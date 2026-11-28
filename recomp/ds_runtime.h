/* ds_runtime.h - runtime ABI shared by all lifted DS code.
 *
 * Lifted functions have the signature:  void fn_XXXXXXXX(Cpu *c)
 * They read/write c->r[], the flags, and memory through rd/wr helpers below.
 * The emulator core supplies the real rd/wr functions (bus, MMIO, TCM, cache...).
 */
#ifndef DS_RUNTIME_H
#define DS_RUNTIME_H
#include <stdint.h>

typedef struct Cpu {
    uint32_t r[16];
    uint32_t N, Z, C, V;      /* each 0 or 1 */
    uint32_t Q;               /* sticky saturation flag */
} Cpu;

/* --- Provided by the host (emulator core / test harness) ---
 * Contract: rd32/wr32 ignore address bits [1:0]; rd16/wr16 ignore bit 0.
 * The lifted code passes the raw (possibly unaligned) address. */
uint32_t rd32(Cpu *c, uint32_t a);
uint16_t rd16(Cpu *c, uint32_t a);
uint8_t  rd8 (Cpu *c, uint32_t a);
void     wr32(Cpu *c, uint32_t a, uint32_t v);
void     wr16(Cpu *c, uint32_t a, uint16_t v);
void     wr8 (Cpu *c, uint32_t a, uint8_t v);

/* Call/jump into code that may or may not be recompiled (interpreter fallback). */
void rt_call(Cpu *c, uint32_t target);      /* like BL: returns when callee returns */
void rt_swi(Cpu *c, uint32_t num);          /* BIOS call */

/* --- Helpers used by lifted code --- */
static inline uint32_t ror32(uint32_t v, uint32_t s) { s &= 31; return s ? (v >> s) | (v << (32 - s)) : v; }

/* unaligned word load: aligned read then rotate (ARMv5 behaviour) */
static inline uint32_t rd32u(Cpu *c, uint32_t a) { return ror32(rd32(c, a), (a & 3) * 8); }

/* Register-specified shifts. s = low byte of Rs. *co = carry out (in/out). */
static inline uint32_t sh_lsl(uint32_t v, uint32_t s, uint32_t *co) {
    s &= 255;
    if (s == 0) return v;
    if (s < 32) { *co = (v >> (32 - s)) & 1; return v << s; }
    if (s == 32) { *co = v & 1; return 0; }
    *co = 0; return 0;
}
static inline uint32_t sh_lsr(uint32_t v, uint32_t s, uint32_t *co) {
    s &= 255;
    if (s == 0) return v;
    if (s < 32) { *co = (v >> (s - 1)) & 1; return v >> s; }
    if (s == 32) { *co = v >> 31; return 0; }
    *co = 0; return 0;
}
static inline uint32_t sh_asr(uint32_t v, uint32_t s, uint32_t *co) {
    s &= 255;
    if (s == 0) return v;
    if (s < 32) { *co = (v >> (s - 1)) & 1; return (uint32_t)((int32_t)v >> s); }
    *co = v >> 31; return (uint32_t)((int32_t)v >> 31);
}
static inline uint32_t sh_ror(uint32_t v, uint32_t s, uint32_t *co) {
    s &= 255;
    if (s == 0) return v;
    s &= 31;
    if (s == 0) { *co = v >> 31; return v; }
    *co = (v >> (s - 1)) & 1; return ror32(v, s);
}

#endif
