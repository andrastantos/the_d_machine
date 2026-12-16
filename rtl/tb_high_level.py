#!/usr/bin/python3
# Runs a program on the readable CPU model (high_level_cpu.py).
#
# Usage: tb_high_level.py [image.bin]
#
# Without an argument it runs tb_cpu.py's instruction test (bct_code), which ends with exit code 0 on success.
# With one, it runs a little-endian binary image of 16-bit words from address 0, as tb_fetch_av.py does: the program
# ends by writing the termination port (0xffe0), whose value is printed as the exit code, and bit 0 of the word at
# 0xffe1 drives the interrupt input.
#
# The model is older than the gate-level CPU (cpu.py), and its interface differs:
#   - one clock: its latches open on the phase decode for the whole cycle, with no clk_n or clk_2;
#   - bus_cmd (idle, read, write) instead of bus_rd and bus_wr; the memory model sees them decoded;
#   - a single interrupt input, and no MMU or interrupt controller: their registers in the I/O page (0xfff8 and up)
#     don't exist, so writes there are ignored and reads return 0xffff. The interrupt line goes straight to the CPU,
#     so programs that only enable and acknowledge it there (intpend.s, istat.s) still run; av.s needs the MMU and
#     doesn't.
# It also writes a memory destination back in phase 5 and an operand read in phase 4.
#
# Writes tb_high_level.vcd in the current directory.

import sys
from silicon import *
import tb_cpu
from tb_cpu import Memory, DataType, AddrType
from asm import assemble
from constants import BusCmds
import high_level_cpu

class TB(Module):
    clk = ClkPort()
    bus_d_rd = Output(DataType)
    bus_d_wr = Output(DataType)
    bus_a = Output(AddrType)
    bus_wr = Output(logic)
    bus_rd = Output(logic)
    rst = RstPort(logic)
    interrupt = Output(logic)

    def body(self):
        dut = high_level_cpu.Cpu()
        self.bus_rd <<= dut.bus_cmd == BusCmds.read
        self.bus_wr <<= dut.bus_cmd == BusCmds.write
        self.bus_a <<= dut.bus_a
        self.bus_d_wr <<= dut.bus_d_out
        dut.bus_d_in <<= self.bus_d_rd
        dut.interrupt <<= self.interrupt
        self.mem = Memory(64*1024)
        self.mem.bus_a <<= self.bus_a
        self.mem.bus_d_wr <<= self.bus_d_wr
        self.mem.bus_wr <<= self.bus_wr
        self.mem.bus_rd <<= self.bus_rd
        self.mem.inst_load <<= dut.inst_load
        self.bus_d_rd <<= self.mem.bus_d_rd

    def simulate(self):
        if len(sys.argv) > 1:
            data = open(sys.argv[1], "rb").read()
            self.mem.load(0, [data[i] | data[i+1] << 8 for i in range(0, len(data), 2)])
        else:
            self.mem.set(0, 0x1000) # reset vector
            base_addr, words = assemble(tb_cpu.bct_code)
            self.mem.load(base_addr, words)
        irq_port = 0xffe1
        self.mem.set(irq_port, 0)
        def clk():
            # clk high for 4, low for 6, as in tb_cpu.py
            yield 4
            self.clk <<= 0
            yield 6
            self.clk <<= 1
            yield 0
        self.interrupt <<= 0
        self.clk <<= 0
        self.rst <<= 1
        for i in range(15): yield from clk()
        self.rst <<= 0
        for i in range(5000):
            if tb_cpu.termination_code is not None:
                print(f"SIMULATION TERMINATED WITH EXIT CODE: 0x{tb_cpu.termination_code:04x}")
                return
            self.interrupt <<= (self.mem.get(irq_port) or 0) & 1
            yield from clk()
        print("SIMULATION TIMED OUT")

if __name__ == "__main__":
    Build.simulation(lambda: TB(), "tb_high_level.vcd", add_unnamed_scopes=True)
