`timescale 1ns / 1ps

module esrgan_ctrl (
    input  logic        clk,
    input  logic        rst_n,

    // CSR interface
    input  logic        start_pulse,
    input  logic [31:0] model_base,
    input  logic [31:0] model_bytes,
    input  logic [31:0] workspace_base,
    input  logic [31:0] workspace_bytes,
    input  logic [31:0] input_base,
    input  logic [31:0] output_base,
    input  logic [31:0] width,
    input  logic [31:0] height,
    input  logic [31:0] input_stride,
    input  logic [31:0] output_stride,
    output logic        busy,
    output logic        done_pulse,
    output logic        err_pulse,
    output logic [31:0] err_code,
    output logic [31:0] layer_index,

    // Conv engine interface
    output logic        conv_cmd_valid,
    input  logic        conv_cmd_ready,
    output logic [9:0]  conv_img_w,
    output logic [9:0]  conv_img_h,
    output logic [18:0] conv_plane_size,
    output logic [3:0]  conv_cin_groups,
    output logic [7:0]  conv_actual_cin,
    output logic [2:0]  conv_cout_groups,
    output logic [6:0]  conv_actual_cout,
    output logic [31:0] conv_param_ptr_in,
    output logic [31:0] conv_param_limit,
    output logic [31:0] conv_src0,
    output logic [31:0] conv_src1,
    output logic [31:0] conv_src2,
    output logic [31:0] conv_src3,
    output logic [31:0] conv_src4,
    output logic [31:0] conv_dst,
    input  logic        conv_done,
    input  logic        conv_failed,
    input  logic        conv_fail_model,
    input  logic [31:0] conv_param_ptr_out,

    // Shared DMA memory interface (arbitrated between ctrl, simd, conv)
    output logic        mem_req_valid,
    input  logic        mem_req_ready,
    output logic        mem_req_write,
    output logic        mem_req_is_ws,
    output logic        mem_req_is_rgb,
    output logic [31:0] mem_req_addr,
    output logic [31:0] mem_req_read_limit,
    output logic [63:0] mem_req_wdata,
    output logic [7:0]  mem_req_wstrb,
    input  logic        mem_rsp_valid,
    input  logic        mem_rsp_error,
    input  logic        mem_rsp_oob,
    input  logic [63:0] mem_rsp_rdata,

    // Conv engine memory master port
    input  logic        c_mem_req_valid,
    input  logic        c_mem_req_write,
    input  logic        c_mem_req_is_ws,
    input  logic [31:0] c_mem_req_addr,
    input  logic [31:0] c_mem_req_read_limit,
    input  logic [63:0] c_mem_req_wdata,
    input  logic [7:0]  c_mem_req_wstrb
);

    // =========================================================================
    // 1. Constants, States, and Geometry/Address Registers
    // =========================================================================
    localparam logic [31:0] MAGIC_ID      = 32'h31583252;
    localparam logic [32:0] DDR_LOW_LIMIT = 33'h0_8000_0000;
    localparam logic [31:0] ERR_CONFIG    = 32'd1;
    localparam logic [31:0] ERR_HEADER    = 32'd2;
    localparam logic [31:0] ERR_MODEL     = 32'd3;
    localparam logic [31:0] ERR_MEMORY    = 32'd4;

    typedef enum logic [4:0] {
        ST_IDLE,
        ST_CFG1,
        ST_CFG2A,
        ST_CFG2B,
        ST_CFG3A,
        ST_CFG3B,
        ST_CFG4,
        ST_HDR_REQ,
        ST_HDR_WAIT,
        ST_LUT_REQ,
        ST_LUT_WAIT,
        ST_LUT_UNPACK,
        ST_ING_RD_REQ,
        ST_ING_RD_WAIT,
        ST_ING_LUT,
        ST_ING_WR_REQ,
        ST_ING_WR_WAIT,
        ST_CONV_START,
        ST_CONV_WAIT,
        ST_ADD_HDR_REQ,
        ST_ADD_HDR_WAIT,
        ST_SIMD_START,
        ST_SIMD_WAIT,
        ST_EGR_RD_REQ,
        ST_EGR_RD_WAIT,
        ST_EGR_LUT,
        ST_EGR_PACK,
        ST_EGR_WR_REQ,
        ST_EGR_WR_WAIT
    } state_t;

    typedef enum logic [3:0] {
        PH_CONV_FIRST,
        PH_RRDB_CONV,
        PH_RDB_ADD,
        PH_RRDB_ADD,
        PH_CONV_BODY,
        PH_TRUNK_ADD,
        PH_UP1,
        PH_CONV_UP1,
        PH_UP2,
        PH_CONV_UP2,
        PH_CONV_HR,
        PH_CONV_LAST
    } phase_t;

    state_t state;
    phase_t phase;

    // Geometry and validated limits
    logic [8:0]  pad_w, pad_h;
    logic [8:0]  lr_w, lr_h;
    logic [9:0]  out_w, out_h;
    logic [9:0]  hr_w, hr_h;
    logic [11:0] in_row_bytes, out_row_bytes;
    logic [14:0] plane_lr;
    logic [16:0] plane_mid;
    logic [18:0] plane_hr;
    logic [8:0]  in_last_rows;
    logic [9:0]  out_last_rows;
    (* use_dsp = "no" *) logic [36:0] in_mul_lo, out_mul_lo, out_mul_hi;
    (* use_dsp = "no" *) logic [35:0] in_mul_hi;
    (* use_dsp = "no" *) logic [41:0] in_last_row_bytes, out_last_row_bytes;
    logic        basic_cfg_ok, stride_ok;

    logic [31:0] param_ptr, model_limit, in_read_limit;
    logic [4:0]  num_rrdb;

    // Multi-cycle config validation registers
    logic [31:0] cfg_u_unit_q, cfg_min_ws_q;
    logic [42:0] cfg_m_end_q, cfg_w_end_q, cfg_i_end_q, cfg_o_end_q;
    logic        cfg_half_ok_q, cfg_pass_q;
    logic        hdr_bad;

    // Disjoint fixed workspace slot addresses (already offset by workspace_base)
    logic [31:0] ws_rrdb, ws_rdb, ws_x1, ws_x2, ws_x3, ws_x4, ws_tmp;
    logic [31:0] ws_hr_0, ws_hr_1, ws_hr_out;
    logic [31:0] unshuf_ch_base [0:11];

    // Network loop indices
    logic [4:0]  rrdb_idx;
    logic [1:0]  rdb_idx;
    logic [2:0]  conv_idx;

    // Header / LUT loading (1-byte unpack into 64-LUT distributed RAM)
    logic [1:0]  hdr_idx;
    logic [5:0]  lut_word_idx;
    logic [2:0]  lut_byte_cnt;
    logic [63:0] lut_shift_q;
    (* ram_style = "distributed" *) logic [7:0] in_lut  [0:255];
    (* ram_style = "distributed" *) logic [7:0] out_lut [0:255];

    // Ingress RGB -> Unshuffled OFF_TMP
    logic [8:0]  ing_x, ing_y;
    logic [1:0]  ing_c;
    logic [31:0] ing_in_row_ptr, ing_in_px_ptr, ing_y_off;
    logic [31:0] ing_rd_addr, ing_wr_addr, ing_base_q;
    logic [7:0]  ing_raw_idx_q, ing_mapped_byte;
    logic [8:0]  ing_nx, ing_ny;
    logic [31:0] ing_npx, ing_nrow;

    // Egress OFF_HR_OUT -> Packed 64-bit RGB writes (pipelined LUT + pack)
    logic [9:0]  eg_x, eg_y;
    logic [1:0]  eg_c;
    logic [31:0] eg_r_ptr, eg_g_ptr, eg_b_ptr;
    logic [31:0] eg_out_row_ptr, eg_out_ptr;
    logic [63:0] eg_rcache, eg_gcache, eg_bcache;
    logic [28:0] eg_rtag, eg_gtag, eg_btag;
    logic        eg_rvalid, eg_gvalid, eg_bvalid;
    logic [7:0]  eg_lut_idx_q, eg_mapped_q;
    logic        eg_flush_q, eg_last_px_ch_q;
    logic [63:0] eg_wbuf;
    logic [7:0]  eg_wstrb;
    logic [31:0] eg_waddr;
    logic        eg_row_done;

    logic        eg_hit;
    logic [63:0] eg_cached_word;
    logic [2:0]  eg_hit_lane, eg_dst_lane;
    logic [7:0]  eg_raw_i8_hit, eg_raw_i8_wait;
    logic        eg_at_last_px_ch, eg_step_next;
    logic [31:0] eg_src_row_step;

    // SIMD unit signals
    logic               simd_start, simd_mode_up2, simd_done, simd_failed;
    logic [31:0]        simd_src_a, simd_src_b, simd_dst;
    logic [19:0]        simd_add_words;
    logic signed [31:0] simd_mul_a, simd_mul_b;
    logic [4:0]         simd_add_shift;
    logic [8:0]         simd_up_w, simd_up_h;
    logic               add_hdr_word;

    logic        s_mem_req_valid, s_mem_req_write;
    logic [31:0] s_mem_req_addr;
    logic [63:0] s_mem_req_wdata;
    logic [7:0]  s_mem_req_wstrb;

    logic        use_conv_mem, use_simd_mem;
    logic [31:0] rrdb_in_base, rdb_in_base;

    assign busy              = (state != ST_IDLE);
    assign use_conv_mem      = (state == ST_CONV_START) || (state == ST_CONV_WAIT);
    assign use_simd_mem      = (state == ST_SIMD_START) || (state == ST_SIMD_WAIT);
    assign simd_start        = (state == ST_SIMD_START);
    assign conv_cmd_valid    = (state == ST_CONV_START);
    assign conv_param_ptr_in = param_ptr;
    assign conv_param_limit  = model_limit;

    assign rrdb_in_base = (rrdb_idx == 5'd0) ? workspace_base : ws_rrdb;
    assign rdb_in_base  = (rdb_idx  == 2'd0) ? rrdb_in_base   : ws_rdb;

    // =========================================================================
    // 2. Combinational Ingress/Egress & Header Validation Helpers
    // =========================================================================
    assign hdr_bad = ((hdr_idx == 2'd0) && ((mem_rsp_rdata[31:0] != MAGIC_ID) || (mem_rsp_rdata[63:32] != 32'd4)))
                  || ((hdr_idx == 2'd1) && ((mem_rsp_rdata[31:0] < 32'd544) || (mem_rsp_rdata[31:0] > model_bytes)
                                         || (mem_rsp_rdata[2:0] != 3'd0)
                                         || (mem_rsp_rdata[63:32] < 32'd1)  || (mem_rsp_rdata[63:32] > 32'd23)));

    assign ing_nx      = ing_x + 9'd1;
    assign ing_npx  = ing_in_px_ptr + 32'd3;
    assign ing_ny   = ing_y + 9'd1;
    assign ing_nrow = (ing_ny == height[8:0]) ? (ing_in_row_ptr - input_stride)
                                              : (ing_in_row_ptr + input_stride);

    assign eg_hit = (eg_c == 2'd0 && eg_rvalid && eg_rtag == eg_r_ptr[31:3])
                 || (eg_c == 2'd1 && eg_gvalid && eg_gtag == eg_g_ptr[31:3])
                 || (eg_c == 2'd2 && eg_bvalid && eg_btag == eg_b_ptr[31:3]);
    assign eg_cached_word = (eg_c == 2'd0) ? eg_rcache     : ((eg_c == 2'd1) ? eg_gcache     : eg_bcache);
    assign eg_hit_lane    = (eg_c == 2'd0) ? eg_r_ptr[2:0] : ((eg_c == 2'd1) ? eg_g_ptr[2:0] : eg_b_ptr[2:0]);

    assign eg_raw_i8_hit    = eg_cached_word[{eg_hit_lane, 3'b000} +: 8];
    assign eg_raw_i8_wait   = mem_rsp_rdata[{eg_hit_lane, 3'b000} +: 8];
    assign eg_dst_lane      = eg_out_ptr[2:0];
    assign eg_at_last_px_ch = ((eg_x + 10'd1) == out_w) && (eg_c == 2'd2);
    assign eg_src_row_step  = width[0] ? 32'd3 : 32'd1;
    assign eg_step_next     = ((state == ST_EGR_PACK) && !eg_flush_q)
                           || ((state == ST_EGR_WR_WAIT) && mem_rsp_valid && !mem_rsp_error && !eg_row_done);

    // =========================================================================
    // 3. Dual RGB LUT Storage (256x8b Distributed RAM, 1-Byte/Cycle Write)
    // =========================================================================
    always_ff @(posedge clk) begin
        if (state == ST_LUT_UNPACK) begin
            if (!lut_word_idx[5]) in_lut[{lut_word_idx[4:0], lut_byte_cnt}]  <= lut_shift_q[7:0];
            else                  out_lut[{lut_word_idx[4:0], lut_byte_cnt}] <= lut_shift_q[7:0];
        end
    end

    // =========================================================================
    // 4. Convolution Layer, SIMD & Memory Mux Decode
    // =========================================================================
    always_comb begin
        conv_img_w       = {1'b0, lr_w};
        conv_img_h       = {1'b0, lr_h};
        conv_plane_size  = {4'd0, plane_lr};
        conv_cin_groups  = 4'd4;
        conv_actual_cin  = 8'd64;
        conv_cout_groups = 3'd4;
        conv_actual_cout = 7'd64;
        conv_src0        = workspace_base;
        conv_src1        = ws_x1;
        conv_src2        = ws_x2;
        conv_src3        = ws_x3;
        conv_src4        = ws_x4;
        conv_dst         = workspace_base;

        case (phase)
            PH_CONV_FIRST: begin
                conv_cin_groups = 4'd1;
                conv_actual_cin = 8'd12;
                conv_src0       = ws_tmp;
            end
            PH_RRDB_CONV: begin
                conv_src0 = rdb_in_base;
                case (conv_idx)
                    3'd0: begin
                        conv_cout_groups = 3'd2;  conv_actual_cout = 7'd32;
                        conv_dst         = ws_x1;
                    end
                    3'd1: begin
                        conv_cin_groups  = 4'd6;  conv_actual_cin  = 8'd96;
                        conv_cout_groups = 3'd2;  conv_actual_cout = 7'd32;
                        conv_dst         = ws_x2;
                    end
                    3'd2: begin
                        conv_cin_groups  = 4'd8;  conv_actual_cin  = 8'd128;
                        conv_cout_groups = 3'd2;  conv_actual_cout = 7'd32;
                        conv_dst         = ws_x3;
                    end
                    3'd3: begin
                        conv_cin_groups  = 4'd10; conv_actual_cin  = 8'd160;
                        conv_cout_groups = 3'd2;  conv_actual_cout = 7'd32;
                        conv_dst         = ws_x4;
                    end
                    default: begin
                        conv_cin_groups  = 4'd12; conv_actual_cin  = 8'd192;
                        conv_dst         = ws_tmp;
                    end
                endcase
            end
            PH_CONV_BODY: begin
                conv_src0 = ws_rrdb;
                conv_dst  = ws_tmp;
            end
            PH_CONV_UP1: begin
                conv_img_w      = {1'b0, pad_w};
                conv_img_h      = {1'b0, pad_h};
                conv_plane_size = {2'd0, plane_mid};
                conv_src0       = ws_rrdb;
                conv_dst        = ws_tmp;
            end
            PH_CONV_UP2: begin
                conv_img_w      = hr_w;
                conv_img_h      = hr_h;
                conv_plane_size = plane_hr;
                conv_src0       = ws_hr_0;
                conv_dst        = ws_hr_1;
            end
            PH_CONV_HR: begin
                conv_img_w      = hr_w;
                conv_img_h      = hr_h;
                conv_plane_size = plane_hr;
                conv_src0       = ws_hr_1;
            end
            PH_CONV_LAST: begin
                conv_img_w       = hr_w;
                conv_img_h       = hr_h;
                conv_plane_size  = plane_hr;
                conv_cout_groups = 3'd1;
                conv_actual_cout = 7'd3;
                conv_dst         = ws_hr_out;
            end
            default: begin end
        endcase
    end

    always_comb begin
        simd_mode_up2  = (phase == PH_UP1) || (phase == PH_UP2);
        simd_add_words = {2'd0, plane_lr, 3'b000};
        simd_src_a     = ws_tmp;
        simd_src_b     = rdb_in_base;
        simd_dst       = ws_rdb;
        simd_up_w      = lr_w;
        simd_up_h      = lr_h;

        case (phase)
            PH_RRDB_ADD: begin
                simd_src_a = ws_rdb;
                simd_src_b = rrdb_in_base;
                simd_dst   = ws_rrdb;
            end
            PH_TRUNK_ADD: begin
                simd_src_a = workspace_base;
                simd_src_b = ws_tmp;
                simd_dst   = workspace_base;
            end
            PH_UP1: begin
                simd_src_a = workspace_base;
                simd_dst   = ws_rrdb;
            end
            PH_UP2: begin
                simd_src_a = ws_tmp;
                simd_dst   = ws_hr_0;
                simd_up_w  = pad_w;
                simd_up_h  = pad_h;
            end
            default: begin end
        endcase
    end

    always_comb begin
        mem_req_valid      = 1'b0;
        mem_req_write      = 1'b0;
        mem_req_is_ws      = 1'b0;
        mem_req_is_rgb     = 1'b0;
        mem_req_addr       = 32'd0;
        mem_req_read_limit = model_limit;
        mem_req_wdata      = 64'd0;
        mem_req_wstrb      = 8'd0;

        if (use_conv_mem) begin
            mem_req_valid      = c_mem_req_valid;
            mem_req_write      = c_mem_req_write;
            mem_req_is_ws      = c_mem_req_is_ws;
            mem_req_addr       = c_mem_req_addr;
            mem_req_read_limit = c_mem_req_read_limit;
            mem_req_wdata      = c_mem_req_wdata;
            mem_req_wstrb      = c_mem_req_wstrb;
        end else if (use_simd_mem) begin
            mem_req_valid = s_mem_req_valid;
            mem_req_write = s_mem_req_write;
            mem_req_is_ws = 1'b1;
            mem_req_addr  = s_mem_req_addr;
            mem_req_wdata = s_mem_req_wdata;
            mem_req_wstrb = s_mem_req_wstrb;
        end else begin
            case (state)
                ST_HDR_REQ, ST_LUT_REQ, ST_ADD_HDR_REQ: begin
                    mem_req_valid = 1'b1;
                    mem_req_addr  = param_ptr;
                end
                ST_ING_RD_REQ: begin
                    mem_req_valid      = 1'b1;
                    mem_req_is_rgb     = 1'b1;
                    mem_req_addr       = ing_rd_addr;
                    mem_req_read_limit = in_read_limit;
                end
                ST_ING_WR_REQ: begin
                    mem_req_valid = 1'b1;
                    mem_req_write = 1'b1;
                    mem_req_is_ws = 1'b1;
                    mem_req_addr  = ing_wr_addr;
                    mem_req_wdata = {8{ing_mapped_byte}};
                    mem_req_wstrb = 8'h01 << ing_wr_addr[2:0];
                end
                ST_EGR_RD_REQ: begin
                    mem_req_valid = !eg_hit;
                    mem_req_is_ws = 1'b1;
                    mem_req_addr  = (eg_c == 2'd0) ? eg_r_ptr : ((eg_c == 2'd1) ? eg_g_ptr : eg_b_ptr);
                end
                ST_EGR_WR_REQ: begin
                    mem_req_valid = 1'b1;
                    mem_req_write = 1'b1;
                    mem_req_addr  = eg_waddr;
                    mem_req_wdata = eg_wbuf;
                    mem_req_wstrb = eg_wstrb;
                end
                default: begin end
            endcase
        end
    end

    // =========================================================================
    // 5. Master Hardwired Sequencer FSM (Pure Register Transfers <=)
    // =========================================================================
    always_ff @(posedge clk) begin
        if (!rst_n) begin
            state       <= ST_IDLE;
            phase       <= PH_CONV_FIRST;
            done_pulse  <= 1'b0;
            err_pulse   <= 1'b0;
            err_code    <= 32'd0;
            layer_index <= 32'd0;
        end else begin
            done_pulse <= 1'b0;
            err_pulse  <= 1'b0;

            if (mem_rsp_valid && mem_rsp_error && !use_conv_mem && !use_simd_mem && busy) begin
                err_code  <= mem_rsp_oob ? ERR_MODEL : ERR_MEMORY;
                err_pulse <= 1'b1;
                state     <= ST_IDLE;
            end else begin
                case (state)
                    ST_IDLE: if (start_pulse) begin
                        err_code    <= 32'd0;
                        layer_index <= 32'd0;
                        state       <= ST_CFG1;
                    end

                    ST_CFG1: begin
                        pad_w         <= width[8:0]  + {8'd0, width[0]};
                        pad_h         <= height[8:0] + {8'd0, height[0]};
                        out_w         <= {width[8:0],  1'b0};
                        out_h         <= {height[8:0], 1'b0};
                        in_last_rows  <= height[8:0] - 9'd1;
                        out_last_rows <= {height[8:0], 1'b0} - 10'd1;
                        in_row_bytes  <= {2'd0, width[8:0], 1'b0} + {3'd0, width[8:0]};
                        out_row_bytes <= {1'b0, width[8:0], 2'b00} + {2'd0, width[8:0], 1'b0};
                        basic_cfg_ok  <= (width >= 32'd2)  && (width <= 32'd256)
                                      && (height >= 32'd2) && (height <= 32'd256)
                                      && (model_base[2:0] == 3'd0) && (workspace_base[2:0] == 3'd0)
                                      && (model_bytes[2:0] == 3'd0) && (workspace_bytes[2:0] == 3'd0)
                                      && (model_bytes >= 32'd544);
                        state         <= ST_CFG2A;
                    end

                    ST_CFG2A: begin
                        lr_w       <= {1'b0, pad_w[8:1]};
                        lr_h       <= {1'b0, pad_h[8:1]};
                        hr_w       <= {pad_w, 1'b0};
                        hr_h       <= {pad_h, 1'b0};
                        plane_lr   <= pad_w[8:1] * pad_h[8:1];
                        in_mul_lo  <= {1'b0, in_last_rows[4:0]}  * input_stride;
                        in_mul_hi  <= {1'b0, in_last_rows[8:5]}  * input_stride;
                        out_mul_lo <= {1'b0, out_last_rows[4:0]} * output_stride;
                        out_mul_hi <= {1'b0, out_last_rows[9:5]} * output_stride;
                        stride_ok  <= (input_stride  >= {20'd0, in_row_bytes})
                                   && (output_stride >= {20'd0, out_row_bytes});
                        state      <= ST_CFG2B;
                    end

                    ST_CFG2B: begin
                        in_last_row_bytes  <= {5'd0, in_mul_lo}  + {1'b0, in_mul_hi, 5'd0};
                        out_last_row_bytes <= {5'd0, out_mul_lo} + {out_mul_hi, 5'd0};
                        plane_mid          <= {plane_lr, 2'b00};
                        plane_hr           <= {plane_lr, 4'b0000};
                        cfg_u_unit_q       <= {12'd0, plane_lr, 5'b00000};
                        cfg_min_ws_q       <= ({12'd0, plane_lr, 5'b00000} << 6)
                                            + ({12'd0, plane_lr, 5'b00000} << 4)
                                            + ({12'd0, plane_lr, 5'b00000} << 1);
                        cfg_m_end_q        <= {11'd0, model_base}     + {11'd0, model_bytes};
                        cfg_w_end_q        <= {11'd0, workspace_base} + {11'd0, workspace_bytes};
                        state              <= ST_CFG3A;
                    end

                    ST_CFG3A: begin
                        cfg_i_end_q   <= {11'd0, input_base}  + {1'b0, in_last_row_bytes}  + {31'd0, in_row_bytes};
                        cfg_o_end_q   <= {11'd0, output_base} + {1'b0, out_last_row_bytes} + {31'd0, out_row_bytes};
                        cfg_half_ok_q <= basic_cfg_ok && stride_ok
                                      && (workspace_bytes >= cfg_min_ws_q)
                                      && (cfg_m_end_q <= {10'd0, DDR_LOW_LIMIT})
                                      && (cfg_w_end_q <= {10'd0, DDR_LOW_LIMIT})
                                      && ((cfg_m_end_q <= {11'd0, workspace_base}) || (cfg_w_end_q <= {11'd0, model_base}));
                        state         <= ST_CFG3B;
                    end

                    ST_CFG3B: begin
                        cfg_pass_q <= cfg_half_ok_q
                                   && (cfg_i_end_q <= {10'd0, DDR_LOW_LIMIT})
                                   && (cfg_o_end_q <= {10'd0, DDR_LOW_LIMIT})
                                   && ((cfg_m_end_q <= {11'd0, input_base})  || (cfg_i_end_q <= {11'd0, model_base}))
                                   && ((cfg_m_end_q <= {11'd0, output_base}) || (cfg_o_end_q <= {11'd0, model_base}))
                                   && ((cfg_w_end_q <= {11'd0, input_base})  || (cfg_i_end_q <= {11'd0, workspace_base}))
                                   && ((cfg_w_end_q <= {11'd0, output_base}) || (cfg_o_end_q <= {11'd0, workspace_base}))
                                   && ((cfg_i_end_q <= {11'd0, output_base}) || (cfg_o_end_q <= {11'd0, input_base}));
                        state      <= ST_CFG4;
                    end

                    ST_CFG4: begin
                        if (cfg_pass_q) begin
                            ws_rrdb   <= workspace_base + (cfg_u_unit_q << 1);
                            ws_rdb    <= workspace_base + (cfg_u_unit_q << 2);
                            ws_x1     <= workspace_base + (cfg_u_unit_q << 2) + (cfg_u_unit_q << 1);
                            ws_x2     <= workspace_base + (cfg_u_unit_q << 3) - cfg_u_unit_q;
                            ws_x3     <= workspace_base + (cfg_u_unit_q << 3);
                            ws_x4     <= workspace_base + (cfg_u_unit_q << 3) + cfg_u_unit_q;
                            ws_tmp    <= workspace_base + (cfg_u_unit_q << 3) + (cfg_u_unit_q << 1);
                            ws_hr_0   <= workspace_base + (cfg_u_unit_q << 4) + (cfg_u_unit_q << 1);
                            ws_hr_1   <= workspace_base + (cfg_u_unit_q << 5) + (cfg_u_unit_q << 4) + (cfg_u_unit_q << 1);
                            ws_hr_out <= workspace_base + (cfg_u_unit_q << 5);

                            unshuf_ch_base[0] <= workspace_base + (cfg_u_unit_q << 3) + (cfg_u_unit_q << 1);
                            model_limit       <= model_base + 32'd32;
                            in_read_limit     <= cfg_i_end_q[31:0];
                            param_ptr         <= model_base;
                            hdr_idx           <= 2'd0;
                            state             <= ST_HDR_REQ;
                        end else begin
                            err_code  <= ERR_CONFIG;
                            err_pulse <= 1'b1;
                            state     <= ST_IDLE;
                        end
                    end

                    ST_HDR_REQ: if (mem_req_ready) state <= ST_HDR_WAIT;
                    ST_HDR_WAIT: if (mem_rsp_valid) begin
                        if (hdr_bad) begin
                            err_code  <= ERR_HEADER;
                            err_pulse <= 1'b1;
                            state     <= ST_IDLE;
                        end else begin
                            if (hdr_idx == 2'd1) begin
                                model_limit <= model_base + mem_rsp_rdata[31:0];
                                num_rrdb    <= mem_rsp_rdata[36:32];
                            end
                            param_ptr <= param_ptr + 32'd8;
                            if (hdr_idx == 2'd3) begin
                                lut_word_idx <= 6'd0;
                                state        <= ST_LUT_REQ;
                            end else begin
                                hdr_idx <= hdr_idx + 2'd1;
                                state   <= ST_HDR_REQ;
                            end
                        end
                    end

                    ST_LUT_REQ: if (mem_req_ready) state <= ST_LUT_WAIT;
                    ST_LUT_WAIT: if (mem_rsp_valid) begin
                        lut_shift_q  <= mem_rsp_rdata;
                        lut_byte_cnt <= 3'd0;
                        param_ptr    <= param_ptr + 32'd8;
                        state        <= ST_LUT_UNPACK;
                    end
                    ST_LUT_UNPACK: begin
                        if ((lut_byte_cnt == 3'd0) && (lut_word_idx < 6'd11)) begin
                            unshuf_ch_base[lut_word_idx[3:0] + 4'd1] <= unshuf_ch_base[lut_word_idx[3:0]]
                                                                      + {17'd0, plane_lr};
                        end
                        lut_shift_q <= {8'd0, lut_shift_q[63:8]};
                        if (lut_byte_cnt != 3'd7) begin
                            lut_byte_cnt <= lut_byte_cnt + 3'd1;
                        end else if (lut_word_idx == 6'd63) begin
                            ing_x          <= 9'd0;
                            ing_y          <= 9'd0;
                            ing_c          <= 2'd0;
                            ing_in_row_ptr <= input_base;
                            ing_in_px_ptr  <= input_base;
                            ing_y_off      <= 32'd0;
                            ing_rd_addr    <= input_base;
                            state          <= ST_ING_RD_REQ;
                        end else begin
                            lut_word_idx <= lut_word_idx + 6'd1;
                            state        <= ST_LUT_REQ;
                        end
                    end

                    ST_ING_RD_REQ: if (mem_req_ready) state <= ST_ING_RD_WAIT;
                    ST_ING_RD_WAIT: if (mem_rsp_valid) begin
                        ing_raw_idx_q <= mem_rsp_rdata[{ing_rd_addr[2:0], 3'b000} +: 8];
                        ing_base_q    <= unshuf_ch_base[{ing_c, ing_y[0], ing_x[0]}];
                        state         <= ST_ING_LUT;
                    end
                    ST_ING_LUT: begin
                        ing_mapped_byte <= in_lut[ing_raw_idx_q];
                        ing_wr_addr     <= ing_base_q + ing_y_off + {24'd0, ing_x[8:1]};
                        state           <= ST_ING_WR_REQ;
                    end
                    ST_ING_WR_REQ: if (mem_req_ready) state <= ST_ING_WR_WAIT;
                    ST_ING_WR_WAIT: if (mem_rsp_valid) begin
                        if (ing_c != 2'd2) begin
                            ing_c       <= ing_c + 2'd1;
                            ing_rd_addr <= ing_rd_addr + 32'd1;
                            state       <= ST_ING_RD_REQ;
                        end else begin
                            ing_c <= 2'd0;
                            if (ing_nx < pad_w) begin
                                ing_x         <= ing_nx;
                                ing_in_px_ptr <= ing_npx;
                                ing_rd_addr   <= (ing_nx == width[8:0]) ? (ing_in_px_ptr - 32'd3) : ing_npx;
                                state         <= ST_ING_RD_REQ;
                            end else begin
                                ing_x <= 9'd0;
                                if (ing_ny < pad_h) begin
                                    ing_y          <= ing_ny;
                                    ing_in_row_ptr <= ing_nrow;
                                    ing_in_px_ptr  <= ing_nrow;
                                    ing_rd_addr    <= ing_nrow;
                                    if (ing_y[0]) begin
                                        ing_y_off <= ing_y_off + {23'd0, lr_w};
                                    end
                                    state <= ST_ING_RD_REQ;
                                end else begin
                                    phase <= PH_CONV_FIRST;
                                    state <= ST_CONV_START;
                                end
                            end
                        end
                    end

                    ST_CONV_START: if (conv_cmd_ready) state <= ST_CONV_WAIT;
                    ST_CONV_WAIT: begin
                        if (conv_failed) begin
                            err_code  <= conv_fail_model ? ERR_MODEL : ERR_MEMORY;
                            err_pulse <= 1'b1;
                            state     <= ST_IDLE;
                        end else if (conv_done) begin
                            param_ptr   <= conv_param_ptr_out;
                            layer_index <= layer_index + 32'd1;
                            case (phase)
                                PH_CONV_FIRST: begin
                                    rrdb_idx <= 5'd0;
                                    rdb_idx  <= 2'd0;
                                    conv_idx <= 3'd0;
                                    phase    <= PH_RRDB_CONV;
                                    state    <= ST_CONV_START;
                                end
                                PH_RRDB_CONV: begin
                                    if (conv_idx != 3'd4) begin
                                        conv_idx <= conv_idx + 3'd1;
                                        state    <= ST_CONV_START;
                                    end else begin
                                        phase        <= PH_RDB_ADD;
                                        add_hdr_word <= 1'b0;
                                        state        <= ST_ADD_HDR_REQ;
                                    end
                                end
                                PH_CONV_BODY: begin
                                    phase        <= PH_TRUNK_ADD;
                                    add_hdr_word <= 1'b0;
                                    state        <= ST_ADD_HDR_REQ;
                                end
                                PH_CONV_UP1: begin
                                    phase <= PH_UP2;
                                    state <= ST_SIMD_START;
                                end
                                PH_CONV_UP2: begin
                                    phase <= PH_CONV_HR;
                                    state <= ST_CONV_START;
                                end
                                PH_CONV_HR: begin
                                    phase <= PH_CONV_LAST;
                                    state <= ST_CONV_START;
                                end
                                PH_CONV_LAST: begin
                                    eg_x           <= 10'd0;
                                    eg_y           <= 10'd0;
                                    eg_c           <= 2'd0;
                                    eg_r_ptr       <= ws_hr_out;
                                    eg_g_ptr       <= ws_hr_out + {13'd0, plane_hr};
                                    eg_b_ptr       <= ws_hr_out + {12'd0, plane_hr, 1'b0};
                                    eg_out_row_ptr <= output_base;
                                    eg_out_ptr     <= output_base;
                                    eg_rvalid      <= 1'b0;
                                    eg_gvalid      <= 1'b0;
                                    eg_bvalid      <= 1'b0;
                                    eg_wbuf        <= 64'd0;
                                    eg_wstrb       <= 8'd0;
                                    eg_waddr       <= output_base;
                                    state          <= ST_EGR_RD_REQ;
                                end
                                default: state <= ST_IDLE;
                            endcase
                        end
                    end

                    ST_ADD_HDR_REQ: if (mem_req_ready) state <= ST_ADD_HDR_WAIT;
                    ST_ADD_HDR_WAIT: if (mem_rsp_valid) begin
                        param_ptr <= param_ptr + 32'd8;
                        if (!add_hdr_word) begin
                            simd_mul_a   <= $signed(mem_rsp_rdata[31:0]);
                            simd_mul_b   <= $signed(mem_rsp_rdata[63:32]);
                            add_hdr_word <= 1'b1;
                            state        <= ST_ADD_HDR_REQ;
                        end else if (mem_rsp_rdata[63:5] != 59'd0) begin
                            err_code  <= ERR_MODEL;
                            err_pulse <= 1'b1;
                            state     <= ST_IDLE;
                        end else begin
                            simd_add_shift <= mem_rsp_rdata[4:0];
                            state          <= ST_SIMD_START;
                        end
                    end

                    ST_SIMD_START: state <= ST_SIMD_WAIT;
                    ST_SIMD_WAIT: begin
                        if (simd_failed) begin
                            err_code  <= ERR_MEMORY;
                            err_pulse <= 1'b1;
                            state     <= ST_IDLE;
                        end else if (simd_done) begin
                            case (phase)
                                PH_RDB_ADD: begin
                                    if (rdb_idx != 2'd2) begin
                                        rdb_idx  <= rdb_idx + 2'd1;
                                        conv_idx <= 3'd0;
                                        phase    <= PH_RRDB_CONV;
                                        state    <= ST_CONV_START;
                                    end else begin
                                        phase        <= PH_RRDB_ADD;
                                        add_hdr_word <= 1'b0;
                                        state        <= ST_ADD_HDR_REQ;
                                    end
                                end
                                PH_RRDB_ADD: begin
                                    if ((rrdb_idx + 5'd1) < num_rrdb) begin
                                        rrdb_idx <= rrdb_idx + 5'd1;
                                        rdb_idx  <= 2'd0;
                                        conv_idx <= 3'd0;
                                        phase    <= PH_RRDB_CONV;
                                        state    <= ST_CONV_START;
                                    end else begin
                                        phase <= PH_CONV_BODY;
                                        state <= ST_CONV_START;
                                    end
                                end
                                PH_TRUNK_ADD: begin
                                    phase <= PH_UP1;
                                    state <= ST_SIMD_START;
                                end
                                PH_UP1: begin
                                    phase <= PH_CONV_UP1;
                                    state <= ST_CONV_START;
                                end
                                PH_UP2: begin
                                    phase <= PH_CONV_UP2;
                                    state <= ST_CONV_START;
                                end
                                default: state <= ST_IDLE;
                            endcase
                        end
                    end

                    ST_EGR_RD_REQ: begin
                        if (eg_hit) begin
                            eg_lut_idx_q <= {~eg_raw_i8_hit[7], eg_raw_i8_hit[6:0]};
                            state        <= ST_EGR_LUT;
                        end else if (mem_req_ready) begin
                            state <= ST_EGR_RD_WAIT;
                        end
                    end

                    ST_EGR_RD_WAIT: if (mem_rsp_valid) begin
                        if (eg_c == 2'd0) begin
                            eg_rcache <= mem_rsp_rdata;
                            eg_rtag   <= eg_r_ptr[31:3];
                            eg_rvalid <= 1'b1;
                        end else if (eg_c == 2'd1) begin
                            eg_gcache <= mem_rsp_rdata;
                            eg_gtag   <= eg_g_ptr[31:3];
                            eg_gvalid <= 1'b1;
                        end else begin
                            eg_bcache <= mem_rsp_rdata;
                            eg_btag   <= eg_b_ptr[31:3];
                            eg_bvalid <= 1'b1;
                        end
                        eg_lut_idx_q <= {~eg_raw_i8_wait[7], eg_raw_i8_wait[6:0]};
                        state        <= ST_EGR_LUT;
                    end

                    ST_EGR_LUT: begin
                        eg_mapped_q      <= out_lut[eg_lut_idx_q];
                        eg_flush_q       <= (eg_dst_lane == 3'd7) || eg_at_last_px_ch;
                        eg_last_px_ch_q  <= eg_at_last_px_ch;
                        state            <= ST_EGR_PACK;
                    end

                    ST_EGR_PACK: begin
                        eg_wbuf[{eg_dst_lane, 3'b000} +: 8] <= eg_mapped_q;
                        eg_wstrb[eg_dst_lane]               <= 1'b1;
                        eg_waddr                            <= eg_out_ptr;
                        eg_row_done                         <= eg_last_px_ch_q;

                        if (eg_flush_q) begin
                            state <= ST_EGR_WR_REQ;
                        end else begin
                            state <= ST_EGR_RD_REQ;
                        end
                    end

                    ST_EGR_WR_REQ: if (mem_req_ready) state <= ST_EGR_WR_WAIT;
                    ST_EGR_WR_WAIT: if (mem_rsp_valid) begin
                        eg_wbuf  <= 64'd0;
                        eg_wstrb <= 8'd0;
                        if (eg_row_done) begin
                            if ((eg_y + 10'd1) == out_h) begin
                                done_pulse <= 1'b1;
                                state      <= ST_IDLE;
                            end else begin
                                eg_y           <= eg_y + 10'd1;
                                eg_x           <= 10'd0;
                                eg_c           <= 2'd0;
                                eg_r_ptr       <= eg_r_ptr + eg_src_row_step;
                                eg_g_ptr       <= eg_g_ptr + eg_src_row_step;
                                eg_b_ptr       <= eg_b_ptr + eg_src_row_step;
                                eg_out_row_ptr <= eg_out_row_ptr + output_stride;
                                eg_out_ptr     <= eg_out_row_ptr + output_stride;
                                state          <= ST_EGR_RD_REQ;
                            end
                        end else begin
                            state <= ST_EGR_RD_REQ;
                        end
                    end

                    default: state <= ST_IDLE;
                endcase

                if (eg_step_next) begin
                    eg_out_ptr <= eg_out_ptr + 32'd1;
                    if (eg_c != 2'd2) begin
                        eg_c <= eg_c + 2'd1;
                    end else begin
                        eg_c     <= 2'd0;
                        eg_x     <= eg_x + 10'd1;
                        eg_r_ptr <= eg_r_ptr + 32'd1;
                        eg_g_ptr <= eg_g_ptr + 32'd1;
                        eg_b_ptr <= eg_b_ptr + 32'd1;
                    end
                end
            end
        end
    end

    // =========================================================================
    // 6. SIMD Residual Add & Nearest x2 Sub-Block
    // =========================================================================
    esrgan_simd_unit u_simd (
        .clk           (clk),
        .rst_n         (rst_n),
        .start         (simd_start),
        .mode_up2      (simd_mode_up2),
        .src_a_base    (simd_src_a),
        .src_b_base    (simd_src_b),
        .dst_base      (simd_dst),
        .add_words     (simd_add_words),
        .mul_a         (simd_mul_a),
        .mul_b         (simd_mul_b),
        .add_shift     (simd_add_shift),
        .up_in_w       (simd_up_w),
        .up_in_h       (simd_up_h),
        .done          (simd_done),
        .failed        (simd_failed),
        .mem_req_valid (s_mem_req_valid),
        .mem_req_ready (mem_req_ready),
        .mem_req_write (s_mem_req_write),
        .mem_req_addr  (s_mem_req_addr),
        .mem_req_wdata (s_mem_req_wdata),
        .mem_req_wstrb (s_mem_req_wstrb),
        .mem_rsp_valid (mem_rsp_valid),
        .mem_rsp_error (mem_rsp_error),
        .mem_rsp_rdata (mem_rsp_rdata)
    );

endmodule
