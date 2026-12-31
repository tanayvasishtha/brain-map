/* Runs Freedoom's built-in demo on a virtual clock and draws into pages the
 * host can read. The parent process only counts and reports how the game
 * ended, so "the game died" and "Linux died" can be told apart.
 *
 * Time never comes from the clock: every drawn frame is one tic. Two copies
 * of one machine therefore draw the same frame at the same tic. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "doomgeneric.h"
#include "i_video.h"
#include "shared.h"

#define TICS_PER_SECOND 35

static struct bm_shared *shared;
static uint64_t virtual_us;
static struct timespec next_frame;
static FILE *dump;
static long dump_frames;

static void fail(const char *what) {
    fprintf(stderr, "brainmap: %s: %s\n", what, strerror(errno));
    exit(1);
}

static uint64_t physical(int pagemap, const void *address) {
    uint64_t entry = 0;
    off_t at = (off_t)((uintptr_t)address / BM_PAGE * sizeof entry);
    if (pread(pagemap, &entry, sizeof entry, at) != sizeof entry) fail("pagemap");
    uint64_t frame = entry & ((1ULL << 55) - 1);
    return (entry >> 63) ? frame * BM_PAGE : 0;
}

static void share(void) {
    shared = mmap(NULL, sizeof *shared, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_ANONYMOUS, -1, 0);
    if (shared == MAP_FAILED) fail("mmap");
    if (mlock(shared, sizeof *shared) != 0) fail("mlock");
    memset(shared, 0, sizeof *shared);

    int pagemap = open("/proc/self/pagemap", O_RDONLY);
    if (pagemap < 0) fail("open pagemap");
    struct bm_header *header = &shared->header;
    for (int i = 0; i < BM_PIXEL_PAGES; i++)
        header->pixels[i] = physical(pagemap, shared->pixels + i * BM_PAGE);
    header->palette = physical(pagemap, shared->palette);
    header->status = physical(pagemap, &shared->status);
    header->version = 1;
    header->width = BM_WIDTH;
    header->height = BM_HEIGHT;
    header->pixel_pages = BM_PIXEL_PAGES;
    memcpy(header->magic, BM_MAGIC, sizeof header->magic);
    /* The host is told this one number; everything else is in the page. */
    printf("header 0x%llx\n", (unsigned long long)physical(pagemap, header));
    fflush(stdout);
    close(pagemap);
}

void DG_Init(void) { clock_gettime(CLOCK_MONOTONIC, &next_frame); }

void DG_DrawFrame(void) {
    struct bm_status *status = &shared->status;
    status->begun++;
    __sync_synchronize();
    memcpy(shared->pixels, DG_ScreenBuffer, BM_WIDTH * BM_HEIGHT);
    for (int i = 0; i < 256; i++) {
        shared->palette[i * 3] = colors[i].r;
        shared->palette[i * 3 + 1] = colors[i].g;
        shared->palette[i * 3 + 2] = colors[i].b;
    }
    __sync_synchronize();
    status->ended++;
    virtual_us = (status->ended * 1000000 + TICS_PER_SECOND - 1) / TICS_PER_SECOND;

    if (dump) {
        fwrite(shared->palette, 768, 1, dump);
        fwrite(shared->pixels, BM_WIDTH * BM_HEIGHT, 1, dump);
        if ((long)status->ended >= dump_frames) { fclose(dump); _exit(0); }
        return;
    }
    next_frame.tv_nsec += 1000000000L / TICS_PER_SECOND;
    if (next_frame.tv_nsec >= 1000000000L) { next_frame.tv_nsec -= 1000000000L; next_frame.tv_sec++; }
    clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next_frame, NULL);
}

void DG_SleepMs(uint32_t ms) { virtual_us += (uint64_t)ms * 1000; }
uint32_t DG_GetTicksMs(void) { return (uint32_t)(virtual_us / 1000); }
int DG_GetKey(int *pressed, unsigned char *key) { (void)pressed; (void)key; return 0; }
void DG_SetWindowTitle(const char *title) { (void)title; }

static void play(const char *wad) {
    char *arguments[] = {"doom", "-iwad", (char *)wad, "-nosound", "-nomusic", "-nogui", "-playdemo", "demo1", NULL};
    doomgeneric_Create(8, arguments);
    for (;;) doomgeneric_Tick();
}

/* Keeps the last of what the game says, counts, and writes the obituary. */
static void watch(pid_t game, int said) {
    struct bm_status *status = &shared->status;
    char last[BM_MESSAGE] = {0};
    size_t length = 0;
    for (;;) {
        status->heart++;
        struct pollfd ready = {.fd = said, .events = POLLIN};
        if (poll(&ready, 1, 10) > 0 && (ready.revents & POLLIN)) {
            char piece[BM_MESSAGE];
            ssize_t got = read(said, piece, sizeof piece);
            if (got > 0) {
                size_t keep = length + (size_t)got > sizeof last ? sizeof last - (size_t)got : length;
                memmove(last, last + (length - keep), keep);
                memcpy(last + keep, piece, (size_t)got);
                length = keep + (size_t)got;
            }
        }
        int how;
        if (!status->game_over && waitpid(game, &how, WNOHANG) == game) {
            memcpy(status->message, last, length);
            status->message_length = (uint32_t)length;
            status->signal = WIFSIGNALED(how) ? WTERMSIG(how) : 0;
            status->code = WIFEXITED(how) ? WEXITSTATUS(how) : 0;
            __sync_synchronize();
            status->game_over = 1;
        }
        if (ready.revents & POLLHUP) usleep(10000);
    }
}

int main(int count, char **values) {
    if (count < 2) { fprintf(stderr, "usage: brainmap-guest WAD [DUMP FRAMES]\n"); return 2; }
    share();
    if (count == 4) {
        dump = fopen(values[2], "wb");
        if (!dump) fail("open dump");
        dump_frames = atol(values[3]);
        play(values[1]);
    }
    int said[2];
    if (pipe(said) != 0) fail("pipe");
    pid_t game = fork();
    if (game < 0) fail("fork");
    if (game == 0) {
        dup2(said[1], 1);
        dup2(said[1], 2);
        close(said[0]);
        close(said[1]);
        setvbuf(stdout, NULL, _IOLBF, 0);
        play(values[1]);
    }
    close(said[1]);
    watch(game, said[0]);
}
