#!/usr/bin/env python3
"""gen_table.py - build recomp_table.c: which lifted functions the emulator runs natively.

Reads the lifted C (arm9_main.c) and functions.json, decides which functions are
SAFE to run natively, and writes a sorted dispatch table with a first-opcode guard.

Policies (widen one step at a time, test the game between steps):
  leaf   : functions that call nothing (no calls, no indirect jumps, no SWI, no loops)
  closed : + functions whose callees are all enabled too (still no loops)   [default]
  loops  : + functions containing backward branches (RISK: a loop that polls
           hardware never yields, so the emulator can hang)

Usage:
  python3 gen_table.py --lifted arm9_main.c --functions functions.json \
      --arm9 arm9.bin --rom game.nds --out recomp_table.c [--policy closed]
      [--max N] [--skip 0x02001234,...] [--only 0x02001234,...] [--base 0x02000000]
"""
import argparse
import json
import re
import struct
import sys

FN_RE = re.compile(r'^void (fn_([0-9a-f]{8}))\(Cpu \*c\) \{')
LABEL_RE = re.compile(r'^L_([0-9a-f]{8}):;')
GOTO_RE = re.compile(r'\bgoto L_([0-9a-f]{8});')
CALL_FN_RE = re.compile(r'\b(fn_([0-9a-f]{8}))\(c\);')
CALL_RT_RE = re.compile(r'\brt_call\(c, (0x[0-9a-fA-F]+)u\);')


def parse_lifted(path):
    funcs = {}
    cur = None
    label = 0
    with open(path, 'r', errors='replace') as f:
        for line in f:
            m = FN_RE.match(line)
            if m:
                cur = {'calls': set(), 'indirect': False, 'swi': False, 'loop': False, 'first': None}
                funcs[int(m.group(2), 16)] = cur
                label = 0
                continue
            if cur is None:
                continue
            if line.startswith('}') and not line.startswith('}\n}'):
                pass
            m = LABEL_RE.match(line)
            if m:
                label = int(m.group(1), 16)
                if cur['first'] is None:
                    w = re.search(r'/\* ([0-9a-f]+) \*/', line)
                    if w:
                        cur['first'] = (int(w.group(1), 16), len(w.group(1)))
            if 'rt_swi(' in line:
                cur['swi'] = True
            if 'rt_call(c, tgt)' in line:
                cur['indirect'] = True
            for g in GOTO_RE.finditer(line):
                if int(g.group(1), 16) <= label:
                    cur['loop'] = True
            for g in CALL_FN_RE.finditer(line):
                cur['calls'].add(int(g.group(2), 16))
            for g in CALL_RT_RE.finditer(line):
                cur['calls'].add(int(g.group(1), 16) & ~1)
    return funcs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--lifted', required=True)
    ap.add_argument('--functions', required=True)
    ap.add_argument('--arm9')
    ap.add_argument('--rom')
    ap.add_argument('--base', default='0x02000000')
    ap.add_argument('--out', default='recomp_table.c')
    ap.add_argument('--policy', choices=['leaf', 'closed', 'loops'], default='closed')
    ap.add_argument('--max', type=int, default=0, help='keep only the first N (lowest address) for bisecting')
    ap.add_argument('--skip', default='')
    ap.add_argument('--only', default='')
    a = ap.parse_args()

    base = int(a.base, 16)
    lifted = parse_lifted(a.lifted)

    meta = json.load(open(a.functions))
    mode = {}
    for seg in meta.values():
        for fn in seg.get('functions', []):
            mode[int(fn['addr'], 16)] = fn.get('mode')

    arm9 = open(a.arm9, 'rb').read() if a.arm9 else None
    # without --arm9 the guard comes from the opcode comments in the lifted C

    skip = {int(x, 16) for x in a.skip.split(',') if x}
    only = {int(x, 16) for x in a.only.split(',') if x}

    cand = {}
    for addr, f in lifted.items():
        if mode.get(addr) not in ('arm', 'thumb'):
            continue
        if addr in skip or (only and addr not in only):
            continue
        if f['swi'] or f['indirect']:
            continue
        if f['loop'] and a.policy != 'loops':
            continue
        if a.policy == 'leaf' and f['calls']:
            continue
        cand[addr] = f

    # closure: every callee must itself be enabled
    changed = True
    while changed:
        changed = False
        for addr in list(cand):
            if any(c not in cand for c in cand[addr]['calls']):
                del cand[addr]
                changed = True

    addrs = sorted(cand)
    if a.max:
        keep = set(addrs[:a.max])
        # keep closure under truncation
        changed = True
        while changed:
            changed = False
            for addr in list(keep):
                if any(c not in keep for c in cand[addr]['calls']):
                    keep.discard(addr)
                    changed = True
        addrs = sorted(keep)

    gamecode = ''
    if a.rom:
        with open(a.rom, 'rb') as f:
            f.seek(0x0C)
            gamecode = f.read(4).decode('ascii', 'replace')

    with open(a.out, 'w') as o:
        o.write('/* generated by gen_table.py - policy=%s, %d native functions */\n' % (a.policy, len(addrs)))
        o.write('#include "ds_runtime.h"\n\n')
        for ad in addrs:
            o.write('void fn_%08x(Cpu *c);\n' % ad)
        o.write('\ntypedef void (*NativeFn)(Cpu *);\n')
        o.write('typedef struct { uint32_t addr, guard, mask, thumb; NativeFn fn; } RecompEntry;\n\n')
        o.write('const char recomp_gamecode[5] = "%s";\n' % gamecode)
        o.write('const unsigned recomp_count = %d;\n' % len(addrs))
        o.write('const RecompEntry recomp_table[] = {\n')
        for ad in addrs:
            th = mode[ad] == 'thumb'
            guard, mask = 0, 0
            first = lifted[ad]['first']          # opcode comment on the function's first label
            if first:
                val, ndig = first
                if th and ndig == 4:
                    guard, mask = val, 0xFFFF
                elif not th and ndig == 8:
                    guard, mask = val, 0xFFFFFFFF
            off = ad - base
            if arm9 is not None and 0 <= off < len(arm9) and not first:
                if th and off + 2 <= len(arm9):
                    guard, mask = struct.unpack_from('<H', arm9, off)[0], 0xFFFF
                elif not th and off + 4 <= len(arm9):
                    guard, mask = struct.unpack_from('<I', arm9, off)[0], 0xFFFFFFFF
            o.write('  { 0x%08xu, 0x%08xu, 0x%08xu, %d, fn_%08x },\n' % (ad, guard, mask, 1 if th else 0, ad))
        if not addrs:
            o.write('  { 0, 0, 0, 0, 0 },\n')
        o.write('};\n')

    print('lifted functions : %d' % len(lifted))
    print('native (policy %s): %d' % (a.policy, len(addrs)))
    print('wrote %s' % a.out)


if __name__ == '__main__':
    main()
