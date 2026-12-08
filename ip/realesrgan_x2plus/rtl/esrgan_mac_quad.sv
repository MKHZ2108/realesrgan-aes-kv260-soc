`timescale 1ns / 1ps

module esrgan_mac_quad (
    input  logic         clk,
    input  logic         rst_n,

    // Control pulses
    input  logic         issue,
    input  logic         last_issue,
    input  logic         acc_init,

    // 4-pixel x 16-Cin activation and 4-Cout x 16-Cin weight vectors
    input  logic [511:0] act_vec,
    input  logic [511:0] wgt_vec,
    input  logic [127:0] bias_vec,
    input  logic [1:0]   rd_sub_lane,

    // Quadrant completion pulse and registered 4-pixel output sums
    output logic         quad_done,
    output logic [127:0] quad_psum
);

    // =========================================================================
    // 1. Local Control Pipeline (Synchronous Reset)
    // =========================================================================
    logic                   local_rst_n;
    (* max_fanout = 32 *) logic [7:0] valid_pipe;
    logic [7:0]             last_pipe;
    logic                   q_acc_init;

    assign quad_done = valid_pipe[7] && last_pipe[7];

    always_ff @(posedge clk) begin
        local_rst_n <= rst_n;
    end

    always_ff @(posedge clk) begin
        if (!local_rst_n) begin
            valid_pipe <= 8'd0;
            last_pipe  <= 8'd0;
            q_acc_init <= 1'b0;
        end else begin
            valid_pipe <= {valid_pipe[6:0], issue};
            last_pipe  <= {last_pipe[6:0],  last_issue};
            q_acc_init <= acc_init;
        end
    end

    // =========================================================================
    // 2. Quadrant Input Station (4 Physical Copies Cut Broadcast Fanout)
    // =========================================================================
    (* dont_touch = "true" *) logic [511:0] q_act_vec;
    logic [511:0]                             q_wgt_vec;
    logic [127:0]                             q_bias_vec;

    always_ff @(posedge clk) begin
        q_act_vec  <= act_vec;
        q_wgt_vec  <= wgt_vec;
        q_bias_vec <= bias_vec;
    end

    // =========================================================================
    // 3. Reset-Free 256-DSP48E2 MAC & Adder-Tree Datapath (4 Pixels x 4 Cout)
    // =========================================================================
    logic signed [31:0] acc_reg [0:3][0:3];

    // Stage 1 of registered output readout (localized inside this quadrant)
    always_ff @(posedge clk) begin
        for (int p = 0; p < 4; p++) begin
            quad_psum[p*32 +: 32] <= acc_reg[p][rd_sub_lane];
        end
    end

    for (genvar p = 0; p < 4; p++) begin : gen_px
        for (genvar o = 0; o < 4; o++) begin : gen_oc
            (* use_dsp = "yes" *) logic signed [7:0]  act_reg [0:15];
            (* use_dsp = "yes" *) logic signed [7:0]  wgt_reg [0:15];
            (* use_dsp = "yes" *) logic signed [15:0] prod_m  [0:15];
            (* use_dsp = "yes" *) logic signed [15:0] prod_p  [0:15];

            (* use_dsp = "no" *)  logic signed [16:0] sum2 [0:7];
            (* use_dsp = "no" *)  logic signed [17:0] sum4 [0:3];
            (* use_dsp = "no" *)  logic signed [18:0] sum8 [0:1];
            (* use_dsp = "no" *)  logic signed [19:0] sum16;

            always_ff @(posedge clk) begin
                // Stage 0: DSP AREG/BREG (gated by localized valid_pipe)
                if (valid_pipe[0]) begin
                    for (int i = 0; i < 16; i++) begin
                        act_reg[i] <= $signed(q_act_vec[(p*16 + i)*8 +: 8]);
                        wgt_reg[i] <= $signed(q_wgt_vec[(o*16 + i)*8 +: 8]);
                    end
                end

                // Stage 1: DSP MREG
                if (valid_pipe[1]) begin
                    for (int i = 0; i < 16; i++) begin
                        prod_m[i] <= act_reg[i] * wgt_reg[i];
                    end
                end

                // Stage 2: DSP PREG
                if (valid_pipe[2]) begin
                    for (int i = 0; i < 16; i++) begin
                        prod_p[i] <= prod_m[i];
                    end
                end

                // Stage 3..6: Balanced signed adder tree
                if (valid_pipe[3]) begin
                    for (int i = 0; i < 8; i++) begin
                        sum2[i] <= {prod_p[2*i][15], prod_p[2*i]} + {prod_p[2*i+1][15], prod_p[2*i+1]};
                    end
                end
                if (valid_pipe[4]) begin
                    for (int i = 0; i < 4; i++) begin
                        sum4[i] <= {sum2[2*i][16], sum2[2*i]} + {sum2[2*i+1][16], sum2[2*i+1]};
                    end
                end
                if (valid_pipe[5]) begin
                    for (int i = 0; i < 2; i++) begin
                        sum8[i] <= {sum4[2*i][17], sum4[2*i]} + {sum4[2*i+1][17], sum4[2*i+1]};
                    end
                end
                if (valid_pipe[6]) begin
                    sum16 <= {sum8[0][18], sum8[0]} + {sum8[1][18], sum8[1]};
                end

                // Stage 7: Bias initialization or accumulation
                if (q_acc_init) begin
                    acc_reg[p][o] <= $signed(q_bias_vec[o*32 +: 32]);
                end else if (valid_pipe[7]) begin
                    acc_reg[p][o] <= acc_reg[p][o] + {{12{sum16[19]}}, sum16};
                end
            end
        end
    end

endmodule
