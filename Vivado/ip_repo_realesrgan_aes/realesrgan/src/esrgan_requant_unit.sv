`timescale 1ns / 1ps

module esrgan_requant_unit (
    input  logic               clk,
    input  logic               rst_n,

    // Input channel sums (4 pixels x 32-bit signed)
    input  logic               in_valid,
    input  logic               in_last,
    input  logic [3:0]         in_lane,
    input  logic [127:0]       psum_in,
    input  logic signed [31:0] coeff_in,
    input  logic [4:0]         conv_shift,
    input  logic               leaky_en,
    input  logic signed [31:0] leaky_pos,
    input  logic signed [31:0] leaky_neg,
    input  logic [4:0]         leaky_shift,

    // Quantized INT8 output (4 pixels x 8-bit)
    output logic               out_valid,
    output logic               out_last,
    output logic [3:0]         out_lane,
    output logic [31:0]        out_bytes
);

    // =========================================================================
    // 1. Safe Clamping Helpers (Pre-Shifted Values -> Low Combinational Depth)
    // =========================================================================
    function automatic logic signed [7:0] clamp64_i8(
        input logic signed [63:0] val
    );
        begin
            if (val > 64'sd127)       clamp64_i8 = 8'sd127;
            else if (val < -64'sd127) clamp64_i8 = -8'sd127;
            else                      clamp64_i8 = val[7:0];
        end
    endfunction

    function automatic logic signed [7:0] clamp41_i8(
        input logic signed [40:0] val
    );
        begin
            if (val > 41'sd127)       clamp41_i8 = 8'sd127;
            else if (val < -41'sd127) clamp41_i8 = -8'sd127;
            else                      clamp41_i8 = val[7:0];
        end
    endfunction

    // =========================================================================
    // 2. Control Pipeline (Synchronous Reset, 13 Stages Total)
    // =========================================================================
    logic [11:0] v_pipe;
    logic [11:0] last_pipe;
    logic [3:0]  lane_pipe [0:11];

    always_ff @(posedge clk) begin
        if (!rst_n) begin
            v_pipe    <= 12'd0;
            last_pipe <= 12'd0;
            out_valid <= 1'b0;
            out_last  <= 1'b0;
            out_lane  <= 4'd0;
            for (int k = 0; k < 12; k++) begin
                lane_pipe[k] <= 4'd0;
            end
        end else begin
            v_pipe    <= {v_pipe[10:0],    in_valid};
            last_pipe <= {last_pipe[10:0], in_last};
            out_valid <= v_pipe[11];
            out_last  <= last_pipe[11];

            lane_pipe[0] <= in_lane;
            for (int k = 1; k < 12; k++) begin
                lane_pipe[k] <= lane_pipe[k-1];
            end
            out_lane <= lane_pipe[11];
        end
    end

    // =========================================================================
    // 3. Layer-Static Hyperparameter & Rounding Bias Registers (Reset-Free)
    // =========================================================================
    logic [4:0]         sh_q, lsh_q;
    logic               leaky_en_q;
    logic signed [31:0] lpos_q, lneg_q;
    logic signed [63:0] rbias_conv_q;
    logic signed [40:0] rbias_leaky_q;

    always_ff @(posedge clk) begin
        sh_q          <= conv_shift;
        lsh_q         <= leaky_shift;
        leaky_en_q    <= leaky_en;
        lpos_q        <= leaky_pos;
        lneg_q        <= leaky_neg;
        rbias_conv_q  <= (conv_shift  == 5'd0) ? 64'sd0 : (64'sd1 <<< (conv_shift  - 5'd1));
        rbias_leaky_q <= (leaky_shift == 5'd0) ? 41'sd0 : (41'sd1 <<< (leaky_shift - 5'd1));
    end

    // =========================================================================
    // 4. Reset-Free 13-Stage DSP48E2 Requant + LeakyReLU Datapath
    // =========================================================================
    for (genvar p = 0; p < 4; p++) begin : gen_px
        // Stage 1..3: 32x32 Requant Multiply -> 4 Single-DSP48E2 Sub-Products
        (* use_dsp = "yes" *) logic signed [17:0] rq_ll_a, rq_ll_b;
        (* use_dsp = "yes" *) logic signed [35:0] rq_ll_m, rq_ll_p;

        (* use_dsp = "yes" *) logic signed [17:0] rq_lh_a;
        (* use_dsp = "yes" *) logic signed [14:0] rq_lh_b;
        (* use_dsp = "yes" *) logic signed [32:0] rq_lh_m, rq_lh_p;

        (* use_dsp = "yes" *) logic signed [14:0] rq_hl_a;
        (* use_dsp = "yes" *) logic signed [17:0] rq_hl_b;
        (* use_dsp = "yes" *) logic signed [32:0] rq_hl_m, rq_hl_p;

        (* use_dsp = "yes" *) logic signed [14:0] rq_hh_a, rq_hh_b;
        (* use_dsp = "yes" *) logic signed [29:0] rq_hh_m, rq_hh_p;

        // Stage 4..7: Fabric Recombination + Rounding -> Split Shift -> Clamp
        (* use_dsp = "no" *)  logic signed [33:0] rq_mid;
        (* use_dsp = "no" *)  logic signed [63:0] rq_base, rq_sum, rq_sh;
        logic signed [7:0]  q1_s7, q1_s8, q1_s9, q1_s10, q1_s11, q1_s12;

        // Stage 8..10: 8x32 LeakyReLU Multiply -> 2 Single-DSP48E2 Sub-Products
        (* use_dsp = "yes" *) logic signed [7:0]  lk_lo_a;
        (* use_dsp = "yes" *) logic signed [17:0] lk_lo_b;
        (* use_dsp = "yes" *) logic signed [25:0] lk_lo_m, lk_lo_p;

        (* use_dsp = "yes" *) logic signed [7:0]  lk_hi_a;
        (* use_dsp = "yes" *) logic signed [14:0] lk_hi_b;
        (* use_dsp = "yes" *) logic signed [22:0] lk_hi_m, lk_hi_p;

        // Stage 11..13: Recombination -> Split Shift -> Clamp
        (* use_dsp = "no" *)  logic signed [40:0] lk_sum, lk_sh;

        always_ff @(posedge clk) begin
            // Stage 1: DSP AREG/BREG for 32x32 requant
            rq_ll_a <= $signed({1'b0, psum_in[p*32 +: 17]});
            rq_ll_b <= $signed({1'b0, coeff_in[16:0]});
            rq_lh_a <= $signed({1'b0, psum_in[p*32 +: 17]});
            rq_lh_b <= $signed(coeff_in[31:17]);
            rq_hl_a <= $signed(psum_in[p*32 + 17 +: 15]);
            rq_hl_b <= $signed({1'b0, coeff_in[16:0]});
            rq_hh_a <= $signed(psum_in[p*32 + 17 +: 15]);
            rq_hh_b <= $signed(coeff_in[31:17]);

            // Stage 2: DSP MREG
            rq_ll_m <= rq_ll_a * rq_ll_b;
            rq_lh_m <= rq_lh_a * rq_lh_b;
            rq_hl_m <= rq_hl_a * rq_hl_b;
            rq_hh_m <= rq_hh_a * rq_hh_b;

            // Stage 3: DSP PREG
            rq_ll_p <= rq_ll_m;
            rq_lh_p <= rq_lh_m;
            rq_hl_p <= rq_hl_m;
            rq_hh_p <= rq_hh_m;

            // Stage 4..5: Fabric recombination & rounding
            rq_mid  <= {rq_lh_p[32], rq_lh_p} + {rq_hl_p[32], rq_hl_p};
            rq_base <= $signed({rq_hh_p[29:0], rq_ll_p[33:0]}) + rbias_conv_q;
            rq_sum  <= rq_base + {{13{rq_mid[33]}}, rq_mid, 17'd0};

            // Stage 6..7: Split variable shift from clamp
            rq_sh   <= rq_sum >>> sh_q;
            q1_s7   <= clamp64_i8(rq_sh);

            // Stage 8: DSP AREG/BREG for 8x32 LeakyReLU + bypass alignment
            q1_s8   <= q1_s7;
            lk_lo_a <= q1_s7;
            lk_lo_b <= q1_s7[7] ? $signed({1'b0, lneg_q[16:0]}) : $signed({1'b0, lpos_q[16:0]});
            lk_hi_a <= q1_s7;
            lk_hi_b <= q1_s7[7] ? $signed(lneg_q[31:17]) : $signed(lpos_q[31:17]);

            // Stage 9: DSP MREG
            q1_s9   <= q1_s8;
            lk_lo_m <= lk_lo_a * lk_lo_b;
            lk_hi_m <= lk_hi_a * lk_hi_b;

            // Stage 10: DSP PREG
            q1_s10  <= q1_s9;
            lk_lo_p <= lk_lo_m;
            lk_hi_p <= lk_hi_m;

            // Stage 11..12: Fabric recombination + Leaky shift
            q1_s11  <= q1_s10;
            lk_sum  <= {{15{lk_lo_p[25]}}, lk_lo_p} + {lk_hi_p[22], lk_hi_p, 17'd0} + rbias_leaky_q;
            q1_s12  <= q1_s11;
            lk_sh   <= lk_sum >>> lsh_q;

            // Stage 13: Final output select & clamp
            if (v_pipe[11]) begin
                out_bytes[p*8 +: 8] <= leaky_en_q ? clamp41_i8(lk_sh) : q1_s12;
            end
        end
    end

endmodule
