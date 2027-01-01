// Times a disk from inside a machine, past its cache. cost read|write FILE MIB, or cost pick|put FILE COUNT
// read and write go through the file 1 MiB at a time and print seconds. pick and put read and write
// 4 KiB at random places, one at a time, and print the median and the 99th percentile in microseconds.
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

enum { SMALL = 4096, LARGE = 1 << 20 };

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

static uint64_t next(uint64_t *state) { // xorshift
    *state ^= *state << 13, *state ^= *state >> 7, *state ^= *state << 17;
    return *state;
}

static int smaller(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

int main(int count, char **word) {
    if (count != 4) return 2;
    int writes = !strcmp(word[1], "write") || !strcmp(word[1], "put"), whole = !strcmp(word[1], "read") || !strcmp(word[1], "write");
    long n = atol(word[3]);
    int file = open(word[2], (writes ? O_RDWR | O_CREAT : O_RDONLY) | O_DIRECT, 0644);
    size_t size = whole ? LARGE : SMALL;
    char *data;
    if (file < 0 || n < 1 || posix_memalign((void **)&data, SMALL, LARGE)) return perror(word[2]), 1;
    uint64_t state = (uint64_t)(now() * 1e9) | 1; // the data is new each time, or a write could be stored as none
    for (size_t at = 0; at < LARGE; at += 8) *(uint64_t *)(data + at) = next(&state);
    struct stat about;
    fstat(file, &about);
    uint64_t blocks = about.st_size / SMALL;
    double *took = malloc(n * sizeof *took), began = now();
    if (!whole && !blocks) return 1;
    for (long i = 0; i < n; i++) {
        off_t at = whole ? i * LARGE : (off_t)(next(&state) % blocks) * SMALL;
        if (writes) *(uint64_t *)data = next(&state);
        double start = now();
        ssize_t done = writes ? pwrite(file, data, size, at) : pread(file, data, size, at);
        took[i] = (now() - start) * 1e6;
        if (done != (ssize_t)size) return perror("a read or a write"), 1;
    }
    if (writes && fsync(file)) return perror("fsync"), 1;
    double all = now() - began;
    qsort(took, n, sizeof *took, smaller);
    if (whole) printf("%.4f\n", all);
    else printf("%.1f %.1f\n", took[n / 2], took[n * 99 / 100]);
}
