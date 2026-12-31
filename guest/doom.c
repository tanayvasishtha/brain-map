/* Runs Freedoom's built-in demo on a virtual clock. Time never comes from the
 * clock: every drawn frame is one tic. Two copies of one machine therefore
 * draw the same frame at the same tic. */
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "doomgeneric.h"
#include "i_video.h"
#include "r_state.h"
#include "stage.h"
#include "w_wad.h"

static uint64_t virtual_us, drawn;
static FILE *dump;
static uint64_t dump_frames;

static void tell_doom(FILE *out) {
    int sprites = W_CheckNumForName("S_START"), sprites_end = W_CheckNumForName("S_END");
    int flats = W_CheckNumForName("F_START"), flats_end = W_CheckNumForName("F_END");
    int patches = W_CheckNumForName("P_START"), patches_end = W_CheckNumForName("P_END");
    for (int i = 0; i < (int)numlumps; i++) {
        const char *kind = i > sprites && i < sprites_end ? "sprite" : i > flats && i < flats_end ? "floor"
                         : i > patches && i < patches_end ? "wall" : "lump";
        thing(out, lumpinfo[i].cache, (size_t)lumpinfo[i].size, kind, lumpinfo[i].name);
    }
    thing(out, vertexes, numvertexes * sizeof *vertexes, "level", "corners");
    thing(out, segs, numsegs * sizeof *segs, "level", "walls");
    thing(out, sectors, numsectors * sizeof *sectors, "level", "rooms");
    thing(out, subsectors, numsubsectors * sizeof *subsectors, "level", "areas");
    thing(out, nodes, numnodes * sizeof *nodes, "level", "tree");
    thing(out, lines, numlines * sizeof *lines, "level", "lines");
    thing(out, sides, numsides * sizeof *sides, "level", "sides");
}

void DG_Init(void) {}

void DG_DrawFrame(void) {
    uint8_t palette[768];
    for (int i = 0; i < 256; i++) {
        palette[i * 3] = colors[i].r;
        palette[i * 3 + 1] = colors[i].g;
        palette[i * 3 + 2] = colors[i].b;
    }
    drawn++;
    virtual_us = (drawn * 1000000 + TICS_PER_SECOND - 1) / TICS_PER_SECOND;
    if (dump) {
        fwrite(palette, sizeof palette, 1, dump);
        fwrite(DG_ScreenBuffer, 320 * 200, 1, dump);
        if (drawn >= dump_frames) { fclose(dump); _exit(0); }
        return;
    }
    stage_show((const uint8_t *)DG_ScreenBuffer, palette);
}

void DG_SleepMs(uint32_t ms) { virtual_us += (uint64_t)ms * 1000; }
uint32_t DG_GetTicksMs(void) { return (uint32_t)(virtual_us / 1000); }
int DG_GetKey(int *pressed, unsigned char *key) { (void)pressed; (void)key; return 0; }
void DG_SetWindowTitle(const char *title) { (void)title; }

static void play(void *wad) {
    char *arguments[] = {"doom", "-iwad", (char *)wad, "-nosound", "-nomusic", "-nogui", "-playdemo", "demo1", NULL};
    doomgeneric_Create(8, arguments);
    for (;;) doomgeneric_Tick();
}

int main(int count, char **values) {
    if (count < 2) { fprintf(stderr, "usage: guest WAD [DUMP FRAMES]\n"); return 2; }
    if (count == 4) {
        dump = fopen(values[2], "wb");
        if (!dump) fail("open dump");
        dump_frames = strtoull(values[3], NULL, 10);
        play(values[1]);
    }
    stage_open("doom");
    stage_run(play, values[1], tell_doom);
}
