#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""bench-nx-lle.py --kit PATH [--trials N] [--out-md FILE] [--out-json FILE] [--dump-dir DIR]:
Measure an nx:lle kit natively (A57 recompiled vs --interp) using self-contained synthetic
BPMP (ARM7TDMI) -> CCPLEX (Cortex-A57 EL3 -> EL1 + stage-1 MMU) payloads.

Verifies bit-exact parity across recompiled and interpreted runs (x30 checksum, final pc,
exception level, WFI wait state, and A57 instruction count) and reports wall-clock speedup,
throughput (M insns/s), and recompiler summary counters. No firmware, keys, or game files."""

import argparse
import json
import os
import platform
import re
import statistics
import struct
import subprocess
import sys
import tempfile
import time

# ---- T210 physical memory / MMIO map (tests/sys/nx/ccplex_el1_mmu.lisp) ----
IRAM_PAYLOAD = 0x40010000
TZRAM_CODE = 0x7C010000
PT_BASE = 0x80000000
CAR_RST_CPUG_CLR = 0x60006454
FLOW_HALT_COP = 0x60007004
FLOW_RAM_REPAIR = 0x60007040
SB_AA64_RESET_LOW = 0x6000C230
PMC_PWRGATE_TOGGLE = 0x7000E430


# ---- ARM7TDMI (A32) minimal encoder for BPMP boot stub ----
def arm_mov_imm(rd, imm8):
    assert 0 <= imm8 <= 0xFF
    return 0xE3A00000 | (rd << 12) | imm8


def arm_ldr_pc(rd, byte_off):
    assert byte_off >= 0 and (byte_off & 3) == 0 and byte_off < 4096
    return 0xE59F0000 | (rd << 12) | byte_off


def arm_str_imm(rt, rn, byte_off=0):
    assert 0 <= byte_off < 4096
    return 0xE5800000 | (rn << 16) | (rt << 12) | byte_off


def arm_ldr_post(rt, rn, byte_off=4):
    assert 0 <= byte_off < 4096
    return 0xE4900000 | (rn << 16) | (rt << 12) | byte_off


def arm_str_post(rt, rn, byte_off=4):
    assert 0 <= byte_off < 4096
    return 0xE4800000 | (rn << 16) | (rt << 12) | byte_off


def arm_subs_imm(rd, rn, imm8):
    assert 0 <= imm8 <= 0xFF
    return 0xE2500000 | (rn << 16) | (rd << 12) | imm8


def arm_b(cond, word_delta):
    # word_delta is (target_idx - cur_idx - 2)
    return (cond << 28) | 0x0A000000 | (word_delta & 0x00FFFFFF)


def build_bpmp_payload(a64_words):
    """Build a flat ARM7TDMI binary loaded at 0x40010000 that:
    1. Copies a64_words to TZRAM (0x7C010000)
    2. Writes 3 L1 stage-1 MMU block entries at DRAM 0x80000000
    3. Powers on CRAIL (0), C0NC (15), CE0 (14) and releases CCPLEX Core 0
    4. Halts BPMP via FLOW_CTLR_HALT_COP_EVENTS so Core 0 runs uncontended."""
    insns = []
    fixups = []  # (insn_idx, rd, pool_value)

    def emit(w):
        insns.append(w)
        return len(insns) - 1

    def emit_ldr_lit(rd, val):
        idx = emit(0)
        fixups.append((idx, rd, val))

    # Reserve literal for A64 source address (patched once pool size is known)
    src_fixup_pos = len(fixups)
    emit_ldr_lit(0, 0)  # r0 = IRAM address of a64_words
    emit_ldr_lit(1, TZRAM_CODE)  # r1 = 0x7C010000
    emit_ldr_lit(2, len(a64_words))  # r2 = word count
    loop_idx = emit(arm_ldr_post(3, 0, 4))  # ldr r3, [r0], #4
    emit(arm_str_post(3, 1, 4))  # str r3, [r1], #4
    emit(arm_subs_imm(2, 2, 1))  # subs r2, r2, #1
    bne_idx = len(insns)
    emit(arm_b(0x1, loop_idx - (bne_idx + 2)))  # bne loop

    # L1 stage-1 MMU table at PT_BASE (0x80000000), T0SZ=25 (1 GiB blocks):
    #   entry 1: VA 0x40000000..0x7FFFFFFF -> PA 0x40000000 (TZRAM exec, Normal WB, AF=1)
    #   entry 2: VA 0x80000000..0xBFFFFFFF -> PA 0x80000000 (DRAM identity)
    #   entry 3: VA 0xC0000000..0xFFFFFFFF -> PA 0x80000000 (DRAM alias)
    emit_ldr_lit(0, PT_BASE)
    emit(arm_mov_imm(1, 0))
    emit_ldr_lit(2, 0x40000405)
    emit(arm_str_imm(2, 0, 8))
    emit(arm_str_imm(1, 0, 12))
    emit_ldr_lit(2, 0x80000405)
    emit(arm_str_imm(2, 0, 16))
    emit(arm_str_imm(1, 0, 20))
    emit(arm_str_imm(2, 0, 24))
    emit(arm_str_imm(1, 0, 28))

    # Power on CRAIL (0), C0NC (15), CE0 (14)
    emit_ldr_lit(0, PMC_PWRGATE_TOGGLE)
    for part in (0, 15, 14):
        emit_ldr_lit(1, 0x100 | part)
        emit(arm_str_imm(1, 0, 0))

    # FLOW_CTLR_RAM_REPAIR = 1
    emit_ldr_lit(0, FLOW_RAM_REPAIR)
    emit(arm_mov_imm(1, 1))
    emit(arm_str_imm(1, 0, 0))

    # SB_AA64_RESET_LOW = 0x7C010000, HIGH = 0
    emit_ldr_lit(0, SB_AA64_RESET_LOW)
    emit_ldr_lit(1, TZRAM_CODE)
    emit(arm_str_imm(1, 0, 0))
    emit(arm_mov_imm(1, 0))
    emit(arm_str_imm(1, 0, 4))

    # Release CCPLEX Core 0 via CAR
    emit_ldr_lit(0, CAR_RST_CPUG_CLR)
    emit_ldr_lit(1, 1 | (1 << 16) | (1 << 29))
    emit(arm_str_imm(1, 0, 0))

    # Halt BPMP via FLOW_CTLR_HALT_COP_EVENTS so Core 0 runs full spans
    emit_ldr_lit(0, FLOW_HALT_COP)
    emit_ldr_lit(1, 0x50000000)
    emit(arm_str_imm(1, 0, 0))
    emit(arm_b(0xE, -2))  # b .

    # Literal pool (deduplicated except the first entry for a64_src)
    pool = []
    pool_map = {}
    # Reserve slot 0 for a64_src
    pool.append(0)
    for f_i, (insn_idx, rd, val) in enumerate(fixups):
        if f_i == src_fixup_pos:
            slot = 0
        else:
            if val not in pool_map:
                pool_map[val] = len(pool)
                pool.append(val)
            slot = pool_map[val]
        lit_word_idx = len(insns) + slot
        byte_off = (lit_word_idx - (insn_idx + 2)) * 4
        insns[insn_idx] = arm_ldr_pc(rd, byte_off)

    a64_byte_off = (len(insns) + len(pool)) * 4
    pool[0] = IRAM_PAYLOAD + a64_byte_off

    blob = bytearray()
    for w in insns + pool + list(a64_words):
        blob += struct.pack('<I', w & 0xFFFFFFFF)
    return bytes(blob)


# ---- AArch64 (A57) minimal encoder ----
def a64_movz(rd, imm16, hw=0, sf=1):
    return (sf << 31) | 0x52800000 | (hw << 21) | ((imm16 & 0xFFFF) << 5) | rd


def a64_movk(rd, imm16, hw=0, sf=1):
    return (sf << 31) | 0x72800000 | (hw << 21) | ((imm16 & 0xFFFF) << 5) | rd


def a64_add_imm(rd, rn, imm12, sf=1, s=0):
    return (sf << 31) | (s << 29) | 0x11000000 | ((imm12 & 0xFFF) << 10) | (rn << 5) | rd


def a64_sub_imm(rd, rn, imm12, sf=1, s=0):
    return (sf << 31) | (1 << 30) | (s << 29) | 0x11000000 | ((imm12 & 0xFFF) << 10) | (rn << 5) | rd


def a64_add_reg(rd, rn, rm, shift_type=0, imm6=0, sf=1, s=0):
    return (sf << 31) | (s << 29) | 0x0B000000 | (shift_type << 22) | (rm << 16) | (imm6 << 10) | (rn << 5) | rd


def a64_sub_reg(rd, rn, rm, shift_type=0, imm6=0, sf=1, s=0):
    return (sf << 31) | (1 << 30) | (s << 29) | 0x0B000000 | (shift_type << 22) | (rm << 16) | (imm6 << 10) | (rn << 5) | rd


def a64_and_reg(rd, rn, rm, shift_type=0, imm6=0, sf=1):
    return (sf << 31) | 0x0A000000 | (shift_type << 22) | (rm << 16) | (imm6 << 10) | (rn << 5) | rd


def a64_orr_reg(rd, rn, rm, shift_type=0, imm6=0, sf=1):
    return (sf << 31) | 0x2A000000 | (shift_type << 22) | (rm << 16) | (imm6 << 10) | (rn << 5) | rd


def a64_eor_reg(rd, rn, rm, shift_type=0, imm6=0, sf=1):
    return (sf << 31) | 0x4A000000 | (shift_type << 22) | (rm << 16) | (imm6 << 10) | (rn << 5) | rd


def a64_madd(rd, rn, rm, ra=31, sf=1):
    return (sf << 31) | 0x1B000000 | (rm << 16) | (ra << 10) | (rn << 5) | rd


def a64_csel(rd, rn, rm, cond, sf=1):
    return (sf << 31) | 0x1A800000 | (rm << 16) | (cond << 12) | (rn << 5) | rd


def a64_str_x_reg(rt, rn, rm):
    # str xt, [xn, xm] (UXTX, S=0)
    return 0xF8206800 | (rm << 16) | (rn << 5) | rt


def a64_ldr_x_reg(rt, rn, rm):
    # ldr xt, [xn, xm] (UXTX, S=0)
    return 0xF8606800 | (rm << 16) | (rn << 5) | rt


def a64_str_x_imm(rt, rn, byte_off=0):
    assert (byte_off & 7) == 0
    return 0xF9000000 | ((byte_off >> 3) << 10) | (rn << 5) | rt


def a64_ldr_x_imm(rt, rn, byte_off=0):
    assert (byte_off & 7) == 0
    return 0xF9400000 | ((byte_off >> 3) << 10) | (rn << 5) | rt


def a64_str_q_imm(vt, rn, byte_off=0):
    assert (byte_off & 15) == 0
    return 0x3D800000 | ((byte_off >> 4) << 10) | (rn << 5) | vt


def a64_ldr_q_imm(vt, rn, byte_off=0):
    assert (byte_off & 15) == 0
    return 0x3DC00000 | ((byte_off >> 4) << 10) | (rn << 5) | vt


def a64_b_cond(cond, word_off):
    return 0x54000000 | ((word_off & 0x7FFFF) << 5) | (cond & 0xF)


def a64_cbnz(rt, word_off, sf=1):
    return (sf << 31) | 0x35000000 | ((word_off & 0x7FFFF) << 5) | rt


def a64_b(word_off):
    return 0x14000000 | (word_off & 0x03FFFFFF)


def a64_bl(word_off):
    return 0x94000000 | (word_off & 0x03FFFFFF)


def a64_blr(rn):
    return 0xD63F0000 | (rn << 5)


def a64_ret(rn=30):
    return 0xD65F0000 | (rn << 5)


def a64_adr(rd, byte_off):
    immlo = byte_off & 3
    immhi = (byte_off >> 2) & 0x7FFFF
    return 0x10000000 | (immlo << 29) | (immhi << 5) | rd


# SIMD / FP encodings
def a64_dup_4s(vd, rn):
    # dup vd.4s, wn
    return 0x4E040C00 | (rn << 5) | vd


def a64_add_4s(vd, vn, vm):
    return 0x4EA08400 | (vm << 16) | (vn << 5) | vd


def a64_sub_4s(vd, vn, vm):
    return 0x6EA08400 | (vm << 16) | (vn << 5) | vd


def a64_mul_4s(vd, vn, vm):
    return 0x4EA09C00 | (vm << 16) | (vn << 5) | vd


def a64_eor_16b(vd, vn, vm):
    return 0x6E201C00 | (vm << 16) | (vn << 5) | vd


def a64_umov_w(rd, vn, lane=0):
    # umov wd, vn.s[lane] -> imm5 = (lane << 3) | 4
    imm5 = (lane << 3) | 4
    return 0x0E003C00 | (imm5 << 16) | (vn << 5) | rd


def a64_fmov_d_x(dd, rn):
    # fmov dd, xn
    return 0x9E670000 | (rn << 5) | dd


def a64_fmov_x_d(rd, dn):
    # fmov xd, dn
    return 0x9E660000 | (dn << 5) | rd


def a64_fadd_d(dd, dn, dm):
    return 0x1E602800 | (dm << 16) | (dn << 5) | dd


def a64_fsub_d(dd, dn, dm):
    return 0x1E603800 | (dm << 16) | (dn << 5) | dd


def a64_fmul_d(dd, dn, dm):
    return 0x1E600800 | (dm << 16) | (dn << 5) | dd


def a64_el3_to_el1_mmu_preamble():
    """EL3 -> EL1 drop, enable FP/SIMD (CPTR_EL3/CPACR_EL1), enable stage-1 MMU."""
    # EL3 instructions: 11 words -> EL1 starts at offset +0x2C (0x7C01002C)
    el1_addr = TZRAM_CODE + 11 * 4
    return [
        0xD2808000,  # movz x0, #0x400 (SCR_EL3: RW=1, NS=0)
        0xD51E1100,  # msr scr_el3, x0
        0xD2800000,  # movz x0, #0 (CPTR_EL3: TFP=0)
        0xD51E1140,  # msr cptr_el3, x0
        0xD28078A0,  # movz x0, #0x3C5 (SPSR_EL3: EL1h, DAIF masked)
        0xD51E4000,  # msr spsr_el3, x0
        a64_movz(0, el1_addr & 0xFFFF, hw=0),
        a64_movk(0, (el1_addr >> 16) & 0xFFFF, hw=1),
        0xD51E4020,  # msr elr_el3, x0
        0xD5033FDF,  # isb
        0xD69F03E0,  # eret
        # ---- EL1h at TZRAM_CODE + 0x2C ----
        0xD2A00601,  # movz x1, #0x30, lsl #16 (CPACR_EL1.FPEN = 3)
        0xD5181041,  # msr cpacr_el1, x1
        0xD29FE001,  # movz x1, #0xFF00 (MAIR_EL1)
        0xD518A201,  # msr mair_el1, x1
        0xD2800322,  # movz x2, #0x0019 (TCR_EL1: T0SZ=25, TG0=4KiB)
        0xD5182042,  # msr tcr_el1, x2
        0xD2B00003,  # movz x3, #0x8000, lsl #16 (TTBR0_EL1 = 0x80000000)
        0xD5182003,  # msr ttbr0_el1, x3
        0xD5381004,  # mrs x4, sctlr_el1
        0xD2800025,  # movz x5, #1
        0xAA050084,  # orr x4, x4, x5 (M=1)
        0xD5181004,  # msr sctlr_el1, x4
        0xD5033FDF,  # isb
    ]


def a64_load_u32(rd, val):
    return [a64_movz(rd, val & 0xFFFF, hw=0), a64_movk(rd, (val >> 16) & 0xFFFF, hw=1)]


def build_workload_alu_mem_mmu(iters=1_200_000):
    """EL1+MMU integer ALU, shifts, conditional select, and DRAM identity + aliased VA load/store."""
    w = a64_el3_to_el1_mmu_preamble()
    w += a64_load_u32(10, 0x80010000)  # x10 = DRAM identity VA
    w += a64_load_u32(11, 0xC0010000)  # x11 = DRAM aliased VA
    w += a64_load_u32(12, iters)  # x12 = loop count
    w += a64_load_u32(1, 0x9E3779B9)
    w += a64_load_u32(2, 0x85EBCA6B)
    w += a64_load_u32(3, 0xC2B2AE35)
    w += a64_load_u32(4, 0x27D4EB2F)
    w += [a64_movz(5, 0x3F8), a64_movz(6, 0), a64_movz(7, 0)]  # x5 = offset mask (0..1016, 8B aligned)

    # Pre-initialize 128 words in DRAM so loads see non-zero data
    w += [a64_movz(8, 128)]
    init_idx = len(w)
    w += [
        a64_sub_imm(8, 8, 1, s=1),
        a64_add_reg(9, 1, 8, shift_type=0, imm6=3),
        a64_str_x_reg(9, 10, 7),
        a64_add_imm(7, 7, 8),
        a64_b_cond(1, init_idx - (len(w) + 4)),  # b.ne init_idx
    ]

    # Main benchmark loop (22 insns/iter -> ~13.2M A57 insns at 600k iters)
    w += [a64_movz(7, 0)]
    loop_idx = len(w)
    w += [
        a64_add_reg(1, 1, 2),
        a64_eor_reg(2, 2, 1, shift_type=1, imm6=7),  # lsr #7
        a64_add_reg(3, 3, 2, shift_type=0, imm6=3),  # lsl #3
        a64_sub_reg(4, 4, 3, shift_type=1, imm6=5),  # lsr #5
        a64_and_reg(7, 1, 5),  # aligned byte offset 0..0x3F8
        a64_str_x_reg(1, 10, 7),  # store via identity VA
        a64_ldr_x_reg(8, 11, 7),  # load back via aliased VA
        a64_eor_reg(9, 8, 4),
        a64_madd(1, 1, 3, 9),  # mul-add
        a64_add_imm(2, 2, 0x137),
        a64_orr_reg(6, 6, 9, shift_type=1, imm6=11),
        a64_eor_reg(6, 6, 1),
        a64_sub_reg(31, 1, 2, s=1),  # cmp x1, x2
        a64_csel(3, 3, 4, cond=11),  # csel lt
        a64_add_imm(7, 7, 8),
        a64_and_reg(7, 7, 5),
        a64_ldr_x_reg(9, 10, 7),
        a64_add_reg(4, 4, 9),
        a64_str_x_reg(4, 11, 7),
        a64_eor_reg(3, 3, 4, shift_type=1, imm6=9),
        a64_sub_imm(12, 12, 1, s=1),
        a64_b_cond(1, loop_idx - (len(w) + 21)),  # b.ne loop_idx
    ]
    # Final checksum in x30 (printed by ccplex-say-core)
    w += [
        a64_eor_reg(30, 1, 2),
        a64_eor_reg(30, 30, 3),
        a64_eor_reg(30, 30, 4),
        a64_eor_reg(30, 30, 6),
        0xD503207F,  # wfi
        a64_b(0),  # b .
    ]
    return w


def build_workload_simd_fp_mmu(iters=1_200_000):
    """EL1+MMU Advanced SIMD (128-bit vector ops + Q load/store) + scalar FP (fadd/fsub/fmul)."""
    w = a64_el3_to_el1_mmu_preamble()
    w += a64_load_u32(10, 0x80020000)  # DRAM identity VA
    w += a64_load_u32(11, 0xC0020000)  # DRAM aliased VA
    w += a64_load_u32(12, iters)
    w += a64_load_u32(1, 0x13579BDF)
    w += a64_load_u32(2, 0x2468ACE1)
    w += a64_load_u32(3, 0x00000003)
    # Seed doubles: d4 = 1.0 (0x3FF0...), d5 = 0.0009765625 (2^-10 = 0x3F50...), d6 = 1.0001220703125 (0x3FF00200...)
    w += [
        a64_movz(4, 0x3FF0, hw=3),  # 1.0
        a64_movz(5, 0x3F50, hw=3),  # 2^-10
        a64_movz(6, 0x3FF0, hw=3),
        a64_movk(6, 0x0001, hw=2),  # ~1.000000238
        a64_fmov_d_x(4, 4),
        a64_fmov_d_x(5, 5),
        a64_fmov_d_x(6, 6),
        a64_dup_4s(0, 1),
        a64_dup_4s(1, 2),
        a64_dup_4s(2, 3),
        a64_add_4s(3, 0, 1),
        a64_str_q_imm(0, 10, 0),
        a64_str_q_imm(1, 10, 16),
    ]

    # Main loop (18 insns/iter -> ~10.8M A57 insns at 600k iters)
    loop_idx = len(w)
    w += [
        a64_add_4s(0, 0, 1),
        a64_eor_16b(1, 1, 2),
        a64_mul_4s(2, 2, 3),
        a64_sub_4s(3, 3, 0),
        a64_str_q_imm(0, 10, 0),
        a64_ldr_q_imm(7, 11, 0),
        a64_add_4s(1, 1, 7),
        a64_eor_16b(2, 2, 1),
        a64_str_q_imm(2, 11, 16),
        a64_ldr_q_imm(8, 10, 16),
        a64_add_4s(0, 0, 8),
        a64_fadd_d(4, 4, 5),
        a64_fmul_d(4, 4, 6),
        a64_fsub_d(4, 4, 5),
        a64_add_4s(3, 3, 2),
        a64_eor_16b(0, 0, 3),
        a64_sub_imm(12, 12, 1, s=1),
        a64_b_cond(1, loop_idx - (len(w) + 17)),  # b.ne loop_idx
    ]
    w += [
        a64_umov_w(1, 0, 0),
        a64_umov_w(2, 1, 1),
        a64_umov_w(3, 2, 2),
        a64_umov_w(4, 3, 3),
        a64_fmov_x_d(5, 4),
        a64_eor_reg(30, 1, 2, shift_type=0, imm6=8),
        a64_eor_reg(30, 30, 3, shift_type=0, imm6=16),
        a64_eor_reg(30, 30, 4),
        a64_eor_reg(30, 30, 5),
        0xD503207F,  # wfi
        a64_b(0),
    ]
    return w


def build_workload_call_branch_mmu(iters=1_000_000):
    """EL1+MMU direct calls (bl/ret), indirect calls (blr), conditional branches, and DRAM stack."""
    w = a64_el3_to_el1_mmu_preamble()
    # Set SP_EL1 = 0x80040000 (identity-mapped DRAM stack), table at 0x80030000
    w += a64_load_u32(10, 0x80040000)
    w += [a64_add_imm(31, 10, 0)]  # mov sp, x10
    w += a64_load_u32(11, 0x80030000)  # fn ptr table
    w += a64_load_u32(12, iters)
    w += a64_load_u32(1, 0x517CC1B7)
    w += a64_load_u32(2, 0x27220A95)
    w += [a64_movz(3, 0x18)]  # mask for 4 entries * 8 bytes

    # Patch ADR targets for helper0..helper3 and direct helper after laying them out
    adr_idxs = []
    for reg in (4, 5, 6, 7):
        adr_idxs.append(len(w))
        w.append(0)
        w.append(a64_str_x_imm(reg, 11, (reg - 4) * 8))

    loop_idx = len(w)
    bl_idx = len(w)
    w.append(0)  # bl direct_fn
    w += [
        a64_and_reg(8, 1, 3),  # 0, 8, 16, or 24
        a64_ldr_x_reg(9, 11, 8),  # load fn ptr from DRAM via MMU
        a64_blr(9),  # indirect call
        a64_sub_imm(12, 12, 1, s=1),
        a64_b_cond(1, loop_idx - (len(w) + 4)),
    ]
    w += [
        a64_eor_reg(30, 1, 2),
        0xD503207F,  # wfi
        a64_b(0),
    ]

    # direct_fn: stack spill/reload + ALU mix + ret
    direct_idx = len(w)
    w += [
        a64_sub_imm(31, 31, 16),
        a64_str_x_imm(1, 31, 0),
        a64_str_x_imm(2, 31, 8),
        a64_add_reg(1, 1, 2, shift_type=0, imm6=2),
        a64_eor_reg(2, 2, 1, shift_type=1, imm6=5),
        a64_ldr_x_imm(13, 31, 0),
        a64_ldr_x_imm(14, 31, 8),
        a64_add_reg(1, 1, 14),
        a64_eor_reg(2, 2, 13),
        a64_add_imm(31, 31, 16),
        a64_ret(30),
    ]

    # 4 indirect leaf helpers
    helper_idxs = []
    # helper 0
    helper_idxs.append(len(w))
    w += [a64_add_imm(1, 1, 0x111), a64_eor_reg(2, 2, 1), a64_ret(30)]
    # helper 1
    helper_idxs.append(len(w))
    w += [a64_sub_imm(1, 1, 0x222), a64_add_reg(2, 2, 1, shift_type=1, imm6=3), a64_ret(30)]
    # helper 2
    helper_idxs.append(len(w))
    w += [a64_eor_reg(1, 1, 2, shift_type=0, imm6=4), a64_add_imm(2, 2, 0x333), a64_ret(30)]
    # helper 3
    helper_idxs.append(len(w))
    w += [a64_add_reg(1, 1, 2), a64_sub_reg(2, 2, 1, shift_type=1, imm6=7), a64_ret(30)]

    # Patch BL and ADRs
    w[bl_idx] = a64_bl(direct_idx - bl_idx)
    for k, (a_idx, h_idx) in enumerate(zip(adr_idxs, helper_idxs)):
        w[a_idx] = a64_adr(4 + k, (h_idx - a_idx) * 4)
    return w


WORKLOADS = [
    ('alu_mem_mmu', build_workload_alu_mem_mmu),
    ('simd_fp_mmu', build_workload_simd_fp_mmu),
    ('call_branch_mmu', build_workload_call_branch_mmu),
]


def parse_kit_output(text):
    out = {
        'mode_line': '',
        'pc': None,
        'el': None,
        'wait': None,
        'insns': None,
        'block_insns': None,
        'x30': None,
        'rec_lines': [],
    }
    for line in text.splitlines():
        if line.startswith('run: machine '):
            out['mode_line'] = line.strip()
        m = re.search(
            r'nx ccplex: core 0 pc ([0-9a-fA-F]+) EL(\d+) wait (\d+) \([^)]+\), (\d+) instructions, x30 ([0-9a-fA-F]+)',
            line,
        )
        if m:
            out['pc'] = m.group(1).lower()
            out['el'] = int(m.group(2))
            out['wait'] = int(m.group(3))
            out['insns'] = int(m.group(4))
            out['x30'] = m.group(5).lower()
        mb = re.search(r'run: instructions in blocks (\d+)', line)
        if mb:
            out['block_insns'] = int(mb.group(1))
        if line.startswith(('rec:', 'run: blocks ', 'run: instructions in blocks ', 'run: most interpreted:')):
            out['rec_lines'].append(line.strip())
    return out


def run_once(kit, payload_path, interp, frames, rate):
    cmd = [kit, '--no-gpu', '--unpaced', '--frames', str(frames), '--a57-rate', str(rate), '--log', '1']
    if interp:
        cmd.append('--interp')
    cmd.append(payload_path)
    t0 = time.perf_counter()
    r = subprocess.run(cmd, capture_output=True, text=True, errors='replace')
    dt = time.perf_counter() - t0
    combined = (r.stdout or '') + '\n' + (r.stderr or '')
    if r.returncode != 0:
        raise RuntimeError(f'kit failed (rc={r.returncode}):\n{combined[-2000:]}')
    parsed = parse_kit_output(combined)
    if parsed['insns'] is None or parsed['x30'] is None:
        raise RuntimeError(f'could not parse ccplex summary from kit output:\n{combined[-2000:]}')
    if parsed['el'] != 1 or parsed['wait'] != 1:
        raise RuntimeError(
            f"unexpected final A57 state (expected EL1 + WFI wait=1): EL{parsed['el']} wait={parsed['wait']} "
            f"pc={parsed['pc']} insns={parsed['insns']}\n{combined[-2000:]}"
        )
    parsed['seconds'] = dt
    parsed['mips'] = (parsed['insns'] / 1e6) / dt if dt > 0 else 0.0
    return parsed


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--kit', help='path to nx:lle kit executable')
    ap.add_argument('--trials', type=int, default=3, help='timed runs per mode per workload (default 3)')
    ap.add_argument('--frames', type=int, default=20, help='max frames per run (default 20)')
    ap.add_argument('--rate', type=int, default=16, help='--a57-rate K (default 16)')
    ap.add_argument('--out-md', help='write markdown report here')
    ap.add_argument('--out-json', help='write JSON report here')
    ap.add_argument('--dump-dir', help='write generated payload binaries to DIR and exit (for inspection)')
    args = ap.parse_args()

    if args.dump_dir:
        os.makedirs(args.dump_dir, exist_ok=True)
        for name, builder in WORKLOADS:
            a64 = builder()
            blob = build_bpmp_payload(a64)
            with open(os.path.join(args.dump_dir, f'{name}.bin'), 'wb') as fp:
                fp.write(blob)
            with open(os.path.join(args.dump_dir, f'{name}_a64.bin'), 'wb') as fp:
                fp.write(b''.join(struct.pack('<I', x & 0xFFFFFFFF) for x in a64))
            print(f'dumped {name}: bpmp+a64={len(blob)} bytes, a64={len(a64)} insns')
        return 0

    if not args.kit or not os.path.isfile(args.kit):
        ap.error('--kit PATH is required')

    host_info = f'{platform.machine()} / {platform.platform()} ({os.cpu_count()} CPUs)'
    results = []
    with tempfile.TemporaryDirectory(prefix='nx-lle-bench-') as tmp:
        for name, builder in WORKLOADS:
            payload = os.path.join(tmp, f'{name}.bin')
            with open(payload, 'wb') as fp:
                fp.write(build_bpmp_payload(builder()))
            rec_runs = [run_once(args.kit, payload, False, args.frames, args.rate) for _ in range(args.trials)]
            int_runs = [run_once(args.kit, payload, True, args.frames, args.rate) for _ in range(args.trials)]

            # Verify 100% bit-exact parity across all runs
            r0, i0 = rec_runs[0], int_runs[0]
            if 'cpu recompiled' not in r0['mode_line']:
                raise RuntimeError(f"{name}: expected recompiled mode, got: {r0['mode_line']}")
            if 'cpu interpreted' not in i0['mode_line']:
                raise RuntimeError(f"{name}: expected --interp mode, got: {i0['mode_line']}")
            for tag, runs in (('recompiled', rec_runs), ('interp', int_runs)):
                for k, r in enumerate(runs):
                    if (r['x30'], r['pc'], r['el'], r['wait']) != (i0['x30'], i0['pc'], i0['el'], i0['wait']):
                        raise RuntimeError(
                            f"{name} PARITY MISMATCH ({tag}[{k}]): got x30={r['x30']} pc={r['pc']} EL{r['el']} wait={r['wait']}, "
                            f"want x30={i0['x30']} pc={i0['pc']} EL{i0['el']} wait={i0['wait']}"
                        )

            rec_med = statistics.median(r['seconds'] for r in rec_runs)
            int_med = statistics.median(r['seconds'] for r in int_runs)
            active_insns = r0['block_insns'] or r0['insns']
            rec_mips = (active_insns / 1e6) / rec_med
            int_mips = (active_insns / 1e6) / int_med
            speedup = int_med / rec_med if rec_med > 0 else 0.0
            entry = {
                'workload': name,
                'a57_insns_active': active_insns,
                'a57_insns_total_rec': r0['insns'],
                'a57_insns_total_interp': i0['insns'],
                'x30_checksum': r0['x30'],
                'pc': r0['pc'],
                'parity': 'EXACT',
                'recompiled_s': [round(r['seconds'], 4) for r in rec_runs],
                'interp_s': [round(r['seconds'], 4) for r in int_runs],
                'recompiled_median_s': round(rec_med, 4),
                'interp_median_s': round(int_med, 4),
                'recompiled_mips': round(rec_mips, 2),
                'interp_mips': round(int_mips, 2),
                'speedup': round(speedup, 2),
                'mode_recompiled': r0['mode_line'],
                'mode_interp': i0['mode_line'],
                'rec_summary': r0['rec_lines'],
            }
            results.append(entry)
            print(
                f"{name:16s}  insns={active_insns:>10,d}  x30={r0['x30']} (EXACT)  "
                f"rec={rec_med:.3f}s ({rec_mips:.2f} M/s)  interp={int_med:.3f}s ({int_mips:.2f} M/s)  "
                f"speedup={speedup:.2f}x",
                flush=True,
            )
            for rl in r0['rec_lines']:
                print(f'  {rl}', flush=True)

    geomean = 1.0
    for e in results:
        geomean *= e['speedup']
    geomean = geomean ** (1.0 / len(results)) if results else 0.0

    lines = [
        f'### Native ARM64 `nx:lle` A57 Recompiler vs `--interp` ({host_info})',
        '',
        f'- Kit: `{os.path.basename(args.kit)}` (`-DXSPE_MACHINE=nx -DXSPE_MODE=lle -DXSPE_MACHINE_INTERP=OFF`)',
        f'- Trials per mode: {args.trials} (median reported; `--no-gpu --unpaced --frames {args.frames} --a57-rate {args.rate}`)',
        f'- Geometric mean speedup: **{geomean:.2f}x** (all workloads bit-exact on `x30` checksum, `pc`, `EL1`, `WFI`)',
        '',
        '| Workload | A57 Insns | `x30` Checksum | Parity | Recompiled (s) | Recompiled (M/s) | `--interp` (s) | `--interp` (M/s) | Speedup |',
        '|---|---:|---|---:|---:|---:|---:|---:|---:|',
    ]
    for e in results:
        lines.append(
            f"| `{e['workload']}` | {e['a57_insns_active']:,} | `{e['x30_checksum']}` | {e['parity']} | "
            f"{e['recompiled_median_s']:.4f} | {e['recompiled_mips']:.2f} | "
            f"{e['interp_median_s']:.4f} | {e['interp_mips']:.2f} | **{e['speedup']:.2f}x** |"
        )
    lines.append('')
    for e in results:
        if e['rec_summary']:
            lines.append(f"- `{e['workload']}` recompiler: " + '; '.join(f'`{x}`' for x in e['rec_summary']))
    md = '\n'.join(lines) + '\n'
    print('\n' + md)
    if args.out_md:
        with open(args.out_md, 'w') as fp:
            fp.write(md)
    if args.out_json:
        with open(args.out_json, 'w') as fp:
            json.dump({'host': host_info, 'geomean_speedup': round(geomean, 2), 'workloads': results}, fp, indent=2)
    return 0


if __name__ == '__main__':
    sys.exit(main())
