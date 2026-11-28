#!/usr/bin/env python3
"""apply_recomp.py - wire the recompiled-code hook into the melonDS core during the CI build.

Run from the repo root, after checkout (with submodules):
    python3 recomp/apply_recomp.py

It never needs you to fork the melonDS-android-lib submodule: the core is patched in
the build workspace only. Safe to run twice. Fails loudly if an anchor is not found
(which means the core version changed and the anchors here need updating).
"""
import os
import shutil
import sys

ROOT = os.getcwd()
HERE = os.path.dirname(os.path.abspath(__file__))
LIB = os.path.join(ROOT, 'melonDS-android-lib')
SRC = os.path.join(LIB, 'src')


def patch(path, old, new, marker):
    s = open(path).read()
    if marker in s:
        print('already patched: %s (%s)' % (os.path.relpath(path, ROOT), marker))
        return
    if s.count(old) != 1:
        sys.exit('ANCHOR NOT FOUND (%d matches) in %s:\n%s' % (s.count(old), path, old))
    open(path, 'w').write(s.replace(old, new))
    print('patched: %s' % os.path.relpath(path, ROOT))


def patch_in(path, start, end, old, new, marker):
    """Like patch(), but the anchor must lie between the text 'start' and the text 'end'."""
    s = open(path).read()
    if marker in s:
        print('already patched: %s (%s)' % (os.path.relpath(path, ROOT), marker))
        return
    a, b = s.find(start), s.find(end)
    if a < 0 or b < a:
        sys.exit('SCOPE NOT FOUND in %s: %s .. %s' % (path, start, end))
    i = s.find(old, a, b)
    if i < 0:
        sys.exit('ANCHOR NOT FOUND in %s between %s and %s:\n%s' % (path, start, end, old))
    open(path, 'w').write(s[:i] + new + s[i + len(old):])
    print('patched: %s' % os.path.relpath(path, ROOT))


def main():
    if not os.path.isdir(SRC):
        sys.exit('melonDS-android-lib/src not found - run from the repo root after checking out submodules')

    # 1) copy the runtime, lifted code and table into the core's source tree
    dst = os.path.join(SRC, 'recomp')
    os.makedirs(dst, exist_ok=True)
    for name in ('recomp.h', 'recomp.cpp', 'recomp_table.c', 'arm9_main.c', 'ds_runtime.h'):
        p = os.path.join(HERE, name)
        if not os.path.exists(p):
            sys.exit('missing %s in recomp/ - add it to the repo' % name)
        shutil.copy(p, dst)

    # 2) ARM.h: a field on ARMv5 that JumpTo uses to hand an entry to the Execute loop
    patch(os.path.join(SRC, 'ARM.h'),
          'class ARMv5 : public ARM\n{\npublic:\n',
          'class ARMv5 : public ARM\n{\npublic:\n    const void* RecompFn = nullptr; // RECOMP\n',
          '// RECOMP')

    arm = os.path.join(SRC, 'ARM.cpp')
    # 3) ARM.cpp: include
    patch(arm, '#include "ARMJIT_Memory.h"\n',
          '#include "ARMJIT_Memory.h"\n#include "recomp/recomp.h" // RECOMP\n', '#include "recomp/recomp.h"')
    # 4) JumpTo: after the optional CPSR restore, ask the table about the target
    patch(arm,
          '    u32 oldregion = R[15] >> 24;\n    u32 newregion = addr >> 24;\n\n    RegionCodeCycles = MemTimings[addr >> 12][0];\n\n    if (addr & 0x1)\n    {\n        addr &= ~0x1;\n        R[15] = addr+2;\n\n        if (newregion != oldregion) SetupCodeMem(addr);\n\n        // two-opcodes-at-once fetch\n        // doesn\'t matter if we put garbage in the MSbs there\n        if (addr & 0x2)\n        {\n            NextInstr[0] = CodeRead32(addr-2, true) >> 16;\n            Cycles += CodeCycles;\n            NextInstr[1] = CodeRead32(addr+2, false);',
          '    RecompFn = Recomp::Find(this, addr); // RECOMP_JUMP\n\n    u32 oldregion = R[15] >> 24;\n    u32 newregion = addr >> 24;\n\n    RegionCodeCycles = MemTimings[addr >> 12][0];\n\n    if (addr & 0x1)\n    {\n        addr &= ~0x1;\n        R[15] = addr+2;\n\n        if (newregion != oldregion) SetupCodeMem(addr);\n\n        // two-opcodes-at-once fetch\n        // doesn\'t matter if we put garbage in the MSbs there\n        if (addr & 0x2)\n        {\n            NextInstr[0] = CodeRead32(addr-2, true) >> 16;\n            Cycles += CodeCycles;\n            NextInstr[1] = CodeRead32(addr+2, false);',
          'RECOMP_JUMP')
    # 5) Execute (interpreter branch): run the native function before fetching the next instruction
    patch_in(arm, 'void ARMv5::Execute()', 'void ARMv4::Execute()',
          '        else\n#endif\n        {\n            if (CPSR & 0x20) // THUMB\n            {\n                if constexpr (mode == CPUExecuteMode::InterpreterGDB)\n                    GdbCheckC();\n\n                // prefetch\n                R[15] += 2;',
          '        else\n#endif\n        {\n            if (RecompFn) Recomp::Run(this); // RECOMP_RUN\n\n            if (CPSR & 0x20) // THUMB\n            {\n                if constexpr (mode == CPUExecuteMode::InterpreterGDB)\n                    GdbCheckC();\n\n                // prefetch\n                R[15] += 2;',
          'RECOMP_RUN')
    # 6) FillPipeline (savestate load etc.): drop any stale entry
    patch(arm,
          'void ARMv5::FillPipeline()\n{\n',
          'void ARMv5::FillPipeline()\n{\n    RecompFn = nullptr; // RECOMP_FILL\n',
          'RECOMP_FILL')

    # 7) core CMake: add the new sources
    patch(os.path.join(SRC, 'CMakeLists.txt'),
          'add_library(core STATIC\n    ARCodeFile.cpp\n',
          'add_library(core STATIC\n    recomp/recomp.cpp\n    recomp/recomp_table.c\n    recomp/arm9_main.c\n    ARCodeFile.cpp\n',
          'recomp/recomp.cpp')
    cm = os.path.join(SRC, 'CMakeLists.txt')
    s = open(cm).read()
    if 'RECOMP_INCLUDE' not in s:
        s += '\n# RECOMP_INCLUDE\ntarget_include_directories(core PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/recomp ${CMAKE_CURRENT_SOURCE_DIR})\n'
        s += 'set_source_files_properties(recomp/arm9_main.c recomp/recomp_table.c PROPERTIES COMPILE_FLAGS "-O1 -w")\n'
        open(cm, 'w').write(s)
        print('patched: melonDS-android-lib/src/CMakeLists.txt (include path)')

    # 8) frontend: force the interpreter (the JIT never reaches the hook)
    eab = os.path.join(ROOT, 'app/src/main/cpp/EmulatorArgsBuilder.cpp')
    patch(eab,
          'configuration.useJit ? std::make_optional(_jitArgs) : std::nullopt',
          'false /* RECOMP: interpreter only */ ? std::make_optional(_jitArgs) : std::nullopt',
          'RECOMP: interpreter only')


if __name__ == '__main__':
    main()
