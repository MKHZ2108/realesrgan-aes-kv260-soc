`timescale 1ns / 1ps

module esrgan_dma_mem #(
    parameter integer LOCAL_WORKSPACE_BYTES = 1310720,
    parameter integer READ_BURST_BEATS      = 64
) (
    input  logic        aclk,
    input  logic        aresetn,
    input  logic        cache_flush,
    input  logic [31:0] workspace_base,

    // Flat 64-bit aligned memory client interface
    input  logic        req_valid,
    output logic        req_ready,
    input  logic        req_write,
    input  logic        req_is_ws,
    input  logic        req_is_rgb,
    input  logic [31:0] req_addr,
    input  logic [31:0] req_read_limit,
    input  logic [63:0] req_wdata,
    input  logic [7:0]  req_wstrb,
    (* max_fanout = 16 *) output logic        rsp_valid,
    (* max_fanout = 16 *) output logic        rsp_error,
    (* max_fanout = 16 *) output logic        rsp_oob,
    (* max_fanout = 16 *) output logic [63:0] rsp_rdata,

    // AXI4 64-bit Master interface
    output logic [31:0] m_axi_awaddr,
    output logic [7:0]  m_axi_awlen,
    output logic [2:0]  m_axi_awsize,
    output logic [1:0]  m_axi_awburst,
    output logic [2:0]  m_axi_awprot,
    output logic [3:0]  m_axi_awcache,
    output logic        m_axi_awlock,
    output logic [3:0]  m_axi_awqos,
    output logic        m_axi_awvalid,
    input  logic        m_axi_awready,
    output logic [63:0] m_axi_wdata,
    output logic [7:0]  m_axi_wstrb,
    output logic        m_axi_wlast,
    output logic        m_axi_wvalid,
    input  logic        m_axi_wready,
    input  logic [1:0]  m_axi_bresp,
    input  logic        m_axi_bvalid,
    output logic        m_axi_bready,

    output logic [31:0] m_axi_araddr,
    output logic [7:0]  m_axi_arlen,
    output logic [2:0]  m_axi_arsize,
    output logic [1:0]  m_axi_arburst,
    output logic [2:0]  m_axi_arprot,
    output logic [3:0]  m_axi_arcache,
    output logic        m_axi_arlock,
    output logic [3:0]  m_axi_arqos,
    output logic        m_axi_arvalid,
    input  logic        m_axi_arready,
    input  logic [63:0] m_axi_rdata,
    input  logic [1:0]  m_axi_rresp,
    input  logic        m_axi_rlast,
    input  logic        m_axi_rvalid,
    output logic        m_axi_rready
);

    // =========================================================================
    // 1. State, Local URAM Sizing, and Pipelined Request Registers
    // =========================================================================
    localparam integer SCRATCH_WORDS   = (LOCAL_WORKSPACE_BYTES >= 8) ? (LOCAL_WORKSPACE_BYTES / 8) : 1;
    localparam integer SCRATCH_BITS    = (SCRATCH_WORDS > 1) ? $clog2(SCRATCH_WORDS) : 1;
    localparam integer CACHE_BITS      = (READ_BURST_BEATS > 1) ? $clog2(READ_BURST_BEATS) : 1;
    localparam logic [8:0] MAX_READ_U9 = READ_BURST_BEATS;

    generate
        if ((LOCAL_WORKSPACE_BYTES < 0) || ((LOCAL_WORKSPACE_BYTES % 8) != 0)) begin : gen_bad_local_ws
`ifdef SYNTHESIS
            $fatal(1, "esrgan_dma_mem: LOCAL_WORKSPACE_BYTES must be >= 0 and a multiple of 8");
`else
            initial $fatal(1, "esrgan_dma_mem: LOCAL_WORKSPACE_BYTES must be >= 0 and a multiple of 8");
`endif
        end
        if ((READ_BURST_BEATS < 1) || (READ_BURST_BEATS > 256)) begin : gen_bad_burst_beats
`ifdef SYNTHESIS
            $fatal(1, "esrgan_dma_mem: READ_BURST_BEATS must be in 1..256");
`else
            initial $fatal(1, "esrgan_dma_mem: READ_BURST_BEATS must be in 1..256");
`endif
        end
    endgenerate

    typedef enum logic [3:0] {
        S_IDLE,
        S_DEC,
        S_LOCAL_RD1,
        S_LOCAL_RD2,
        S_AR,
        S_R,
        S_R_DRAIN,
        S_W_BEAT,
        S_W_ACK
    } state_t;

    state_t state;

    // Input request staging registers (cut cross-chip mux/adder -> URAM/AXI paths)
    logic        q_write, q_is_ws, q_is_rgb, q_in_ws_lo;
    logic [31:0] q_addr, q_ws_off, q_limit;
    logic [28:0] q_cache_off;
    logic [63:0] q_wdata;
    logic [7:0]  q_wstrb;

    logic        local_hit;
    logic [63:0] local_q;

    // 64x64b read prefetch cache (model & RGB) + 1x64b DDR workspace cache
    logic        cache_valid;
    logic        cache_is_rgb;
    logic [28:0] cache_base_word;
    logic [8:0]  cache_len;
    logic [63:0] cache_words [0:READ_BURST_BEATS-1];

    logic        ws_cache_valid;
    logic [28:0] ws_cache_tag;
    logic [63:0] ws_cache_word;

    logic        prefetch_hit;
    logic        ws_spill_hit;

    logic [28:0] limit_rem_words;
    logic [9:0]  page_beats;
    logic [8:0]  max_req_beats;
    logic [8:0]  clamped_beats;
    logic [8:0]  burst_beats;
    logic        model_oob;

    logic        rd_is_ws;
    logic        rd_err, r_err;
    logic [8:0]  rd_beat_idx;
    logic [63:0] rd_first_word;

    // =========================================================================
    // 2. Registered-Input Decode & AXI Constant Tie-Offs
    // =========================================================================
    assign local_hit       = (LOCAL_WORKSPACE_BYTES >= 8)
                          && q_is_ws
                          && q_in_ws_lo
                          && (q_ws_off < LOCAL_WORKSPACE_BYTES);

    assign model_oob       = !q_write && !q_is_ws && !q_is_rgb && (limit_rem_words == 29'd0);

    assign prefetch_hit    = !q_is_ws && cache_valid
                          && (cache_is_rgb == q_is_rgb)
                          && (q_addr[31:3] >= cache_base_word)
                          && (q_cache_off < {20'd0, cache_len});
    assign ws_spill_hit    = q_is_ws && !local_hit && ws_cache_valid
                          && (ws_cache_tag == q_addr[31:3]);

    assign limit_rem_words = (q_limit > q_addr) ? ((q_limit - q_addr) >> 3) : 29'd0;
    assign page_beats      = 10'd512 - {1'b0, q_addr[11:3]};
    assign max_req_beats   = q_is_ws ? 9'd1 : MAX_READ_U9;
    assign clamped_beats   = (limit_rem_words == 29'd0) ? 9'd1 :
                             ((limit_rem_words < {20'd0, max_req_beats}) ? limit_rem_words[8:0] : max_req_beats);
    assign burst_beats     = (page_beats < {1'b0, clamped_beats}) ? page_beats[8:0] : clamped_beats;
    assign r_err           = rd_err || (m_axi_rresp != 2'b00);

    assign req_ready     = (state == S_IDLE);
    assign m_axi_arvalid = (state == S_AR);
    assign m_axi_rready  = (state == S_R) || (state == S_R_DRAIN);
    assign m_axi_bready  = (state == S_W_ACK);

    assign m_axi_awlen   = 8'd0;
    assign m_axi_awsize  = 3'd3;
    assign m_axi_awburst = 2'b01;
    assign m_axi_awprot  = 3'd0;
    assign m_axi_awcache = 4'b0011;
    assign m_axi_awlock  = 1'b0;
    assign m_axi_awqos   = 4'd0;
    assign m_axi_wlast   = 1'b1;

    assign m_axi_arsize  = 3'd3;
    assign m_axi_arburst = 2'b01;
    assign m_axi_arprot  = 3'd0;
    assign m_axi_arcache = 4'b0011;
    assign m_axi_arlock  = 1'b0;
    assign m_axi_arqos   = 4'd0;

    // =========================================================================
    // 3. On-Chip Local Workspace URAM (2-Cycle Read with Hardware OREG)
    // =========================================================================
    generate
        if (LOCAL_WORKSPACE_BYTES >= 8) begin : gen_uram
            (* ram_style = "ultra", cascade_height = 4 *) logic [63:0] ws_uram [0:SCRATCH_WORDS-1];
            logic [SCRATCH_BITS-1:0] ws_word_idx;
            logic [63:0]             local_raw;

            assign ws_word_idx = q_ws_off[SCRATCH_BITS+2 : 3];

            always_ff @(posedge aclk) begin
                if ((state == S_DEC) && local_hit) begin
                    if (q_write) begin
                        for (int b = 0; b < 8; b++) begin
                            if (q_wstrb[b]) begin
                                ws_uram[ws_word_idx][b*8 +: 8] <= q_wdata[b*8 +: 8];
                            end
                        end
                    end else begin
                        local_raw <= ws_uram[ws_word_idx];
                    end
                end
                if (state == S_LOCAL_RD1) begin
                    local_q <= local_raw;
                end
            end
        end else begin : gen_no_uram
            assign local_q = 64'd0;
        end
    endgenerate

    // =========================================================================
    // 4. AXI4 Transaction & Prefetch Control FSM
    // =========================================================================
    always_ff @(posedge aclk) begin
        if (!aresetn) begin
            state           <= S_IDLE;
            rsp_valid       <= 1'b0;
            rsp_error       <= 1'b0;
            rsp_oob         <= 1'b0;
            rsp_rdata       <= 64'd0;
            q_write         <= 1'b0;
            q_is_ws         <= 1'b0;
            q_is_rgb        <= 1'b0;
            q_in_ws_lo      <= 1'b0;
            q_addr          <= 32'd0;
            q_ws_off        <= 32'd0;
            q_limit         <= 32'd0;
            q_cache_off     <= 29'd0;
            q_wdata         <= 64'd0;
            q_wstrb         <= 8'd0;
            cache_valid     <= 1'b0;
            cache_is_rgb    <= 1'b0;
            cache_base_word <= 29'd0;
            cache_len       <= 9'd0;
            ws_cache_valid  <= 1'b0;
            ws_cache_tag    <= 29'd0;
            ws_cache_word   <= 64'd0;
            m_axi_awvalid   <= 1'b0;
            m_axi_wvalid    <= 1'b0;
            m_axi_awaddr    <= 32'd0;
            m_axi_wdata     <= 64'd0;
            m_axi_wstrb     <= 8'd0;
            m_axi_araddr    <= 32'd0;
            m_axi_arlen     <= 8'd0;
            rd_is_ws        <= 1'b0;
            rd_err          <= 1'b0;
            rd_beat_idx     <= 9'd0;
            rd_first_word   <= 64'd0;
        end else begin
            rsp_valid <= 1'b0;
            rsp_oob   <= 1'b0;

            if (cache_flush) begin
                cache_valid    <= 1'b0;
                ws_cache_valid <= 1'b0;
            end

            case (state)
                S_IDLE: if (req_valid) begin
                    q_write     <= req_write;
                    q_is_ws     <= req_is_ws;
                    q_is_rgb    <= req_is_rgb;
                    q_addr      <= {req_addr[31:3], 3'b000};
                    q_ws_off    <= req_addr - workspace_base;
                    q_in_ws_lo  <= (req_addr >= workspace_base);
                    q_cache_off <= req_addr[31:3] - cache_base_word;
                    q_limit     <= req_read_limit;
                    q_wdata     <= req_wdata;
                    q_wstrb     <= req_wstrb;
                    state       <= S_DEC;
                end

                S_DEC: begin
                    if (local_hit) begin
                        if (q_write) begin
                            rsp_valid <= 1'b1;
                            rsp_error <= 1'b0;
                            state     <= S_IDLE;
                        end else begin
                            state <= S_LOCAL_RD1;
                        end
                    end else if (q_write) begin
                        if (ws_spill_hit) begin
                            ws_cache_valid <= 1'b0;
                        end
                        m_axi_awaddr  <= q_addr;
                        m_axi_wdata   <= q_wdata;
                        m_axi_wstrb   <= q_wstrb;
                        m_axi_awvalid <= 1'b1;
                        m_axi_wvalid  <= 1'b1;
                        state         <= S_W_BEAT;
                    end else if (model_oob) begin
                        rsp_valid <= 1'b1;
                        rsp_error <= 1'b1;
                        rsp_oob   <= 1'b1;
                        state     <= S_IDLE;
                    end else if (prefetch_hit || ws_spill_hit) begin
                        rsp_valid <= 1'b1;
                        rsp_error <= 1'b0;
                        rsp_rdata <= q_is_ws ? ws_cache_word
                                             : cache_words[q_cache_off[CACHE_BITS-1:0]];
                        state     <= S_IDLE;
                    end else begin
                        rd_is_ws    <= q_is_ws;
                        rd_err      <= 1'b0;
                        rd_beat_idx <= 9'd0;
                        if (q_is_ws) begin
                            ws_cache_valid <= 1'b0;
                            ws_cache_tag   <= q_addr[31:3];
                        end else begin
                            cache_valid     <= 1'b0;
                            cache_is_rgb    <= q_is_rgb;
                            cache_base_word <= q_addr[31:3];
                            cache_len       <= burst_beats;
                        end
                        m_axi_araddr <= q_addr;
                        m_axi_arlen  <= burst_beats[7:0] - 8'd1;
                        state        <= S_AR;
                    end
                end

                S_LOCAL_RD1: begin
                    state <= S_LOCAL_RD2;
                end

                S_LOCAL_RD2: begin
                    rsp_valid <= 1'b1;
                    rsp_error <= 1'b0;
                    rsp_rdata <= local_q;
                    state     <= S_IDLE;
                end

                S_AR: begin
                    if (m_axi_arready) begin
                        state <= S_R;
                    end
                end

                S_R: begin
                    if (m_axi_rvalid) begin
                        if (m_axi_rlast != (rd_beat_idx == {1'b0, m_axi_arlen})) begin
                            if (m_axi_rlast) begin
                                rsp_valid <= 1'b1;
                                rsp_error <= 1'b1;
                                state     <= S_IDLE;
                            end else begin
                                state <= S_R_DRAIN;
                            end
                        end else begin
                            if (rd_is_ws) begin
                                ws_cache_word <= m_axi_rdata;
                            end else begin
                                cache_words[rd_beat_idx[CACHE_BITS-1:0]] <= m_axi_rdata;
                            end
                            if (rd_beat_idx == 9'd0) begin
                                rd_first_word <= m_axi_rdata;
                            end
                            rd_err <= r_err;

                            if (m_axi_rlast) begin
                                if (rd_is_ws) begin
                                    ws_cache_valid <= !r_err;
                                end else begin
                                    cache_valid    <= !r_err;
                                end
                                rsp_valid <= 1'b1;
                                rsp_error <= r_err;
                                rsp_rdata <= (rd_beat_idx == 9'd0) ? m_axi_rdata : rd_first_word;
                                state     <= S_IDLE;
                            end else begin
                                rd_beat_idx <= rd_beat_idx + 9'd1;
                            end
                        end
                    end
                end

                S_R_DRAIN: if (m_axi_rvalid && m_axi_rlast) begin
                    rsp_valid <= 1'b1;
                    rsp_error <= 1'b1;
                    state     <= S_IDLE;
                end

                S_W_BEAT: begin
                    if (m_axi_awready) m_axi_awvalid <= 1'b0;
                    if (m_axi_wready)  m_axi_wvalid  <= 1'b0;
                    if ((!m_axi_awvalid || m_axi_awready) && (!m_axi_wvalid || m_axi_wready)) begin
                        state <= S_W_ACK;
                    end
                end

                S_W_ACK: begin
                    if (m_axi_bvalid) begin
                        rsp_valid <= 1'b1;
                        rsp_error <= (m_axi_bresp != 2'b00);
                        state     <= S_IDLE;
                    end
                end

                default: state <= S_IDLE;
            endcase
        end
    end

endmodule
