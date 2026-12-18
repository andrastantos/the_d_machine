#!/usr/bin/python3
from typing import *
from silicon import *
from silicon.memory import SimpleDualPortMemory
import silicon2 as si2
from constants import *
from types import MethodType

"""
This is a simulation model of the transistorized computer.

It is intended to verify the design concepts and serve as a reference implementation.
Since Silicon (at least at the moment) doesn't output netlists and at any rate optimizing
the logic to transistors is a significant undertaking, right now this is NOT the design
that is the basis of the physical implementation.
"""

"""
Musings about protected mode
=======================================

One simple way to provide memory protection is the CRAY-style offset/limit scheme.
Here's how it would work in this case: the memory is broken up into 512-byte (256-word)
pages. Every memory access is adjusted by an offset register which is added to the
top 8-bits of the address bus. Simultaneously, a second adder (in subtract) mode
subtracts the limit register from the top 8 bits of the address. The physical
address handed to the memory subsystem is the offset-ed address and a violation
exception (interrupt) really is thrown if the limit-subtraction results in a negative
number.

This page translation mechanism is disabled any time interrupts are disabled. The offset
and limit registers are a single 16-bit I/O register. This provides memory protection
both to page zero and page -1 (I/O) with the proper settings, so user code can't change
the interrupt address nor can interact with I/O.

Supervisory mode gets control back though an interrupt, which automatically disables
interrupts, and thus disables the translation mechanism as well. Physical and logical
addresses are the same. At this point the interrupt handler can zero out the limit
and offset registers before re-enabling interrupts, thus staying in supervisory mode.

Transition to supervisory mode (syscall) can be achieved by a jump to an invalid address,
probably 0xffff by convention.

The only thing left to do is to prevent user-mode code to disable interrupts. This can
simply be done by blocking the ISWAP instruction. There are two options here: either
ISWAP in user-mode causes an exception or it simply behaves as SWAP. Either way, this
needs knowledge by the CPU whether it executes user code or not. Hmmm...

We have to also think about how to return to user-mode. The part of memory management
is simple: all we need to do is to set up the offset and limit registers with interrupts
disabled, put the user code somewhere in page 0 and ISWAP to it.

The harder part is again: how does the CPU know it's in user-mode?

Implementation
-------------------

So far this is a rather elegant system and requires *almost* no modification of the CPU
itself, the whole memory management part can be bolted on externally.

At least in theory. In practice this is a bit more complicated. The problem is that the
address translation still involves an 8-bit adder finishing its operation before we can
start doing anything in the memory. My expectation is that it will take about 180ns to
come up with the results. This eats more than a third of the available time for memory
accesses, so unless the memory is significantly faster than I fear it to be, it's not
going to fit while still running at 2MHz.

Now, we can be a bit more intrusive about the way we go here: the address latch
is loaded in phase 0 and 2. However, the value we load in is computed in phase 5 and 1
respectively (and help constant during phase 0 and 2 the address latch being, well
a latch). We can't really put the translator in front of this latch as its output
is fed back to the ALU (for the immediate+offset type addressing mode). What we can
do though is to replicate the address latch: one, bypassing the translator and feeding
back into the ALU and another that leaves the CPU towards the memory. By putting the
translator in front of this second latch, we can shave off quite a bit from the timing
budget: not only we have the ALU being done with the address calculation in 330ns, but
as it produces bits (ripple-carry), our inputs for lower bits stabilize even further.
In other words, the translator output will become valid only about 50ns after the
ALU result does.

Resource needs
----------------

Overall, this solution thus needs three 8-bit latches (one for the translation pages and
another for the address-latch replication), two 8-bit adders with some comparison logic
on one, some gates to enable/disable translation and exception (interrupt) generation.

We will need another latch to keep around the interrupt cause (i.e. that we had an AV).

USER mode bit
==============

Now to how to implement a USER-mode bit. This is a bit that the CPU needs in order to know
if ISWAP is allowed or not. The trick, again, is that this bit is ignored if interrupts
are disabled. That's because we *know* that interrupts are only disabled in supervisory mode.
This trick allows us to put the USER bit into an I/O mapped register and set/cleared the same
way as the offset/limit registers are.

Then, the CPU can have an input pin that is driven by this bit.
We also need an output from the CPU to let the translator know if interrupts are enabled or not.

Modifications needed
========================

CPU modifications
------------------
- We need to expose the input bus of 'l_bus_a' as well as its 'enable' pin. These are used
  to implement the secondary address latch outside the CPU as well as to feed the translator
  with early results.
- We need to expose an 'ISWAP inhibit' input and an 'interrupt enabled' output pins on the CPU.
- We need to actually inhibit ISWAP instructions if they are inhibited.

External additions
-------------------
- The MMU needs a 16-bit offset/limit register composed of two 8-bit parts. These are fed
  to two adders on the (unlatched) address bus. The output of the first address is latched into
  the secondary address bus latch (another 8-bit latch, the bottom 8-bits can come from the existing)
- Both adders are bypassed/disabled/something if interrupts are disabled. For instance their second
  input, the one normally connected to the offset/limit registers is AND-ed with this bit
- We need comparison logic for the second (the limit) adder to catch AVs. The output of this is
  latched into an I/O register bit at the same time the address bus latches are. This bit sticky and
  can only be cleared by an I/O write and is directly OR-ed with other interrupt sources on its output.
- There is yet another bit, which can be written using an I/O location that determines user-mode operation.
  This bit is AND-ed with the interrupt enabled output from the CPU and fed back to the ISWAP inhibit

Variations
===========
One variation worth considering is to implement 9-bit (1kByte/512Word) pages and compress all accesses into
a single I/O register. Honestly that's probably still granular enough and saves both on logic size, timing
and SW complexity.

Syscall changes
================
Syscalls are intentional AVs. This of course means that address translation for user-mode code needs to be set up
such that it can generate an AV. This is not a big deal though: if it can't generate an AV, then, by definition
it has access to the whole of memory, which defeats the purpose.

The way to determine if a SYSCALL happened is rather simple: when an interrupt occurs, system code needs to
determine the source of the interrupt anyway. This process involves reading the AV bit to see if it was the
memory mapper causing the interrupt. If it was, the saved off PC points to the *next* instruction after the
SYSCALL. This means we can't really JUMP to a SYSCALL: that would mean we have no access to the user-mode PC
anymore. It needs to be a read or write that triggers the AV. To simplify system code, we can designate a
particular instruction for this purpose, say:
   MOV $R0, [-1] which encodes to 0b1000_1011_1011_1111.
So, SW reads the instruction prior to the stored PC, compares it to this particular bit-pattern if it matches,
assumes a SYSCALL took place. The rest of the protocol is as follows: the word after the instruction (so the one
saved PC is pointing to) contains the SYSCALL number while $sp points to the SYSCALL parameters on the stack,
just as a normal function call would.


  +--------------------------+             bottom 9 bits
  |                          +--\-----------------------------\----
  |              Addr[15:0]  |   +    ,------------------.     +  to address decode
  |                          +--/---. |                  | .--/----
  |                          |      | | top 7 bits       | |
  |                          |      | |                  | |
  |                          |      | |                  | |
  |                          |      | |     +-----+      | |
  |                          |      | '-----+  +  +------' |
  |                          |      | .-----+     +--------'
  |                          |      | |     +-+-+-+
  |                          |      | |       | |
  |                          |      | |       | |       +-----+ C_OUT
  |                          |      | '-----------------+  -  +-------> access violation
  |                          |      '-------------------+     +
  |                          |                | |       +-+-+-+
  |                          |                | |         | |
  |                          |                | |         | |
  |                          |                .-.         .-.           +--.
  |                  INT_EN  +----->---------/ & \-------/ & \----------+ & \___
  |                          |              +-+-+-+     +-+-+-+     .---+   /   |
  |                          |                | |         | |       |   +--'    |
  |                          |           +----+-+---------+-+-------+-+         |
  |                          |  MMU CFG  |   offset  |   limit    | U |         |
  |                          |  REGISTER +----------------------------+         |
  |                          |                                                  |
  |               USER_MODE  +-----<--------------------------------------------+
  |                          |
  +--------------------------+


                                                                       REG_BUS_A
  +--------------------------+                  bottom 9 bits           +-----+
  |                          +-------\-----------------------------\----+     +---------------------------------------\---
  |              Addr[15:0]  |        +    ,------------------.     +   |     |                                        +  to address decode
  |                          +-------/---. |                  | .--/----+     +---------------------------------------/---
  |                          |           | | top 7 bits       | |       +-----+
  |                          |           | |                  | |
  |                          |           | |                  | |
  |                          |           | |     +-----+      | |
  |                          |           | '-----+  +  +------' |
  |                          |           | .-----+     +--------'
  |                          |           | |     +-+-+-+
  |                          |           | |       | |
  |                          |           | |       | |       +-----+ C_OUT                                 +------+
  |                          |           | '-----------------+  -  +---------------------*-----------------+S     |
  |                          |           '-------------------+     +                     |                 |  ff Q+------> AV status flag
  |                          |                     | |       +-+-+-+                     |               .-+R     |
  |                          |                     | |         | |                       |               | +------+
  |                          |  .----------------- | | ------- | | ------.               |               |
  |                          |  |  ____+---.       .-.         .-.       |___+---.       |               |
  |                  INT_EN  +--*-' ___| &  )-----| & |-------| & |       ___| &  )--.   |               |
  |             ~INST_BIT_10 +-----'   +---'      ++-++       ++-++      |   +---'   |   |               |
  |                          |                     | |         | |       |           |   |               |
  |                          |                     | |         | |       |    _______|___|________+---.  |
  |                          |                     | |         | |       |   |       |   |     ___| &  )-+
  |                          |                     | |         | |       |   |       |   |    |   +---'
  |                          |                +----+-+---------+-+-------+-+---+     |   |    |
  |                          |       MMU CFG  |   offset  |   limit    | U |AVC|     |   |    |
  |                          |       REGISTER +----------------------------+---+     |   |    |
  |                          |                                                       |   |    |
  |               USER_MODE  +----------<--------------------------------------------+   |    |
  |                          |       .-*-------------------------------------------------'    |
  |                          |       | |__+---.                                               |
  |                  BUS_WD  +-----.______| &  )----------------------------------------------*-------------------------> BUS_WR
  |                          |            +---'
  |                          |       |
  |                          |       |
  |                          |       |____+---.
  |                  BUS_RD  +-----.______| &  )------------------------------------------------------------------------> BUS_RD
  |                          |            +---'
  |                          |
  +--------------------------+

  """
AddrWidth = 16
DataWidth = 16
AddrType = Unsigned(AddrWidth)
DataType = Unsigned(DataWidth)


# ADD:   and_en_n=1 or_en_n=0 rol_en=0 ror_en=0 cout_0=0 cout_1=0
# XNOR:  and_en_n=1 or_en_n=X rol_en=0 ror_en=0 cout_0=0 cout_1=1 c_in=1
# XOR:   and_en_n=X or_en_n=0 rol_en=0 ror_en=0 cout_0=1 cout_1=0 c_in=0
# NOR:   and_en_n=0 or_en_n=X rol_en=0 ror_en=0 cout_0=0 cout_1=1 c_in=1
# NAND:  and_en_n=X or_en_n=1 rol_en=0 ror_en=0 cout_0=1 cout_1=0 c_in=0
# MOV_A: and_en_n=1 or_en_n=0 rol_en=0 ror_en=0 cout_0=1 cout_1=0 c_in=0 a_in=X b_in=0
# MOV_B: and_en_n=1 or_en_n=0 rol_en=0 ror_en=0 cout_0=1 cout_1=0 c_in=0 a_in=0 b_in=X
# ROL:   and_en_n=X or_en_n=1 rol_en=1 ror_en=0 cout_0=1 cout_1=0 c_in=0 a_in=X b_in=0
# ROR:   and_en_n=X or_en_n=1 rol_en=0 ror_en=1 cout_0=1 cout_1=0 c_in=0 a_in=X b_in=0

def repeat(signal, count):
    return concat(*([signal]*count))

class Board_OneHotDecode(OneHotDecode):
    """Silicon's one-hot decoder; synthesis maps each one onto one or two 3-to-8 decoder boards (DEC38). Modules named
    Board_* become dedicated boards in modules_c (see synth_c.py)."""
    pass

class Board_AluBitSlice(Module):
    a_prev_n = Input(logic)
    a_next_n = Input(logic)
    a_in = Input(logic)
    b_in = Input(logic)
    nand_en = Input(logic)
    nor_en_n = Input(logic)
    inv_a_in = Input(logic)
    inv_a_in_n = Input(logic)
    inv_b_in = Input(logic)
    inv_b_in_n = Input(logic)
    c_in = Input(logic)
    rol_en = Input(logic)
    ror_en = Input(logic)
    and1_en = Input(logic)

    cout_0_n = Input(logic)
    cout_1 = Input(logic)

    a_n_out = Output(logic)
    o_out = Output(logic)
    c_out = Output(logic)

    def body(self):
        a_n = not_gate(self.a_in)
        b_n = not_gate(self.b_in)
        self.a_n_out <<= a_n
        a = or_gate(and_gate(self.inv_a_in, a_n), and_gate(self.inv_a_in_n, self.a_in))
        b = or_gate(and_gate(self.inv_b_in, b_n), and_gate(self.inv_b_in_n, self.b_in))
        # generating bit output
        onand = not_gate(and_gate(a, b, self.c_in, self.nand_en))
        onor = not_gate(or_gate(a, b, self.c_in, self.nor_en_n))
        and1 = and_gate(a, b, onand, self.and1_en)
        and2 = and_gate(a, self.c_in, onand)
        and3 = and_gate(b, self.c_in, onand)
        rol_and = and_gate(self.rol_en, self.a_prev_n)
        ror_and = and_gate(self.ror_en, self.a_next_n)
        final_or = or_gate(onor, and1, and2, and3, rol_and, ror_and)
        self.o_out <<= not_gate(final_or)

        # generating carry
        cand1 = and_gate(a, b, self.cout_0_n)
        cand2 = and_gate(a, self.c_in, self.cout_0_n)
        cand3 = and_gate(b, self.c_in, self.cout_0_n)
        cor = or_gate(cand1, cand2, cand3, self.cout_1)
        self.c_out <<= not_gate(not_gate(cor))



class Alu(Module):
    a_in      = Input(DataType)
    b_in      = Input(DataType)
    cmd_add   = Input(logic) # 1-hot encoded command code signals
    cmd_nor   = Input(logic) # ...
    cmd_nand  = Input(logic) # ...
    cmd_xor   = Input(logic) # ...
    cmd_ror   = Input(logic) # ...
    cmd_rol   = Input(logic) # ...
    inv_a_in  = Input(logic)
    inv_b_in  = Input(logic)
    c_in      = Input(logic)

    o_out = Output(DataType)
    c_out = Output(logic)
    z_out = Output(logic)
    s_out = Output(logic)
    v_out = Output(logic)

    def body(self):
        alu_array: Sequence[Board_AluBitSlice] = []
        carry_chain = Wire(DataType)
        data_size = self.a_in.get_num_bits()
        c_chain = self.c_in
        inv_a_in_n = not_gate(self.inv_a_in)
        inv_b_in_n = not_gate(self.inv_b_in)

        bitslice_nand_en = not_gate(self.cmd_nor)
        bitslice_nor_en_n = and_gate(not_gate(self.cmd_add), not_gate(self.cmd_xor))
        bitslice_and1_en = and_gate(not_gate(self.cmd_rol) & not_gate(self.cmd_ror))
        bitslice_rol_en = self.cmd_rol
        bitslice_ror_en = self.cmd_ror
        bitslice_cout_0_n = or_gate(self.cmd_add, self.cmd_nor)
        bitslice_cout_1 = self.cmd_nor

        for i in range(data_size):
            bitslice = Board_AluBitSlice()
            # register a name for this slice by adding it as an attribute
            #setattr(self, f"bitslice_{i}", bitslice)
            scope_table = self._impl.netlist.symbol_table[self._impl._true_module]
            scope_table.add_hard_symbol(bitslice, f"bitslice_{i}")
            alu_array.append(bitslice)
            bitslice.a_in <<= self.a_in[i]
            bitslice.b_in <<= self.b_in[i]
            #if i == 0:
            #    bitslice.c_in <<= self.c_in
            #else:
            #    bitslice.c_in <<= carry_chain[i-1]
            bitslice.c_in <<= c_chain
            bitslice.inv_a_in <<= self.inv_a_in
            bitslice.inv_a_in_n <<= inv_a_in_n
            bitslice.inv_b_in <<= self.inv_b_in
            bitslice.inv_b_in_n <<= inv_b_in_n

# ADD:   and_en_n=1 or_en_n=0 rol_en=0 ror_en=0 cout_0=0 cout_1=0
# XOR:   and_en_n=X or_en_n=0 rol_en=0 ror_en=0 cout_0=1 cout_1=0 c_in=0
# NOR:   and_en_n=0 or_en_n=X rol_en=0 ror_en=0 cout_0=0 cout_1=1 c_in=1
# NAND:  and_en_n=X or_en_n=1 rol_en=0 ror_en=0 cout_0=1 cout_1=0 c_in=0
# ROL:   and_en_n=X or_en_n=1 rol_en=1 ror_en=0 cout_0=1 cout_1=0 c_in=0 a_in=X b_in=0
# ROR:   and_en_n=X or_en_n=1 rol_en=0 ror_en=1 cout_0=1 cout_1=0 c_in=0 a_in=X b_in=0

            bitslice.nand_en  <<= bitslice_nand_en
            bitslice.nor_en_n <<= bitslice_nor_en_n
            bitslice.and1_en  <<= bitslice_and1_en
            bitslice.rol_en   <<= bitslice_rol_en
            bitslice.ror_en   <<= bitslice_ror_en
            bitslice.cout_0_n <<= bitslice_cout_0_n
            bitslice.cout_1   <<= bitslice_cout_1

            self.o_out[i] <<= bitslice.o_out
            #carry_chain[i] <<= bitslice.c_out
            c_chain = bitslice.c_out
            carry_chain[i] <<= c_chain

        # Now that we have all the slices, we can hook up the ROL/ROR chains
        for i, bitslice in enumerate(alu_array):
            bitslice.a_prev_n <<= alu_array[(i-1) % data_size].a_n_out
            bitslice.a_next_n <<= alu_array[(i+1) % data_size].a_n_out

        del bitslice # clean up the namespace a little

        self.c_out <<= c_chain ^ (self.inv_a_in | self.inv_b_in)
        self.z_out <<= ~or_gate(*self.o_out)
        self.s_out <<= self.o_out[15]
        # overflow for now is only valid for a_minus_b (which is what all the predicates use)
        # See https://en.wikipedia.org/wiki/Overflow_flag for details
        minuend_msb = self.a_in[15] #Select(self.inv_b_in, self.b_in[15], self.a_in[15])
        self.v_out <<= (self.a_in[15] != self.b_in[15]) & (minuend_msb != self.o_out[15])


class DataPath(Module):
    clk = ClkPort()
    rst = RstPort()
    interrupt = Input(logic)

    bus_d_out = Output(DataType)
    bus_d_in = Input(DataType)
    bus_a = Output(DataType)

    l_bus_a_ld = Input(logic)
    l_bus_d_ld = Input(logic)
    l_alu_result_ld = Input(logic)
    l_pc_ld = Input(logic)
    l_sp_ld = Input(logic)
    l_r0_ld = Input(logic)
    l_r1_ld = Input(logic)
    l_inst_ld = Input(logic)

    l_bus_d_load_bus_d = Input(logic)
    l_bus_d_load_alu_result = Input(logic)
    l_bus_d_load_l_alu_result = Input(logic)

    alu_a_select_pc = Input(logic)
    alu_a_select_sp = Input(logic)
    alu_a_select_r0 = Input(logic)
    alu_a_select_r1 = Input(logic)
    alu_a_select_zero = Input(logic)
    alu_a_select_int_stat = Input(logic)
    alu_a_select_l_bus_d = Input(logic)

    # ALU B input is zero if none of these signals are asserted.
    # So there's not 'alu_b_select_zero' signal.
    alu_b_select_immed = Input(logic)
    alu_b_select_one = Input(logic)
    alu_b_select_l_bus_d = Input(logic)
    alu_b_select_l_bus_a = Input(logic)

    alu_cmd_add   = Input(logic) # 1-hot encoded command code signals
    alu_cmd_nor   = Input(logic) # ...
    alu_cmd_nand  = Input(logic) # ...
    alu_cmd_xor   = Input(logic) # ...
    alu_cmd_ror   = Input(logic) # ...
    alu_cmd_rol   = Input(logic) # ...

    alu_inv_a_in = Input(logic)
    alu_inv_b_in = Input(logic)

    intdis = Input(logic)
    fetch_av = Input(logic) # Access violation during instruction fetch: don't latch the (undriven) bus into the instruction register

    alu_c_in = Input(logic)
    alu_c_out = Output(logic)
    alu_z_out = Output(logic)
    alu_s_out = Output(logic)
    alu_v_out = Output(logic)

    inst_field_opcode = Output(Unsigned(4))
    inst_field_d   = Output(logic)
    inst_field_opb = Output(Unsigned(3))
    inst_field_opa = Output(Unsigned(2))

    serve_interrupt = Output(logic)

    # MMU signals
    logical_addr = Output(DataType)
    physical_addr = Input(DataType)

    def body(self):
        # The 8 latches we have in our system
        l_bus_a = HighLatch()
        l_bus_d = HighLatch()
        l_alu_result = HighLatch()
        l_pc = HighLatch()
        l_sp = HighLatch()
        l_r0 = HighLatch()
        l_r1 = HighLatch()
        l_inst = HighLatch()
        inst = Wire(DataType)

        alu_a_in = Wire()
        alu_b_in = Wire()
        alu_result = Wire()

        inst <<= l_inst.output_port
        immed = Wire(Unsigned(16))
        # Sign-extend the immediate field to 16 bits
        immed_sign = inst[IMMED_OFS+IMMED_SIZE-1]
        immed <<= concat(
            immed_sign, immed_sign, immed_sign, immed_sign,
            immed_sign, immed_sign, immed_sign, immed_sign,
            immed_sign, immed_sign, inst[IMMED_OFS+IMMED_SIZE-1:IMMED_OFS]
        )
        self.inst_field_opcode <<= inst[OPCODE_OFS+OPCODE_SIZE-1:OPCODE_OFS]
        self.inst_field_d <<= inst[D_OFS+D_SIZE-1:D_OFS]
        self.inst_field_opb <<= inst[OPB_OFS+OPB_SIZE-1:OPB_OFS]
        self.inst_field_opa <<= inst[OPA_OFS+OPA_SIZE-1:OPA_OFS]

        alu = Alu()
        alu_result <<= alu.o_out
        self.alu_c_out <<= alu.c_out
        self.alu_z_out <<= alu.z_out
        self.alu_s_out <<= alu.s_out
        self.alu_v_out <<= alu.v_out
        alu.a_in <<= alu_a_in
        alu.b_in <<= alu_b_in
        alu.cmd_add <<= self.alu_cmd_add
        alu.cmd_nor <<= self.alu_cmd_nor
        alu.cmd_nand <<= self.alu_cmd_nand
        alu.cmd_xor <<= self.alu_cmd_xor
        alu.cmd_ror <<= self.alu_cmd_ror
        alu.cmd_rol <<= self.alu_cmd_rol
        alu.inv_a_in <<= self.alu_inv_a_in
        alu.inv_b_in <<= self.alu_inv_b_in
        alu.c_in <<= self.alu_c_in

        l_bus_a.latch_port <<= self.l_bus_a_ld
        l_bus_d.latch_port <<= self.l_bus_d_ld
        l_alu_result.latch_port <<= self.l_alu_result_ld
        l_pc.latch_port <<= self.l_pc_ld
        l_sp.latch_port <<= self.l_sp_ld
        l_r0.latch_port <<= self.l_r0_ld
        l_r1.latch_port <<= self.l_r1_ld
        l_inst.latch_port <<= self.l_inst_ld # includes reset, see Sequencer
        l_inst.reset_port <<= 0

        # Add MMU into the address path
        self.logical_addr <<= alu_result
        l_bus_a.input_port <<= self.physical_addr

        l_bus_d.input_port <<= or_gate(
            and_gate(repeat(self.l_bus_d_load_bus_d, DataWidth), self.bus_d_in),
            and_gate(repeat(self.l_bus_d_load_alu_result, DataWidth), alu_result),
            and_gate(repeat(self.l_bus_d_load_l_alu_result, DataWidth), l_alu_result.output_port)
        )
        l_alu_result.input_port <<= alu_result
        l_pc.input_port <<= l_alu_result.output_port
        l_sp.input_port <<= l_alu_result.output_port
        l_r0.input_port <<= l_alu_result.output_port
        l_r1.input_port <<= l_alu_result.output_port

        serve_interrupt = and_gate(not_gate(self.intdis), self.interrupt)
        self.serve_interrupt <<= serve_interrupt
        # On a faulting fetch the bus isn't driven. Instead of latching whatever is on it, we load the interrupt instruction.
        # It has no effect: the access violation cancels its bus cycles and register update, and SWAPI doesn't change INTDIS
        # in user mode. The interrupt itself is taken at the next instruction boundary with the saved PC pointing past the
        # faulting address.
        int_inst_sel = or_gate(serve_interrupt, self.fetch_av)
        int_inst_sel_n = not_gate(int_inst_sel)

        # We're creating the input mux for the instruction latch. This is highly optimized because the only alternatives to bus_d
        # are constants. So, we examine them bit-by-bit and generate the most optimal logic. We are also careful about priorities:
        # if both reset and interrupt are asserted, reset takes priority.
        assert (INST_SWAP ^ INST_MOV).bit_count() == 1, "INST_MOV and INST_SWAP should differ in one bit only. Review instruction codes!"
        rst_inst = (INST_MOV  << OPCODE_OFS) | (DEST_REG << D_OFS) | (OPB_MEM_IMMED << OPB_OFS) | (OPA_PC << OPA_OFS) | (0 << IMMED_OFS)
        int_inst = (INST_SWAP << OPCODE_OFS) | (DEST_REG << D_OFS) | (OPB_MEM_IMMED << OPB_OFS) | (OPA_PC << OPA_OFS) | (1 << IMMED_OFS)
        int_or_reset = or_gate(int_inst_sel, self.rst)
        rst_n = not_gate(self.rst)
        int_or_reset_n = not_gate(int_or_reset)
        l_inst_input = Wire(DataType)
        # TODO: not sure what the iteration order is: is it MSB or LSB first? At any rate, since the instructions at the moment are symmetrical,
        #       it doesn't matter.
        for idx, (l_inst_bit, bus_d_in_bit) in enumerate(zip(l_inst_input, self.bus_d_in)):
            rst_inst_bit = (rst_inst >> idx) & 1
            int_inst_bit = (int_inst >> idx) & 1
            if rst_inst_bit == int_inst_bit:
                if rst_inst_bit == 0:
                    # The alternate bit is 0, we can get away with an AND gate
                    l_inst_bit <<= and_gate(int_or_reset_n, bus_d_in_bit)
                else:
                    # Alternate bit is 1, this is an OR gate
                    l_inst_bit <<= or_gate(int_or_reset, bus_d_in_bit)
            else:
                # Reset and interrupts are different, we'll have to be more considerate
                if int_inst_bit == 1:
                    int_or_inst = or_gate(int_inst_sel, bus_d_in_bit)
                else:
                    int_or_inst = and_gate(int_inst_sel_n, bus_d_in_bit)
                if rst_inst_bit == 1:
                    l_inst_bit <<= or_gate(self.rst, int_or_inst)
                else:
                    l_inst_bit <<= and_gate(rst_n, int_or_inst)
        del rst_inst_bit, int_inst_bit, l_inst_bit, bus_d_in_bit, int_or_inst
        l_inst.input_port <<= l_inst_input

        # This is the readable implementation:
        #l_inst.input_port <<= SelectFirst(
        #    serve_interrupt | self.rst, (Select(self.rst, INST_SWAP, INST_MOV) << OPCODE_OFS) | (DEST_REG << D_OFS) | (OPB_MEM_IMMED << OPB_OFS) | (OPA_PC << OPA_OFS) | ((~self.rst) << IMMED_OFS),
        #    default_port = self.bus_d_in
        #)

        # The A input mux: four 4-bit 5-way mux boards (Board_Mux5x4), one gate level from the select latches to the ALU.
        # The select for zero has no data. INT_STAT (bits 1:0) is a sixth source: on the low board it shares the
        # l_bus_d leg, selected by a gate in front of the mux (both are stable long before they're selected), and
        # that leg's select is tied high.
        int_stat = concat(self.intdis, self.interrupt)
        low_leg = or_gate(
            and_gate(repeat(self.alu_a_select_l_bus_d, 4), l_bus_d.output_port[3:0]),
            and_gate(repeat(self.alu_a_select_int_stat, 4), concat(0, 0, int_stat)),
        )
        a_mux_out = []
        for b in range(DataWidth // 4):
            m = Board_Mux5x4()
            bits = slice(b * 4 + 3, b * 4)
            m.d0 <<= l_pc.output_port[bits]
            m.d1 <<= l_sp.output_port[bits]
            m.d2 <<= l_r0.output_port[bits]
            m.d3 <<= l_r1.output_port[bits]
            m.s0 <<= self.alu_a_select_pc
            m.s1 <<= self.alu_a_select_sp
            m.s2 <<= self.alu_a_select_r0
            m.s3 <<= self.alu_a_select_r1
            if b == 0:
                m.d4 <<= low_leg
                m.s4 <<= 1
            else:
                m.d4 <<= l_bus_d.output_port[bits]
                m.s4 <<= self.alu_a_select_l_bus_d
            a_mux_out.append(m.y)
        alu_a_in <<= concat(*reversed(a_mux_out))
        alu_b_in <<= or_gate(
            and_gate(repeat(self.alu_b_select_immed, DataWidth), immed),
            and_gate(repeat(self.alu_b_select_one, DataWidth), 1),
            and_gate(repeat(self.alu_b_select_l_bus_d, DataWidth), l_bus_d.output_port),
            and_gate(repeat(self.alu_b_select_l_bus_a, DataWidth), l_bus_a.output_port),
        )

        self.bus_d_out <<= l_bus_d.output_port
        self.bus_a <<= l_bus_a.output_port

### TODO: there's a huge issue here!!! Any latch load signal with glitches is highly problematic!!!!
class Sequencer(Module):
    clk = ClkPort()
    # The complement of clk, from a separate output of the clock generator: it falls shortly *before* clk rises and
    # rises shortly after clk falls (non-overlapping). See the note on latch enables in body().
    clk_n = Input(logic)
    # Rises about 70 ns after clk and falls about 70 ns after clk_n rises (another output of the clock generator).
    # Only the address latch uses it, see l_bus_a_ld.
    clk_2 = Input(logic)
    rst = RstPort()

    interrupt = Input(logic)
    exception = Input(logic)

    bus_wr = Output(logic)
    bus_rd = Output(logic)

    l_bus_a_ld =      Output(logic)
    l_bus_d_ld =      Output(logic)
    l_alu_result_ld = Output(logic)
    l_pc_ld =         Output(logic)
    l_sp_ld =         Output(logic)
    l_r0_ld =         Output(logic)
    l_r1_ld =         Output(logic)
    l_inst_ld =       Output(logic)
    inst_load =       Output(logic)
    phase_fault =     Output(logic)
    l_interrupt_ld =  Output(logic)


    l_bus_d_load_bus_d =        Output(logic)
    l_bus_d_load_alu_result =   Output(logic)
    l_bus_d_load_l_alu_result = Output(logic)

    alu_a_select_pc       = Output(logic)
    alu_a_select_sp       = Output(logic)
    alu_a_select_r0       = Output(logic)
    alu_a_select_r1       = Output(logic)
    alu_a_select_zero     = Output(logic)
    alu_a_select_int_stat = Output(logic)
    alu_a_select_l_bus_d  = Output(logic)

    alu_b_select_immed   = Output(logic)
    alu_b_select_one     = Output(logic)
    alu_b_select_l_bus_d = Output(logic)
    alu_b_select_l_bus_a = Output(logic)

    alu_cmd_add  =   Output(logic) # 1-hot encoded command code signals
    alu_cmd_nor  =   Output(logic) # ...
    alu_cmd_nand =   Output(logic) # ...
    alu_cmd_xor  =   Output(logic) # ...
    alu_cmd_ror  =   Output(logic) # ...
    alu_cmd_rol  =   Output(logic) # ...
    alu_inv_a =      Output(logic)
    alu_inv_b =      Output(logic)

    intdis =  Output(logic)

    alu_c_in =  Output(logic)
    alu_c_out = Input(logic)
    alu_z_out = Input(logic)
    alu_s_out = Input(logic)
    alu_v_out = Input(logic)

    inst_field_opcode = Input(Unsigned(4))
    inst_field_d      = Input(logic)
    inst_field_opb    = Input(Unsigned(3))
    inst_field_opa    = Input(Unsigned(2))

    serve_interrupt = Input(logic)

    # MMU interface
    opb_is_mem_ref = Output(logic)
    # MMU interface for access violations, see Mmu
    fetch_req = Output(logic)
    operand_req = Output(logic)
    fetch_precheck = Output(logic)
    operand_precheck = Output(logic)
    # Which bus read the address latch is to receive next: the fetch (phases 5 and 0) or the operand read (phases 1 to 4)
    fetch_side = Output(logic)
    block_fetch = Input(logic)
    block_operand = Input(logic)
    # INTDIS as it will be for the next instruction fetch. Differs from intdis only between phase 5 of an
    # SWAPI and phase 1 of the following instruction.
    fetch_intdis = Output(logic)
    user_mode = Input(logic)

    def body(self):
        # Latch enables
        # ==============
        # (l_bus_a is the exception, see there.)
        # The phase register changes when clk rises. Every latch enable that is decoded from the phase (or from anything
        # that changes with it) is ANDed with clk_n, so a latch is only open in the second half of its phase and every
        # latch closes at the same, well-defined edge: when clk_n falls, just before clk rises and the phase changes.
        # Without this, a latch would close whenever its decoded enable happened to fall, which can be well after the
        # next phase has started changing its input. In the first half of a phase, while clk_n is low, the phase decode
        # settles, so the enables open glitch-free when clk_n rises.
        def gated(enable):
            return clk_gate(enable, self.clk_n)

        # State
        update_reg = Wire(logic)
        update_mem = Wire(logic)
        l_skip = HighLatch()
        l_intdis_prev = HighLatch()
        l_intdis = HighLatch()
        l_was_branch = HighLatch()
        l_int_cycle = HighLatch()

        inst_group_decoder = Board_OneHotDecode()
        inst_group_decoder.input_port <<= self.inst_field_opcode[3:2]
        inst_is_predicate = inst_group_decoder.decode(INST_GROUP_PREDICATE)
        inst_is_not_predicate = not_gate(inst_is_predicate)
        inst_is_unary = inst_group_decoder.decode(INST_GROUP_UNARY)
        inst_is_not_unary = not_gate(inst_is_unary)

        opcode_decoder = Board_OneHotDecode()
        opcode_decoder.input_port <<= self.inst_field_opcode

        inst_is_INST_SWAP  = opcode_decoder.decode(INST_SWAP)
        inst_is_INST_OR    = opcode_decoder.decode(INST_OR)
        inst_is_INST_AND   = opcode_decoder.decode(INST_AND)
        inst_is_INST_XOR   = opcode_decoder.decode(INST_XOR)
        inst_is_INST_ADD   = opcode_decoder.decode(INST_ADD)
        inst_is_INST_SUB   = opcode_decoder.decode(INST_SUB)
        inst_is_INST_ISUB  = opcode_decoder.decode(INST_ISUB)
        inst_is_INST_ROR   = opcode_decoder.decode(INST_ROR)
        inst_is_INST_ROL   = opcode_decoder.decode(INST_ROL)
        inst_is_INST_MOV   = opcode_decoder.decode(INST_MOV)
        inst_is_INST_ISTAT = opcode_decoder.decode(INST_ISTAT)
        inst_is_INST_EQ    = opcode_decoder.decode(INST_EQ)
        inst_is_INST_LTU   = opcode_decoder.decode(INST_LTU)
        inst_is_INST_LTS   = opcode_decoder.decode(INST_LTS)
        inst_is_INST_LES   = opcode_decoder.decode(INST_LES)

        inst_is_not_INST_SWAP = not_gate(inst_is_INST_SWAP)
        inst_is_not_INST_MOV   = not_gate(inst_is_INST_MOV)
        inst_is_not_INST_ISTAT = not_gate(inst_is_INST_ISTAT)

        inst_field_d_n = not_gate(self.inst_field_d)

        # The phase counter is one-hot: bit k of the phase register is phase k, so no decoder sits between the register
        # and the logic. At every phase change exactly one bit falls and one rises, so a signal made of terms that
        # each AND one phase bit (uninverted) with qualifiers steady across the change can't pulse while it should
        # stay low (a binary count switches up to three bits at once and its decode may pass through other phases).
        # Master-slave: the master (l_phase_next) loads the next phase while clk_n is high, the register follows it
        # while clk is high.
        phase = Wire(Unsigned(6))
        l_phase = HighLatch()
        l_phase_next = HighLatch()
        l_phase.latch_port <<= self.clk
        l_phase_next.latch_port <<= self.clk_n
        l_phase.input_port <<= l_phase_next.output_port
        l_phase.reset_value_port <<= 1 << 1          # held in phase 1 during reset, going to phase 2
        l_phase_next.reset_value_port <<= 1 << 2
        phase <<= l_phase.output_port
        phase0 = phase[0]    # Instruction fetch
        phase1 = phase[1]    # Doesn't matter, latch is disabled
        phase2 = phase[2]    # Data fetch, capture it for write-back
        phase3 = phase[3]    # SWAP: l_bus_d into l_alu_result; memory destination: execute into l_alu_result
        phase4 = phase[4]    # Execute (SWAP: the register into l_bus_d; memory destination: copy to l_bus_d)
        phase5 = phase[5]    # Capture ALU result for result write-back
        phase_0_to_4 = or_gate(phase0, phase1, phase2, phase3, phase4)

        self.opb_is_mem_ref <<= self.inst_field_opb[2] != OPB_CLASS_IMM
        opb_is_imm_ref = not_gate(self.opb_is_mem_ref)
        # A memory destination (other than SWAP): an ALU instruction whose result is written back to memory.
        # These execute in phase 3, into l_alu_result, and copy the result to l_bus_d in phase 4. l_bus_d can't
        # load the ALU's output directly, as other instructions do with l_alu_result: it holds the memory operand
        # the ALU is computing from, and the result would race around the loop while the latch is open.
        mem_dest = and_gate(inst_is_not_INST_SWAP, inst_is_not_predicate, self.opb_is_mem_ref, self.inst_field_d)
        # We skip over phase 3 for anything but SWAP and memory destinations
        do_phase3 = Wire(logic)
        #####
        ##### do_phase3 can be safely tied high (by a jumper) to make every instruction execute in 6 phases
        #####
        do_phase3 <<= update_mem
        #do_phase3 <<= 1
        # The ring: 0 -> 1 -> 2 -> (3) -> 4 -> 5 -> 0. It corrects itself: phase 0 follows when none of bits 0-4 is
        # set (in a valid state, exactly when phase 5 is), so with no bit set the ring restarts at phase 0, and extra
        # ones shift out through bit 5 without being replaced, within 6 phases.
        # Here we could introduce wait-states by holding the phase while external waitstates are requested:
        #  wait_state = (self.bus_rd | self.bus_wr) & self.bus_wait
        #  next_k = phase_k & wait_state | (the term below) & ~wait_state
        l_phase_next.input_port <<= concat(
            phase4,                                         # 5
            or_gate(phase3, and_gate(phase2, ~do_phase3)),  # 4
            and_gate(phase2, do_phase3),                    # 3
            phase1,                                         # 2
            phase0,                                         # 1
            not_gate(phase_0_to_4),                         # 0
        )

        # A phase counter fault (none or more than one bit set): in a valid state phase 5 is set exactly when none of
        # bits 0-4 is. No bit set is seen at once; with several, the leading one reaches bit 5 while another is still
        # in bits 0-4 (except two that merge into phase 4, which heals by itself). The test glitches while the phase
        # changes, so it is sampled while clk_n is high, into an RS flop that only the CPU reset clears: the fault
        # stays visible on phase_fault after the ring has corrected itself. During reset the register and the master
        # hold valid phases, so the flop is never set while it is cleared.
        phase_bad = or_gate(and_gate(phase5, phase_0_to_4), and_gate(not_gate(phase5), not_gate(phase_0_to_4)))
        phase_fault_flop = RSFlop()
        phase_fault_flop.s <<= gated(phase_bad)         # clk_n on the last gate, like the latch enables
        phase_fault_flop.r <<= self.rst
        self.phase_fault <<= phase_fault_flop.q

        # Early decode: signals decoded from the *next* phase (the phase master, l_phase_next) during the second half of
        # the previous phase, and held in latches that are open while clk is high, i.e. in the first half of the phase
        # they are for. Their inputs come from latches that only change while clk_n is high (the phase master, l_inst,
        # l_skip, ...), so the pair acts as a master-slave flop: the signal changes once, at the start of the phase,
        # instead of rippling (and glitching) through the phase decode after the phase changes. Used for the ALU
        # controls, and for everything that must not glitch while a phase starts: the address latch's phase term
        # (it opens with clk_2, before the phase decode settles) and the MMU's bus requests (they set an RS flop).
        next_phase = l_phase_next.output_port      # one-hot, like the register: bit k is the next phase being k

        update_mem <<= or_gate(
            # Swap always updates mem
            inst_is_INST_SWAP,
            # Not a predicate instruction --> field D determines if we write to memory
            mem_dest
        )
        update_reg <<= and_gate(
            or_gate(
                # Swap always updates reg
                inst_is_INST_SWAP,
                # Not a predicate instruction --> field D determines if we write to registers
                and_gate(inst_is_not_predicate, inst_field_d_n)
            ),
            not_gate(self.exception) # If there's an exception, we prevent register updates. NOTE: this assumes exceptions auto-clear once the handler is entered.
        )

        l_int_cycle.input_port <<= SelectOne(
            phase0, self.serve_interrupt,
            phase1, 0,
            phase2, 0,
            phase3, 0,
            phase4, 0,
            phase5, 0,
        )
        l_int_cycle.latch_port <<= gated(phase0) # Captured at the fetch, held for the whole instruction
        # 1 out of reset: reset holds the CPU in phase 1, and this keeps that phase's write-back strobe off (see bus_wr).
        # The latch next loads in phase 0, so the 1 lasts until the first fetch.
        l_int_cycle.reset_value_port <<= 1

        not_serve_interrupt = not_gate(self.serve_interrupt)

        # The bus strobes and requests aren't gated with rst: on the backplane each board leaves reset at its own time,
        # and a strobe gate released before the latches it reads would act on a partly reset state. The reset state
        # keeps them off by itself instead: the phase register holds phase 1 (no read, no request) and l_int_cycle's 1
        # blocks phase 1's write-back. On release the register moves to phase 2 and the reset instruction's operand read
        # starts. The rst left on gates (the instruction latch's reset instruction and enable, int_dis_next, the
        # phase_fault clear) only acts in the second half of a phase, by when every board has left reset.
        self.bus_wr <<= SelectOne(
            phase0, 0,
            phase1, ~l_int_cycle.output_port & ~self.block_fetch,     # No write-back of a read that wasn't done
            phase2, 0,
            phase3, 0, # SWAP-only cycle
            phase4, 0,
            phase5, self.opb_is_mem_ref & ~self.block_operand,
        )

        # Reads that would be access violations are never started (see Mmu). The blocking signals are latched in the preceding
        # phase, so they are stable when the phase starts and the strobe doesn't glitch.
        # The requests set the MMU's access-violation RS flop (with the blocking signals), so they must not glitch while
        # the phase changes: one phase bit each, ANDed with a qualifier that is steady through the phase.
        # serve_interrupt only changes in the second half of phase 5 (l_interrupt) and in phase 1 (l_intdis_prev), and
        # opb_is_mem_ref in phase 0 (l_inst).
        self.fetch_req <<= and_gate(phase0, not_serve_interrupt)
        self.operand_req <<= and_gate(phase2, self.opb_is_mem_ref)
        # Ungated: it only switches at the start of phases 1 and 5, while the address latch is closed
        self.fetch_side <<= or_gate(phase5, phase0)
        self.bus_rd <<= SelectOne(
            phase0, not_serve_interrupt & ~self.block_fetch,
            phase1, 0,
            phase2, self.opb_is_mem_ref & ~self.block_operand,
            phase3, 0, # SWAP-only cycle
            phase4, 0,
            phase5, 0,
        )

        # The address latch passes the address through to the memory, so it must open early in phases 0 and 2, not only
        # when clk_n rises. clk_2 | clk_n is high from about 70 ns after clk rises until clk_n falls: the latch opens
        # early and still closes with the others, before the phase changes. The phase term must settle before clk_2
        # rises, so it is decoded early, into a latch of its own: from the phase register, phase0 | phase2 settled
        # after clk_2 rose (those bits drive heavy loads). The clocks are combined in the gate itself (ClkGate2, one
        # AO22): with an OR of the clocks in front of an AND, the enable closed so late after clk_n fell that the early
        # term, rising at the next phase start, could reopen it briefly.
        self.l_bus_a_ld <<= clk_gate2(early(or_gate(next_phase[0], next_phase[2]), self.clk), self.clk_n, self.clk_2)

        self.l_bus_d_ld <<= gated(SelectOne(
            phase0, 1,
            phase1, 0,
            phase2, 1,
            phase3, 0, # SWAP cycle: in here we put l_bus_d into l_alu_result
            phase4, update_mem,
            phase5, 0,
        ))

        self.l_bus_d_load_bus_d <<= SelectOne(
            phase0, 1, # Instruction fetch, capture it for write-back
            phase1, 0, # Doesn't matter, latch is disabled
            phase2, 1, # Data fetch, capture it for write-back
            phase3, 0, # SWAP cycle: Doesn't matter, latch is disabled
            phase4, 0, # Capture ALU result
            phase5, 0  # Capture ALU result for result write-back
        )
        self.l_bus_d_load_alu_result <<= SelectOne(
            phase0, 0, # Instruction fetch, capture it for write-back
            phase1, 0, # Doesn't matter, latch is disabled
            phase2, 0, # Data fetch, capture it for write-back
            phase3, 0, # SWAP cycle: Doesn't matter, latch is disabled
            phase4, inst_is_INST_SWAP, # Capture the register SWAP writes to memory
            phase5, 0  # Doesn't matter, latch is disabled
        )
        self.l_bus_d_load_l_alu_result <<= SelectOne(
            phase0, 0,
            phase1, 0,
            phase2, 0,
            phase3, 0,
            phase4, inst_is_not_INST_SWAP, # Memory destination: copy the result, computed in phase 3
            phase5, 0
        )

        self.l_alu_result_ld <<= gated(SelectOne(
            phase0, 1,
            phase1, 0,
            phase2, 0,
            phase3, 1, # SWAP: the memory value; memory destination: the result
            phase4, not_gate(update_mem), # Capture the result, except where phase 3 did (l_bus_d copies it in phase 4)
            phase5, 0,
        ))

        # The instruction latch also loads the forced reset instruction: reset goes inside the clock gate, not after it,
        # so the latch closes with the other gated enables (clocks run during reset)
        self.l_inst_ld <<= gated(or_gate(phase0, self.rst))
        self.inst_load <<= gated(phase0)
        # The ALU computes the next bus address one phase before it's used: the next PC in phase 5 and the operand in phase 1
        self.fetch_precheck <<= gated(phase5)
        self.operand_precheck <<= gated(phase1)
        self.l_interrupt_ld <<= gated(phase5)

        opa_decoder = Board_OneHotDecode()
        opa_decoder.input_port <<= self.inst_field_opa
        opa_is_pc = opa_decoder.decode(OPA_PC)
        opa_is_sp = opa_decoder.decode(OPA_SP)
        opa_is_r0 = opa_decoder.decode(OPA_R0)
        opa_is_r1 = opa_decoder.decode(OPA_R1)

        is_branch = update_reg & opa_is_pc
        l_was_branch.input_port <<= is_branch
        l_was_branch.latch_port <<= gated(phase5)

        ld_target = and_gate(phase5, update_reg)
        self.l_sp_ld <<= gated(ld_target & opa_is_sp)
        self.l_r0_ld <<= gated(ld_target & opa_is_r0)
        self.l_r1_ld <<= gated(ld_target & opa_is_r1)

        opb_base_decode = Board_OneHotDecode()
        inst_field_opb_base = self.inst_field_opb[OPB_BASE_SIZE+OPB_BASE_OFS-1:OPB_BASE_OFS]
        opb_base_decode.input_port <<= inst_field_opb_base
        opb_base = SelectOne(
            opb_base_decode.decode(OPB_IMMED_PC & OPB_BASE_MASK),      AluASelect.pc,
            opb_base_decode.decode(OPB_IMMED_SP & OPB_BASE_MASK),      AluASelect.sp,
            opb_base_decode.decode(OPB_IMMED_R0 & OPB_BASE_MASK),      AluASelect.r0,
            opb_base_decode.decode(OPB_IMMED    & OPB_BASE_MASK),      AluASelect.zero,
        )
        opa_reg = SelectOne(
            opa_is_pc, AluASelect.pc,
            opa_is_sp, AluASelect.sp,
            opa_is_r0, AluASelect.r0,
            opa_is_r1, AluASelect.r1,
        )
        move_to_reg =   and_gate(inst_is_INST_MOV, inst_field_d_n)
        move_to_reg_n = and_gate(not_gate(move_to_reg), inst_is_not_INST_ISTAT)
        dst_is_memory = and_gate(move_to_reg_n, self.inst_field_d, inst_is_not_INST_MOV)
        dst_is_reg =    and_gate(move_to_reg_n, or_gate(inst_field_d_n, inst_is_INST_MOV))
        opa_select = EnumNet(AluASelect)(or_gate(
            and_gate(repeat(inst_is_not_unary, 3), opa_reg),
            and_gate(repeat(inst_is_unary, 3),
                or_gate(
                    and_gate(repeat(inst_is_INST_ISTAT, 3), AluASelect.int_stat),
                    and_gate(repeat(move_to_reg,3), AluASelect.zero),
                    and_gate(repeat(dst_is_memory,3), AluASelect.l_bus_d),
                    and_gate(repeat(dst_is_reg,3), opa_reg)
                )
            )
        ))

        # Old implementation kept for documentation purposes
        #opa_select = Select(
        #    inst_is_unary,
        #    # Binary and predicate group
        #    opa_reg,
        #    # Unary group select operand based on 'D' bit
        #    Select(
        #        inst_is_INST_ISTAT,
        #        # Not ISTAT
        #        Select(
        #            inst_is_INST_MOV & inst_field_d_n,
        #            # Not move or move to memory
        #            Select(and_gate(self.inst_field_d, inst_is_not_INST_MOV),
        #                # register source and destination
        #                opa_reg,
        #                AluASelect.l_bus_d
        #            ),
        #            # Move to register
        #            AluASelect.zero
        #        ),
        #        # ISTAT
        #        AluASelect.int_stat
        #    ),
        #)

        # B is zero when executing SWAP, MOV to memory and ISTAT (the status alone, to a register or to memory; the
        # operand field only names the destination)
        alu_b_is_zero_for_exec = or_gate(inst_is_INST_SWAP, and_gate(inst_is_INST_MOV, self.inst_field_d), inst_is_INST_ISTAT)
        alu_b_is_ref_for_exec = not_gate(alu_b_is_zero_for_exec)
        alu_b_is_mem_ref_for_exec = and_gate(alu_b_is_ref_for_exec, self.opb_is_mem_ref)
        alu_b_is_imm_ref_for_exec = and_gate(alu_b_is_ref_for_exec, opb_is_imm_ref)


        # Let's figure out what the ALU should do and on what for each cycle.
        #
        # The ALU controls are decoded early, from the phase master (see early() and the early decode note above).

        def alu_controls(phase0, phase1, phase2, phase3, phase4, phase5):
            # The instruction executes in phase 3 for memory destinations, in phase 4 otherwise. (SWAP passes l_bus_d
            # through in phase 3 and executes in phase 4; in phase 4 of a memory destination the ALU's result isn't used.)
            ex = or_gate(and_gate(phase3, mem_dest), and_gate(phase4, not_gate(mem_dest)))
            c_alu_cmd_nor   = and_gate(ex, inst_is_INST_AND)
            c_alu_cmd_nand  = and_gate(ex, inst_is_INST_OR)
            c_alu_cmd_xor   = and_gate(ex, inst_is_INST_XOR)
            c_alu_cmd_ror   = and_gate(ex, inst_is_INST_ROR)
            c_alu_cmd_rol   = and_gate(ex, inst_is_INST_ROL)
            c_alu_cmd_add   = not_gate(or_gate(
                c_alu_cmd_nor,
                c_alu_cmd_nand,
                c_alu_cmd_xor,
                c_alu_cmd_ror,
                c_alu_cmd_rol,
            ))

            c_alu_inv_a = and_gate(ex, or_gate(
                inst_is_INST_OR,
                inst_is_INST_AND,
                inst_is_INST_ISUB,
            ))
            c_alu_inv_b = and_gate(ex, or_gate(
                inst_is_INST_OR,
                inst_is_INST_AND,
                inst_is_INST_SUB,
                inst_is_predicate
            ))
            c_alu_c_in = or_gate(
                and_gate(phase0, ~l_was_branch.output_port),
                and_gate(ex, or_gate(
                    inst_is_INST_AND,
                    inst_is_INST_SUB,
                    inst_is_INST_ISUB,
                    inst_is_predicate,
                    and_gate(inst_is_INST_SWAP, opa_is_pc, not_gate(l_int_cycle.output_port))
                )),
                and_gate(phase5, ~is_branch)
            )

            alu_a_select = SelectOne(
                phase0, AluASelect.pc,   # increment PC or do nothing (i.e. adding 0)
                phase1, opb_base,   # compute opb offset
                phase2, opb_base,   # compute opb offset
                phase3, Select(mem_dest, AluASelect.l_bus_d, opa_select), # SWAP: pass l_bus_d; memory destination: execute
                phase4, opa_select, # execute instruction
                phase5, AluASelect.pc,   # increment PC or do nothing (i.e. adding 0)
            )

            alu_a_decode = Board_OneHotDecode()
            alu_a_decode.input_port <<= alu_a_select
            c_alu_a_select_pc       = alu_a_decode.decode(AluASelect.pc)
            c_alu_a_select_sp       = alu_a_decode.decode(AluASelect.sp)
            c_alu_a_select_r0       = alu_a_decode.decode(AluASelect.r0)
            c_alu_a_select_r1       = alu_a_decode.decode(AluASelect.r1)
            c_alu_a_select_zero     = alu_a_decode.decode(AluASelect.zero)
            c_alu_a_select_int_stat = alu_a_decode.decode(AluASelect.int_stat)
            c_alu_a_select_l_bus_d  = alu_a_decode.decode(AluASelect.l_bus_d)


            c_alu_b_select_immed = or_gate(phase1, phase2)
            c_alu_b_select_one = and_gate(l_skip.output_port, or_gate(phase0, phase5))
            c_alu_b_select_l_bus_d = and_gate(ex, alu_b_is_mem_ref_for_exec)
            c_alu_b_select_l_bus_a = and_gate(ex, alu_b_is_imm_ref_for_exec)
            return {k: v for k, v in locals().items() if k.startswith("c_alu_")}

        ctl = alu_controls(*(next_phase[i] for i in range(6)))

        # l_pc_ld: phase 1, and taken branches in phase 5. l_pc loads from l_alu_result in phase 1 (the current
        # instruction's address, computed in phase 0) and, for a taken branch, in phase 5 (the target, computed in phase
        # 4). l_alu_result doesn't load in phases 1, 2 and 5, so l_pc can be open for the whole of those phases: the ALU
        # then computes from the new PC from the start of the phase (the operand address in phase 1, the next fetch
        # address in phase 5) instead of from when clk_n rises. The enable is a first-half latch like the ALU controls:
        # one clean edge at the start of the phase and at the start of the next, no decode glitches. It closes at the
        # start of phases 2 and 0, while l_alu_result is still closed. l_pc must stay closed in phase 0 (the ALU
        # computes the fetch address from the old l_pc and l_alu_result loads it: a transparent loop) and in phases 3
        # and 4 (l_alu_result loads the instruction's results).
        # is_branch only depends on the instruction and on exception, which changes in phases 0 and 2 (an access
        # violation) or in the second half of phase 5 (a write to the MMU control or interrupt enable): it is stable
        # from phase 4, when this latch's input settles, to the end of its open first half in phase 5.
        self.l_pc_ld <<= early(or_gate(next_phase[1], and_gate(next_phase[5], is_branch)), self.clk)

        self.alu_cmd_nor <<= early(ctl['c_alu_cmd_nor'], self.clk)
        self.alu_cmd_nand <<= early(ctl['c_alu_cmd_nand'], self.clk)
        self.alu_cmd_xor <<= early(ctl['c_alu_cmd_xor'], self.clk)
        self.alu_cmd_ror <<= early(ctl['c_alu_cmd_ror'], self.clk)
        self.alu_cmd_rol <<= early(ctl['c_alu_cmd_rol'], self.clk)
        self.alu_cmd_add <<= early(ctl['c_alu_cmd_add'], self.clk)
        self.alu_inv_a <<= early(ctl['c_alu_inv_a'], self.clk)
        self.alu_inv_b <<= early(ctl['c_alu_inv_b'], self.clk)
        self.alu_c_in <<= early(ctl['c_alu_c_in'], self.clk)
        self.alu_a_select_pc <<= early(ctl['c_alu_a_select_pc'], self.clk)
        self.alu_a_select_sp <<= early(ctl['c_alu_a_select_sp'], self.clk)
        self.alu_a_select_r0 <<= early(ctl['c_alu_a_select_r0'], self.clk)
        self.alu_a_select_r1 <<= early(ctl['c_alu_a_select_r1'], self.clk)
        self.alu_a_select_zero <<= early(ctl['c_alu_a_select_zero'], self.clk)
        self.alu_a_select_int_stat <<= early(ctl['c_alu_a_select_int_stat'], self.clk)
        self.alu_a_select_l_bus_d <<= early(ctl['c_alu_a_select_l_bus_d'], self.clk)
        self.alu_b_select_immed <<= early(ctl['c_alu_b_select_immed'], self.clk)
        self.alu_b_select_one <<= early(ctl['c_alu_b_select_one'], self.clk)
        self.alu_b_select_l_bus_d <<= early(ctl['c_alu_b_select_l_bus_d'], self.clk)
        self.alu_b_select_l_bus_a <<= early(ctl['c_alu_b_select_l_bus_a'], self.clk)

        raw_condition_match = SelectOne(
            inst_is_INST_EQ, (self.alu_z_out),
            inst_is_INST_LTU, (self.alu_c_out),
            inst_is_INST_LTS, (self.alu_s_out ^ self.alu_v_out),
            inst_is_INST_LES, (self.alu_s_out ^ self.alu_v_out) | (self.alu_z_out),
        )
        condition_match = raw_condition_match ^ ~self.inst_field_d

        l_skip.latch_port <<= gated(or_gate(phase1, phase4)) # clear in phase 1, set, if needed in phase4
        l_skip.input_port <<= phase4 & inst_is_predicate & condition_match & ~self.exception # A cancelled predicate must not skip either

        # Interrupt enable/disable can happen in phase 0 for external interrupts (the interrupt instruction disables them)
        # or in phase 5 for ISWAP. Both take effect in phase 1: l_intdis_prev (INTDIS) loads at the start of phase 1,
        # from l_intdis (the ISWAP flip, loaded in phase 5) or l_int_cycle (captured in phase 0: this is the interrupt
        # instruction). Both are stable through phase 1, and the enable is a first-half latch like the ALU controls, so
        # INTDIS switches once, at the start of the phase: the operand address of the interrupt instruction (the vector,
        # [1]) is computed with the MMU off from the start. INTDIS doesn't decide anything about the instruction it
        # changes in: serve_interrupt only matters in phase 0, and later phases use l_int_cycle.
        int_dis_next = Wire(logic)

        l_intdis_prev.input_port <<= or_gate(l_intdis.output_port, l_int_cycle.output_port)
        l_intdis.latch_port <<= gated(phase5)
        l_intdis.reset_value_port <<= 1
        # Interrupts are disabled out of reset. Without its own reset value this latch only picked up l_intdis' 1 if its
        # enable happened to be open at the instant rst was released.
        l_intdis_prev.reset_value_port <<= 1
        l_intdis_prev.latch_port <<= early(next_phase[1], self.clk)
        # The interrupt instruction is an SWAPI, but its INTDIS flip must be suppressed: INTDIS was set in phase 1, and
        # flipping it in phase 5 would start the handler with interrupts enabled (and in user mode).
        int_dis_next <<= (l_intdis_prev.output_port ^ inst_is_INST_SWAP & inst_field_d_n & ~self.user_mode & ~l_int_cycle.output_port) | self.rst
        l_intdis.input_port <<= int_dis_next
        # We delay the change in interrupt state till the next instruction fetch. This is to prevent the MMU from throwing up when entering user mode.
        # Since interrupts are checked for in phase 0, this means that the first instruction after an ISWAP still executes with interrupts disabled, or
        # to put it differently, the first instruction after an ISWAP will execute even if interrupts are pending.
        self.intdis <<= l_intdis_prev.output_port
        # l_intdis only loads the interrupt instruction's INTDIS in phase 5: until then, l_int_cycle says it
        self.fetch_intdis <<= or_gate(l_intdis.output_port, l_int_cycle.output_port)


class ClkGate(Module):
    """A latch enable gated by a clock: y = en & clk, as one AND gate with the clock on its last level. Synthesis keeps
    it as a cell (modules_c synth_c.py), so the logic mapper can't push the clock deeper into the decode: every gated
    enable closes one gate delay after the clock falls."""
    en = Input(logic)
    clk = Input(logic)
    y = Output(logic)

    def body(self):
        self.y <<= and_gate(self.en, self.clk)

class ClkGate2(Module):
    """A latch enable gated by either of two clocks: y = en & clk_a | en & clk_b, as one AND-OR gate (AO22) with the
    clocks on its last level. Kept as a cell like ClkGate. One gate level instead of an OR of the clocks followed by an
    AND: the enable closes one gate delay after the clocks fall, before a decode that switches at the next phase start
    (decoded early) can reopen it."""
    en = Input(logic)
    clk_a = Input(logic)
    clk_b = Input(logic)
    y = Output(logic)

    def body(self):
        self.y <<= or_gate(and_gate(self.en, self.clk_a), and_gate(self.en, self.clk_b))

def early(sig, clk):
    """A latch open while clk is high, in the first half of the phase: it takes a signal that only changes in the
    second half of the previous phase and changes once, at the start of the phase. See Sequencer's early decode."""
    l = HighLatch()
    l.latch_port <<= clk
    l.input_port <<= sig
    return l.output_port

def clk_gate(en, clk):
    g = ClkGate()
    g.en <<= en
    g.clk <<= clk
    return g.y

def clk_gate2(en, clk_a, clk_b):
    g = ClkGate2()
    g.en <<= en
    g.clk_a <<= clk_a
    g.clk_b <<= clk_b
    return g.y

class Board_Mux5x4(Module):
    """4 bits of a one-hot 5-way mux: y = d0 s0 | d1 s1 | d2 s2 | d3 s3 | d4 s4. One board (modules_c mux5x4): one
    5-product gate per bit, the selects shared by the four bits."""
    d0 = Input(Unsigned(4))
    d1 = Input(Unsigned(4))
    d2 = Input(Unsigned(4))
    d3 = Input(Unsigned(4))
    d4 = Input(Unsigned(4))
    s0 = Input(logic)
    s1 = Input(logic)
    s2 = Input(logic)
    s3 = Input(logic)
    s4 = Input(logic)
    y = Output(Unsigned(4))

    def body(self):
        self.y <<= or_gate(
            and_gate(repeat(self.s0, 4), self.d0),
            and_gate(repeat(self.s1, 4), self.d1),
            and_gate(repeat(self.s2, 4), self.d2),
            and_gate(repeat(self.s3, 4), self.d3),
            and_gate(repeat(self.s4, 4), self.d4),
        )

class Board_MmuAdd4(Module):
    """4 bits of the MMU offset adder: s_out = a_in + (b_in AND en) + c_in. One board (modules_c add4): a ripple
    carry, so each bit follows its ALU result bit with one carry stage instead of waiting for all of them."""
    a_in = Input(Unsigned(4))
    b_in = Input(Unsigned(4))
    en = Input(logic)
    c_in = Input(logic)
    s_out = Output(Unsigned(4))
    c_out = Output(logic)

    def body(self):
        c = self.c_in
        s = []
        for i in range(4):
            og = self.b_in[i] & self.en
            p = self.a_in[i] ^ og
            s.append(p ^ c)
            c = (self.a_in[i] & og) | (p & c)
        self.s_out <<= concat(s[3], s[2], s[1], s[0])
        self.c_out <<= c

class Board_MmuCmp7(Module):
    """The MMU limit compare: over = carry out of a_in + NOT l_in, i.e. a_in > l_in. One board (modules_c cmp7):
    a ripple of majority gates alongside the ALU's carry chain."""
    a_in = Input(Unsigned(7))
    l_in = Input(Unsigned(7))
    over = Output(logic)

    def body(self):
        c = self.a_in[0] & ~self.l_in[0]
        for i in range(1, 7):
            a, ln = self.a_in[i], ~self.l_in[i]
            c = (a & ln) | (a & c) | (ln & c)
        self.over <<= c

class Mmu(Module):
    clk = ClkPort()
    clk_n = Input(logic) # see Sequencer
    rst = RstPort()

    logical_addr = Input(DataType)
    physical_addr = Output(DataType)

    interrupt = Output(logic)
    av = Output(logic)
    # av for the bus strobes: from the AV flag as it was at the end of the previous phase (see below)
    bus_av = Output(logic)

    bus_d = Input(DataType)
    bus_wr = Input(logic)

    user_mode = Output(logic)

    int_en = Input(logic)
    # Interrupt enable as it will be for the next instruction fetch. The CPU only switches int_en in phase 1 of the
    # instruction after an SWAPI (to keep the SWAPI itself in supervisor mode), which would leave the first fetch
    # after entering user mode untranslated and unchecked.
    fetch_int_en = Input(logic)
    # Bus reads the sequencer wants to do (before access violations are taken into account): instruction fetch (phase 0)
    # and operand read (phase 2). The ALU output is a bus address only in these cycles.
    fetch_req = Input(logic)
    operand_req = Input(logic)
    # The phases preceding those (5 and 1), where the ALU already computes the same address.
    fetch_precheck = Input(logic)
    operand_precheck = Input(logic)
    # Selects the translation the address latch needs next: the fetch's (phases 5 and 0) or the operand's (phases 1 to 4)
    fetch_side = Input(logic)
    opb_is_mem_ref = Input(logic)
    # Asserted if the upcoming fetch or operand read must not be started, because it's an access violation.
    block_fetch = Output(logic)
    block_operand = Output(logic)

    def body(self):
        l_mmu_ctrl = HighLatch()
        l_mmu_ctrl.latch_port <<= clk_gate(self.bus_wr, self.clk_n) # closes before the phase changes, see Sequencer
        l_mmu_ctrl.input_port <<= self.bus_d[15:1]

        mmu_offset = l_mmu_ctrl.output_port[14:8]
        mmu_limit = l_mmu_ctrl.output_port[7:1]
        mmu_user_mode = l_mmu_ctrl.output_port[0]
        mmu_clear_av = self.bus_d[0] & self.bus_wr & self.clk_n # Including clock as a safey measure against data bus glitches. Not sure it's needed

        # We MUST disable the MMU once we're not in user mode. The CPU sequencer relies on us removing the exception input once we're in the handler.
        mmu_active = and_gate(mmu_user_mode, self.int_en)
        # The logical address is the raw ALU output. The address latch (open in phases 0 and 2) passes it to the bus, and
        # it must only be translated when it's a bus address: always in phase 0 (the fetch), and in phase 2 only for
        # memory operands (immediates are read back from the address latch in phase 4).
        # Translation is selected for the next latch opening, not just while it's open: the fetch's in phases 5 and 0,
        # the operand's in phases 1 to 4. Phase 5 computes the same address as phase 0, and phase 1 the same as phase 2,
        # so the physical address has settled when the latch opens, and the bus address doesn't change again at the
        # start of the read cycle. The selection switches at the start of phases 1 and 5, while the latch is closed.
        # The interrupt cycle's phase 0 is translated too: no read is done and the address isn't used.
        fetch_mmu_active = and_gate(mmu_user_mode, self.fetch_int_en)
        mmu_en = Select(self.fetch_side, and_gate(mmu_active, self.opb_is_mem_ref), fetch_mmu_active)

        self.physical_addr[8:0] <<= self.logical_addr[8:0]
        # physical page = logical page + offset (when the MMU is enabled): two 4-bit adder boards, the top bit unused
        add_lo = Board_MmuAdd4()
        add_lo.a_in <<= self.logical_addr[12:9]
        add_lo.b_in <<= mmu_offset[3:0]
        add_lo.en <<= mmu_en
        add_lo.c_in <<= 0
        add_hi = Board_MmuAdd4()
        add_hi.a_in <<= concat(0, self.logical_addr[15:13])
        add_hi.b_in <<= concat(0, mmu_offset[6:4])
        add_hi.en <<= mmu_en
        add_hi.c_in <<= add_lo.c_out
        self.physical_addr[15:9] <<= concat(add_hi.s_out[2:0], add_lo.s_out)
        # Carry out of page + ~limit (no carry in, so the limit is inclusive): set if the logical page is above the limit
        limit_cmp = Board_MmuCmp7()
        limit_cmp.a_in <<= self.logical_addr[15:9]
        limit_cmp.l_in <<= mmu_limit
        page_over_limit = limit_cmp.over
        # The limit check is done one phase early, in phase 5 (next PC) and phase 1 (operand address), and latched. This way it's
        # stable by the time the bus cycle starts in phase 0 or 2, and the sequencer can leave the read strobe off from the start:
        # a read of core memory that's started and cut short would destroy the word without writing it back. Phase 5 and 0, as
        # well as phase 1 and 2 compute the same address. The enables are gated by clk_n in the sequencer.
        # Fetch and operand checks are kept separately: phase 1 (where the operand is checked) also writes back the instruction,
        # which must only be blocked by an AV in the fetch itself.
        l_block_fetch = HighLatch()
        l_block_fetch.latch_port <<= self.fetch_precheck
        l_block_fetch.input_port <<= and_gate(page_over_limit, fetch_mmu_active)
        l_block_operand = HighLatch()
        l_block_operand.latch_port <<= self.operand_precheck
        l_block_operand.input_port <<= and_gate(page_over_limit, mmu_active)
        self.block_fetch <<= l_block_fetch.output_port
        self.block_operand <<= l_block_operand.output_port
        av = or_gate(
            and_gate(l_block_fetch.output_port, self.fetch_req),
            and_gate(l_block_operand.output_port, self.operand_req)
        )
        not_av = not_gate(av)

        av_sticky_bit = RSFlop()

        av_sticky_bit.s <<= av
        #av_sticky_bit.r <<= or_gate(and_gate(mmu_clear_av, not_av), self.rst) # If there is an AV, we in the current cycle, we prevent the sticky bit from clearing
        av_sticky_bit.r <<= and_gate(mmu_clear_av, not_av) # If there is an AV, we in the current cycle, we prevent the sticky bit from clearing

        self.interrupt <<= av_sticky_bit.q
        # We're working on logical address pre-address latch. The memory subsystem however sees the latched address.
        # The write-back portion of accesses happen without a new latch into the address latch (being the point of a latch there).
        # This means that the instantenous AV bit is not useful. What is useful is to prevent any and all memory accesses after an AV as long as the MMU is enabled.
        # This is also what cancels the rest of the faulting instruction (bus cycles, register and skip updates), for every
        # phase and every operand type. That matters for faulting instruction fetches, where the 'instruction' that
        # executes is whatever happened to be on the bus. It stays asserted until the handler is entered and disables interrupts.
        # av gates the bus strobes and the register write-backs, so it must only change at the start of a phase: it takes
        # the MMU's enable through a latch open in the first half of the phase (clk high). A write to the MMU control
        # register changes mmu_user_mode in the second half of phase 5, and INTDIS changes at the start of phase 1 (after
        # the phase has started: with the AV flag left set by a handler returning to user mode, it cut the phase-1
        # write-back short). The latch takes the interrupt enable the fetch uses instead (fetch_int_en: l_intdis and
        # l_int_cycle, which change in the second half of phases 5 and 0). It equals int_en from phase 1 to 5; in phase 0
        # after an SWAPI it is the new one, like the fetch's MMU check.
        mmu_en_early = early(and_gate(mmu_user_mode, self.fetch_int_en), self.clk)
        self.av <<= and_gate(av_sticky_bit.q, mmu_en_early)
        # The bus strobes have no clock gate, so their av must not change inside a phase. The AV flag sets in the first
        # half of phases 0 and 2, when that phase's access is blocked: then the strobe is already off (~block_fetch,
        # ~block_operand), and only a flag set in an earlier phase must cancel the access. So the strobes take the flag
        # through a master-slave pair (open while clk_n, then clk, is high): its value at the end of the previous phase,
        # which changes only at the start of a phase. The flag only clears in the second half of phase 1 or 5 (a write
        # to the MMU control register), well before the master closes.
        l_av_prev_m = HighLatch()
        l_av_prev_m.latch_port <<= self.clk_n
        l_av_prev_m.input_port <<= av_sticky_bit.q
        l_av_prev = HighLatch()
        l_av_prev.latch_port <<= self.clk
        l_av_prev.input_port <<= l_av_prev_m.output_port
        self.bus_av <<= and_gate(l_av_prev.output_port, mmu_en_early)
        self.user_mode <<= mmu_active


class IntCtrl(Module):
    clk = ClkPort()
    clk_n = Input(logic) # see Sequencer
    rst = RstPort()

    interrupts = Input(Unsigned(8))
    int_out = Output(logic)

    bus_d_in = Input(DataType)
    bus_d_out = Output(DataType)

    bus_wr = Input(logic)
    bus_rd = Input(logic)

    l_interrupt_ld = Input(logic)

    def body(self):
        l_int_en = HighLatch()

        int_stat = Wire(Unsigned(8))
        sticky_bits = []
        for idx, interrupt in enumerate(self.interrupts):
            sticky_bit = RSFlop()
            sticky_bits.append(sticky_bit)
            sticky_bit.s <<= interrupt
            sticky_bit.r <<= and_gate(self.bus_wr, self.bus_d_in[idx], self.clk_n) # Including clock as a safey measure against data bus glitches. Not sure it's needed
            int_stat[idx] <<= sticky_bit.q

        del interrupt
        del idx
        del sticky_bit

        # Writes: upper 8 bits are enable/disable, a 1 in the lower 8 bits clears the pending interrupt
        l_int_en.input_port <<= self.bus_d_in[15:8]
        l_int_en_out = Wire(Unsigned(8))
        l_int_en_out <<= l_int_en.output_port

        # Reads: the enable mask in the upper 8 bits, pending interrupts in the lower 8. Every read is followed by a write-back
        # of the value read, so this layout keeps the enable mask and acknowledges exactly the interrupts that were read.
        # We have a wired-and on the data-bus, so things that are disabled, should output a '1'
        self.bus_d_out <<= or_gate(repeat(not_gate(self.bus_rd), 16), concat(l_int_en_out, int_stat))
        # This is hard to read. In essence, we AND together the interrupt enable with the sticky bit output, then
        # OR the whole thing together to create the interrupt output
        common_interrupt = or_gate(*list(and_gate(int_s, int_en) for int_s, int_en in zip(int_stat, l_int_en_out)))

        # We need to clean interrupts up at least a little. Only allow interrupts to change during phase4, when no memory access is happening
        # This is needed because we need stable interrupt handling status during phase0 and 1, when the instruction fetch and its write-back is done
        l_interrupt = HighLatch()
        l_interrupt.latch_port <<= self.l_interrupt_ld
        l_interrupt.input_port <<= common_interrupt
        self.int_out <<= l_interrupt.output_port

        l_int_en.latch_port <<= clk_gate(self.bus_wr, self.clk_n) # closes before the phase changes, see Sequencer



class Cpu(Module):
    clk = ClkPort()
    # Non-overlapping complement of clk (a second output of the clock generator, not an inverted clk): it must fall
    # before clk rises. All latch enables are gated by it, see Sequencer.
    clk_n = Input(logic)
    clk_2 = Input(logic) # a third generator output, see Sequencer.l_bus_a_ld
    rst = RstPort()

    interrupts = Input(Unsigned(7))

    bus_wr = Output(logic)
    bus_rd = Output(logic)

    bus_d_out = Output(DataType)
    bus_d_in = Input(DataType)
    bus_a = Output(DataType)

    inst_load = Output(logic) # goes high for the cycle where the instruction is fetched. Similar to the M1 cycle of the Z80
    phase_fault = Output(logic) # the phase counter left its one-hot states (sticky until reset); see Sequencer

    def body(self):
        data_path = DataPath()
        sequencer = Sequencer()
        mmu = Mmu()
        int_ctrl = IntCtrl()
        sequencer.clk_n <<= self.clk_n
        sequencer.clk_2 <<= self.clk_2
        mmu.clk_n <<= self.clk_n
        int_ctrl.clk_n <<= self.clk_n

        io_decoder = Board_OneHotDecode()
        io_decoder.input_port <<= data_path.bus_a[2:0]
        addr_top = Wire(Unsigned(13))
        addr_top <<= data_path.bus_a[15:3]
        io_page = and_gate(*addr_top)

        mmu_sel         = and_gate(io_decoder.decode(0b111), io_page)
        int_ctrl_sel    = and_gate(io_decoder.decode(0b110), io_page)

        # An access violation cancels the bus cycles of the offending instruction. This must
        # include the internal I/O registers too, otherwise user code could write the MMU or
        # interrupt controller registers through an access that faults.
        gated_bus_wr = and_gate(sequencer.bus_wr, not_gate(mmu.bus_av))
        gated_bus_rd = and_gate(sequencer.bus_rd, not_gate(mmu.bus_av))

        int_ctrl.bus_d_in <<= self.bus_d_out
        int_ctrl.bus_wr <<= and_gate(int_ctrl_sel, gated_bus_wr)
        int_ctrl.bus_rd <<= and_gate(int_ctrl_sel, gated_bus_rd)
        int_ctrl.l_interrupt_ld <<= sequencer.l_interrupt_ld
        int_ctrl.interrupts <<= concat(self.interrupts, mmu.interrupt)

        # NOTE: we are depending on all exceptions (well, AV) to also generate an interrupt.
        # Otherwise the data-path would not latch in the proper instruction during the handler invocation
        # and would report no pending interrupts either.
        data_path.interrupt <<= int_ctrl.int_out
        sequencer.interrupt <<= int_ctrl.int_out
        sequencer.exception <<= mmu.av

        mmu.bus_d <<= self.bus_d_out
        mmu.bus_wr <<= and_gate(mmu_sel, gated_bus_wr)
        mmu.int_en <<= not_gate(sequencer.intdis)
        mmu.fetch_int_en <<= not_gate(sequencer.fetch_intdis)

        mmu.logical_addr <<= data_path.logical_addr
        data_path.physical_addr <<= mmu.physical_addr
        sequencer.user_mode <<= mmu.user_mode
        mmu.fetch_req <<= sequencer.fetch_req
        mmu.operand_req <<= sequencer.operand_req
        mmu.fetch_side <<= sequencer.fetch_side
        mmu.opb_is_mem_ref <<= sequencer.opb_is_mem_ref
        mmu.fetch_precheck <<= sequencer.fetch_precheck
        mmu.operand_precheck <<= sequencer.operand_precheck
        sequencer.block_fetch <<= mmu.block_fetch
        sequencer.block_operand <<= mmu.block_operand

        self.bus_a <<= data_path.bus_a
        self.bus_wr <<= gated_bus_wr
        self.bus_rd <<= gated_bus_rd
        self.bus_d_out <<= data_path.bus_d_out
        data_path.bus_d_in <<= and_gate(int_ctrl.bus_d_out, self.bus_d_in)

        data_path.l_bus_a_ld <<= sequencer.l_bus_a_ld
        data_path.l_bus_d_ld <<= sequencer.l_bus_d_ld
        data_path.l_alu_result_ld <<= sequencer.l_alu_result_ld
        data_path.l_pc_ld <<= sequencer.l_pc_ld
        data_path.l_sp_ld <<= sequencer.l_sp_ld
        data_path.l_r0_ld <<= sequencer.l_r0_ld
        data_path.l_r1_ld <<= sequencer.l_r1_ld
        data_path.l_inst_ld <<= sequencer.l_inst_ld

        data_path.l_bus_d_load_bus_d <<= sequencer.l_bus_d_load_bus_d
        data_path.l_bus_d_load_alu_result <<= sequencer.l_bus_d_load_alu_result
        data_path.l_bus_d_load_l_alu_result <<= sequencer.l_bus_d_load_l_alu_result

        data_path.alu_a_select_pc <<= sequencer.alu_a_select_pc
        data_path.alu_a_select_sp <<= sequencer.alu_a_select_sp
        data_path.alu_a_select_r0 <<= sequencer.alu_a_select_r0
        data_path.alu_a_select_r1 <<= sequencer.alu_a_select_r1
        data_path.alu_a_select_zero <<= sequencer.alu_a_select_zero
        data_path.alu_a_select_int_stat <<= sequencer.alu_a_select_int_stat
        data_path.alu_a_select_l_bus_d <<= sequencer.alu_a_select_l_bus_d

        data_path.alu_b_select_immed <<= sequencer.alu_b_select_immed
        data_path.alu_b_select_one <<= sequencer.alu_b_select_one
        data_path.alu_b_select_l_bus_d <<= sequencer.alu_b_select_l_bus_d
        data_path.alu_b_select_l_bus_a <<= sequencer.alu_b_select_l_bus_a

        data_path.alu_cmd_add   <<= sequencer.alu_cmd_add
        data_path.alu_cmd_nor   <<= sequencer.alu_cmd_nor
        data_path.alu_cmd_nand  <<= sequencer.alu_cmd_nand
        data_path.alu_cmd_xor   <<= sequencer.alu_cmd_xor
        data_path.alu_cmd_ror   <<= sequencer.alu_cmd_ror
        data_path.alu_cmd_rol   <<= sequencer.alu_cmd_rol

        data_path.alu_inv_a_in <<= sequencer.alu_inv_a
        data_path.alu_inv_b_in <<= sequencer.alu_inv_b

        data_path.intdis <<= sequencer.intdis
        data_path.fetch_av <<= or_gate(mmu.block_fetch, mmu.av) # Only matters in phase 0, when the instruction latch is open

        data_path.alu_c_in <<= sequencer.alu_c_in

        sequencer.serve_interrupt <<= data_path.serve_interrupt

        sequencer.alu_c_out <<= data_path.alu_c_out
        sequencer.alu_z_out <<= data_path.alu_z_out
        sequencer.alu_s_out <<= data_path.alu_s_out
        sequencer.alu_v_out <<= data_path.alu_v_out

        sequencer.inst_field_opcode <<= data_path.inst_field_opcode
        sequencer.inst_field_d <<= data_path.inst_field_d
        sequencer.inst_field_opb <<= data_path.inst_field_opb
        sequencer.inst_field_opa <<= data_path.inst_field_opa

        self.inst_load <<= sequencer.inst_load
        self.phase_fault <<= sequencer.phase_fault

# We don't want to hack in a whole new back-end in Silicon to enable Spice generation.
# For one, the actual code-gen is rather process-specific and second, this is not a very expandable way of dealing with things
# So what we're doing is to 'extend' the Modules in Silicon by injecting new members into them.
# Modules don't have a terribly wild inhertience structure (as opposed to nets which inherit from their nettype dynamically)
# so a simple lookup should suffice

def default_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: Module):
        transistor_counts = dict()
        sub_modules = self.get_sub_modules()
        if len(sub_modules) == 0:
            print(f"****************** {module} doesn't have any transistors defined!!!")
        for sub_module in sub_modules:
            sub_counts = sub_module.get_transistor_count()
            for sub_key, sub_count in sub_counts.items():
                transistor_counts[sub_key] = transistor_counts.get(sub_key, 0) + sub_count
        return transistor_counts

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

def generic_latch_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        bit_count = self.input_port.get_num_bits()
        # For now, we'll simply assume
        # - two NOR gates (3 transistors per) to make the bit-cell
        # - a data inverter (2 transistors) to create d_n from d
        # - two NAND gates (3 transistors per) to create the latch-enable logic
        # I don't think the reset port matters in this particular design so that's going to be ignored for now
        return {self.transistor_count_category: bit_count * (3+3+2+3+3)}

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

# Gates will get much more complex for at least two reasons:
# - AOI gates get created
# - Constant inputs simplfy gates on a *bit* level
# For now, however, I simply assume no double-inverters on AND and OR gates and no simplification either.
# This should get me in the ballpark at least.

def xor_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        bit_count = max(port.get_num_bits() for port in self.get_ports().values())
        return {self.transistor_count_category: bit_count * 8}

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

def or_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        bit_count = max(port.get_num_bits() for port in self.get_ports().values())
        return {self.transistor_count_category: bit_count}

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

def and_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        bit_count = max(port.get_num_bits() for port in self.get_ports().values())
        return {self.transistor_count_category: bit_count}

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

def not_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        bit_count = max(port.get_num_bits() for port in self.get_ports().values())
        return {self.transistor_count_category: bit_count}

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

def zero_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        return {self.transistor_count_category: 0}

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

def eq_ne_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        bit_count = max(port.get_num_bits() for port in self.get_ports().values())
        return {self.transistor_count_category: bit_count * 9 + 2} # We need an XOR gate for each bit, plus an AND gate that has two inverters at the end

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

def sum_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        adder_count = len(self.get_inputs())-1
        bit_count = max(port.get_num_bits() for port in self.get_ports().values())
        return {self.transistor_count_category: bit_count * adder_count * (8+8+4)} # We need two XOR gates and an OR gate (the two AND gates are assumed to be pulled from the XORs)

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)

def select_one_injector(module: Module, base: Union[Type, str]):
    def transistor_count(self: GenericLatch):
        bit_count = 0
        branch_count = 0
        for port_name, port in self.get_inputs().items():
            if port_name.startswith("value_"):
                bit_count = max(bit_count, port.get_num_bits())
                branch_count += 1
            elif port_name == "default_port" and port.get_net_type() is not None:
                bit_count = max(bit_count, port.get_num_bits())
                branch_count += 1
        return {self.transistor_count_category: bit_count * (branch_count*(2 + 1) + 2)} # For ech bit we need an AND gate and an OR input per branch plus a non-inverting driver in the end

    method = MethodType(transistor_count, module)
    module._impl.supersetattr("get_transistor_count", method)
    module._impl.supersetattr("transistor_count_category", base)


module_injectors = {
    GenericLatch: generic_latch_injector,
    Concatenator: zero_injector,
    "Slice": zero_injector,
    Module: default_injector,
    xor_gate: xor_injector,
    or_gate: or_injector,
    and_gate: and_injector,
    not_gate: not_injector,
    ConstantModule: zero_injector,
    #eq_gate: eq_ne_injector,
    ne_gate: eq_ne_injector,
    "PhiSlice": zero_injector,
    "TrivialAdaptor": zero_injector,
    #Select: select_injector,
    sum_gate: sum_injector,
    SelectOne: select_one_injector,
    "EnumAdaptor": zero_injector,

}

'''
if __name__ == '__main__':
    with Netlist().elaborate() as netlist:
        Cpu()
    print("Done with elaboration")
    import inspect
    for module in netlist.modules:
        print(f"Module: {module}")
        bases = inspect.getmro(type(module))
        found = False
        for base in bases:
            # We try both the type and it's name
            # In some instances (converters, slicers, etc.) the types are numerous
            # or embedded inside net types, so listing them by type would be troublesome
            try:
                injector = module_injectors[base]
            except KeyError:
                try:
                    injector = module_injectors[base.__name__]
                except KeyError:
                    continue
            injector(module, base)
            found = True
            break
        assert found
        continue
    transistor_counts: Dict = netlist.top_level.get_transistor_count()
    transistor_count = sum(transistor_counts.values())
    print(f"Total transistors needed: {transistor_count}")
    for key, count in transistor_counts.items():
        try:
            name = key.__name__
        except AttributeError:
            name = key
        if count > 0:
            print(f"    {name}: {count}")
    netlist.generate(SystemVerilog())
'''
if __name__ == '__main__':
    from asciitree import LeftAligned

    def import_si(top: Module) -> si2.Scope:
        with Netlist().elaborate() as netlist:
            top()
        print("Done with elaboration")
        top_scope = si2.import_si1(netlist)
        return top_scope

    top_scope = import_si(Cpu)
    with open("cpu.md", "wt") as f:
        f.write(LeftAligned()(si2.dump_scope(top_scope)))
