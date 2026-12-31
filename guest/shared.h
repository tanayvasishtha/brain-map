/* What the guest shares with the host. The host reads these pages through the
 * machine's memory, so they stay readable after the guest's kernel is dead. */
#ifndef BRAINMAP_SHARED_H
#define BRAINMAP_SHARED_H

#include <stdint.h>

#define BM_PAGE 4096
#define BM_WIDTH 320
#define BM_HEIGHT 200
#define BM_PIXEL_PAGES 16 /* 320 * 200 = 64000 bytes */
#define BM_MESSAGE 512

static const char BM_MAGIC[16] = "BRAINMAP-SCREEN";

/* One page. The physical addresses are fixed before the machine is captured. */
struct bm_header {
    char magic[16];
    uint32_t version;
    uint32_t width;
    uint32_t height;
    uint32_t pixel_pages;
    uint64_t pixels[BM_PIXEL_PAGES];
    uint64_t palette;
    uint64_t status;
};

/* One page. begun == ended means the frame in the pixel pages is whole. */
struct bm_status {
    volatile uint64_t begun;
    volatile uint64_t ended;
    volatile uint64_t heart;     /* counts up while the guest still schedules */
    volatile uint32_t game_over; /* 1 once the game's process has ended */
    volatile int32_t signal;     /* the signal that ended it, or 0 */
    volatile int32_t code;       /* its exit code, or 0 */
    volatile uint32_t message_length;
    char message[BM_MESSAGE];    /* the last thing the game said */
};

struct bm_shared {
    union { struct bm_header header; uint8_t page0[BM_PAGE]; };
    union { struct bm_status status; uint8_t page1[BM_PAGE]; };
    uint8_t palette[BM_PAGE]; /* 256 * RGB */
    uint8_t pixels[BM_PIXEL_PAGES * BM_PAGE];
};

#endif
