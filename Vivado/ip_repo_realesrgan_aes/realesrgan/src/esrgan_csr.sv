`timescale 1ns / 1ps

module esrgan_csr (
    input  logic        aclk,
    input  logic        aresetn,

    // Accelerator control and status
    input  logic        busy,
    input  logic        done_pulse,
    input  logic        err_pulse,
    input  logic [31:0] err_code,
    input  logic [31:0] layer_index,
    output logic        start_pulse,
    output logic        irq,

    // Job configuration registers
    output logic [31:0] model_base,
    output logic [31:0] model_bytes,
    output logic [31:0] workspace_base,
    output logic [31:0] workspace_bytes,
    output logic [31:0] input_base,
    output logic [31:0] output_base,
    output logic [31:0] width,
    output logic [31:0] height,
    output logic [31:0] input_stride,
    output logic [31:0] output_stride,

    // AXI4-Lite slave interface
    input  logic [7:0]  s_axi_awaddr,
    input  logic [2:0]  s_axi_awprot,
    input  logic        s_axi_awvalid,
    output logic        s_axi_awready,
    input  logic [31:0] s_axi_wdata,
    input  logic [3:0]  s_axi_wstrb,
    input  logic        s_axi_wvalid,
    output logic        s_axi_wready,
    output logic [1:0]  s_axi_bresp,
    output logic        s_axi_bvalid,
    input  logic        s_axi_bready,
    input  logic [7:0]  s_axi_araddr,
    input  logic [2:0]  s_axi_arprot,
    input  logic        s_axi_arvalid,
    output logic        s_axi_arready,
    output logic [31:0] s_axi_rdata,
    output logic [1:0]  s_axi_rresp,
    output logic        s_axi_rvalid,
    input  logic        s_axi_rready
);

    // =========================================================================
    // 1. Constants and Internal Signals
    // =========================================================================
    localparam logic [31:0] MAGIC_ID = 32'h31583252;

    logic        aw_hold;
    logic        w_hold;
    logic [7:0]  aw_addr_q;
    logic [31:0] w_data_q;
    logic [3:0]  w_strb_q;

    logic        done_sticky;
    logic        err_sticky;

    logic        wr_commit;
    logic [7:0]  addr_eff;
    logic [31:0] data_eff;
    logic [3:0]  strb_eff;
    logic        wr_irq_clr;
    logic        start_accept;

    function automatic logic [31:0] merge_wstrb(
        input logic [31:0] old_val,
        input logic [31:0] new_val,
        input logic [3:0]  strb
    );
        logic [31:0] res;
        begin
            res[7:0]   = strb[0] ? new_val[7:0]   : old_val[7:0];
            res[15:8]  = strb[1] ? new_val[15:8]  : old_val[15:8];
            res[23:16] = strb[2] ? new_val[23:16] : old_val[23:16];
            res[31:24] = strb[3] ? new_val[31:24] : old_val[31:24];
            merge_wstrb = res;
        end
    endfunction

    // =========================================================================
    // 2. Combinational Handshake & Commit Decode
    // =========================================================================
    assign s_axi_awready = !aw_hold && !s_axi_bvalid;
    assign s_axi_wready  = !w_hold  && !s_axi_bvalid;
    assign s_axi_arready = !s_axi_rvalid;

    assign wr_commit    = (aw_hold || (s_axi_awvalid && s_axi_awready))
                       && (w_hold  || (s_axi_wvalid  && s_axi_wready))
                       && !s_axi_bvalid;
    assign addr_eff     = aw_hold ? aw_addr_q : s_axi_awaddr;
    assign data_eff     = w_hold  ? w_data_q  : s_axi_wdata;
    assign strb_eff     = w_hold  ? w_strb_q  : s_axi_wstrb;
    assign wr_irq_clr   = wr_commit && (addr_eff == 8'h0C) && strb_eff[0] && data_eff[0];
    assign start_accept = wr_commit && (addr_eff == 8'h04) && strb_eff[0] && data_eff[0] && !busy && !start_pulse;

    // =========================================================================
    // 3. AXI4-Lite Write & Status Registers
    // =========================================================================
    always_ff @(posedge aclk) begin
        if (!aresetn) begin
            aw_hold         <= 1'b0;
            w_hold          <= 1'b0;
            aw_addr_q       <= 8'd0;
            w_data_q        <= 32'd0;
            w_strb_q        <= 4'd0;
            s_axi_bvalid    <= 1'b0;
            s_axi_bresp     <= 2'b00;
            s_axi_rvalid    <= 1'b0;
            s_axi_rdata     <= 32'd0;
            s_axi_rresp     <= 2'b00;
            start_pulse     <= 1'b0;
            done_sticky     <= 1'b0;
            err_sticky      <= 1'b0;
            irq             <= 1'b0;
            model_base      <= 32'd0;
            model_bytes     <= 32'd0;
            workspace_base  <= 32'd0;
            workspace_bytes <= 32'd0;
            input_base      <= 32'd0;
            output_base     <= 32'd0;
            width           <= 32'd0;
            height          <= 32'd0;
            input_stride    <= 32'd0;
            output_stride   <= 32'd0;
        end else begin
            start_pulse <= 1'b0;

            if (s_axi_awvalid && s_axi_awready && !wr_commit) begin
                aw_hold   <= 1'b1;
                aw_addr_q <= s_axi_awaddr;
            end
            if (s_axi_wvalid && s_axi_wready && !wr_commit) begin
                w_hold   <= 1'b1;
                w_data_q <= s_axi_wdata;
                w_strb_q <= s_axi_wstrb;
            end
            if (s_axi_bvalid && s_axi_bready) begin
                s_axi_bvalid <= 1'b0;
            end

            if (wr_commit) begin
                aw_hold      <= 1'b0;
                w_hold       <= 1'b0;
                s_axi_bvalid <= 1'b1;
                s_axi_bresp  <= 2'b00;

                if (addr_eff == 8'h04) begin
                    if (strb_eff[0] && data_eff[0]) begin
                        if (start_accept) start_pulse <= 1'b1;
                        else              s_axi_bresp <= 2'b10;
                    end
                end else if (addr_eff != 8'h0C) begin
                    if (!busy && !start_pulse) begin
                        case (addr_eff)
                            8'h18: model_base      <= merge_wstrb(model_base,      data_eff, strb_eff);
                            8'h1C: model_bytes     <= merge_wstrb(model_bytes,     data_eff, strb_eff);
                            8'h20: workspace_base  <= merge_wstrb(workspace_base,  data_eff, strb_eff);
                            8'h24: workspace_bytes <= merge_wstrb(workspace_bytes, data_eff, strb_eff);
                            8'h28: input_base      <= merge_wstrb(input_base,      data_eff, strb_eff);
                            8'h2C: output_base     <= merge_wstrb(output_base,     data_eff, strb_eff);
                            8'h30: width           <= merge_wstrb(width,           data_eff, strb_eff);
                            8'h34: height          <= merge_wstrb(height,          data_eff, strb_eff);
                            8'h38: input_stride    <= merge_wstrb(input_stride,    data_eff, strb_eff);
                            8'h3C: output_stride   <= merge_wstrb(output_stride,   data_eff, strb_eff);
                            default: s_axi_bresp <= 2'b10;
                        endcase
                    end else begin
                        s_axi_bresp <= 2'b10;
                    end
                end
            end

            if (start_accept) begin
                done_sticky <= 1'b0;
                err_sticky  <= 1'b0;
            end else begin
                if (done_pulse) done_sticky <= 1'b1;
                if (err_pulse)  err_sticky  <= 1'b1;
            end

            if (done_pulse || err_pulse) begin
                irq <= 1'b1;
            end else if (wr_irq_clr || start_accept) begin
                irq <= 1'b0;
            end

            if (s_axi_rvalid && s_axi_rready) begin
                s_axi_rvalid <= 1'b0;
            end
            if (s_axi_arvalid && s_axi_arready) begin
                s_axi_rvalid <= 1'b1;
                s_axi_rresp  <= 2'b00;
                case (s_axi_araddr)
                    8'h00: s_axi_rdata <= MAGIC_ID;
                    8'h04: s_axi_rdata <= 32'd0;
                    8'h08: s_axi_rdata <= {29'd0,
                                           err_sticky  && !start_pulse,
                                           done_sticky && !start_pulse,
                                           busy || start_pulse};
                    8'h0C: s_axi_rdata <= {31'd0, irq};
                    8'h10: s_axi_rdata <= err_code;
                    8'h14: s_axi_rdata <= layer_index;
                    8'h18: s_axi_rdata <= model_base;
                    8'h1C: s_axi_rdata <= model_bytes;
                    8'h20: s_axi_rdata <= workspace_base;
                    8'h24: s_axi_rdata <= workspace_bytes;
                    8'h28: s_axi_rdata <= input_base;
                    8'h2C: s_axi_rdata <= output_base;
                    8'h30: s_axi_rdata <= width;
                    8'h34: s_axi_rdata <= height;
                    8'h38: s_axi_rdata <= input_stride;
                    8'h3C: s_axi_rdata <= output_stride;
                    default: begin
                        s_axi_rdata <= 32'd0;
                        s_axi_rresp <= 2'b10;
                    end
                endcase
            end
        end
    end

endmodule
