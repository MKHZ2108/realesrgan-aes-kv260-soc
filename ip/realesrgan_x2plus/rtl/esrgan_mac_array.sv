`timescale 1ns / 1ps

module esrgan_mac_array (
    input  logic          clk,
    input  logic          rst_n,

    // Control pulses
    input  logic          issue,
    input  logic          last_issue,
    input  logic          acc_init,

    // 4-pixel x 16-Cin activation and 16-Cout x 16-Cin weight vectors
    input  logic [511:0]  act_vec,
    input  logic [2047:0] wgt_vec,
    input  logic [511:0]  bias_vec,
    input  logic [3:0]    rd_lane,

    // Output completion pulse and 2-cycle registered selected channel psums
    output logic          mac_done,
    output logic [127:0]  psum_sel
);

    logic [3:0]   quad_done_vec;
    logic [127:0] quad_psum_vec [0:3];
    logic [1:0]   rd_quad_q;

    assign mac_done = quad_done_vec[0];

    // Stage 2 of registered output readout (quadrant select)
    always_ff @(posedge clk) begin
        rd_quad_q <= rd_lane[3:2];
        psum_sel  <= quad_psum_vec[rd_quad_q];
    end

    // 4 Spatial Output-Channel Quadrants (4 x 256 DSP48E2 = 1,024 DSPs)
    for (genvar q = 0; q < 4; q++) begin : gen_quad
        esrgan_mac_quad u_quad (
            .clk         (clk),
            .rst_n       (rst_n),
            .issue       (issue),
            .last_issue  (last_issue),
            .acc_init    (acc_init),
            .act_vec     (act_vec),
            .wgt_vec     (wgt_vec[q*512 +: 512]),
            .bias_vec    (bias_vec[q*128 +: 128]),
            .rd_sub_lane (rd_lane[1:0]),
            .quad_done   (quad_done_vec[q]),
            .quad_psum   (quad_psum_vec[q])
        );
    end

`ifndef SYNTHESIS
    always_ff @(posedge clk) begin
        if (rst_n && (quad_done_vec != {4{quad_done_vec[0]}})) begin
            $fatal(1, "esrgan_mac_array: quad_done_vec out of lockstep: %b", quad_done_vec);
        end
    end
`endif

endmodule
