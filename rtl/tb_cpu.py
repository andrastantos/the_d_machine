#!/usr/bin/python3
from typing import *
from silicon import *

from cpu import *
from asm import *
from disasm import *

termination_code = None
# Same port as the ISA simulator's EXIT port: reads return 0x8000, writes with bit 15 set are
# ignored (so the write-back of a read is harmless), any other write terminates the simulation.
termination_port = -32
# The CPU decodes 0xfff8...0xffff internally (MMU, interrupt controller). Memory doesn't respond there;
# the data bus is pulled high, as the CPU ANDs the internal devices' outputs with it.
io_page_start = 0xfff8
class Memory(GenericModule):
    clk = ClkPort()
    bus_d_rd = Output(DataType)
    bus_d_wr = Input(DataType)
    bus_a = Input(AddrType)
    bus_wr = Input(logic)
    bus_rd = Input(logic)
    inst_load = Input(logic)

    def construct(self, size: int, base_addr: int = 0):
        self.mem = {}
        self.rd_hold = None # (address, word) of the read in progress: a real memory holds the word it read in its data register
        self.size = size
        self.base_addr = base_addr

    def simulate(self, simulator: Simulator):
        while(True):
            now = yield (self.bus_wr, self.bus_rd, self.bus_a, self.bus_d_wr, self.clk)
            if self.bus_wr.sim_value is None or self.bus_rd.sim_value is None:
                continue
            if (self.bus_rd):
                assert self.bus_wr.sim_value == 0
                if self.bus_a.sim_value is None:
                    print(f"{now}: Reading from NONE - ignored for now")
                    self.bus_d_rd <<= None
                    continue
                addr = int(self.bus_a.sim_value)
                if addr >= io_page_start:
                    self.bus_d_rd <<= 0xffff
                    continue
                if addr == termination_port & 0xffff:
                    self.bus_d_rd <<= 0x8000
                    continue
                if self.rd_hold is not None and self.rd_hold[0] == addr:
                    data = self.rd_hold[1] # the read already destroyed the word: keep driving what was read
                else:
                    data = self.mem.get(addr, None)
                    self.rd_hold = (addr, data)
                if data is not None:
                    print(f"{now}: Reading MEM[0x{addr:04x}] -> 0x{data:04x}")
                else:
                    print(f"{now}: Reading MEM[0x{addr:04x}] -> NONE")
                self.bus_d_rd <<= data
                # Read is destructive, make sure we set the data to all 0-s
                if (self.clk == 0):
                    if self.inst_load:
                        print(f"{now}: FETCHING INSTRUCTION: '{disasm_inst(data)}'")
                    print(f"{now}: Resetting MEM[0x{addr:04x}] -> 0")
                    self.mem[addr] = 0
            elif (self.bus_wr & (self.clk == 0)):
                self.rd_hold = None
                assert self.bus_rd.sim_value == 0
                if self.bus_a.sim_value is None:
                    print(f"{now}: Writing to NONE - ignored for now")
                    continue
                addr = int(self.bus_a.sim_value)
                data = self.bus_d_wr.sim_value
                if data is not None:
                    data = int(data) & 0xffff # a plain int: the simulator's value type can't be inverted, which disasm_inst does when it fetches back
                    print(f"{now}: Writing MEM[0x{addr:04x}] = 0x{data:04x}")
                else:
                    print(f"{now}: Writing MEM[0x{addr:04x}] = NONE")
                if addr >= io_page_start:
                    continue
                if addr == termination_port & 0xffff:
                    if data is not None and data & 0x8000 == 0:
                        print(f"{now}: TERMINATING WITH EXIT CODE: {data:04x}")
                        global termination_code
                        termination_code = data
                    continue
                # Write can only flip bits from 0 to 1. So, we have to make sure that all writes happen to locations
                # that have been reset to 0 by a read previously
                assert self.mem[addr] == 0
                self.mem[addr] = data
            else:
                self.rd_hold = None
                self.bus_d_rd <<= None
    def set(self, addr, data):
        self.mem[addr] = data & 0xffff if data is not None else None
    def get(self, addr):
        return self.mem.get(addr, None)

    def get_size(self) -> int:
        return self.size

    def load(self, start_addr: int, content: Sequence[int]) -> None:
        assert start_addr >= self.base_addr
        assert start_addr < self.base_addr + self.size
        for ofs, data in enumerate(content):
            assert ofs + start_addr < self.base_addr + self.size
            self.mem[ofs+start_addr] = data

    def compare(self, expected_content: Dict[int, Sequence[int]]) -> bool:
        checked_addresses: Set[int] = set()
        ret_val = True
        for start, values in expected_content.items():
            for ofs, value in enumerate(values):
                addr = start+ofs
                if addr not in self.mem:
                    print(f"Expected content at address 0x{addr:04x} with value 0x{value:04x} is deleted from memory")
                    ret_val = False
                elif self.mem[addr] != value:
                    print(f"Expected content at address 0x{addr:04x} with expected value 0x{value:04x} is different in memory with value: 0x{self.mem[addr]:04x}")
                    ret_val = False
                checked_addresses.add(addr)
        for addr in self.mem.keys():
            if addr not in checked_addresses:
                print(f"Memory contains extraneous data at address 0x{addr:04x} with value: 0x{self.mem[addr]:04x}")
                ret_val = False
        return ret_val








bct_code = \
f"""
    ; This is a basic confidence test
    ; We start by not assuming anything works
    ; and build our toolbox as we go.
    ; During the test we save things into memory
    ; and rely on post-execution memory content compare
    ; to verify that things went well. At least for the very
    ; beginning.
    .section TEXT 0x1000
    .def TERMINATE_PORT = {termination_port}
    MOV $sp, 3
    mov [1], $sp      ; we should expect memory location 1 to contain 3
    mov $r0, 4
    mov [$sp-1], $r0  ; we should expect memory location 2 to contain 4
    mov $r1, 5
    sub $sp, 1
    mov [$sp+1], $r1  ; we should expect memory location 3 to contain 5
    add $sp, 4
    mov [$r0], $sp   ; we should expect memory location 4 to contain 6
    ; At this point we can trust loading constants into registers
    ; and memory writes with offsets to work at least $sp-relative and immediate
    ; we can also trust add and subtract to a certain degree
    ; From here on, we put counter in $r1 and we're going to decrement it every time we test something
    ; Eventually we declare success by terminating with code 0
    mov $r1, 31
    add $r1, 31
    if_eq $r0, $sp
    mov [TERMINATE_PORT], $r1     ; This we should skip
    if_neq $r0, 4
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    if_eq $r0, 4
    mov $pc, $pc+2                   ; This we should NOT skip
    mov [TERMINATE_PORT], $r1
    if_neq $r0, 3
    mov $pc, $pc+2                   ; This we should NOT skip
    mov [TERMINATE_PORT], $r1
    sub $r1, 1

    ; Now we can trust equal and not-equal compares, so let's do some arithmetic!
    mov $r0, 31
    mov $sp, $r0
    rol $r0
    isub $r0, $sp     ; $r0 should contain 31-62 = -31
    isub $sp, 0
    if_neq $sp, $r0
    mov [TERMINATE_PORT], $r1    ; This we should skip
    sub $r1, 1
    mov $r0, 3
    ror $r0
    if_neq $r0, $r0 ; skip over a constant
    .word 0b1000_0000_0000_0001
    if_neq $r0, [$pc-1] ; reference the constant above
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    ; Now we trust ADD,SUB,ISUB, ROL,ROR,MOV, at least on a basic level
    sub $r1, 1
    mov $sp, 12
    mov $r0, 26
    xor $r0, $sp
    if_neq $r0, (12 ^ 26)
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $r0, 26
    and $r0, $sp
    if_neq $r0, (12 & 26)
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $r0, 26
    or $r0, $sp
    if_neq $r0, (12 | 26)
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    ; Now we trust AND,OR,XOR,ADD,SUB,ISUB, ROL,ROR,MOV, at least on a basic level
    ; We will play around with ISTAT and SWAP (as well as SWAPI)
    ; First we have to make sure the AV bit is cleared as the reset state of that is unknown
    mov $r0, 1
    mov [-1], $r0
    istat $r0
    if_neq $r0, 0x2
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $sp, 7
    mov $r0, 0x10
    mov [5], $r0
    add $r0, 1
    swap $sp, [5]
    if_neq $sp, 0x10
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    istat $r0
    if_neq $r0, 0x2
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $r0, 0x11
    mov $sp, 5
    swapi $r0, [$sp]
    if_neq $r0, 0x7
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $r0, [$sp]
    if_neq $r0, 0x11
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    istat $r0
    if_neq $r0, 0
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1

    mov $r0, 7
    sub $sp, 1
    swapi $r0, [$sp+1]
    if_neq $r0, 0x11
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $sp, [$sp+1]
    if_neq $sp, 7
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    istat $r0
    if_neq $r0, 2
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1

    ; At this point we trust all instructions, except for a few predicates. Let's test those...
    mov $sp, 3
    mov $r0, 5
    if_ltu $r0, $sp
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $r0, -4
    if_lts $sp, $r0
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $sp, -4
    if_lts $sp, $r0
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $sp, 3
    if_les $sp, $r0
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1

    if_geu $sp, $r0
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $r0, -4
    if_ges $r0, $sp
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $sp, -4
    if_ges $r0, $sp
    mov $pc, $pc+2
    mov [TERMINATE_PORT], $r1    ; This we should skip too
    sub $r1, 1
    mov $sp, 3
    if_gts $r0, $sp
    mov [TERMINATE_PORT], $r1    ; This we should skip too

    ; Now let's test the inverse cases to make sure we indeed have conditionals
    mov $sp, 3
    mov $r0, 5
    if_ltu $sp, $r0
    mov $pc, $pc+2
    mov [TERMINATE_PORT], $r1
    mov $r0, -4
    if_lts $r0, $sp
    mov $pc, $pc+2
    mov [TERMINATE_PORT], $r1
    mov $sp, 3
    if_les $r0, $sp
    mov $pc, $pc+2
    mov [TERMINATE_PORT], $r1

    if_geu $r0, $sp
    mov $pc, $pc+2
    mov [TERMINATE_PORT], $r1
    mov $r0, -4
    if_ges $r0, $r0
    mov $pc, $pc+2
    mov [TERMINATE_PORT], $r1
    mov $sp, 3
    if_gts $sp, $r0
    add $pc, 2
    mov [TERMINATE_PORT], $r1

    ; Test SWAP against $pc: this should increment $pc as it is swapped.
    sub $r1, 1
    mov $r0, $pc+4
    mov [6], $r0
    swap $pc, [6]
    mov [TERMINATE_PORT], $r1 ; this should not get executed
    mov $r0, [6]
    add $r0, 3
    if_neq $r0, $pc
    mov [TERMINATE_PORT], $r1 ; this should not get executed

    ; During these tests, we also had a bunch of PC manipulation instructions.
    ; That is to say: we've tested the fact that PC should not get incremented
    ; if it was the target of the operation. So, at this point, we can be pretty
    ; confident in our ISA implementation. There still could be edge-cases of
    ; course and this is not a full test, but should suffice as a basic confidence
    ; test.
    ; As an added insurance we're going to test the memory content for extraneous
    ; writes or corruption in expected values. But that step is outside the CPU.

    mov $r1, 0
    mov [TERMINATE_PORT], $r1    ; WE DECLARE SUCCESS HERE!
    mov $pc, $pc
"""




class TB(Module):
    clk = ClkPort()
    bus_d_rd = Output(DataType)
    bus_d_wr = Output(DataType)
    bus_a = Output(AddrType)
    bus_wr = Output(logic)
    bus_rd = Output(logic)
    rst = RstPort(logic)
    interrupt = Output(logic)
    clk_n = Output(logic)   # non-overlapping complement of clk, as the clock generator makes it
    clk_2 = Output(logic)   # rises after clk, falls after clk_n rises

    def body(self):
        dut = Cpu()
        dut.clk_n <<= self.clk_n
        dut.clk_2 <<= self.clk_2
        self.bus_wr <<= dut.bus_wr
        self.bus_rd <<= dut.bus_rd
        self.bus_a <<= dut.bus_a
        self.bus_d_wr <<= dut.bus_d_out
        dut.bus_d_in <<= self.bus_d_rd

        dut.interrupts <<= concat("6'b0", self.interrupt)

        self.mem = Memory(16*1024)
        self.mem.bus_a <<= self.bus_a
        self.mem.bus_d_wr <<= self.bus_d_wr
        self.mem.bus_wr <<= self.bus_wr
        self.mem.bus_rd <<= self.bus_rd
        self.mem.inst_load <<= dut.inst_load
        self.bus_d_rd <<= self.mem.bus_d_rd

    def simulate(self):
        self.mem.set(0, 0x1000) # Reset vector to 0x1000
        base_addr, words = assemble(bct_code)
        self.mem.load(base_addr, words)


        #self.mem.set(0x1000, (INST_MOV   << 12) | (DEST_REG << 11)    | (OPB_IMMED        << 8) | (OPA_SP << 6) | (3 << 0))
        #self.mem.set(0x1001, (INST_MOV   << 12) | (DEST_REG << 11)    | (OPB_IMMED        << 8) | (OPA_R0 << 6) | (4 << 0))
        #self.mem.set(0x1002, (INST_MOV   << 12) | (DEST_REG << 11)    | (OPB_IMMED        << 8) | (OPA_R1 << 6) | (0x3f << 0))
        #self.mem.set(0x1003, (INST_ADD   << 12) | (DEST_REG << 11)    | (OPB_IMMED        << 8) | (OPA_SP << 6) | (1 << 0))
        #self.mem.set(0x1004, (INST_EQ    << 12) | (PRED_INVERT << 11) | (OPB_IMMED        << 8) | (OPA_SP << 6) | (3 << 0))
        #self.mem.set(0x1005, (INST_MOV   << 12) | (DEST_REG << 11)    | (OPB_MEM_IMMED_PC << 8) | (OPA_PC << 6) | (2 << 0))
        #self.mem.set(0x1006, (INST_MOV   << 12) | (DEST_REG << 11)    | (OPB_IMMED_PC     << 8) | (OPA_PC << 6) | (0 << 0))
        #self.mem.set(0x1007, 0x1005) # Endless loop


        def clk():
            global termination_code
            if termination_code is not None:
                yield 0
            # clk high for 4, low for 6; clk_n high for 4 in the middle of clk's low half; clk_2 high from 1 to 6
            yield 1
            self.clk_2 <<= 1
            yield 3
            self.clk <<= 0
            yield 1
            self.clk_n <<= 1
            yield 1
            self.clk_2 <<= 0
            yield 3
            self.clk_n <<= 0
            yield 1
            self.clk <<= 1
            yield 0

        global termination_code
        self.interrupt <<= 0
        self.clk <<= 0
        self.clk_n <<= 0
        self.clk_2 <<= 0
        self.rst <<= 1
        for i in range(15): yield from clk()
        self.rst <<= 0
        for i in range(5000):
            if termination_code is not None:
                print(f"SIMULATION TERMINATED WITH EXIT CODE: 0x{termination_code:04x}")
                break
            yield from clk()

def sim():
    def sim_top():
        return TB()

    Build.simulation(sim_top, "tb_cpu.vcd", add_unnamed_scopes=True)

if __name__ == "__main__":
    sim()

