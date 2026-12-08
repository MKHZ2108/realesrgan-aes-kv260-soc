`timescale 1ns/1ps

module tb_esrgan_hw #(
    parameter integer LOCAL_WORKSPACE_BYTES = 1310720,
    parameter integer READ_BURST_BEATS      = 16,
    parameter integer MODEL_BASE            = 32'h0000_0FA0,
    parameter integer WORKSPACE_BASE        = 32'h0020_0000
);
    localparam integer MEMORY_BYTES = 32'h0060_0000;
    localparam logic [7:0] GUARD = 8'hA5;

    logic aclk = 1'b0;
    logic aresetn = 1'b0;
    logic irq;
    always #5 aclk = ~aclk;

    // AXI4-Lite Slave
    logic [7:0]  s_axi_awaddr, s_axi_araddr;
    logic [2:0]  s_axi_awprot = 3'd0, s_axi_arprot = 3'd0;
    logic        s_axi_awvalid = 1'b0, s_axi_awready;
    logic [31:0] s_axi_wdata;
    logic [3:0]  s_axi_wstrb;
    logic        s_axi_wvalid = 1'b0, s_axi_wready;
    logic [1:0]  s_axi_bresp, s_axi_rresp;
    logic        s_axi_bvalid, s_axi_bready = 1'b0;
    logic        s_axi_arvalid = 1'b0, s_axi_arready;
    logic [31:0] s_axi_rdata;
    logic        s_axi_rvalid, s_axi_rready = 1'b0;

    // AXI4 64-bit Master
    logic [31:0] m_axi_awaddr, m_axi_araddr;
    logic [7:0]  m_axi_awlen, m_axi_arlen;
    logic [2:0]  m_axi_awsize, m_axi_arsize, m_axi_awprot, m_axi_arprot;
    logic [1:0]  m_axi_awburst, m_axi_arburst;
    logic [3:0]  m_axi_awcache, m_axi_arcache, m_axi_awqos, m_axi_arqos;
    logic        m_axi_awlock, m_axi_arlock, m_axi_awvalid, m_axi_awready;
    logic [63:0] m_axi_wdata, m_axi_rdata;
    logic [7:0]  m_axi_wstrb;
    logic        m_axi_wlast, m_axi_wvalid, m_axi_wready;
    logic [1:0]  m_axi_bresp, m_axi_rresp;
    logic        m_axi_bvalid, m_axi_bready, m_axi_arvalid, m_axi_arready;
    logic        m_axi_rlast, m_axi_rvalid, m_axi_rready;

    axi_R_ESRGAN_ACCELERATOR #(
        .LOCAL_WORKSPACE_BYTES (LOCAL_WORKSPACE_BYTES),
        .PIXELS_PER_CYCLE      (4),
        .READ_BURST_BEATS      (READ_BURST_BEATS)
    ) dut (
        .*
    );

    logic [7:0] memory   [0:MEMORY_BYTES-1];
    logic [7:0] expected [0:4095];

    logic [15:0] prbs = 16'hCA43;
    logic        aw_pending, w_pending;
    logic [31:0] write_address, read_address;
    logic [2:0]  write_size, read_size;
    logic [63:0] write_data;
    logic [7:0]  write_strobe;
    integer      read_delay, write_delay, read_remaining;

    integer model_bytes, workspace_bytes, input_bytes, output_bytes;
    integer width, height, input_stride, output_stride;
    integer input_base, output_base, last_output_address;

    integer cycles = 0, reads = 0, read_beats = 0, writes = 0;
    integer read_bytes = 0, write_bytes = 0, strobed_bytes = 0, multibeat_reads = 0, packed_stores = 0;
    logic   terminal_write_waiting, output_write_waiting;
    logic   inject_read_error  = 1'b0;
    logic   inject_output_error = 1'b0;
    logic        check_model_ar_limit = 1'b0;
    logic [31:0] model_ar_base  = 32'd0;
    logic [31:0] model_ar_limit = 32'hFFFF_FFFF;
    logic        check_first_hdr_ar = 1'b0;
    integer      first_hdr_ar_idx   = 0;
    logic [31:0] expected_hdr_base  = 32'd0;
    integer      expected_hdr_beats = 4;

    assign m_axi_arready = aresetn && (read_remaining == 0) && prbs[0];
    assign m_axi_awready = aresetn && !aw_pending && (write_delay == 0) && !m_axi_bvalid && prbs[1];
    assign m_axi_wready  = aresetn && !w_pending  && (write_delay == 0) && !m_axi_bvalid && prbs[3];

    always @(posedge aclk) begin : memory_model
        bit final_beat, output_beat;
        if (!aresetn) begin
            prbs                   <= 16'hCA43;
            aw_pending             <= 1'b0;
            w_pending              <= 1'b0;
            read_delay             <= 0;
            read_remaining         <= 0;
            write_delay            <= 0;
            m_axi_rvalid           <= 1'b0;
            m_axi_bvalid           <= 1'b0;
            m_axi_rresp            <= 2'b00;
            m_axi_bresp            <= 2'b00;
            m_axi_rlast            <= 1'b0;
            terminal_write_waiting <= 1'b0;
            output_write_waiting   <= 1'b0;
        end else begin
            cycles <= cycles + 1;
            prbs   <= {prbs[14:0], prbs[15] ^ prbs[13] ^ prbs[12] ^ prbs[10]};

            if (m_axi_arvalid && m_axi_arready) begin
                if (int'(m_axi_arlen) + 1 > READ_BURST_BEATS || m_axi_arsize != 3'd3 || m_axi_arburst != 2'b01 ||
                    (m_axi_araddr[2:0] != 3'd0) ||
                    int'(m_axi_araddr[11:0]) + ((int'(m_axi_arlen) + 1) << 3) > 4096 ||
                    m_axi_araddr + ((int'(m_axi_arlen) + 1) << 3) > MEMORY_BYTES) begin
                    $fatal(1, "Invalid read burst at %h len=%0d size=%0d", m_axi_araddr, m_axi_arlen, m_axi_arsize);
                end
                if (check_first_hdr_ar && (reads == first_hdr_ar_idx)) begin
                    if (m_axi_araddr !== expected_hdr_base || (int'(m_axi_arlen) + 1) != expected_hdr_beats) begin
                        $fatal(1, "First header AXI AR mismatch: addr=%h (exp %h) beats=%0d (exp %0d)",
                               m_axi_araddr, expected_hdr_base, int'(m_axi_arlen) + 1, expected_hdr_beats);
                    end
                end
                if (check_model_ar_limit && (m_axi_araddr >= model_ar_base) && (m_axi_araddr < WORKSPACE_BASE) &&
                    (m_axi_araddr + ((int'(m_axi_arlen) + 1) << 3) > model_ar_limit)) begin
                    $fatal(1, "Model AXI AR exceeded header limit: addr=%h len=%0d limit=%h",
                           m_axi_araddr, m_axi_arlen, model_ar_limit);
                end
                read_address   <= m_axi_araddr;
                read_size      <= m_axi_arsize;
                read_delay     <= 1 + int'(prbs[5:4]);
                read_remaining <= int'(m_axi_arlen) + 1;
                reads          <= reads + 1;
                if (m_axi_arlen != 8'd0) multibeat_reads <= multibeat_reads + 1;
            end

            if (read_delay != 0) begin
                read_delay <= read_delay - 1;
                if (read_delay == 1) begin
                    for (integer lane = 0; lane < 8; lane = lane + 1) begin
                        m_axi_rdata[lane*8 +: 8] <= memory[read_address + lane];
                    end
                    m_axi_rlast  <= (read_remaining == 1);
                    m_axi_rresp  <= inject_read_error ? 2'b10 : 2'b00;
                    m_axi_rvalid <= 1'b1;
                end
            end

            if (m_axi_rvalid && m_axi_rready) begin
                m_axi_rvalid   <= 1'b0;
                read_remaining <= read_remaining - 1;
                read_beats     <= read_beats + 1;
                read_bytes     <= read_bytes + 8;
                if (read_remaining > 1) begin
                    read_address <= read_address + 32'd8;
                    read_delay   <= 1 + int'(prbs[6]);
                end
            end

            if (m_axi_awvalid && m_axi_awready) begin
                if (m_axi_awlen != 8'd0 || m_axi_awsize != 3'd3 || m_axi_awburst != 2'b01 ||
                    (m_axi_awaddr[2:0] != 3'd0) || m_axi_awaddr + 8 > MEMORY_BYTES) begin
                    $fatal(1, "Invalid write burst at %h len=%0d size=%0d", m_axi_awaddr, m_axi_awlen, m_axi_awsize);
                end
                write_address <= m_axi_awaddr;
                write_size    <= m_axi_awsize;
                aw_pending    <= 1'b1;
            end

            if (m_axi_wvalid && m_axi_wready) begin
                if (!m_axi_wlast || m_axi_wstrb == 8'd0) begin
                    $fatal(1, "Invalid write data beat wlast=%b wstrb=%h", m_axi_wlast, m_axi_wstrb);
                end
                write_data   <= m_axi_wdata;
                write_strobe <= m_axi_wstrb;
                w_pending    <= 1'b1;
            end

            if (aw_pending && w_pending) begin
                final_beat  = 1'b0;
                output_beat = 1'b0;
                for (integer lane = 0; lane < 8; lane = lane + 1) begin
                    if (write_strobe[lane]) begin
                        integer byte_addr;
                        byte_addr = int'(write_address) + lane;
                        if (byte_addr == last_output_address) final_beat = 1'b1;
                        if (byte_addr >= output_base)         output_beat = 1'b1;
                        if (!((byte_addr >= WORKSPACE_BASE && byte_addr < WORKSPACE_BASE + workspace_bytes) ||
                              (byte_addr >= output_base    && byte_addr < output_base + output_bytes))) begin
                            $fatal(1, "Write escaped DDR buffer at %h", byte_addr);
                        end
                        if (byte_addr >= WORKSPACE_BASE &&
                            byte_addr < WORKSPACE_BASE + workspace_bytes &&
                            byte_addr < WORKSPACE_BASE + LOCAL_WORKSPACE_BYTES) begin
                            $fatal(1, "Local workspace byte escaped to DDR at %h", byte_addr);
                        end
                        memory[byte_addr] <= write_data[lane*8 +: 8];
                    end
                end
                writes        <= writes + 1;
                write_bytes   <= write_bytes + 8;
                strobed_bytes <= strobed_bytes + $countones(write_strobe);
                if ($countones(write_strobe) > 1) packed_stores <= packed_stores + 1;
                aw_pending             <= 1'b0;
                w_pending              <= 1'b0;
                terminal_write_waiting <= final_beat;
                output_write_waiting   <= output_beat;
                write_delay            <= final_beat ? 17 : (1 + int'(prbs[7:6]));
            end

            if (write_delay != 0) begin
                write_delay <= write_delay - 1;
                if (write_delay == 1) begin
                    m_axi_bvalid <= 1'b1;
                    m_axi_bresp  <= (inject_output_error && output_write_waiting) ? 2'b10 : 2'b00;
                end
            end

            if (m_axi_bvalid && m_axi_bready) begin
                m_axi_bvalid           <= 1'b0;
                terminal_write_waiting <= 1'b0;
                output_write_waiting   <= 1'b0;
            end

            if (irq && terminal_write_waiting) begin
                $fatal(1, "IRQ preceded the final write response");
            end
        end
    end

    task automatic send_aw(input logic [7:0] addr);
        @(negedge aclk);
        s_axi_awaddr  = addr;
        s_axi_awvalid = 1'b1;
        do @(posedge aclk); while (!s_axi_awready);
        @(negedge aclk);
        s_axi_awvalid = 1'b0;
    endtask

    task automatic send_w(input logic [31:0] data, input logic [3:0] strobe);
        @(negedge aclk);
        s_axi_wdata  = data;
        s_axi_wstrb  = strobe;
        s_axi_wvalid = 1'b1;
        do @(posedge aclk); while (!s_axi_wready);
        @(negedge aclk);
        s_axi_wvalid = 1'b0;
    endtask

    // mode: 0 = aw_first, 1 = w_first, 2 = simultaneous
    task automatic csr_write(input logic [7:0] addr, input logic [31:0] data,
                             input integer mode = 0, input logic [3:0] strobe = 4'hF,
                             input logic [1:0] response = 2'b00);
        if (mode == 2) begin
            @(negedge aclk);
            s_axi_awaddr  = addr;
            s_axi_awvalid = 1'b1;
            s_axi_wdata   = data;
            s_axi_wstrb   = strobe;
            s_axi_wvalid  = 1'b1;
            @(posedge aclk);
            @(negedge aclk);
            s_axi_awvalid = 1'b0;
            s_axi_wvalid  = 1'b0;
        end else if (mode == 1) begin
            send_w(data, strobe);
            repeat (1) @(negedge aclk);
            send_aw(addr);
        end else begin
            send_aw(addr);
            repeat (1) @(negedge aclk);
            send_w(data, strobe);
        end
        @(negedge aclk);
        s_axi_bready = 1'b1;
        do @(posedge aclk); while (!s_axi_bvalid);
        if (s_axi_bresp !== response)
            $fatal(1, "CSR write %h response %h expected %h", addr, s_axi_bresp, response);
        @(negedge aclk);
        s_axi_bready = 1'b0;
    endtask

    task automatic csr_read(input logic [7:0] addr, output logic [31:0] data);
        @(negedge aclk);
        s_axi_araddr  = addr;
        s_axi_arvalid = 1'b1;
        do @(posedge aclk); while (!s_axi_arready);
        @(negedge aclk);
        s_axi_arvalid = 1'b0;
        repeat (2) @(negedge aclk);
        s_axi_rready = 1'b1;
        do @(posedge aclk); while (!s_axi_rvalid);
        if (s_axi_rresp !== 2'b00)
            $fatal(1, "CSR read %h response %h", addr, s_axi_rresp);
        data = s_axi_rdata;
        @(negedge aclk);
        s_axi_rready = 1'b0;
    endtask

    task automatic expect_register(input logic [7:0] addr, input logic [31:0] expected_value);
        logic [31:0] actual;
        csr_read(addr, actual);
        if (actual !== expected_value)
            $fatal(1, "CSR %h = %h expected %h", addr, actual, expected_value);
    endtask

    task automatic configure;
        csr_write(8'h18, MODEL_BASE, 2);
        csr_write(8'h1C, model_bytes, 1);
        csr_write(8'h20, WORKSPACE_BASE, 0);
        csr_write(8'h24, workspace_bytes, 2);
        csr_write(8'h28, input_base, 1);
        csr_write(8'h2C, output_base, 0);
        csr_write(8'h30, width, 2, 4'b0001);
        csr_write(8'h34, height, 1);
        csr_write(8'h38, input_stride, 0);
        csr_write(8'h3C, output_stride, 2);
    endtask

    task automatic complete_job(input logic [31:0] status);
        wait (irq === 1'b1);
        expect_register(8'h08, status);
        expect_register(8'h0C, 32'd1);
        repeat (4) @(negedge aclk);
        if (!irq) $fatal(1, "IRQ was not held");
    endtask

    task automatic reset_dut;
        @(negedge aclk);
        aresetn = 1'b0;
        repeat (5) @(negedge aclk);
        aresetn = 1'b1;
    endtask

    task automatic expect_bad_config(input logic [7:0] address, input logic [31:0] value);
        integer reads_before, writes_before;
        configure();
        csr_write(address, value, 2);
        reads_before  = reads;
        writes_before = writes;
        csr_write(8'h04, 32'd1, 2);
        complete_job(32'd4);
        expect_register(8'h10, 32'd1);
        if (reads != reads_before || writes != writes_before)
            $fatal(1, "Invalid job accessed DDR for CSR %h value %h", address, value);
        csr_write(8'h0C, 32'd1, 0);
        expect_register(8'h0C, 32'd0);
    endtask

    string fixture;
    integer job, fields;
    integer cycle_start, read_start, write_start, read_bytes_start, write_bytes_start;
    integer read_beats_start, strobed_start, multibeat_start, packed_stores_start;
    logic [7:0]  saved_b0, saved_b1, saved_b2, saved_b3;
    logic [31:0] page_model_base;
    integer      page_room_beats;

    initial begin
        if (!$value$plusargs("fixture=%s", fixture))
            fixture = "ip/realesrgan_x2plus/out/fixture_hw";
        job = $fopen({fixture, "/job.txt"}, "r");
        if (!job) $fatal(1, "Fixture job.txt missing at %s", fixture);
        fields = $fscanf(job, "%d %d %d %d %d %d %d %d",
                         model_bytes, workspace_bytes, input_bytes, output_bytes,
                         width, height, input_stride, output_stride);
        $fclose(job);
        if (fields != 8 || output_bytes > 4096)
            $fatal(1, "Invalid fixture parameters");

        // Place input/output in unaligned addresses past workspace (no overlap!)
        input_base          = WORKSPACE_BASE + workspace_bytes + 32'h0000_1003;
        output_base         = input_base + input_bytes + 32'h0000_1002;
        last_output_address = output_base + (height * 2 - 1) * output_stride + width * 6 - 1;
        if (output_base + output_bytes + 64 > MEMORY_BYTES)
            $fatal(1, "MEMORY_BYTES too small for fixture");

        for (integer i = 0; i < MEMORY_BYTES; i = i + 1) memory[i] = GUARD;
        $readmemh({fixture, "/model.mem"},  memory, MODEL_BASE, MODEL_BASE + model_bytes - 1);
        $readmemh({fixture, "/input.mem"},  memory, input_base, input_base + input_bytes - 1);
        $readmemh({fixture, "/output.mem"}, expected, 0, output_bytes - 1);

        reset_dut();
        expect_register(8'h00, 32'h31583252);
        expect_register(8'h08, 32'd0);

        if (!$test$plusargs("positive-only")) begin
            // 1. Bad configs: width=1, stride too small, DDR_LOW > 2GB, unaligned, overlapping buffers
            expect_bad_config(8'h30, 32'd1);
            expect_bad_config(8'h38, width * 3 - 1);
            expect_bad_config(8'h28, 32'h8000_0000);
            expect_bad_config(8'h18, MODEL_BASE + 4);
            expect_bad_config(8'h20, WORKSPACE_BASE + 4);
            expect_bad_config(8'h2C, WORKSPACE_BASE + 16); // overlaps workspace!

            // 2. Bad header magic
            memory[MODEL_BASE] = 8'h00;
            configure();
            csr_write(8'h04, 32'd1, 0);
            complete_job(32'd4);
            expect_register(8'h10, 32'd2);
            csr_write(8'h0C, 32'd1, 2);
            memory[MODEL_BASE] = 8'h52;

            // 2b. First header burst (32B exact at 4KiB-aligned base) + truncated total_model_bytes (F1)
            page_model_base = (MODEL_BASE + model_bytes + 32'h0000_0FFF) & 32'hFFFF_F000;
            if (page_model_base + 32'd4096 <= WORKSPACE_BASE) begin
                for (integer i = 0; i < 544; i = i + 1) memory[page_model_base + i] = memory[MODEL_BASE + i];
                memory[page_model_base + 8]  = 8'h20; // 544 = 0x220
                memory[page_model_base + 9]  = 8'h02;
                memory[page_model_base + 10] = 8'h00;
                memory[page_model_base + 11] = 8'h00;
                configure();
                csr_write(8'h18, page_model_base, 2);
                csr_write(8'h1C, 32'd4096, 1);
                first_hdr_ar_idx     = reads;
                expected_hdr_base    = page_model_base;
                expected_hdr_beats   = (READ_BURST_BEATS < 4) ? READ_BURST_BEATS : 4;
                check_first_hdr_ar   = 1'b1;
                model_ar_base        = page_model_base;
                model_ar_limit       = page_model_base + 32'd544;
                check_model_ar_limit = 1'b1;
                csr_write(8'h04, 32'd1, 0);
                complete_job(32'd4);
                expect_register(8'h10, 32'd3);
                if (reads <= first_hdr_ar_idx)
                    $fatal(1, "Expected first header AXI AR was not observed");
                check_first_hdr_ar   = 1'b0;
                check_model_ar_limit = 1'b0;
                csr_write(8'h0C, 32'd1, 2);
                for (integer i = 0; i < 544; i = i + 1) memory[page_model_base + i] = GUARD;
            end else begin
                saved_b0 = memory[MODEL_BASE + 8];
                saved_b1 = memory[MODEL_BASE + 9];
                saved_b2 = memory[MODEL_BASE + 10];
                saved_b3 = memory[MODEL_BASE + 11];
                memory[MODEL_BASE + 8]  = 8'h20;
                memory[MODEL_BASE + 9]  = 8'h02;
                memory[MODEL_BASE + 10] = 8'h00;
                memory[MODEL_BASE + 11] = 8'h00;
                page_room_beats      = (4096 - int'(MODEL_BASE[11:0])) >> 3;
                first_hdr_ar_idx     = reads;
                expected_hdr_base    = MODEL_BASE;
                expected_hdr_beats   = (READ_BURST_BEATS < 4) ? READ_BURST_BEATS : 4;
                if (page_room_beats < expected_hdr_beats) expected_hdr_beats = page_room_beats;
                check_first_hdr_ar   = 1'b1;
                model_ar_base        = MODEL_BASE;
                model_ar_limit       = MODEL_BASE + 32'd544;
                check_model_ar_limit = 1'b1;
                configure();
                csr_write(8'h04, 32'd1, 0);
                complete_job(32'd4);
                expect_register(8'h10, 32'd3);
                if (reads <= first_hdr_ar_idx)
                    $fatal(1, "Expected first header AXI AR was not observed");
                check_first_hdr_ar   = 1'b0;
                check_model_ar_limit = 1'b0;
                csr_write(8'h0C, 32'd1, 2);
                memory[MODEL_BASE + 8]  = saved_b0;
                memory[MODEL_BASE + 9]  = saved_b1;
                memory[MODEL_BASE + 10] = saved_b2;
                memory[MODEL_BASE + 11] = saved_b3;
            end

            // 2c. Out-of-range conv_shift (> 31) in conv_first header (F4 shift check)
            saved_b0 = memory[MODEL_BASE + 32'h220];
            memory[MODEL_BASE + 32'h220] = 8'd32;
            configure();
            csr_write(8'h04, 32'd1, 0);
            complete_job(32'd4);
            expect_register(8'h10, 32'd3);
            csr_write(8'h0C, 32'd1, 2);
            memory[MODEL_BASE + 32'h220] = saved_b0;

            // 2c2. Single-source conv_first (Cin=12) with concat_shift!=0 must fail with ERROR_CODE=3
            saved_b0 = memory[MODEL_BASE + 32'h222];
            memory[MODEL_BASE + 32'h222] = 8'd1;
            configure();
            csr_write(8'h04, 32'd1, 0);
            complete_job(32'd4);
            expect_register(8'h10, 32'd3);
            expect_register(8'h14, 32'd0);
            csr_write(8'h0C, 32'd1, 2);
            memory[MODEL_BASE + 32'h222] = saved_b0;

            // 2d. Multi-source RDB conv1 (Cin=96) with concat_shift=0 must fail with ERROR_CODE=3
            if (model_bytes > 32'h7162) begin
                saved_b0 = memory[MODEL_BASE + 32'h7162];
                memory[MODEL_BASE + 32'h7162] = 8'd0;
                configure();
                csr_write(8'h04, 32'd1, 0);
                complete_job(32'd4);
                expect_register(8'h10, 32'd3);
                expect_register(8'h14, 32'd2);
                csr_write(8'h0C, 32'd1, 2);
                memory[MODEL_BASE + 32'h7162] = saved_b0;
            end

            // 2e. Out-of-range add_shift (> 31) in RDB0 residual add (F4 shift check)
            if (model_bytes > 32'h3D6E8) begin
                saved_b0 = memory[MODEL_BASE + 32'h3D6E8];
                memory[MODEL_BASE + 32'h3D6E8] = 8'd32;
                configure();
                csr_write(8'h04, 32'd1, 0);
                complete_job(32'd4);
                expect_register(8'h10, 32'd3);
                expect_register(8'h14, 32'd6);
                csr_write(8'h0C, 32'd1, 2);
                memory[MODEL_BASE + 32'h3D6E8] = saved_b0;
            end

            // 3. AXI read fault
            configure();
            inject_read_error = 1'b1;
            csr_write(8'h04, 32'd1, 1);
            complete_job(32'd4);
            expect_register(8'h10, 32'd4);
            csr_write(8'h0C, 32'd1, 0);
            inject_read_error = 1'b0;

            // 4. AXI write fault
            inject_output_error = 1'b1;
            csr_write(8'h04, 32'd1, 2);
            complete_job(32'd4);
            expect_register(8'h10, 32'd4);
            csr_write(8'h0C, 32'd1, 1);
            inject_output_error = 1'b0;
            @(negedge aclk);
            for (integer i = 0; i < output_bytes; i = i + 1) memory[output_base + i] = GUARD;

            // 5. Mid-job reset recovery
            csr_write(8'h04, 32'd1, 2);
            expect_register(8'h08, 32'd1);
            reset_dut();
            expect_register(8'h08, 32'd0);
            expect_register(8'h0C, 32'd0);
        end

        configure();
        // Partial wstrb on 0x04 bit 0=0 must NOT start
        csr_write(8'h04, 32'd1, 1, 4'b0010);
        expect_register(8'h08, 32'd0);

        cycle_start         = cycles;
        read_start          = reads;
        write_start         = writes;
        read_bytes_start    = read_bytes;
        write_bytes_start   = write_bytes;
        read_beats_start    = read_beats;
        strobed_start       = strobed_bytes;
        multibeat_start     = multibeat_reads;
        packed_stores_start = packed_stores;

        csr_write(8'h04, 32'd1, 2);
        expect_register(8'h08, 32'd1);
        // Busy SLVERR checks on start & config
        csr_write(8'h04, 32'd1, 0, 4'hF, 2'b10);
        csr_write(8'h30, 32'd1, 2, 4'hF, 2'b10);

        complete_job(32'd2);
        expect_register(8'h10, 32'd0);
        expect_register(8'h30, width);

        for (integer i = 0; i < output_bytes; i = i + 1) begin
            if (memory[output_base + i] !== expected[i]) begin
                $fatal(1, "Output offset %0d got %h expected %h", i, memory[output_base + i], expected[i]);
            end
        end
        if (memory[output_base - 1] !== GUARD || memory[output_base + output_bytes] !== GUARD)
            $fatal(1, "Output guard overwritten");

        csr_write(8'h0C, 32'd1, 1);
        expect_register(8'h0C, 32'd0);
        expect_register(8'h08, 32'd2);

        if (LOCAL_WORKSPACE_BYTES >= workspace_bytes && (strobed_bytes - strobed_start) != width * height * 12)
            $fatal(1, "Fully local workspace produced unexpected DDR writes: %0d vs %0d",
                   strobed_bytes - strobed_start, width * height * 12);
        if (LOCAL_WORKSPACE_BYTES < workspace_bytes && (strobed_bytes - strobed_start) <= width * height * 12)
            $fatal(1, "Spill configuration produced no DDR workspace writes");
        if (READ_BURST_BEATS > 1 && multibeat_reads == multibeat_start)
            $fatal(1, "Burst-enabled accelerator issued no read burst");

        $display("PASS local=%0d %0dx%0d (%0d RGB + %0d stride), %0d cyc, AR=%0d (burst=%0d, R_B=%0d), AW=%0d (packed=%0d, W_strb_B=%0d)",
                 LOCAL_WORKSPACE_BYTES, width, height,
                 width * height * 12, output_bytes - width * height * 12,
                 cycles - cycle_start, reads - read_start, multibeat_reads - multibeat_start,
                 read_bytes - read_bytes_start, writes - write_start,
                 packed_stores - packed_stores_start, strobed_bytes - strobed_start);
        $finish;
    end

    initial begin
        repeat (20000000) @(posedge aclk);
        $fatal(1, "Simulation timeout at cycle %0d", cycles);
    end
endmodule
