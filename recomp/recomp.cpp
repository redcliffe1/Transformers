// recomp.cpp - runtime glue for the lifted Transformers DS code.
//
// Flow: interpreter executes a BL/B/BX -> ARMv5::JumpTo -> Recomp::Find says
// "native version exists" -> the Execute loop calls Recomp::Run -> lifted C runs
// against a Cpu struct -> registers/flags are copied back -> JumpTo(LR).
//
// Only meaningful in interpreter mode (the JIT bypasses the Execute loop).

#include <string.h>
#include <vector>

#include "recomp.h"
#include "ARM.h"
#include "NDS.h"
#include "NDSCart.h"
#include "Platform.h"

extern "C"
{
#include "ds_runtime.h"

typedef void (*NativeFn)(Cpu*);
typedef struct
{
    uint32_t addr;     // function address, bit 0 clear
    uint32_t guard;    // expected first opcode (masked)
    uint32_t mask;     // 0xFFFFFFFF (ARM), 0xFFFF (Thumb), 0 = no check
    uint32_t thumb;    // 1 = Thumb function
    NativeFn fn;
} RecompEntry;

extern const RecompEntry recomp_table[];
extern const unsigned recomp_count;
extern const char recomp_gamecode[5];   // e.g. "TXYE", or "" to skip the check
}

namespace melonDS
{
namespace Recomp
{

static const u32 RegionBase = 0x02000000;
static const u32 RegionSize = 0x00400000;     // 4 MB main RAM

static ARMv5* g_cpu = nullptr;
static std::vector<u32> g_bits;               // one bit per halfword of main RAM
static bool g_ready = false;
static bool g_enabled = false;
static const void* g_cartSeen = nullptr;
static unsigned g_depth = 0;

static void Setup(ARMv5* cpu)
{
    g_cartSeen = cpu->NDS.GetNDSCart();
    g_enabled = false;

    if (!g_cartSeen) return;

    if (recomp_gamecode[0] != '\0')
    {
        const auto& hdr = cpu->NDS.GetNDSCart()->GetHeader();
        if (memcmp(hdr.GameCode, recomp_gamecode, 4) != 0)
        {
            Platform::Log(Platform::LogLevel::Info, "Recomp: game code mismatch, native code disabled\n");
            return;
        }
    }

    g_bits.assign((RegionSize / 2 + 31) / 32, 0);
    unsigned used = 0;
    for (unsigned i = 0; i < recomp_count; i++)
    {
        u32 off = recomp_table[i].addr - RegionBase;
        if (off >= RegionSize) continue;
        u32 bit = off >> 1;
        g_bits[bit >> 5] |= 1u << (bit & 31);
        used++;
    }
    g_enabled = used != 0;
    Platform::Log(Platform::LogLevel::Info, "Recomp: %u native functions active\n", used);
}

static const RecompEntry* Lookup(u32 a, u32 thumb)
{
    unsigned lo = 0, hi = recomp_count;
    while (lo < hi)
    {
        unsigned mid = (lo + hi) / 2;
        if (recomp_table[mid].addr < a) lo = mid + 1; else hi = mid;
    }
    if (lo < recomp_count && recomp_table[lo].addr == a && recomp_table[lo].thumb == thumb)
        return &recomp_table[lo];
    return nullptr;
}

const void* Find(ARMv5* cpu, u32 addr)
{
    u32 off = (addr & ~1u) - RegionBase;
    if (off >= RegionSize) return nullptr;                 // not in main RAM

    if (cpu->NDS.GetNDSCart() != g_cartSeen) Setup(cpu);
    if (!g_enabled) return nullptr;

    u32 bit = off >> 1;
    if (!((g_bits[bit >> 5] >> (bit & 31)) & 1)) return nullptr;

    const RecompEntry* e = Lookup(addr & ~1u, addr & 1);
    if (!e) return nullptr;

    if (e->mask)
    {
        // guard against overlays / different ROMs: first opcode must match
        u32 w = 0;
        u32 idx = (addr & ~1u) & cpu->NDS.MainRAMMask;
        memcpy(&w, cpu->NDS.MainRAM + idx, (idx + 4 <= cpu->NDS.MainRAMMask + 1) ? 4 : 2);
        if ((w & e->mask) != e->guard) return nullptr;
    }
    return e;
}

static void ToCpu(ARMv5* a, Cpu* c)
{
    for (int i = 0; i < 16; i++) c->r[i] = a->R[i];
    c->N = (a->CPSR >> 31) & 1;
    c->Z = (a->CPSR >> 30) & 1;
    c->C = (a->CPSR >> 29) & 1;
    c->V = (a->CPSR >> 28) & 1;
    c->Q = (a->CPSR >> 27) & 1;
}

static void FromCpu(ARMv5* a, const Cpu* c)
{
    for (int i = 0; i < 15; i++) a->R[i] = c->r[i];       // PC is set by JumpTo
    a->CPSR = (a->CPSR & 0x07FFFFFFu)
            | (c->N << 31) | (c->Z << 30) | (c->C << 29) | (c->V << 28) | (c->Q << 27);
}

void Run(ARMv5* cpu)
{
    const RecompEntry* e = (const RecompEntry*)cpu->RecompFn;
    cpu->RecompFn = nullptr;

    g_cpu = cpu;
    Cpu c;
    ToCpu(cpu, &c);
    u32 ret = cpu->R[14];                                  // return address at entry

    g_depth = 1;
    e->fn(&c);
    g_depth = 0;

    FromCpu(cpu, &c);
    cpu->JumpTo(ret);                                      // like 'bx lr'
    cpu->RecompFn = nullptr;                               // run the instruction at 'ret' in the interpreter
}

}
}

// ---------------------------------------------------------------------------
// Host side of ds_runtime.h
// ---------------------------------------------------------------------------
using melonDS::Recomp::g_cpu;

extern "C"
{

uint32_t rd32(Cpu*, uint32_t a)
{
    uint32_t v;
    g_cpu->DataRead32(a & ~3u, &v);
    g_cpu->AddCycles_CD();
    return v;
}

uint16_t rd16(Cpu*, uint32_t a)
{
    uint32_t v;
    g_cpu->DataRead16(a & ~1u, &v);
    g_cpu->AddCycles_CD();
    return (uint16_t)v;
}

uint8_t rd8(Cpu*, uint32_t a)
{
    uint32_t v;
    g_cpu->DataRead8(a, &v);
    g_cpu->AddCycles_CD();
    return (uint8_t)v;
}

void wr32(Cpu*, uint32_t a, uint32_t v)
{
    g_cpu->DataWrite32(a & ~3u, v);
    g_cpu->AddCycles_CD();
}

void wr16(Cpu*, uint32_t a, uint16_t v)
{
    g_cpu->DataWrite16(a & ~1u, v);
    g_cpu->AddCycles_CD();
}

void wr8(Cpu*, uint32_t a, uint8_t v)
{
    g_cpu->DataWrite8(a, v);
    g_cpu->AddCycles_CD();
}

// Direct calls to functions that are native too. gen_table.py only enables
// functions whose callees are all native, so the fallback below should never run.
void rt_call(Cpu* c, uint32_t target)
{
    unsigned lo = 0, hi = recomp_count;
    uint32_t a = target & ~1u;
    while (lo < hi)
    {
        unsigned mid = (lo + hi) / 2;
        if (recomp_table[mid].addr < a) lo = mid + 1; else hi = mid;
    }
    if (lo < recomp_count && recomp_table[lo].addr == a && recomp_table[lo].thumb == (target & 1))
    {
        recomp_table[lo].fn(c);
        return;
    }
    melonDS::Platform::Log(melonDS::Platform::LogLevel::Error,
                           "Recomp: native code called unlisted target %08X\n", target);
}

void rt_swi(Cpu*, uint32_t num)
{
    melonDS::Platform::Log(melonDS::Platform::LogLevel::Error,
                           "Recomp: SWI %X inside native code (function should be excluded)\n", num);
}

}
