#pragma once
#include <stdint.h>
static inline unsigned char _BitScanReverse(unsigned long *index, unsigned long mask) { if (!mask) return 0; *index = 31 - __builtin_clz((unsigned)mask); return 1; }
static inline unsigned char _BitScanForward(unsigned long *index, unsigned long mask) { if (!mask) return 0; *index = __builtin_ctz((unsigned)mask); return 1; }
#define _ReturnAddress() ((void *)0)
