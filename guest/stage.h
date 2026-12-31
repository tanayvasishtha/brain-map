/* What every program on the wall needs: a screen the host can read, a clock of
 * whole frames, and a second process that says how the program ended. */
#ifndef BRAINMAP_STAGE_H
#define BRAINMAP_STAGE_H

#include <stdint.h>
#include <stdio.h>

#define TICS_PER_SECOND 35

void fail(const char *what);
void stage_open(const char *program);
/* Shows 320 * 200 colour numbers and 256 RGB colours, then waits for the next tic. */
void stage_show(const uint8_t *pixels, const uint8_t *palette);
/* Forks. The child runs `play` and never returns; the parent watches it. */
void stage_run(void (*play)(void *), void *with, void (*tell)(FILE *));
uint64_t physical(int pagemap, const void *address);
/* Names a stretch of the program's memory for the map. */
void thing(FILE *out, const void *at, size_t size, const char *kind, const char *name);

#endif
