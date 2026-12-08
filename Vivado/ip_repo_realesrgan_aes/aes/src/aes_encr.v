`timescale 1ns / 1ps
//////////////////////////////////////////////////////////////////////////////////
// Module Name: aes_encr
// Description: High-Speed AES-256 Encryption Engine Lane (15-cycle lockstep)
//              - Uses a SINGLE shared 16-byte SubBytes stage (eliminates duplicate
//                final-round S-Box array!)
//              - Driven by pre-registered round keys (k0 & rk_round) -> ZERO
//                key-schedule combinational logic on the round critical path!
//              - Total critical path: 1 S-Box slice + 1 LUT5 (MixCol) + 1 LUT4
//                (FinalMux + AddRoundKey) = 3 logic levels (~2.0 ns -> >300 MHz!)
//////////////////////////////////////////////////////////////////////////////////

module aes_encr(
    input  wire         clk,
    input  wire         rst,        // active-high synchronous reset
    input  wire         start,      // 1-cycle start pulse
    input  wire [127:0] in,
    input  wire [127:0] k0,         // Registered Round-0 Key (key_reg[255:128])
    input  wire [127:0] rk_round,   // Registered Round-r Key (K1..K14 from keyexpan)
    output reg  [127:0] out,
    output reg          done,
    output reg          busy
);

    reg [127:0] state_reg;
    reg [3:0]   round_cnt;
    reg         is_final_reg;

    wire [127:0] sb_out;
    wire [127:0] sr_out;
    wire [127:0] mc_out;

    subbyte  u_sb (.in(state_reg), .out(sb_out));
    shiftrow u_sr (.in(sb_out),    .out(sr_out));
    mixcol   u_mc (.in(sr_out),    .out(mc_out));

    // Single LUT4 per bit: (is_final_reg ? sr_out : mc_out) ^ rk_round
    wire [127:0] round_next = (is_final_reg ? sr_out : mc_out) ^ rk_round;

    always @(posedge clk) begin
        if (rst) begin
            state_reg    <= 128'd0;
            out          <= 128'd0;
            done         <= 1'b0;
            busy         <= 1'b0;
            round_cnt    <= 4'd0;
            is_final_reg <= 1'b0;
        end else begin
            done <= 1'b0;
            if (!busy) begin
                if (start) begin
                    state_reg    <= in ^ k0;
                    busy         <= 1'b1;
                    round_cnt    <= 4'd1;
                    is_final_reg <= 1'b0;
                end
            end else begin
                state_reg <= round_next;
                if (is_final_reg) begin
                    out          <= round_next;
                    done         <= 1'b1;
                    busy         <= 1'b0;
                    round_cnt    <= 4'd0;
                    is_final_reg <= 1'b0;
                end else begin
                    round_cnt    <= round_cnt + 4'd1;
                    is_final_reg <= (round_cnt == 4'd13);
                end
            end
        end
    end

endmodule
