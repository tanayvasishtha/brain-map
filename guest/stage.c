#define _GNU_SOURCE
#include "stage.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "shared.h"

static struct bm_shared *shared;
static struct timespec next_frame;
static void (*tell_things)(FILE *);

void fail(const char *what) {
    fprintf(stderr, "brainmap: %s: %s\n", what, strerror(errno));
    exit(1);
}

uint64_t physical(int pagemap, const void *address) {
    uint64_t entry = 0;
    off_t at = (off_t)((uintptr_t)address / BM_PAGE * sizeof entry);
    if (pread(pagemap, &entry, sizeof entry, at) != sizeof entry) fail("pagemap");
    uint64_t frame = entry & ((1ULL << 55) - 1);
    return (entry >> 63) ? frame * BM_PAGE : 0;
}

void stage_open(const char *program) {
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
    /* The host is told this one number and the name; everything else is in the page. */
    printf("header 0x%llx %s\n", (unsigned long long)physical(pagemap, header), program);
    fflush(stdout);
    close(pagemap);
}

/* ---- who owns which page ---- */

static volatile sig_atomic_t asked;
static void ask(int signal) { (void)signal; asked = 1; }

static void pages_of(FILE *out, const char *who, const char *process) {
    char path[64], line[512];
    snprintf(path, sizeof path, "/proc/%s/maps", process);
    FILE *maps = fopen(path, "r");
    snprintf(path, sizeof path, "/proc/%s/pagemap", process);
    int pagemap = open(path, O_RDONLY);
    while (maps && pagemap >= 0 && fgets(line, sizeof line, maps)) {
        unsigned long from, to;
        char name[256] = "";
        if (sscanf(line, "%lx-%lx %*s %*s %*s %*s %255s", &from, &to, name) < 2 || from >> 47) continue;
        for (unsigned long at = from; at < to; at += BM_PAGE) {
            uint64_t page = physical(pagemap, (void *)at);
            if (page) fprintf(out, "page %llu %lu %s %s\n", (unsigned long long)page / BM_PAGE, at, who, *name ? name : "-");
        }
    }
    if (maps) fclose(maps);
    if (pagemap >= 0) close(pagemap);
}

void thing(FILE *out, const void *at, size_t size, const char *kind, const char *name) {
    if (at && size) fprintf(out, "thing %lu %zu %s %.8s\n", (unsigned long)at, size, kind, name);
}

/* What this machine's memory holds, for the page that shows the damage. Written
 * into a pipe between two frames, so that it leaves next to nothing behind. */
static void tell(void) {
    FILE *out = fopen("/held", "w");
    if (!out) return;
    char parent[16];
    snprintf(parent, sizeof parent, "%d", getppid());
    pages_of(out, "game", "self");
    pages_of(out, "watcher", parent);
    tell_things(out);
    int flags = open("/proc/kpageflags", O_RDONLY);
    uint64_t flag;
    for (unsigned long page = 0; flags >= 0 && read(flags, &flag, sizeof flag) == sizeof flag; page++)
        fprintf(out, "flags %lu %llx\n", page, (unsigned long long)flag);
    if (flags >= 0) close(flags);
    fclose(out);
}

void stage_show(const uint8_t *pixels, const uint8_t *palette) {
    struct bm_status *status = &shared->status;
    status->begun++;
    __sync_synchronize();
    memcpy(shared->pixels, pixels, BM_WIDTH * BM_HEIGHT);
    memcpy(shared->palette, palette, 768);
    __sync_synchronize();
    status->ended++;

    if (asked) { asked = 0; tell(); }
    if (!next_frame.tv_sec) clock_gettime(CLOCK_MONOTONIC, &next_frame);
    next_frame.tv_nsec += 1000000000L / TICS_PER_SECOND;
    if (next_frame.tv_nsec >= 1000000000L) { next_frame.tv_nsec -= 1000000000L; next_frame.tv_sec++; }
    clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &next_frame, NULL);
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

void stage_run(void (*play)(void *), void *with, void (*things)(FILE *)) {
    tell_things = things;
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
        signal(SIGUSR1, ask);
        signal(SIGPIPE, SIG_IGN);
        play(with);
        _exit(0);
    }
    close(said[1]);
    watch(game, said[0]);
}
