// Testbench for the mapped netlist (gatesim.py): clocks, reset, memory and the event log.
//
// Clocks: one phase is PERIOD ns starting at clk's rise; clk_sel = clk. The edge times come from gatesim.py
// (the pass-1 waveforms, i.e. the clock-generator outputs).
// Memory, like tb_cpu.py's: reads are destructive (the word is cleared when the read ends, and kept in a hold
// register for a read of the same word that follows at once), I/O-page reads return 0xffff, the termination
// port (0xffe0) reads 0x8000 and a write to it with bit 15 clear ends the run. Bit 0 of the word at 0xffe1 drives
// interrupts[0], updated at each phase start.
// Read timing: the data bus is invalid from the moment bus_rd rises or the address changes while it is high, and
// the word appears T_ACC ns after the phase start (or at once, if that has passed). It is invalid again when bus_rd
// falls: zero hold. Invalid means random garbage, a new word at every change (default), or X with +bus=x; with no
// read the bus is 0xffff (the pull-ups), or X with +bus=x. Garbage that reaches the address or a register shows up
// as a difference from the RTL trace; X shows it at once, but also where X pessimism of the gates is the only cause. A write takes the address and data as they are when bus_wr falls.
// Log lines: "<phase> FETCH <addr> <data>" (a read during which inst_load was high) and
// "<phase> WRITE <addr> <data>" (the phase bus_wr rose in), the phase counted from 1 at the first clk rise; "WARN ..." for suspect bus activity.
`timescale 1ns/10ps
module tb;
  // power-up state of every storage bit (cells.v reads it through GATESIM_INIT): +init=rand (default, seeded by
  // +seed=), +init=0, +init=1 or +init=x. Reset sets the bits that have a reset; the rest start like this.
  integer init_seed = -1, init_mode = -1;
  function init_bit(input dummy);
    reg [1023:0] m;
    begin
      if (init_mode < 0) begin
        init_mode = 0;
        if ($value$plusargs("init=%s", m)) init_mode = m == "0" ? 1 : m == "1" ? 2 : (m == "x" || m == "X") ? 3 : 0;
        if (!$value$plusargs("seed=%d", init_seed)) init_seed = 1;
      end
      case (init_mode)
        1: init_bit = 1'b0;
        2: init_bit = 1'b1;
        3: init_bit = 1'bx;
        default: init_bit = $random(init_seed);
      endcase
    end
  endfunction

  parameter real PERIOD = 500.0;
  parameter real CLK_FALL = 244.84;
  parameter real CLKN_RISE = 250.24, CLKN_FALL = 493.11;
  parameter real CLK2_RISE = 65.80, CLK2_FALL = 307.47;
  parameter real T_ACC = 400.0;
  parameter RST_PHASES = 15;
  // reset is released RST_AT ns into phase RST_PHASES. Not at the clk rise (the RTL testbench's choice): bit 0 of
  // the forced reset instruction is ~rst, and inst's clk_n-gated enable closes some 20 ns after clk rises, so inst
  // would take the bit as 1 and the reset instruction would read address 1. In the first half of the phase the
  // gated enables are closed. rst here is CPU_RST at the clock board: gatesim.py gives each load on the CPU's rst
  // its own further (backplane) delay.
  parameter real RST_AT = 85.0;

  reg clk = 0, clk_n = 0, clk_2 = 0, rst = 1;
  reg settled = 0;                 // cells.v (GATESIM_SETTLED): X on the storage controls counts from here
  initial #(PERIOD) settled = 1;
  reg [6:0] interrupts = 0;
  reg [15:0] d_in = 16'hxxxx;
  reg bus_x = 0; integer bus_seed = 7;
  initial bus_x = $test$plusargs("bus=x");
  function [15:0] garbage(input idle);
    garbage = bus_x ? 16'hxxxx : idle ? 16'hffff : $random(bus_seed);
  endfunction
  wire bus_wr, bus_rd, inst_load, phase_fault;
  wire [15:0] bus_d_out, bus_a;

  Cpu dut (.clk(clk), .clk_n(clk_n), .clk_2(clk_2), .clk_sel(clk), .rst(rst), .interrupts(interrupts),
           .bus_wr(bus_wr), .bus_rd(bus_rd), .bus_d_out(bus_d_out), .bus_d_in(d_in), .bus_a(bus_a),
           .inst_load(inst_load), .phase_fault(phase_fault));

  reg [15:0] mem [0:65535];
  integer phase = 0, max_phases, warns = 0, i;
  real phase_start = 0.0;
  reg [1023:0] hexfile, sdffile;

  initial begin
    for (i = 0; i < 65536; i = i + 1) mem[i] = 16'h0000;
    if (!$value$plusargs("hex=%s", hexfile)) begin $display("ERROR: no +hex="); $finish; end
    $readmemh(hexfile, mem);
    if ($value$plusargs("sdf=%s", sdffile)) $sdf_annotate(sdffile, dut);
    if (!$value$plusargs("phases=%d", max_phases)) max_phases = 5000;
    if ($test$plusargs("vcd")) begin $dumpfile("tb_gate.vcd"); $dumpvars(0, tb); end
  end

  // clocks: phase n starts at n * PERIOD
  initial begin
    #(PERIOD);
    forever fork
      clk = 1;
      #(CLK_FALL) clk = 0;
      #(CLK2_RISE) clk_2 = 1;
      #(CLK2_FALL) clk_2 = 0;
      #(CLKN_RISE) clk_n = 1;
      #(CLKN_FALL) clk_n = 0;
      #(PERIOD);
    join
  end

  always @(posedge clk) begin
    phase = phase + 1;
    phase_start = $realtime;
    if (phase == RST_PHASES) rst <= #(RST_AT) 1'b0;
    interrupts[0] = mem[16'hffe1][0];
    if (phase > RST_PHASES + max_phases) begin
      $display("SIMULATION TIMED OUT after %0d phases, %0d warnings", phase, warns);
      $finish;
    end
  end

  always @(posedge phase_fault) if (!rst) begin
    $display("%0d WARN phase_fault set", phase); warns = warns + 1;
  end

  // ---- reads ----
  integer rd_seq = 0, rd_due = -1;
  reg rd_valid = 0, rd_fetch = 0;
  reg [15:0] rd_addr, rd_data;
  integer rd_phase;
  reg hold_valid = 0; reg [15:0] hold_addr, hold_data; real hold_t;

  function [15:0] word(input [15:0] a);
    if (a >= 16'hfff8) word = 16'hffff;
    else if (a == 16'hffe0) word = 16'h8000;
    else if (hold_valid && hold_addr == a && $realtime - hold_t < 100.0) word = hold_data;
    else word = mem[a];
  endfunction

  task end_read;   // the word read is gone from memory
    begin
      if (rd_valid) begin
        if (rd_fetch) $display("%0d FETCH %h %h", rd_phase, rd_addr, rd_data);
        if (rd_addr < 16'hfff8 && rd_addr != 16'hffe0) mem[rd_addr] = 16'h0000;
        hold_valid = 1; hold_addr = rd_addr; hold_data = rd_data; hold_t = $realtime;
      end
      rd_valid = 0; rd_fetch = 0;
    end
  endtask

  always @(bus_rd or bus_a) begin
    rd_seq = rd_seq + 1;
    d_in = garbage(bus_rd !== 1'b1);
    if (rd_valid) end_read;
    if (bus_rd === 1'b1 && bus_wr === 1'b1) begin
      $display("%0d WARN bus_rd and bus_wr both high", phase); warns = warns + 1;
    end
    if (bus_rd === 1'b1) begin
      if (^bus_a === 1'bx) begin
        $display("%0d WARN read from address %h", phase, bus_a); warns = warns + 1;
      end else if (phase_start + T_ACC > $realtime)
        rd_due <= #(phase_start + T_ACC - $realtime) rd_seq;
      else
        rd_due <= #0 rd_seq;
    end else if (bus_rd !== 1'b0 && phase > 1) begin
      $display("%0d WARN bus_rd is %b", phase, bus_rd); warns = warns + 1;
    end
  end

  always @(rd_due) if (rd_due == rd_seq && bus_rd === 1'b1) begin
    rd_addr = bus_a; rd_data = word(bus_a); rd_valid = 1; rd_phase = phase;
    rd_fetch = inst_load === 1'b1;
    d_in = rd_data;
  end
  always @(inst_load) if (rd_valid && inst_load === 1'b1) rd_fetch = 1;

  // ---- writes ----
  reg [15:0] wr_addr, wr_data; real wr_t; integer wr_phase;
  always @(bus_wr or bus_a or bus_d_out) if (bus_wr === 1'b1) begin
    if (wr_t > 0 && bus_a !== wr_addr) begin
      $display("%0d WARN address changed %h -> %h while bus_wr is high", phase, wr_addr, bus_a); warns = warns + 1;
    end
    if (wr_t == 0) wr_phase = phase;
    wr_addr = bus_a; wr_data = bus_d_out; wr_t = $realtime;
  end else if (bus_wr !== 1'b0 && phase > 1) begin
    $display("%0d WARN bus_wr is %b", phase, bus_wr); warns = warns + 1;
  end
  initial wr_t = 0;

  always @(negedge bus_wr) if (wr_t > 0) begin
    wr_t = 0;
    $display("%0d WRITE %h %h", wr_phase, wr_addr, wr_data);
    if (^wr_addr === 1'bx || ^wr_data === 1'bx) warns = warns + 1;
    else if (wr_addr == 16'hffe0) begin
      if (!wr_data[15]) begin
        $display("SIMULATION TERMINATED WITH EXIT CODE: 0x%h after %0d phases, %0d warnings", wr_data, phase, warns);
        #(PERIOD) $finish;
      end
    end else if (wr_addr < 16'hfff8) begin
      if (mem[wr_addr] != 0 && !(hold_valid && hold_addr == wr_addr)) begin
        $display("%0d WARN write to %h, which holds %h", phase, wr_addr, mem[wr_addr]); warns = warns + 1;
      end
      mem[wr_addr] = wr_data;
      if (hold_valid && hold_addr == wr_addr) hold_valid = 0;
    end
  end
endmodule
