`timescale 1ns / 1ps

module esrgan_simd_unit (
    input  logic               clk,
    input  logic               rst_n,

    // Mode 0: 8-byte/cycle residual Add | Mode 1: Fast Nearest x2 Upsample
    input  logic               start,
    input  logic               mode_up2,
    input  logic [31:0]        src_a_base,
    input  logic [31:0]        src_b_base,
    input  logic [31:0]        dst_base,
    input  logic [19:0]        add_words,
    input  logic signed [31:0] mul_a,
    input  logic signed [31:0] mul_b,
    input  logic [4:0]         add_shift,
    input  logic [8:0]         up_in_w,
    input  logic [8:0]         up_in_h,

    output logic               done,
    output logic               failed,

    // Memory client interface (workspace only)
    output logic               mem_req_valid,
    input  logic               mem_req_ready,
    output logic               mem_req_write,
    output logic [31:0]        mem_req_addr,
    output logic [63:0]        mem_req_wdata,
    output logic [7:0]         mem_req_wstrb,
    input  logic               mem_rsp_valid,
    input  logic               mem_rsp_error,
    input  logic [63:0]        mem_rsp_rdata
);

    // =========================================================================
    // 1. State and Control Registers
    // =========================================================================
    typedef enum logic [4:0] {
        S_IDLE,
        S_ADD_RDA_REQ,
        S_ADD_RDA_WAIT,
        S_ADD_RDB_REQ,
        S_ADD_RDB_WAIT,
        S_ADD_PIPE1,
        S_ADD_PIPE2,
        S_ADD_PIPE3,
        S_ADD_PIPE4,
        S_ADD_PIPE5,
        S_ADD_PIPE6,
        S_ADD_PIPE7,
        S_ADD_WR_REQ,
        S_ADD_WR_WAIT,
        S_UP_RD_REQ,
        S_UP_RD_WAIT,
        S_UP_WR_REQ,
        S_UP_WR_WAIT
    } state_t;

    state_t state;

    logic [31:0] ptr_a, ptr_b, ptr_dst;
    logic [19:0] words_rem;

    // Nearest x2 pointers and counters
    logic [5:0]  up_ch;
    logic [8:0]  up_x, up_y;
    logic [8:0]  up_w_q, up_h_q;
    logic [9:0]  up_out_w;
    logic [31:0] up_in_ptr, up_row0_ptr, up_row1_ptr, up_wr_ptr;
    logic [2:0]  up_wr_lane;
    logic        up_second_row;
    logic [2:0]  up_step;
    logic [3:0]  up_dup_total, up_dup_sent, up_beat_len;
    logic [63:0] up_dup_pkt;

    // Combinational helpers (outside always_ff / always_comb)
    logic [8:0]  up_rem_x;
    logic [3:0]  up_in_room, up_s1;
    logic [3:0]  up_rem_dup, up_w_room;
    logic [3:0]  up_next_sent;
    logic [63:0] up_pkt_sh;
    logic [31:0] up_raw4;
    logic [7:0]  up_base_strb;
    logic [31:0] up_r1_end;
    logic [9:0]  up_next_x, up_next_y;

    // =========================================================================
    // 2. Reset-Free 8-Lane SIMD Add Datapath (7 Pipeline Stages, Single-DSP48E2)
    // =========================================================================
    logic [63:0]        word_a_q, word_b_q;
    logic [4:0]         add_shift_q;
    logic signed [40:0] add_rbias_q;
    logic [63:0]        add_out_q;

    function automatic logic [7:0] clamp41_only_i8(
        input logic signed [40:0] sh_val
    );
        begin
            if (sh_val > 41'sd127)       clamp41_only_i8 = 8'sd127;
            else if (sh_val < -41'sd127) clamp41_only_i8 = -8'sd127;
            else                         clamp41_only_i8 = sh_val[7:0];
        end
    endfunction

    always_ff @(posedge clk) begin
        if (state == S_ADD_RDA_WAIT && mem_rsp_valid) begin
            word_a_q <= mem_rsp_rdata;
        end
        if (state == S_ADD_RDB_WAIT && mem_rsp_valid) begin
            word_b_q <= mem_rsp_rdata;
        end
        if (state == S_ADD_PIPE1) begin
            add_shift_q <= add_shift;
            add_rbias_q <= (add_shift == 5'd0) ? 41'sd0 : (41'sd1 <<< (add_shift - 5'd1));
        end
    end

    for (genvar k = 0; k < 8; k++) begin : gen_add_lane
        (* use_dsp = "yes" *) logic signed [7:0]  a_lo_a, a_hi_a, b_lo_a, b_hi_a;
        (* use_dsp = "yes" *) logic signed [17:0] a_lo_b, b_lo_b;
        (* use_dsp = "yes" *) logic signed [14:0] a_hi_b, b_hi_b;
        (* use_dsp = "yes" *) logic signed [25:0] a_lo_m, a_lo_p, b_lo_m, b_lo_p;
        (* use_dsp = "yes" *) logic signed [22:0] a_hi_m, a_hi_p, b_hi_m, b_hi_p;
        (* use_dsp = "no" *)  logic signed [40:0] add_pa, add_pb, add_sum, add_sh;

        always_ff @(posedge clk) begin
            // Stage 1: DSP AREG/BREG
            a_lo_a <= $signed(word_a_q[k*8 +: 8]);
            a_lo_b <= $signed({1'b0, mul_a[16:0]});
            a_hi_a <= $signed(word_a_q[k*8 +: 8]);
            a_hi_b <= $signed(mul_a[31:17]);

            b_lo_a <= $signed(word_b_q[k*8 +: 8]);
            b_lo_b <= $signed({1'b0, mul_b[16:0]});
            b_hi_a <= $signed(word_b_q[k*8 +: 8]);
            b_hi_b <= $signed(mul_b[31:17]);

            // Stage 2: DSP MREG
            a_lo_m <= a_lo_a * a_lo_b;
            a_hi_m <= a_hi_a * a_hi_b;
            b_lo_m <= b_lo_a * b_lo_b;
            b_hi_m <= b_hi_a * b_hi_b;

            // Stage 3: DSP PREG
            a_lo_p <= a_lo_m;
            a_hi_p <= a_hi_m;
            b_lo_p <= b_lo_m;
            b_hi_p <= b_hi_m;

            // Stage 4: Fabric 8x32 recombination
            add_pa <= {{15{a_lo_p[25]}}, a_lo_p} + {a_hi_p[22], a_hi_p, 17'd0};
            add_pb <= {{15{b_lo_p[25]}}, b_lo_p} + {b_hi_p[22], b_hi_p, 17'd0};

            // Stage 5: Sum + rounding bias
            add_sum <= add_pa + add_pb + add_rbias_q;

            // Stage 6: Split variable shift
            add_sh <= add_sum >>> add_shift_q;

            // Stage 7: Clamped INT8 output word
            if (state == S_ADD_PIPE7) begin
                add_out_q[k*8 +: 8] <= clamp41_only_i8(add_sh);
            end
        end
    end

    // =========================================================================
    // 3. Combinational Step & Memory Output Decode
    // =========================================================================
    assign up_wr_lane   = up_wr_ptr[2:0];
    assign up_rem_x     = up_w_q - up_x;
    assign up_in_room   = 4'd8 - {1'b0, up_in_ptr[2:0]};
    assign up_s1        = (up_rem_x < 9'd4) ? up_rem_x[3:0] : 4'd4;

    assign up_rem_dup   = up_dup_total - up_dup_sent;
    assign up_w_room    = 4'd8 - {1'b0, up_wr_lane};
    assign up_beat_len  = (up_rem_dup < up_w_room) ? up_rem_dup : up_w_room;
    assign up_next_sent = up_dup_sent + up_beat_len;

    assign up_raw4      = mem_rsp_rdata[{up_in_ptr[2:0], 3'b000} +: 32];
    assign up_pkt_sh    = up_dup_pkt >> {up_dup_sent[2:0], 3'b000};
    assign up_base_strb = 8'hFF >> (4'd8 - up_beat_len);
    assign up_r1_end    = up_row1_ptr + {28'd0, up_dup_total};
    assign up_next_x    = {1'b0, up_x} + {7'd0, up_step};
    assign up_next_y    = {1'b0, up_y} + 10'd1;

    always_comb begin
        mem_req_valid = (state == S_ADD_RDA_REQ) || (state == S_ADD_RDB_REQ) || (state == S_ADD_WR_REQ)
                     || (state == S_UP_RD_REQ)   || (state == S_UP_WR_REQ);
        mem_req_write = (state == S_ADD_WR_REQ)  || (state == S_UP_WR_REQ);
        mem_req_addr  = 32'd0;
        mem_req_wdata = 64'd0;
        mem_req_wstrb = 8'd0;

        case (state)
            S_ADD_RDA_REQ: mem_req_addr = ptr_a;
            S_ADD_RDB_REQ: mem_req_addr = ptr_b;
            S_ADD_WR_REQ: begin
                mem_req_addr  = ptr_dst;
                mem_req_wdata = add_out_q;
                mem_req_wstrb = 8'hFF;
            end
            S_UP_RD_REQ: mem_req_addr = up_in_ptr;
            S_UP_WR_REQ: begin
                mem_req_addr  = up_wr_ptr;
                mem_req_wdata = up_pkt_sh << {up_wr_lane, 3'b000};
                mem_req_wstrb = up_base_strb << up_wr_lane;
            end
            default: begin end
        endcase
    end

    // =========================================================================
    // 4. Control FSM
    // =========================================================================
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state  <= S_IDLE;
            done   <= 1'b0;
            failed <= 1'b0;
        end else begin
            done   <= 1'b0;
            failed <= 1'b0;

            if (mem_rsp_valid && mem_rsp_error && (state != S_IDLE)) begin
                failed <= 1'b1;
                state  <= S_IDLE;
            end else begin
                case (state)
                    S_IDLE: if (start) begin
                        if (!mode_up2) begin
                            ptr_a     <= src_a_base;
                            ptr_b     <= src_b_base;
                            ptr_dst   <= dst_base;
                            words_rem <= add_words;
                            state     <= S_ADD_RDA_REQ;
                        end else begin
                            up_w_q      <= up_in_w;
                            up_h_q      <= up_in_h;
                            up_out_w    <= {up_in_w, 1'b0};
                            up_ch       <= 6'd0;
                            up_y        <= 9'd0;
                            up_x        <= 9'd0;
                            up_in_ptr   <= src_a_base;
                            up_row0_ptr <= dst_base;
                            up_row1_ptr <= dst_base + {22'd0, up_in_w, 1'b0};
                            state       <= S_UP_RD_REQ;
                        end
                    end

                    S_ADD_RDA_REQ:  if (mem_req_ready) state <= S_ADD_RDA_WAIT;
                    S_ADD_RDA_WAIT: if (mem_rsp_valid) state <= S_ADD_RDB_REQ;
                    S_ADD_RDB_REQ:  if (mem_req_ready) state <= S_ADD_RDB_WAIT;
                    S_ADD_RDB_WAIT: if (mem_rsp_valid) state <= S_ADD_PIPE1;
                    S_ADD_PIPE1:    state <= S_ADD_PIPE2;
                    S_ADD_PIPE2:    state <= S_ADD_PIPE3;
                    S_ADD_PIPE3:    state <= S_ADD_PIPE4;
                    S_ADD_PIPE4:    state <= S_ADD_PIPE5;
                    S_ADD_PIPE5:    state <= S_ADD_PIPE6;
                    S_ADD_PIPE6:    state <= S_ADD_PIPE7;
                    S_ADD_PIPE7:    state <= S_ADD_WR_REQ;
                    S_ADD_WR_REQ:   if (mem_req_ready) state <= S_ADD_WR_WAIT;
                    S_ADD_WR_WAIT:  if (mem_rsp_valid) begin
                        if (words_rem == 20'd1) begin
                            done  <= 1'b1;
                            state <= S_IDLE;
                        end else begin
                            words_rem <= words_rem - 20'd1;
                            ptr_a     <= ptr_a   + 32'd8;
                            ptr_b     <= ptr_b   + 32'd8;
                            ptr_dst   <= ptr_dst + 32'd8;
                            state     <= S_ADD_RDA_REQ;
                        end
                    end

                    S_UP_RD_REQ: if (mem_req_ready) begin
                        up_step <= (up_s1 < up_in_room) ? up_s1[2:0] : up_in_room[2:0];
                        state   <= S_UP_RD_WAIT;
                    end
                    S_UP_RD_WAIT: if (mem_rsp_valid) begin
                        up_dup_pkt <= {up_raw4[31:24], up_raw4[31:24],
                                       up_raw4[23:16], up_raw4[23:16],
                                       up_raw4[15:8],  up_raw4[15:8],
                                       up_raw4[7:0],   up_raw4[7:0]};
                        up_dup_total  <= {up_step, 1'b0};
                        up_dup_sent   <= 4'd0;
                        up_second_row <= 1'b0;
                        up_wr_ptr     <= up_row0_ptr;
                        state         <= S_UP_WR_REQ;
                    end
                    S_UP_WR_REQ: if (mem_req_ready) begin
                        state <= S_UP_WR_WAIT;
                    end
                    S_UP_WR_WAIT: if (mem_rsp_valid) begin
                        if (up_next_sent != up_dup_total) begin
                            up_dup_sent <= up_next_sent;
                            up_wr_ptr   <= up_wr_ptr + {28'd0, up_beat_len};
                            state       <= S_UP_WR_REQ;
                        end else if (!up_second_row) begin
                            up_second_row <= 1'b1;
                            up_dup_sent   <= 4'd0;
                            up_wr_ptr     <= up_row1_ptr;
                            state         <= S_UP_WR_REQ;
                        end else begin
                            up_in_ptr <= up_in_ptr + {29'd0, up_step};
                            if (up_next_x < {1'b0, up_w_q}) begin
                                up_x        <= up_next_x[8:0];
                                up_row0_ptr <= up_row0_ptr + {28'd0, up_dup_total};
                                up_row1_ptr <= up_row1_ptr + {28'd0, up_dup_total};
                                state       <= S_UP_RD_REQ;
                            end else begin
                                up_x <= 9'd0;
                                if (up_next_y < {1'b0, up_h_q}) begin
                                    up_y        <= up_next_y[8:0];
                                    up_row0_ptr <= up_r1_end;
                                    up_row1_ptr <= up_r1_end + {22'd0, up_out_w};
                                    state       <= S_UP_RD_REQ;
                                end else begin
                                    up_y <= 9'd0;
                                    if (up_ch == 6'd63) begin
                                        done  <= 1'b1;
                                        state <= S_IDLE;
                                    end else begin
                                        up_ch       <= up_ch + 6'd1;
                                        up_row0_ptr <= up_r1_end;
                                        up_row1_ptr <= up_r1_end + {22'd0, up_out_w};
                                        state       <= S_UP_RD_REQ;
                                    end
                                end
                            end
                        end
                    end

                    default: state <= S_IDLE;
                endcase
            end
        end
    end

endmodule
