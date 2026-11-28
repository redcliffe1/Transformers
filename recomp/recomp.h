// recomp.h - hook between the melonDS ARM9 interpreter and lifted native code.
#ifndef MELONDS_RECOMP_H
#define MELONDS_RECOMP_H

#include "types.h"

namespace melonDS
{
class ARMv5;

namespace Recomp
{

// Called from ARMv5::JumpTo. Returns an opaque entry pointer if a native
// version of the function at 'addr' (bit 0 = Thumb) should run, else nullptr.
const void* Find(ARMv5* cpu, u32 addr);

// Called from the ARMv5 interpreter loop when Find() returned an entry.
// Runs the native function, then returns to the address held in LR.
void Run(ARMv5* cpu);

}
}

#endif
