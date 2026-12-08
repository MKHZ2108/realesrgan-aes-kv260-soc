`timescale 1 ns / 1 ps

module aes_final_ip_slave_lite_v1_0_S00_AXI #
(
    // Width of S_AXI data bus
    parameter integer C_S_AXI_DATA_WIDTH = 32,
    // Width of S_AXI address bus
    parameter integer C_S_AXI_ADDR_WIDTH = 8
)
(
    // Global Clock Signal
    input wire                                  S_AXI_ACLK,
    // Global Reset Signal. Active LOW
    input wire                                  S_AXI_ARESETN,
    // Write address (issued by master, accepted by Slave)
    input wire [C_S_AXI_ADDR_WIDTH-1 : 0]       S_AXI_AWADDR,
    // Write channel Protection type
    input wire [2 : 0]                          S_AXI_AWPROT,
    // Write address valid
    input wire                                  S_AXI_AWVALID,
    // Write address ready
    output wire                                 S_AXI_AWREADY,
    // Write data (issued by master, accepted by Slave)
    input wire [C_S_AXI_DATA_WIDTH-1 : 0]       S_AXI_WDATA,
    // Write strobes
    input wire [(C_S_AXI_DATA_WIDTH/8)-1 : 0]   S_AXI_WSTRB,
    // Write valid
    input wire                                  S_AXI_WVALID,
    // Write ready
    output wire                                 S_AXI_WREADY,
    // Write response
    output wire [1 : 0]                         S_AXI_BRESP,
    // Write response valid
    output wire                                 S_AXI_BVALID,
    // Response ready
    input wire                                  S_AXI_BREADY,
    // Read address (issued by master, accepted by Slave)
    input wire [C_S_AXI_ADDR_WIDTH-1 : 0]       S_AXI_ARADDR,
    // Protection type
    input wire [2 : 0]                          S_AXI_ARPROT,
    // Read address valid
    input wire                                  S_AXI_ARVALID,
    // Read address ready
    output wire                                 S_AXI_ARREADY,
    // Read data (issued by slave)
    output wire [C_S_AXI_DATA_WIDTH-1 : 0]      S_AXI_RDATA,
    // Read response
    output wire [1 : 0]                         S_AXI_RRESP,
    // Read valid
    output wire                                 S_AXI_RVALID,
    // Read ready
    input wire                                  S_AXI_RREADY
);

    // AXI4-Lite Internal Signals
    reg [C_S_AXI_ADDR_WIDTH-1 : 0]  axi_awaddr;
    reg                             axi_awready;
    reg                             axi_wready;
    reg [1 : 0]                     axi_bresp;
    reg                             axi_bvalid;
    reg [C_S_AXI_ADDR_WIDTH-1 : 0]  axi_araddr;
    reg                             axi_arready;
    reg [1 : 0]                     axi_rresp;
    reg                             axi_rvalid;

    // Address decoding:
    // ADDR_LSB = 2 for 32-bit data (byte address [1:0] ignored)
    // OPT_MEM_ADDR_BITS = 5 -> address bits [7:2] give 6-bit index (64 registers)
    localparam integer ADDR_LSB = (C_S_AXI_DATA_WIDTH/32) + 1;
    localparam integer OPT_MEM_ADDR_BITS = 5;

    // -------------------------------------------------------------------------
    // 64 Slave Registers
    // -------------------------------------------------------------------------
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg0;   // Key[255:224]  - 0x00
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg1;   // Key[223:192]  - 0x04
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg2;   // Key[191:160]  - 0x08
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg3;   // Key[159:128]  - 0x0C
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg4;   // Key[127:96]   - 0x10
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg5;   // Key[95:64]    - 0x14
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg6;   // Key[63:32]    - 0x18
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg7;   // Key[31:0]     - 0x1C
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg8;   // Nonce[95:64]  - 0x20
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg9;   // Nonce[63:32]  - 0x24
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg10;  // Nonce[31:0]   - 0x28
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg11;  // PT1[127:96]   - 0x2C
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg12;  // PT1[95:64]    - 0x30
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg13;  // PT1[63:32]    - 0x34
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg14;  // PT1[31:0]     - 0x38
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg15;  // PT2[127:96]   - 0x3C
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg16;  // PT2[95:64]    - 0x40
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg17;  // PT2[63:32]    - 0x44
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg18;  // PT2[31:0]     - 0x48
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg19;  // PT3[127:96]   - 0x4C
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg20;  // PT3[95:64]    - 0x50
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg21;  // PT3[63:32]    - 0x54
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg22;  // PT3[31:0]     - 0x58
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg23;  // PT4[127:96]   - 0x5C
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg24;  // PT4[95:64]    - 0x60
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg25;  // PT4[63:32]    - 0x64
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg26;  // PT4[31:0]     - 0x68
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg27;  // AAD[159:128]  - 0x6C
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg28;  // AAD[127:96]   - 0x70
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg29;  // AAD[95:64]    - 0x74
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg30;  // AAD[63:32]    - 0x78
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg31;  // AAD[31:0]     - 0x7C
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg32;  // Control       - 0x80: bit0=start, bit1=mode, bit2=soft_rst
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg33;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg34;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg35;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg36;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg37;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg38;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg39;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg40;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg41;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg42;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg43;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg44;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg45;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg46;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg47;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg48;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg49;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg50;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg51;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg52;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg53;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg54;  // Tag_rx[127:96] - 0xD8
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg55;  // Tag_rx[95:64]  - 0xDC
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg56;  // Tag_rx[63:32]  - 0xE0
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg57;  // Tag_rx[31:0]   - 0xE4
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg58;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg59;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg60;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg61;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg62;
    reg [C_S_AXI_DATA_WIDTH-1:0] slv_reg63;

    integer byte_index;

    // I/O Connections assignments
    assign S_AXI_AWREADY = axi_awready;
    assign S_AXI_WREADY  = axi_wready;
    assign S_AXI_BRESP   = axi_bresp;
    assign S_AXI_BVALID  = axi_bvalid;
    assign S_AXI_ARREADY = axi_arready;
    assign S_AXI_RRESP   = axi_rresp;
    assign S_AXI_RVALID  = axi_rvalid;

    // State machine variables
    reg [1:0] state_write;
    reg [1:0] state_read;
    localparam Idle  = 2'b00;
    localparam Raddr = 2'b10;
    localparam Rdata = 2'b11;
    localparam Waddr = 2'b10;
    localparam Wdata = 2'b11;

    // -------------------------------------------------------------------------
    // Write State Machine
    // -------------------------------------------------------------------------
    always @(posedge S_AXI_ACLK) begin
        if (S_AXI_ARESETN == 1'b0) begin
            axi_awready <= 1'b0;
            axi_wready  <= 1'b0;
            axi_bvalid  <= 1'b0;
            axi_bresp   <= 2'b00;
            axi_awaddr  <= {C_S_AXI_ADDR_WIDTH{1'b0}};
            state_write <= Idle;
        end else begin
            case (state_write)
                Idle: begin
                    if (S_AXI_ARESETN == 1'b1) begin
                        axi_awready <= 1'b1;
                        axi_wready  <= 1'b1;
                        state_write <= Waddr;
                    end else begin
                        state_write <= state_write;
                    end
                end
                Waddr: begin
                    if (S_AXI_AWVALID && S_AXI_AWREADY) begin
                        axi_awaddr <= S_AXI_AWADDR;
                        if (S_AXI_WVALID) begin
                            axi_awready <= 1'b1;
                            state_write <= Waddr;
                            axi_bvalid  <= 1'b1;
                        end else begin
                            axi_awready <= 1'b0;
                            state_write <= Wdata;
                            if (S_AXI_BREADY && axi_bvalid) axi_bvalid <= 1'b0;
                        end
                    end else begin
                        state_write <= state_write;
                        if (S_AXI_BREADY && axi_bvalid) axi_bvalid <= 1'b0;
                    end
                end
                Wdata: begin
                    if (S_AXI_WVALID) begin
                        state_write <= Waddr;
                        axi_bvalid  <= 1'b1;
                        axi_awready <= 1'b1;
                    end else begin
                        state_write <= state_write;
                        if (S_AXI_BREADY && axi_bvalid) axi_bvalid <= 1'b0;
                    end
                end
                default: state_write <= Idle;
            endcase
        end
    end

    // -------------------------------------------------------------------------
    // Memory mapped register select and write logic
    // -------------------------------------------------------------------------
    always @(posedge S_AXI_ACLK) begin
        if (S_AXI_ARESETN == 1'b0) begin
            slv_reg0  <= 32'h0; slv_reg1  <= 32'h0; slv_reg2  <= 32'h0; slv_reg3  <= 32'h0;
            slv_reg4  <= 32'h0; slv_reg5  <= 32'h0; slv_reg6  <= 32'h0; slv_reg7  <= 32'h0;
            slv_reg8  <= 32'h0; slv_reg9  <= 32'h0; slv_reg10 <= 32'h0; slv_reg11 <= 32'h0;
            slv_reg12 <= 32'h0; slv_reg13 <= 32'h0; slv_reg14 <= 32'h0; slv_reg15 <= 32'h0;
            slv_reg16 <= 32'h0; slv_reg17 <= 32'h0; slv_reg18 <= 32'h0; slv_reg19 <= 32'h0;
            slv_reg20 <= 32'h0; slv_reg21 <= 32'h0; slv_reg22 <= 32'h0; slv_reg23 <= 32'h0;
            slv_reg24 <= 32'h0; slv_reg25 <= 32'h0; slv_reg26 <= 32'h0; slv_reg27 <= 32'h0;
            slv_reg28 <= 32'h0; slv_reg29 <= 32'h0; slv_reg30 <= 32'h0; slv_reg31 <= 32'h0;
            slv_reg32 <= 32'h0;
            slv_reg33 <= 32'h0; slv_reg34 <= 32'h0; slv_reg35 <= 32'h0; slv_reg36 <= 32'h0;
            slv_reg37 <= 32'h0; slv_reg38 <= 32'h0; slv_reg39 <= 32'h0; slv_reg40 <= 32'h0;
            slv_reg41 <= 32'h0; slv_reg42 <= 32'h0; slv_reg43 <= 32'h0; slv_reg44 <= 32'h0;
            slv_reg45 <= 32'h0; slv_reg46 <= 32'h0; slv_reg47 <= 32'h0; slv_reg48 <= 32'h0;
            slv_reg49 <= 32'h0; slv_reg50 <= 32'h0; slv_reg51 <= 32'h0; slv_reg52 <= 32'h0;
            slv_reg53 <= 32'h0;
            slv_reg54 <= 32'h0; slv_reg55 <= 32'h0; slv_reg56 <= 32'h0; slv_reg57 <= 32'h0;
            slv_reg58 <= 32'h0; slv_reg59 <= 32'h0; slv_reg60 <= 32'h0; slv_reg61 <= 32'h0;
            slv_reg62 <= 32'h0; slv_reg63 <= 32'h0;
        end else begin
            if (S_AXI_WVALID) begin
                case ((S_AXI_AWVALID) ? S_AXI_AWADDR[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] : axi_awaddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB])
                    6'h00: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg0[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h01: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg1[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h02: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg2[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h03: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg3[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h04: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg4[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h05: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg5[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h06: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg6[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h07: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg7[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h08: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg8[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h09: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg9[(byte_index*8)+:8]  <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h0A: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg10[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h0B: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg11[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h0C: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg12[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h0D: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg13[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h0E: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg14[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h0F: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg15[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h10: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg16[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h11: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg17[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h12: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg18[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h13: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg19[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h14: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg20[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h15: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg21[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h16: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg22[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h17: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg23[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h18: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg24[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h19: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg25[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h1A: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg26[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h1B: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg27[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h1C: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg28[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h1D: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg29[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h1E: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg30[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h1F: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg31[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h20: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg32[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    // 6'h21 ~ 6'h35: Hardware outputs (CT1-4, Tag, Status) -> writes ignored
                    6'h36: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg54[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h37: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg55[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h38: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg56[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h39: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg57[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h3A: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg58[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h3B: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg59[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h3C: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg60[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h3D: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg61[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h3E: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg62[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    6'h3F: for(byte_index=0; byte_index<4; byte_index=byte_index+1) if(S_AXI_WSTRB[byte_index]) slv_reg63[(byte_index*8)+:8] <= S_AXI_WDATA[(byte_index*8)+:8];
                    default: begin end
                endcase
            end
        end
    end

    // -------------------------------------------------------------------------
    // Read State Machine
    // -------------------------------------------------------------------------
    always @(posedge S_AXI_ACLK) begin
        if (S_AXI_ARESETN == 1'b0) begin
            axi_arready <= 1'b0;
            axi_rvalid  <= 1'b0;
            axi_rresp   <= 2'b00;
            state_read  <= Idle;
        end else begin
            case (state_read)
                Idle: begin
                    if (S_AXI_ARESETN == 1'b1) begin
                        state_read  <= Raddr;
                        axi_arready <= 1'b1;
                    end else begin
                        state_read  <= state_read;
                    end
                end
                Raddr: begin
                    if (S_AXI_ARVALID && S_AXI_ARREADY) begin
                        state_read  <= Rdata;
                        axi_araddr  <= S_AXI_ARADDR;
                        axi_rvalid  <= 1'b1;
                        axi_arready <= 1'b0;
                    end else begin
                        state_read  <= state_read;
                    end
                end
                Rdata: begin
                    if (S_AXI_RVALID && S_AXI_RREADY) begin
                        axi_rvalid  <= 1'b0;
                        axi_arready <= 1'b1;
                        state_read  <= Raddr;
                    end else begin
                        state_read  <= state_read;
                    end
                end
                default: state_read <= Idle;
            endcase
        end
    end

    // =========================================================================
    // HARDWARE ACCELERATOR LOGIC & INSTANTIATION
    // =========================================================================

    // 1. Edge detector: generate 1-clock start pulse from slv_reg32[0]
    reg start_d;
    always @(posedge S_AXI_ACLK) begin
        if (~S_AXI_ARESETN)
            start_d <= 1'b0;
        else
            start_d <= slv_reg32[0];
    end
    wire start_pulse = slv_reg32[0] & ~start_d;

    // 2. Control signals from slv_reg32
    wire mode_signal = slv_reg32[1];  // 0=encrypt, 1=decrypt
    wire soft_reset  = slv_reg32[2];  // 1=assert soft-reset

    // 3. Wires from hardware accelerator
    wire [127:0] hw_ct1, hw_ct2, hw_ct3, hw_ct4;
    wire [127:0] hw_tag;
    wire         hw_done;
    wire         hw_tag_match;
    wire [15:0]  hw_last_cycles;

    // 4. Latching logic: done and tag_match remain HIGH until next start or soft_reset
    reg done_latched;
    reg tag_match_latched;
    always @(posedge S_AXI_ACLK) begin
        if (~S_AXI_ARESETN | soft_reset | start_pulse) begin
            done_latched      <= 1'b0;
            tag_match_latched <= 1'b0;
        end else begin
            if (hw_done)      done_latched      <= 1'b1;
            if (hw_tag_match) tag_match_latched <= 1'b1;
        end
    end

    // 5. Instantiation of aes_gcm_top
    aes_gcm_top u_aes_gcm_top (
        .clk          (S_AXI_ACLK),
        .rst          ((~S_AXI_ARESETN) | soft_reset), // Active-high reset
        .start        (start_pulse),                   // 1-cycle clean pulse
        .mode         (mode_signal),

        // Key 256-bit: reg0(MSB) ~ reg7(LSB)
        .key          ({slv_reg0,  slv_reg1,  slv_reg2,  slv_reg3,
                        slv_reg4,  slv_reg5,  slv_reg6,  slv_reg7}),

        // Nonce 96-bit: reg8 ~ reg10
        .nonce        ({slv_reg8,  slv_reg9,  slv_reg10}),

        // Plaintext 4 x 128-bit (PT1 ~ PT4)
        .plaintext1   ({slv_reg11, slv_reg12, slv_reg13, slv_reg14}),
        .plaintext2   ({slv_reg15, slv_reg16, slv_reg17, slv_reg18}),
        .plaintext3   ({slv_reg19, slv_reg20, slv_reg21, slv_reg22}),
        .plaintext4   ({slv_reg23, slv_reg24, slv_reg25, slv_reg26}),

        // AAD 160-bit: reg27 ~ reg31
        .aad          ({slv_reg27, slv_reg28, slv_reg29, slv_reg30, slv_reg31}),

        // Tag received for decrypt verification: reg54 ~ reg57
        .tag_received ({slv_reg54, slv_reg55, slv_reg56, slv_reg57}),

        // Hardware Outputs
        .ciphertext1  (hw_ct1),
        .ciphertext2  (hw_ct2),
        .ciphertext3  (hw_ct3),
        .ciphertext4  (hw_ct4),
        .tag          (hw_tag),
        .done         (hw_done),
        .tag_match    (hw_tag_match),
        .last_cycles  (hw_last_cycles)
    );

    // =========================================================================
    // Read Multiplexer (registers 33..53 overridden by hardware outputs)
    // =========================================================================
    assign S_AXI_RDATA =
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h00) ? slv_reg0  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h01) ? slv_reg1  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h02) ? slv_reg2  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h03) ? slv_reg3  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h04) ? slv_reg4  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h05) ? slv_reg5  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h06) ? slv_reg6  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h07) ? slv_reg7  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h08) ? slv_reg8  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h09) ? slv_reg9  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h0A) ? slv_reg10 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h0B) ? slv_reg11 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h0C) ? slv_reg12 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h0D) ? slv_reg13 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h0E) ? slv_reg14 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h0F) ? slv_reg15 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h10) ? slv_reg16 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h11) ? slv_reg17 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h12) ? slv_reg18 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h13) ? slv_reg19 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h14) ? slv_reg20 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h15) ? slv_reg21 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h16) ? slv_reg22 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h17) ? slv_reg23 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h18) ? slv_reg24 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h19) ? slv_reg25 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h1A) ? slv_reg26 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h1B) ? slv_reg27 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h1C) ? slv_reg28 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h1D) ? slv_reg29 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h1E) ? slv_reg30 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h1F) ? slv_reg31 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h20) ? slv_reg32 :
        // reg33~36: CT1 (or decrypted PT1)
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h21) ? hw_ct1[127:96] :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h22) ? hw_ct1[95:64]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h23) ? hw_ct1[63:32]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h24) ? hw_ct1[31:0]   :
        // reg37~40: CT2 (or decrypted PT2)
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h25) ? hw_ct2[127:96] :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h26) ? hw_ct2[95:64]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h27) ? hw_ct2[63:32]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h28) ? hw_ct2[31:0]   :
        // reg41~44: CT3 (or decrypted PT3)
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h29) ? hw_ct3[127:96] :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h2A) ? hw_ct3[95:64]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h2B) ? hw_ct3[63:32]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h2C) ? hw_ct3[31:0]   :
        // reg45~48: CT4 (or decrypted PT4)
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h2D) ? hw_ct4[127:96] :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h2E) ? hw_ct4[95:64]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h2F) ? hw_ct4[63:32]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h30) ? hw_ct4[31:0]   :
        // reg49~52: TAG
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h31) ? hw_tag[127:96] :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h32) ? hw_tag[95:64]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h33) ? hw_tag[63:32]  :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h34) ? hw_tag[31:0]   :
        // reg53: Status: bit0=done, bit1=tag_match, bit2=soft_reset
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h35) ? {29'b0, soft_reset, (tag_match_latched | hw_tag_match), (done_latched | hw_done)} :
        // reg54~63: Tag_received and scratchpad registers
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h36) ? slv_reg54 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h37) ? slv_reg55 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h38) ? slv_reg56 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h39) ? slv_reg57 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h3A) ? slv_reg58 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h3B) ? slv_reg59 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h3C) ? slv_reg60 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h3D) ? slv_reg61 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h3E) ? slv_reg62 :
        (axi_araddr[ADDR_LSB+OPT_MEM_ADDR_BITS:ADDR_LSB] == 6'h3F) ? ((slv_reg63 != 32'h0) ? slv_reg63 : {16'hAE52, hw_last_cycles}) :
        32'h0;

endmodule
