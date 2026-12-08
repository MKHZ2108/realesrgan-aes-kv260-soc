`timescale 1ns / 1ps

module esrgan_conv_banks (
    input  logic          clk,

    // Activation URAM banks (4 pixel-interleaved banks, 4096 x 128-bit each, 2-cycle read)
    input  logic [3:0]    act_wr_en,
    input  logic [3:0]    act_wr_ch_lane,
    input  logic [11:0]   act_wr_addr,
    input  logic [31:0]   act_wr_bytes,
    input  logic          act_rd_en,
    input  logic [11:0]   act_rd_addr_b0,
    input  logic [11:0]   act_rd_addr_b1,
    input  logic [11:0]   act_rd_addr_b23,
    output logic [511:0]  act_rdata,

    // Weight BRAM banks (16 output-lane banks, 512 x 128-bit each, 2-cycle read)
    input  logic          wgt_wr_en,
    input  logic [3:0]    wgt_wr_lane,
    input  logic [8:0]    wgt_wr_addr,
    input  logic [127:0]  wgt_wr_data,
    input  logic          wgt_rd_en,
    input  logic [8:0]    wgt_rd_addr,
    output logic [2047:0] wgt_rdata,

    // Output tile BRAM banks (16 output-lane banks, 512 x 32-bit each, 2-cycle read)
    input  logic          out_wr_en,
    input  logic [3:0]    out_wr_lane,
    input  logic [8:0]    out_wr_addr,
    input  logic [31:0]   out_wr_data,
    input  logic          out_rd_en,
    input  logic [3:0]    out_rd_lane,
    input  logic [8:0]    out_rd_addr,
    output logic [31:0]   out_rdata
);

    // =========================================================================
    // 1. Read-Enable Pipeline for Built-In URAM OREG & BRAM DOA_REG
    // =========================================================================
    logic       act_rd_en_q;
    logic       wgt_rd_en_q;
    logic       out_rd_en_q;
    logic [3:0] out_rd_lane_d1, out_rd_lane_q;

    always_ff @(posedge clk) begin
        act_rd_en_q <= act_rd_en;
        wgt_rd_en_q <= wgt_rd_en;
        out_rd_en_q <= out_rd_en;
        if (out_rd_en) begin
            out_rd_lane_d1 <= out_rd_lane;
        end
        if (out_rd_en_q) begin
            out_rd_lane_q <= out_rd_lane_d1;
        end
    end

    // =========================================================================
    // 2. Activation Storage (4 x 4096x128b -> 8 x URAM288E2 with OREG)
    // =========================================================================
    logic [11:0] act_rd_addr_mux [0:3];
    assign act_rd_addr_mux[0] = act_rd_addr_b0;
    assign act_rd_addr_mux[1] = act_rd_addr_b1;
    assign act_rd_addr_mux[2] = act_rd_addr_b23;
    assign act_rd_addr_mux[3] = act_rd_addr_b23;

    for (genvar b = 0; b < 4; b++) begin : gen_act_bank
        (* ram_style = "ultra" *) logic [127:0] act_ram [0:4095];
        logic [127:0] act_raw;
        logic [127:0] act_q;

        assign act_rdata[b*128 +: 128] = act_q;

        always_ff @(posedge clk) begin
            if (act_rd_en) begin
                act_raw <= act_ram[act_rd_addr_mux[b]];
            end
            if (act_rd_en_q) begin
                act_q <= act_raw;
            end
            if (act_wr_en[b]) begin
                for (int ch = 0; ch < 16; ch++) begin
                    if (act_wr_ch_lane == ch[3:0]) begin
                        act_ram[act_wr_addr][ch*8 +: 8] <= act_wr_bytes[b*8 +: 8];
                    end
                end
            end
        end
    end

    // =========================================================================
    // 3. Weight & Output Tile Storage (16 Lanes -> BRAM36E2 / BRAM18E2 DOA_REG)
    // =========================================================================
    logic [31:0] out_q_all [0:15];

    assign out_rdata = out_q_all[out_rd_lane_q];

    for (genvar o = 0; o < 16; o++) begin : gen_lane_bank
        localparam logic [3:0] LANE_ID = o;
        (* ram_style = "block" *) logic [127:0] wgt_ram [0:511];
        (* ram_style = "block" *) logic [31:0]  out_ram [0:511];
        logic [127:0] wgt_raw, wgt_q;
        logic [31:0]  out_raw, out_q;

        assign wgt_rdata[o*128 +: 128] = wgt_q;
        assign out_q_all[o]            = out_q;

        always_ff @(posedge clk) begin
            if (wgt_rd_en) begin
                wgt_raw <= wgt_ram[wgt_rd_addr];
            end
            if (wgt_rd_en_q) begin
                wgt_q <= wgt_raw;
            end
            if (wgt_wr_en && (wgt_wr_lane == LANE_ID)) begin
                wgt_ram[wgt_wr_addr] <= wgt_wr_data;
            end

            if (out_rd_en) begin
                out_raw <= out_ram[out_rd_addr];
            end
            if (out_rd_en_q) begin
                out_q <= out_raw;
            end
            if (out_wr_en && (out_wr_lane == LANE_ID)) begin
                out_ram[out_wr_addr] <= out_wr_data;
            end
        end
    end

endmodule
