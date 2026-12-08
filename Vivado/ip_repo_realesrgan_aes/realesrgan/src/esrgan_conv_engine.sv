`timescale 1ns / 1ps

module esrgan_conv_engine (
    input  logic        clk,
    input  logic        rst_n,

    // Layer command interface
    input  logic        cmd_valid,
    output logic        cmd_ready,
    input  logic [9:0]  img_w,
    input  logic [9:0]  img_h,
    input  logic [18:0] plane_size,
    input  logic [3:0]  cin_groups,
    input  logic [7:0]  actual_cin,
    input  logic [2:0]  cout_groups,
    input  logic [6:0]  actual_cout,
    input  logic [31:0] param_ptr_in,
    input  logic [31:0] param_limit,
    input  logic [31:0] src_base0,
    input  logic [31:0] src_base1,
    input  logic [31:0] src_base2,
    input  logic [31:0] src_base3,
    input  logic [31:0] src_base4,
    input  logic [31:0] dst_base,

    output logic        done,
    output logic        failed,
    output logic        fail_model,
    output logic [31:0] param_ptr_out,

    // Memory client interface
    output logic        mem_req_valid,
    input  logic        mem_req_ready,
    output logic        mem_req_write,
    output logic        mem_req_is_ws,
    output logic [31:0] mem_req_addr,
    output logic [31:0] mem_req_read_limit,
    output logic [63:0] mem_req_wdata,
    output logic [7:0]  mem_req_wstrb,
    input  logic        mem_rsp_valid,
    input  logic        mem_rsp_error,
    input  logic        mem_rsp_oob,
    input  logic [63:0] mem_rsp_rdata
);

    // =========================================================================
    // 1. Constants, Tile Descriptors, and Shared Control Signals
    // =========================================================================
    typedef enum logic [1:0] {
        OWN_NONE  = 2'd0,
        OWN_PARAM = 2'd1,
        OWN_FILL  = 2'd2,
        OWN_DRAIN = 2'd3
    } owner_t;

    typedef enum logic [3:0] {
        F_IDLE,
        F_ROW,
        F_REQ,
        F_WAIT,
        F_PIPE1,
        F_PIPE2,
        F_PIPE3,
        F_PIPE4,
        F_PIPE5,
        F_PIPE6,
        F_COMMIT,
        F_NEXT_ROW,
        F_PUBLISH
    } f_state_t;

    typedef enum logic [2:0] {
        C_IDLE,
        C_INIT,
        C_ISSUE,
        C_DRAIN,
        C_POST,
        C_SAVE,
        C_PUBLISH
    } c_state_t;

    owner_t   owner, selected;
    f_state_t fstate;
    c_state_t cstate;
    logic     prefer_drain;

    logic        active;
    logic        accept_cmd;
    logic        abort_op;
    logic        hdr_shift_bad;
    logic        last_store;

    logic [9:0]  cfg_w, cfg_h;
    logic [18:0] cfg_plane;
    logic [12:0] cfg_w_mul6;
    logic [3:0]  cfg_cin_g;
    logic [7:0]  cfg_cin;
    logic [2:0]  cfg_cout_g;
    logic [6:0]  cfg_cout;
    logic [31:0] cfg_param_limit;
    logic [31:0] cfg_src0, cfg_src1, cfg_src2, cfg_src3, cfg_src4;
    logic [31:0] cfg_dst;

    // Layer hyperparameters loaded from sequential parameter stream
    logic [4:0]         conv_shift;
    logic               leaky_en;
    logic [4:0]         leaky_shift;
    logic               concat_en;
    logic [4:0]         concat_shift;
    logic signed [31:0] leaky_pos, leaky_neg;
    logic signed [31:0] concat_mul0, concat_mul1, concat_mul2, concat_mul3, concat_mul4;

    // Ping-pong slot descriptors (0/1)
    logic [9:0]  act_tile_x0, act_tile_x1, act_tile_y0, act_tile_y1;
    logic [5:0]  act_tile_w0, act_tile_w1;
    logic [2:0]  act_tile_h0, act_tile_h1;
    logic [31:0] act_tile_yoff0, act_tile_yoff1;

    logic [9:0]  out_tile_x0, out_tile_x1, out_tile_y0, out_tile_y1;
    logic [5:0]  out_tile_w0, out_tile_w1;
    logic [2:0]  out_tile_h0, out_tile_h1;
    logic [31:0] out_tile_yoff0, out_tile_yoff1;

    logic [1:0]  act_ready, out_ready;
    logic        fill_slot, comp_slot, drain_slot;
    logic        drain_release;

    // Slot-selected descriptor wires (clean muxes avoid unpacked array comb warnings)
    logic [9:0]  comp_tile_x, comp_tile_y;
    logic [5:0]  comp_tile_w;
    logic [2:0]  comp_tile_h;
    logic [31:0] comp_tile_yoff;

    logic [9:0]  drain_tile_x, drain_tile_y;
    logic [5:0]  drain_tile_w;
    logic [2:0]  drain_tile_h;
    logic [31:0] drain_tile_yoff;

    assign comp_tile_x    = comp_slot ? act_tile_x1    : act_tile_x0;
    assign comp_tile_y    = comp_slot ? act_tile_y1    : act_tile_y0;
    assign comp_tile_w    = comp_slot ? act_tile_w1    : act_tile_w0;
    assign comp_tile_h    = comp_slot ? act_tile_h1    : act_tile_h0;
    assign comp_tile_yoff = comp_slot ? act_tile_yoff1 : act_tile_yoff0;

    assign drain_tile_x    = drain_slot ? out_tile_x1    : out_tile_x0;
    assign drain_tile_y    = drain_slot ? out_tile_y1    : out_tile_y0;
    assign drain_tile_w    = drain_slot ? out_tile_w1    : out_tile_w0;
    assign drain_tile_h    = drain_slot ? out_tile_h1    : out_tile_h0;
    assign drain_tile_yoff = drain_slot ? out_tile_yoff1 : out_tile_yoff0;

    assign cmd_ready   = rst_n && !active;
    assign accept_cmd  = cmd_valid && cmd_ready;
    assign abort_op    = active && ((mem_rsp_valid && mem_rsp_error) || hdr_shift_bad);

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            active     <= 1'b0;
            done       <= 1'b0;
            failed     <= 1'b0;
            fail_model <= 1'b0;
        end else begin
            done       <= last_store && !abort_op;
            failed     <= abort_op;
            fail_model <= active && ((mem_rsp_valid && mem_rsp_oob) || hdr_shift_bad);
            if (accept_cmd) begin
                active <= 1'b1;
            end else if (last_store || abort_op) begin
                active <= 1'b0;
            end
        end
    end

    always_ff @(posedge clk) begin
        if (accept_cmd) begin
            cfg_w           <= img_w;
            cfg_h           <= img_h;
            cfg_plane       <= plane_size;
            cfg_w_mul6      <= {1'b0, img_w, 2'b00} + {2'b00, img_w, 1'b0};
            cfg_cin_g       <= cin_groups;
            cfg_cin         <= actual_cin;
            cfg_cout_g      <= cout_groups;
            cfg_cout        <= actual_cout;
            cfg_param_limit <= param_limit;
            cfg_src0        <= src_base0;
            cfg_src1        <= src_base1;
            cfg_src2        <= src_base2;
            cfg_src3        <= src_base3;
            cfg_src4        <= src_base4;
            cfg_dst         <= dst_base;
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n || accept_cmd) begin
            act_ready <= 2'b00;
            out_ready <= 2'b00;
        end else if (active && !abort_op) begin
            if (fstate == F_PUBLISH) begin
                act_ready[fill_slot] <= 1'b1;
            end
            if (cstate == C_PUBLISH) begin
                act_ready[comp_slot] <= 1'b0;
                out_ready[comp_slot] <= 1'b1;
                if (comp_slot) begin
                    out_tile_x1    <= comp_tile_x;
                    out_tile_y1    <= comp_tile_y;
                    out_tile_w1    <= comp_tile_w;
                    out_tile_h1    <= comp_tile_h;
                    out_tile_yoff1 <= comp_tile_yoff;
                end else begin
                    out_tile_x0    <= comp_tile_x;
                    out_tile_y0    <= comp_tile_y;
                    out_tile_w0    <= comp_tile_w;
                    out_tile_h0    <= comp_tile_h;
                    out_tile_yoff0 <= comp_tile_yoff;
                end
            end
            if (drain_release) begin
                out_ready[drain_slot] <= 1'b0;
            end
        end
    end

    // =========================================================================
    // 2. Sequential Parameter & Weight Stream Loader
    // =========================================================================
    typedef enum logic [2:0] {
        W_IDLE,
        W_HDR_REQ,
        W_HDR_WAIT,
        W_CHAN_REQ,
        W_CHAN_WAIT,
        W_WGT_REQ,
        W_WGT_WAIT,
        W_WGT_COMMIT
    } w_state_t;

    w_state_t    wstate;
    logic        w_hi;
    logic        weights_ready;
    logic [31:0] param_ptr;
    logic [1:0]  w_hdr_idx;
    logic [1:0]  w_og;
    logic [3:0]  w_ig;
    logic [3:0]  w_tap;
    logic [6:0]  w_ig_tap;
    logic [3:0]  w_lane;
    logic [63:0] w_lo_word;

    logic        w_req;
    logic        w_rsp;

    (* max_fanout = 16 *) logic chan_wr_q;
    logic [1:0]   chan_og_q;
    logic [3:0]   chan_lane_q;
    logic [63:0]  chan_data_q;

    logic         wgt_wr_q;
    logic [3:0]   wgt_wr_lane_q;
    logic [8:0]   wgt_wr_addr_q;
    logic [127:0] wgt_wr_data_q;

    (* ram_style = "distributed" *) logic [31:0] coeff_ram [0:63];
    logic [31:0] coeff_q1, coeff_q2;

    logic [31:0]  bias_tbl [0:15][0:3];
    logic [511:0] bias_stage_vec;

    assign w_req = (wstate == W_HDR_REQ) || (wstate == W_CHAN_REQ) || (wstate == W_WGT_REQ);
    assign w_rsp = mem_rsp_valid && (owner == OWN_PARAM);
    assign hdr_shift_bad = (wstate == W_HDR_WAIT) && w_rsp && !mem_rsp_error && (w_hdr_idx == 2'd0)
                        && ((mem_rsp_rdata[7:5]   != 3'd0)
                         || (mem_rsp_rdata[15:13] != 3'd0)
                         || (mem_rsp_rdata[23:21] != 3'd0)
                         || ((cfg_cin > 8'd64) != (mem_rsp_rdata[23:16] != 8'd0)));
    assign param_ptr_out = param_ptr;

    // Reset-free parameter capture & registered local RAM write staging
    always_ff @(posedge clk) begin
        if ((wstate == W_HDR_WAIT) && w_rsp) begin
            case (w_hdr_idx)
                2'd0: begin
                    conv_shift   <= mem_rsp_rdata[4:0];
                    leaky_shift  <= mem_rsp_rdata[12:8];
                    leaky_en     <= (mem_rsp_rdata[15:8] != 8'd0);
                    concat_shift <= mem_rsp_rdata[20:16];
                    concat_en    <= (mem_rsp_rdata[23:16] != 8'd0);
                    leaky_pos    <= $signed(mem_rsp_rdata[63:32]);
                end
                2'd1: begin
                    leaky_neg   <= $signed(mem_rsp_rdata[31:0]);
                    concat_mul0 <= $signed(mem_rsp_rdata[63:32]);
                end
                2'd2: begin
                    concat_mul1 <= $signed(mem_rsp_rdata[31:0]);
                    concat_mul2 <= $signed(mem_rsp_rdata[63:32]);
                end
                2'd3: begin
                    concat_mul3 <= $signed(mem_rsp_rdata[31:0]);
                    concat_mul4 <= $signed(mem_rsp_rdata[63:32]);
                end
            endcase
        end
        if ((wstate == W_CHAN_WAIT) && w_rsp) begin
            chan_og_q   <= w_og;
            chan_lane_q <= w_lane;
            chan_data_q <= mem_rsp_rdata;
        end
        if (chan_wr_q) begin
            coeff_ram[{chan_og_q, chan_lane_q}] <= chan_data_q[63:32];
            bias_tbl[chan_lane_q][chan_og_q]    <= chan_data_q[31:0];
        end
        if ((wstate == W_WGT_WAIT) && !w_hi && w_rsp) begin
            w_lo_word <= mem_rsp_rdata;
        end
        if ((wstate == W_WGT_WAIT) && w_hi && w_rsp) begin
            wgt_wr_lane_q <= w_lane;
            wgt_wr_addr_q <= {w_og, w_ig_tap};
            wgt_wr_data_q <= {mem_rsp_rdata, w_lo_word};
        end
    end

    always_ff @(posedge clk) begin
        if (!rst_n || abort_op) begin
            wstate        <= W_IDLE;
            w_hi          <= 1'b0;
            weights_ready <= 1'b0;
            chan_wr_q     <= 1'b0;
            wgt_wr_q      <= 1'b0;
        end else if (accept_cmd) begin
            wstate        <= W_HDR_REQ;
            w_hi          <= 1'b0;
            weights_ready <= 1'b0;
            chan_wr_q     <= 1'b0;
            wgt_wr_q      <= 1'b0;
            param_ptr     <= param_ptr_in;
            w_hdr_idx     <= 2'd0;
            w_og          <= 2'd0;
            w_ig          <= 4'd0;
            w_tap         <= 4'd0;
            w_ig_tap      <= 7'd0;
            w_lane        <= 4'd0;
        end else if (active) begin
            chan_wr_q <= (wstate == W_CHAN_WAIT) && w_rsp;
            wgt_wr_q  <= (wstate == W_WGT_WAIT)  && w_hi && w_rsp;

            case (wstate)
                W_HDR_REQ: if ((selected == OWN_PARAM) && mem_req_ready) wstate <= W_HDR_WAIT;
                W_HDR_WAIT: if (w_rsp) begin
                    param_ptr <= param_ptr + 32'd8;
                    if (w_hdr_idx == 2'd3) begin
                        w_og   <= 2'd0;
                        w_lane <= 4'd0;
                        wstate <= W_CHAN_REQ;
                    end else begin
                        w_hdr_idx <= w_hdr_idx + 2'd1;
                        wstate    <= W_HDR_REQ;
                    end
                end

                W_CHAN_REQ: if ((selected == OWN_PARAM) && mem_req_ready) wstate <= W_CHAN_WAIT;
                W_CHAN_WAIT: if (w_rsp) begin
                    param_ptr <= param_ptr + 32'd8;
                    if (w_lane == 4'd15) begin
                        w_lane <= 4'd0;
                        if ({1'b0, w_og} + 3'd1 == cfg_cout_g) begin
                            w_og     <= 2'd0;
                            w_ig     <= 4'd0;
                            w_tap    <= 4'd0;
                            w_ig_tap <= 7'd0;
                            w_hi     <= 1'b0;
                            wstate   <= W_WGT_REQ;
                        end else begin
                            w_og   <= w_og + 2'd1;
                            wstate <= W_CHAN_REQ;
                        end
                    end else begin
                        w_lane <= w_lane + 4'd1;
                        wstate <= W_CHAN_REQ;
                    end
                end

                W_WGT_REQ: if ((selected == OWN_PARAM) && mem_req_ready) wstate <= W_WGT_WAIT;
                W_WGT_WAIT: if (w_rsp) begin
                    param_ptr <= param_ptr + 32'd8;
                    w_hi      <= !w_hi;
                    if (!w_hi) begin
                        wstate <= W_WGT_REQ;
                    end else begin
                        if (w_lane == 4'd15) begin
                            w_lane <= 4'd0;
                            if (w_tap == 4'd8) begin
                                w_tap <= 4'd0;
                                if (w_ig + 4'd1 == cfg_cin_g) begin
                                    w_ig     <= 4'd0;
                                    w_ig_tap <= 7'd0;
                                    if ({1'b0, w_og} + 3'd1 == cfg_cout_g) begin
                                        wstate <= W_WGT_COMMIT;
                                    end else begin
                                        w_og   <= w_og + 2'd1;
                                        wstate <= W_WGT_REQ;
                                    end
                                end else begin
                                    w_ig     <= w_ig + 4'd1;
                                    w_ig_tap <= w_ig_tap + 7'd1;
                                    wstate   <= W_WGT_REQ;
                                end
                            end else begin
                                w_tap    <= w_tap + 4'd1;
                                w_ig_tap <= w_ig_tap + 7'd1;
                                wstate   <= W_WGT_REQ;
                            end
                        end else begin
                            w_lane <= w_lane + 4'd1;
                            wstate <= W_WGT_REQ;
                        end
                    end
                end

                W_WGT_COMMIT: begin
                    weights_ready <= 1'b1;
                    wstate        <= W_IDLE;
                end

                default: wstate <= W_IDLE;
            endcase
        end
    end

    // =========================================================================
    // 3. Ping-Pong Activation Tile Loader (TILE_W=32, TILE_H=6, Optional Concat)
    // =========================================================================
    logic     fill_finished;

    logic [9:0]  next_tx, next_ty;
    logic [31:0] next_ty_off;
    logic [10:0] rem_w, rem_h;
    logic [5:0]  next_tw;
    logic [2:0]  next_th;

    logic [9:0]  fill_cur_x, fill_cur_y;
    logic [5:0]  fill_cur_w;
    logic [2:0]  fill_cur_h;
    logic [31:0] fill_cur_start_off;

    logic [7:0]  fill_ic;
    logic [2:0]  fill_ly;
    logic [5:0]  fill_lx, fill_first_lx, fill_end_lx;
    logic [31:0] fill_ch_base, fill_row_ptr, fill_addr;
    logic signed [31:0] fill_branch_mul;

    logic [2:0]  fill_step, fill_pend_step;
    logic [5:0]  fill_pend_lx;
    logic [2:0]  fill_pend_lane;
    logic        fill_row_done;

    logic        fill_req, fill_rsp;
    logic        fill_has_right;
    logic [5:0]  fill_rem_lx;
    logic [2:0]  fill_bank_room, fill_s1;
    logic [3:0]  fill_word_room;
    logic [31:0] next_start_off;

    logic        fill_top_skip, fill_bot_skip;
    logic [5:0]  fill_lx_next;
    logic [31:0] fill_next_ch_base;
    logic signed [31:0] fill_next_branch_mul;

    // 6-stage virtual concat scaler pipeline (reset-free single-DSP48E2)
    logic [31:0]        cat_raw_q;
    logic signed [40:0] cat_rbias;
    logic [31:0]        cat_scaled_q;

    logic [31:0] wr_payload;
    logic [3:0]  act_wr_en;
    logic [11:0] act_wr_addr;
    logic [31:0] act_wr_bytes;

    function automatic logic [7:0] clamp41_only_i8(
        input logic signed [40:0] sh_val
    );
        begin
            if (sh_val > 41'sd127)       clamp41_only_i8 = 8'sd127;
            else if (sh_val < -41'sd127) clamp41_only_i8 = -8'sd127;
            else                         clamp41_only_i8 = sh_val[7:0];
        end
    endfunction

    assign fill_req     = (fstate == F_REQ);
    assign fill_rsp     = mem_rsp_valid && (owner == OWN_FILL);

    assign rem_w          = {1'b0, cfg_w} - {1'b0, next_tx};
    assign rem_h          = {1'b0, cfg_h} - {1'b0, next_ty};
    assign next_tw        = (rem_w < 11'd32) ? rem_w[5:0] : 6'd32;
    assign next_th        = (rem_h < 11'd6)  ? rem_h[2:0] : 3'd6;
    assign next_start_off = next_ty_off + {22'd0, next_tx}
                          - ((next_tx != 10'd0) ? 32'd1 : 32'd0)
                          - ((next_ty != 10'd0) ? {22'd0, cfg_w} : 32'd0);

    assign fill_first_lx  = (fill_cur_x == 10'd0) ? 6'd1 : 6'd0;
    assign fill_has_right = ({1'b0, fill_cur_x} + {5'd0, fill_cur_w}) < {1'b0, cfg_w};
    assign fill_end_lx    = fill_cur_w + 6'd1 + {5'd0, fill_has_right};

    assign fill_rem_lx    = fill_end_lx - fill_lx;
    assign fill_bank_room = 3'd4 - {1'b0, fill_lx[1:0]};
    assign fill_word_room = 4'd8 - {1'b0, fill_addr[2:0]};
    assign fill_s1        = (fill_rem_lx < {3'd0, fill_bank_room}) ? fill_rem_lx[2:0] : fill_bank_room;
    assign fill_step      = ({1'b0, fill_s1} < fill_word_room) ? fill_s1 : fill_word_room[2:0];

    assign fill_top_skip = (fill_cur_y == 10'd0) && (fill_ly == 3'd0);
    assign fill_bot_skip = ({1'b0, fill_ly} == ({1'b0, fill_cur_h} + 4'd1))
                        && (({1'b0, fill_cur_y} + {8'd0, fill_cur_h}) >= {1'b0, cfg_h});
    assign fill_lx_next  = fill_lx + {3'd0, fill_pend_step};

    always_comb begin
        fill_next_ch_base    = fill_ch_base + {13'd0, cfg_plane};
        fill_next_branch_mul = fill_branch_mul;
        if (concat_en) begin
            if (fill_ic == 8'd63) begin
                fill_next_ch_base    = cfg_src1;
                fill_next_branch_mul = concat_mul1;
            end else if (fill_ic == 8'd95) begin
                fill_next_ch_base    = cfg_src2;
                fill_next_branch_mul = concat_mul2;
            end else if (fill_ic == 8'd127) begin
                fill_next_ch_base    = cfg_src3;
                fill_next_branch_mul = concat_mul3;
            end else if (fill_ic == 8'd159) begin
                fill_next_ch_base    = cfg_src4;
                fill_next_branch_mul = concat_mul4;
            end
        end
    end

    // Reset-free concat scaler datapath (single-DSP48E2 AREG/BREG -> MREG -> PREG)
    always_ff @(posedge clk) begin
        if (fstate == F_WAIT && fill_rsp) begin
            cat_raw_q <= mem_rsp_rdata[{fill_pend_lane, 3'b000} +: 32];
        end
        if (fstate == F_PIPE1) begin
            cat_rbias <= (concat_shift == 5'd0) ? 41'sd0 : (41'sd1 <<< (concat_shift - 5'd1));
        end
    end

    for (genvar b = 0; b < 4; b++) begin : gen_cat_lane
        (* use_dsp = "yes" *) logic signed [7:0]  cat_lo_a, cat_hi_a;
        (* use_dsp = "yes" *) logic signed [17:0] cat_lo_b;
        (* use_dsp = "yes" *) logic signed [14:0] cat_hi_b;
        (* use_dsp = "yes" *) logic signed [25:0] cat_lo_m, cat_lo_p;
        (* use_dsp = "yes" *) logic signed [22:0] cat_hi_m, cat_hi_p;
        (* use_dsp = "no" *)  logic signed [40:0] cat_sum, cat_sh;

        always_ff @(posedge clk) begin
            // Stage 1: DSP AREG/BREG
            cat_lo_a <= $signed(cat_raw_q[b*8 +: 8]);
            cat_lo_b <= $signed({1'b0, fill_branch_mul[16:0]});
            cat_hi_a <= $signed(cat_raw_q[b*8 +: 8]);
            cat_hi_b <= $signed(fill_branch_mul[31:17]);

            // Stage 2: DSP MREG
            cat_lo_m <= cat_lo_a * cat_lo_b;
            cat_hi_m <= cat_hi_a * cat_hi_b;

            // Stage 3: DSP PREG
            cat_lo_p <= cat_lo_m;
            cat_hi_p <= cat_hi_m;

            // Stage 4: Fabric recombination + rounding bias
            cat_sum <= {{15{cat_lo_p[25]}}, cat_lo_p} + {cat_hi_p[22], cat_hi_p, 17'd0} + cat_rbias;

            // Stage 5: Split variable shift
            cat_sh <= cat_sum >>> concat_shift;

            // Stage 6: Clamped INT8 output
            if (fstate == F_PIPE6) begin
                cat_scaled_q[b*8 +: 8] <= clamp41_only_i8(cat_sh);
            end
        end
    end

    // Direct 4-bank activation write routing (registered stage F_COMMIT)
    assign wr_payload  = concat_en ? cat_scaled_q : cat_raw_q;
    assign act_wr_addr = {fill_slot, fill_ic[7:4], fill_ly[2:0], fill_pend_lx[5:2]};

    for (genvar b = 0; b < 4; b++) begin : gen_fill_bank_wr
        localparam logic [1:0] B_ID = b;
        logic       in_range;
        logic [1:0] lane_off;

        assign in_range = (fstate == F_COMMIT)
                       && (B_ID >= fill_pend_lx[1:0])
                       && ({1'b0, B_ID} < ({1'b0, fill_pend_lx[1:0]} + fill_pend_step));
        assign lane_off = B_ID - fill_pend_lx[1:0];
        assign act_wr_en[b]            = in_range;
        assign act_wr_bytes[b*8 +: 8]  = in_range ? wr_payload[lane_off*8 +: 8] : 8'd0;
    end

    always_ff @(posedge clk) begin
        if (!rst_n || abort_op) begin
            fstate        <= F_IDLE;
            fill_finished <= 1'b0;
            fill_slot     <= 1'b0;
        end else if (accept_cmd) begin
            fstate        <= F_IDLE;
            fill_finished <= 1'b0;
            fill_slot     <= 1'b0;
            next_tx       <= 10'd0;
            next_ty       <= 10'd0;
            next_ty_off   <= 32'd0;
        end else if (active) begin
            case (fstate)
                F_IDLE: begin
                    if (weights_ready && !fill_finished && !act_ready[fill_slot]) begin
                        if (fill_slot) begin
                            act_tile_x1    <= next_tx;
                            act_tile_y1    <= next_ty;
                            act_tile_w1    <= next_tw;
                            act_tile_h1    <= next_th;
                            act_tile_yoff1 <= next_ty_off;
                        end else begin
                            act_tile_x0    <= next_tx;
                            act_tile_y0    <= next_ty;
                            act_tile_w0    <= next_tw;
                            act_tile_h0    <= next_th;
                            act_tile_yoff0 <= next_ty_off;
                        end

                        fill_cur_x         <= next_tx;
                        fill_cur_y         <= next_ty;
                        fill_cur_w         <= next_tw;
                        fill_cur_h         <= next_th;
                        fill_cur_start_off <= next_start_off;
                        fill_ch_base       <= cfg_src0;
                        fill_branch_mul    <= concat_mul0;
                        fill_ic            <= 8'd0;
                        fill_ly            <= 3'd0;
                        fill_row_ptr       <= cfg_src0 + next_start_off;
                        fstate             <= F_ROW;
                    end
                end

                F_ROW: begin
                    if (fill_top_skip || fill_bot_skip) begin
                        fstate <= F_NEXT_ROW;
                    end else begin
                        fill_lx   <= fill_first_lx;
                        fill_addr <= fill_row_ptr;
                        fstate    <= F_REQ;
                    end
                end

                F_REQ: if ((selected == OWN_FILL) && mem_req_ready) begin
                    fill_pend_step <= fill_step;
                    fill_pend_lx   <= fill_lx;
                    fill_pend_lane <= fill_addr[2:0];
                    fstate         <= F_WAIT;
                end

                F_WAIT: if (fill_rsp) begin
                    fill_lx       <= fill_lx_next;
                    fill_addr     <= fill_addr + {29'd0, fill_pend_step};
                    fill_row_done <= (fill_lx_next == fill_end_lx);
                    fstate        <= concat_en ? F_PIPE1 : F_COMMIT;
                end

                F_PIPE1: fstate <= F_PIPE2;

                F_PIPE2: fstate <= F_PIPE3;

                F_PIPE3: fstate <= F_PIPE4;

                F_PIPE4: fstate <= F_PIPE5;

                F_PIPE5: fstate <= F_PIPE6;

                F_PIPE6: fstate <= F_COMMIT;

                F_COMMIT: begin
                    if (fill_row_done) begin
                        fill_row_ptr <= fill_row_ptr + {22'd0, cfg_w};
                        fstate       <= F_NEXT_ROW;
                    end else begin
                        fstate <= F_REQ;
                    end
                end

                F_NEXT_ROW: begin
                    if (fill_ly == (fill_cur_h + 3'd1)) begin
                        fill_ly <= 3'd0;
                        if ((fill_ic + 8'd1) == cfg_cin) begin
                            fstate <= F_PUBLISH;
                        end else begin
                            fill_ic         <= fill_ic + 8'd1;
                            fill_ch_base    <= fill_next_ch_base;
                            fill_branch_mul <= fill_next_branch_mul;
                            fill_row_ptr    <= fill_next_ch_base + fill_cur_start_off;
                            fstate          <= F_ROW;
                        end
                    end else begin
                        fill_ly <= fill_ly + 3'd1;
                        fstate  <= F_ROW;
                    end
                end

                F_PUBLISH: begin
                    fill_slot <= !fill_slot;
                    if (({1'b0, next_tx} + 11'd32) < {1'b0, cfg_w}) begin
                        next_tx <= next_tx + 10'd32;
                    end else begin
                        next_tx     <= 10'd0;
                        next_ty     <= next_ty + 10'd6;
                        next_ty_off <= next_ty_off + {19'd0, cfg_w_mul6};
                        if (({1'b0, next_ty} + 11'd6) >= {1'b0, cfg_h}) begin
                            fill_finished <= 1'b1;
                        end
                    end
                    fstate <= F_IDLE;
                end

                default: fstate <= F_IDLE;
            endcase
        end
    end

    // =========================================================================
    // 4. Compute Scheduler, Storage Banks, MAC Array & Requant Pipeline
    // =========================================================================
    logic [1:0]  c_og;
    logic [2:0]  c_row;
    logic [2:0]  c_vec, c_vec_last;
    logic [3:0]  c_ig;
    logic [1:0]  c_tap_y, c_tap_x;
    logic [6:0]  c_ig_tap;
    logic [3:0]  post_lane, post_last_lane;

    (* max_fanout = 16 *) logic pipe_rst_n;
    logic        init_stage;
    logic        c_issue_now, c_last_issue;

    // 4-stage RAM-command -> OREG -> Post-Mux Broadcast pipeline
    (* max_fanout = 16 *) logic       b0_rd_en;
    logic [11:0] b0_act_b0, b0_act_b1, b0_act_b23;
    (* max_fanout = 16 *) logic [8:0] b0_wgt_addr;
    logic        b0_last, b1_last, b2_last, b3_last;
    logic        b1_issue, b2_issue, b3_issue;
    logic [1:0]  b0_tap_x, b1_tap_x, b2_tap_x;
    logic [3:0]  b0_px_mask, b1_px_mask, b2_px_mask;
    logic [15:0] b0_ch_mask, b1_ch_mask, b2_ch_mask;

    logic [511:0] mac_act_comb;
    logic [511:0] b3_act_vec;
    logic [2047:0] b3_wgt_vec;

    logic        mac_done;
    logic [127:0] psum_sel;

    logic        rq_v1, rq_last1;
    logic [3:0]  rq_lane1;
    logic        rq_in_valid, rq_in_last;
    logic [3:0]  rq_in_lane;
    logic        rq_out_valid, rq_out_last;
    logic [3:0]  rq_out_lane;
    logic [31:0] rq_out_bytes;

    logic [511:0]  act_rdata;
    logic [2047:0] wgt_rdata;
    logic [31:0]   out_rdata;

    logic [11:0] act_rd_b0, act_rd_b1, act_rd_b23;
    logic [2:0]  c_read_ly;
    logic [10:0] sample_y_p1, first_sample_x_p1;
    logic        row_in_bounds;
    logic [3:0]  next_px_mask;
    logic [15:0] next_ch_mask;

    assign c_issue_now    = active && (cstate == C_ISSUE);
    assign c_last_issue   = (c_tap_x == 2'd2) && (c_tap_y == 2'd2) && ((c_ig + 4'd1) == cfg_cin_g);
    assign c_vec_last     = (comp_tile_w - 6'd1) >> 2;
    assign post_last_lane = (cfg_cout < 7'd16) ? (cfg_cout[3:0] - 4'd1) : 4'd15;

    assign c_read_ly         = c_row + {1'b0, c_tap_y};
    assign sample_y_p1       = {1'b0, comp_tile_y} + {8'd0, c_read_ly};
    assign row_in_bounds     = (sample_y_p1 != 11'd0) && (sample_y_p1 <= {1'b0, cfg_h});
    assign first_sample_x_p1 = {1'b0, comp_tile_x} + {6'd0, c_vec, 2'b00} + {9'd0, c_tap_x};

    assign act_rd_b0  = {comp_slot, c_ig, c_read_ly, ({1'b0, c_vec}) + {3'd0, (2'd0 < c_tap_x)}};
    assign act_rd_b1  = {comp_slot, c_ig, c_read_ly, ({1'b0, c_vec}) + {3'd0, (2'd1 < c_tap_x)}};
    assign act_rd_b23 = {comp_slot, c_ig, c_read_ly, 1'b0, c_vec};

    for (genvar p = 0; p < 4; p++) begin : gen_mac_act
        localparam logic [1:0]  PX_ID    = p;
        localparam logic [10:0] PX_ID_11 = p;
        logic [1:0]   sel_bank;
        logic [127:0] bank_word;
        logic [10:0]  sx_p1;

        assign sx_p1           = first_sample_x_p1 + PX_ID_11;
        assign next_px_mask[p] = row_in_bounds && (sx_p1 != 11'd0) && (sx_p1 <= {1'b0, cfg_w});
        assign sel_bank        = PX_ID + b2_tap_x;
        assign bank_word       = act_rdata[sel_bank*128 +: 128];

        for (genvar i = 0; i < 16; i++) begin : gen_ch
            assign mac_act_comb[(p*16 + i)*8 +: 8] = (b2_px_mask[p] && b2_ch_mask[i])
                                                   ? bank_word[i*8 +: 8] : 8'd0;
        end
    end

    for (genvar i = 0; i < 16; i++) begin : gen_ch_mask
        localparam logic [3:0] CH_ID = i;
        assign next_ch_mask[i] = ({c_ig, CH_ID} < cfg_cin);
    end

    always_ff @(posedge clk) begin
        pipe_rst_n <= rst_n && active;
    end

    always_ff @(posedge clk) begin
        if (!pipe_rst_n) begin
            init_stage  <= 1'b0;
            b0_rd_en    <= 1'b0;
            b0_last     <= 1'b0;
            b1_issue    <= 1'b0;
            b1_last     <= 1'b0;
            b2_issue    <= 1'b0;
            b2_last     <= 1'b0;
            b3_issue    <= 1'b0;
            b3_last     <= 1'b0;
            rq_v1       <= 1'b0;
            rq_last1    <= 1'b0;
            rq_lane1    <= 4'd0;
            rq_in_valid <= 1'b0;
            rq_in_last  <= 1'b0;
            rq_in_lane  <= 4'd0;
        end else begin
            init_stage <= active && (cstate == C_INIT);

            b0_rd_en <= c_issue_now;
            b0_last  <= c_issue_now && c_last_issue;
            b1_issue <= b0_rd_en;
            b1_last  <= b0_last;
            b2_issue <= b1_issue;
            b2_last  <= b1_last;
            b3_issue <= b2_issue;
            b3_last  <= b2_last;

            rq_v1 <= (cstate == C_POST);
            if (cstate == C_POST) begin
                rq_last1 <= (post_lane == post_last_lane);
                rq_lane1 <= post_lane;
            end else begin
                rq_last1 <= 1'b0;
            end
            rq_in_valid <= rq_v1;
            rq_in_last  <= rq_last1;
            rq_in_lane  <= rq_lane1;
        end
    end

    // Reset-free datapath staging between banks, bias, MAC quadrants, and requant
    always_ff @(posedge clk) begin
        if (cstate == C_INIT) begin
            for (int o = 0; o < 16; o++) begin
                bias_stage_vec[o*32 +: 32] <= bias_tbl[o][c_og];
            end
        end
        if (c_issue_now) begin
            b0_act_b0   <= act_rd_b0;
            b0_act_b1   <= act_rd_b1;
            b0_act_b23  <= act_rd_b23;
            b0_wgt_addr <= {c_og, c_ig_tap};
            b0_tap_x    <= c_tap_x;
            b0_px_mask  <= next_px_mask;
            b0_ch_mask  <= next_ch_mask;
        end
        b1_tap_x   <= b0_tap_x;
        b1_px_mask <= b0_px_mask;
        b1_ch_mask <= b0_ch_mask;
        b2_tap_x   <= b1_tap_x;
        b2_px_mask <= b1_px_mask;
        b2_ch_mask <= b1_ch_mask;

        b3_act_vec <= mac_act_comb;
        b3_wgt_vec <= wgt_rdata;

        if (cstate == C_POST) begin
            coeff_q1 <= coeff_ram[{c_og, post_lane}];
        end
        coeff_q2 <= coeff_q1;
    end

    always_ff @(posedge clk) begin
        if (!rst_n || abort_op) begin
            cstate    <= C_IDLE;
            comp_slot <= 1'b0;
        end else if (accept_cmd) begin
            cstate    <= C_IDLE;
            comp_slot <= 1'b0;
        end else if (active) begin
            case (cstate)
                C_IDLE: begin
                    if (weights_ready && act_ready[comp_slot] && !out_ready[comp_slot]) begin
                        c_og   <= 2'd0;
                        c_row  <= 3'd0;
                        c_vec  <= 3'd0;
                        cstate <= C_INIT;
                    end
                end

                C_INIT: begin
                    c_ig     <= 4'd0;
                    c_tap_y  <= 2'd0;
                    c_tap_x  <= 2'd0;
                    c_ig_tap <= 7'd0;
                    cstate   <= C_ISSUE;
                end

                C_ISSUE: begin
                    c_ig_tap <= c_ig_tap + 7'd1;
                    if (c_tap_x == 2'd2) begin
                        c_tap_x <= 2'd0;
                        if (c_tap_y == 2'd2) begin
                            c_tap_y <= 2'd0;
                            if ((c_ig + 4'd1) == cfg_cin_g) begin
                                cstate <= C_DRAIN;
                            end else begin
                                c_ig <= c_ig + 4'd1;
                            end
                        end else begin
                            c_tap_y <= c_tap_y + 2'd1;
                        end
                    end else begin
                        c_tap_x <= c_tap_x + 2'd1;
                    end
                end

                C_DRAIN: if (mac_done) begin
                    post_lane <= 4'd0;
                    cstate    <= C_POST;
                end

                C_POST: begin
                    if (post_lane == post_last_lane) begin
                        cstate <= C_SAVE;
                    end else begin
                        post_lane <= post_lane + 4'd1;
                    end
                end

                C_SAVE: if (rq_out_valid && rq_out_last) begin
                    if (c_vec != c_vec_last) begin
                        c_vec  <= c_vec + 3'd1;
                        cstate <= C_INIT;
                    end else begin
                        c_vec <= 3'd0;
                        if ((c_row + 3'd1) < comp_tile_h) begin
                            c_row  <= c_row + 3'd1;
                            cstate <= C_INIT;
                        end else begin
                            c_row <= 3'd0;
                            if (({1'b0, c_og} + 3'd1) == cfg_cout_g) begin
                                cstate <= C_PUBLISH;
                            end else begin
                                c_og   <= c_og + 2'd1;
                                cstate <= C_INIT;
                            end
                        end
                    end
                end

                C_PUBLISH: begin
                    comp_slot <= !comp_slot;
                    cstate    <= C_IDLE;
                end

                default: cstate <= C_IDLE;
            endcase
        end
    end

    // =========================================================================
    // 5. Output Tile Drain Writer
    // =========================================================================
    typedef enum logic [2:0] {
        D_IDLE,
        D_FETCH1,
        D_FETCH2,
        D_CAP,
        D_REQ,
        D_WAIT
    } d_state_t;

    d_state_t    dstate;
    logic [5:0]  d_oc;
    logic [2:0]  d_row;
    logic [2:0]  d_vec, d_vec_last;
    logic [31:0] d_ch_base, d_row_base, d_addr;
    logic [2:0]  d_wr_lane;
    logic [31:0] d_pkt;
    logic [2:0]  d_pkt_bytes, d_sent, d_step, d_pend_step;
    logic        d_req, d_rsp;
    logic        d_last_beat, d_last_vec, d_last_row, d_last_oc;

    logic [5:0]  d_rem_w;
    logic [2:0]  d_rem_b, d_next_sent;
    logic [3:0]  d_word_room;
    logic [31:0] d_next_ch, d_next_row_base;
    logic [31:0] d_pkt_shifted;
    logic [3:0]  d_base_strb;

    assign d_wr_lane       = d_addr[2:0];
    assign d_req           = (dstate == D_REQ);
    assign d_rsp           = mem_rsp_valid && (owner == OWN_DRAIN);
    assign d_vec_last      = (drain_tile_w - 6'd1) >> 2;
    assign d_rem_w         = drain_tile_w - {d_vec, 2'b00};
    assign d_rem_b         = d_pkt_bytes - d_sent;
    assign d_word_room     = 4'd8 - {1'b0, d_wr_lane};
    assign d_step          = ({1'b0, d_rem_b} < d_word_room) ? d_rem_b : d_word_room[2:0];
    assign d_next_sent     = d_sent + d_pend_step;
    assign d_next_row_base = d_row_base + {22'd0, cfg_w};
    assign d_next_ch       = d_ch_base + {13'd0, cfg_plane};

    assign d_pkt_shifted = d_pkt >> {d_sent[1:0], 3'b000};
    assign d_base_strb   = 4'hF >> (3'd4 - d_step);

    assign d_last_beat   = ((d_sent + d_pend_step) == d_pkt_bytes);
    assign d_last_vec    = (d_vec == d_vec_last);
    assign d_last_row    = ((d_row + 3'd1) == drain_tile_h);
    assign d_last_oc     = (({1'b0, d_oc} + 7'd1) == cfg_cout);
    assign drain_release = (dstate == D_WAIT) && d_rsp && d_last_beat
                        && d_last_vec && d_last_row && d_last_oc;
    assign last_store    = active && drain_release
                        && (({1'b0, drain_tile_x} + {5'd0, drain_tile_w}) == {1'b0, cfg_w})
                        && (({1'b0, drain_tile_y} + {8'd0, drain_tile_h}) == {1'b0, cfg_h});

    always_ff @(posedge clk) begin
        if (!rst_n || abort_op) begin
            dstate     <= D_IDLE;
            drain_slot <= 1'b0;
        end else if (accept_cmd) begin
            dstate     <= D_IDLE;
            drain_slot <= 1'b0;
        end else if (active) begin
            case (dstate)
                D_IDLE: if (out_ready[drain_slot]) begin
                    d_oc       <= 6'd0;
                    d_row      <= 3'd0;
                    d_vec      <= 3'd0;
                    d_ch_base  <= cfg_dst;
                    d_row_base <= cfg_dst + drain_tile_yoff + {22'd0, drain_tile_x};
                    d_addr     <= cfg_dst + drain_tile_yoff + {22'd0, drain_tile_x};
                    dstate     <= D_FETCH1;
                end

                D_FETCH1: begin
                    dstate <= D_FETCH2;
                end

                D_FETCH2: begin
                    dstate <= D_CAP;
                end

                D_CAP: begin
                    d_pkt       <= out_rdata;
                    d_pkt_bytes <= (d_rem_w < 6'd4) ? d_rem_w[2:0] : 3'd4;
                    d_sent      <= 3'd0;
                    dstate      <= D_REQ;
                end

                D_REQ: if ((selected == OWN_DRAIN) && mem_req_ready) begin
                    d_pend_step <= d_step;
                    dstate      <= D_WAIT;
                end

                D_WAIT: if (d_rsp) begin
                    d_sent <= d_next_sent;
                    d_addr <= d_addr + {29'd0, d_pend_step};
                    if (d_next_sent != d_pkt_bytes) begin
                        dstate <= D_REQ;
                    end else if (!d_last_vec) begin
                        d_vec  <= d_vec + 3'd1;
                        dstate <= D_FETCH1;
                    end else begin
                        d_vec <= 3'd0;
                        if (!d_last_row) begin
                            d_row      <= d_row + 3'd1;
                            d_row_base <= d_next_row_base;
                            d_addr     <= d_next_row_base;
                            dstate     <= D_FETCH1;
                        end else begin
                            d_row <= 3'd0;
                            if (d_last_oc) begin
                                drain_slot <= !drain_slot;
                                dstate     <= D_IDLE;
                            end else begin
                                d_oc       <= d_oc + 6'd1;
                                d_ch_base  <= d_next_ch;
                                d_row_base <= d_next_ch + drain_tile_yoff + {22'd0, drain_tile_x};
                                d_addr     <= d_next_ch + drain_tile_yoff + {22'd0, drain_tile_x};
                                dstate     <= D_FETCH1;
                            end
                        end
                    end
                end

                default: dstate <= D_IDLE;
            endcase
        end
    end

    // =========================================================================
    // 6. Shared Memory Port Arbiter & Sub-Block Instantiations
    // =========================================================================
    always_comb begin
        selected = OWN_NONE;
        if (active && (owner == OWN_NONE)) begin
            if (w_req)                                       selected = OWN_PARAM;
            else if (d_req && (!fill_req || prefer_drain))   selected = OWN_DRAIN;
            else if (fill_req)                               selected = OWN_FILL;
        end

        mem_req_valid      = (selected != OWN_NONE);
        mem_req_write      = (selected == OWN_DRAIN);
        mem_req_is_ws      = (selected == OWN_FILL) || (selected == OWN_DRAIN);
        mem_req_addr       = 32'd0;
        mem_req_read_limit = cfg_param_limit;
        mem_req_wdata      = 64'd0;
        mem_req_wstrb      = 8'd0;

        case (selected)
            OWN_PARAM: begin
                mem_req_addr = param_ptr;
            end
            OWN_FILL: begin
                mem_req_addr = fill_addr;
            end
            OWN_DRAIN: begin
                mem_req_addr  = d_addr;
                mem_req_wdata = {32'd0, d_pkt_shifted} << {d_wr_lane, 3'b000};
                mem_req_wstrb = {4'd0, d_base_strb} << d_wr_lane;
            end
            default: begin end
        endcase
    end

    always_ff @(posedge clk) begin
        if (!rst_n || accept_cmd) begin
            owner        <= OWN_NONE;
            prefer_drain <= 1'b0;
        end else if (active) begin
            if (mem_rsp_valid) begin
                owner <= OWN_NONE;
            end
            if (mem_req_valid && mem_req_ready) begin
                owner <= selected;
                if (selected == OWN_FILL)  prefer_drain <= 1'b1;
                if (selected == OWN_DRAIN) prefer_drain <= 1'b0;
            end
        end
    end

    esrgan_conv_banks u_banks (
        .clk            (clk),
        .act_wr_en      (act_wr_en),
        .act_wr_ch_lane (fill_ic[3:0]),
        .act_wr_addr    (act_wr_addr),
        .act_wr_bytes   (act_wr_bytes),
        .act_rd_en      (b0_rd_en),
        .act_rd_addr_b0 (b0_act_b0),
        .act_rd_addr_b1 (b0_act_b1),
        .act_rd_addr_b23(b0_act_b23),
        .act_rdata      (act_rdata),

        .wgt_wr_en      (wgt_wr_q),
        .wgt_wr_lane    (wgt_wr_lane_q),
        .wgt_wr_addr    (wgt_wr_addr_q),
        .wgt_wr_data    (wgt_wr_data_q),
        .wgt_rd_en      (b0_rd_en),
        .wgt_rd_addr    (b0_wgt_addr),
        .wgt_rdata      (wgt_rdata),

        .out_wr_en      (rq_out_valid),
        .out_wr_lane    (rq_out_lane),
        .out_wr_addr    ({comp_slot, c_og, c_row, c_vec}),
        .out_wr_data    (rq_out_bytes),
        .out_rd_en      (dstate == D_FETCH1),
        .out_rd_lane    (d_oc[3:0]),
        .out_rd_addr    ({drain_slot, d_oc[5:4], d_row, d_vec}),
        .out_rdata      (out_rdata)
    );

    esrgan_mac_array u_mac (
        .clk        (clk),
        .rst_n      (pipe_rst_n),
        .issue      (b3_issue),
        .last_issue (b3_last),
        .acc_init   (init_stage),
        .act_vec    (b3_act_vec),
        .wgt_vec    (b3_wgt_vec),
        .bias_vec   (bias_stage_vec),
        .rd_lane    (post_lane),
        .mac_done   (mac_done),
        .psum_sel   (psum_sel)
    );

    esrgan_requant_unit u_requant (
        .clk         (clk),
        .rst_n       (pipe_rst_n),
        .in_valid    (rq_in_valid),
        .in_last     (rq_in_last),
        .in_lane     (rq_in_lane),
        .psum_in     (psum_sel),
        .coeff_in    ($signed(coeff_q2)),
        .conv_shift  (conv_shift),
        .leaky_en    (leaky_en),
        .leaky_pos   (leaky_pos),
        .leaky_neg   (leaky_neg),
        .leaky_shift (leaky_shift),
        .out_valid   (rq_out_valid),
        .out_last    (rq_out_last),
        .out_lane    (rq_out_lane),
        .out_bytes   (rq_out_bytes)
    );

endmodule
