// Checks the disks of a virtax 0.1 storage server against the checksums virtax keeps beside
// every write, and with --repair puts damaged bytes right. Needs nothing but this file:
//   cc -O2 -pthread diskcheck.c -o diskcheck && sudo ./diskcheck /var/lib/virtax/storage /var/lib/virtax/pool.img
// Reads only, and can run beside a working virtax, unless --repair is given.
// Exit: 0 nothing wrong, 1 damage left, 2 could not check.
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <pthread.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

// From worker/storage/src/engine/format.rs in virtax 0.1.30.
enum { BLOCK = 4096, CRC_AT = BLOCK - 4, ENTRIES_AT = 32, ENTRY = 24, MAX_ENTRIES = (CRC_AT - ENTRIES_AT) / ENTRY, LOG = 1 };
#define SEGMENT (64u << 20)
enum { BLOCKS = SEGMENT / BLOCK, CHOICES = 16, STALE = 64 };

static void fail(const char *form, ...) {
    va_list args;
    va_start(args, form);
    fprintf(stderr, "diskcheck: ");
    vfprintf(stderr, form, args);
    fprintf(stderr, "\n");
    exit(2);
}

static uint16_t u16(const uint8_t *at) { uint16_t v; memcpy(&v, at, 2); return v; }
static uint32_t u32(const uint8_t *at) { uint32_t v; memcpy(&v, at, 4); return v; }
static uint64_t u64(const uint8_t *at) { uint64_t v; memcpy(&v, at, 8); return v; }

// CRC-32C without its first and last inversion, so that it is linear.
static uint32_t table[256];
static bool fast;

#ifdef __x86_64__
__attribute__((target("sse4.2"))) static uint32_t raw_fast(uint32_t sum, const uint8_t *at, size_t len) {
    uint64_t wide = sum;
    for (; len >= 8; at += 8, len -= 8) wide = __builtin_ia32_crc32di(wide, u64(at));
    for (sum = (uint32_t)wide; len; at++, len--) sum = __builtin_ia32_crc32qi(sum, *at);
    return sum;
}
#else
#define raw_fast raw_slow
static uint32_t raw_slow(uint32_t sum, const uint8_t *at, size_t len);
#endif

static uint32_t raw_slow(uint32_t sum, const uint8_t *at, size_t len) {
    while (len--) sum = sum >> 8 ^ table[(sum ^ *at++) & 255];
    return sum;
}

static uint32_t raw(uint32_t sum, const uint8_t *at, size_t len) { return fast ? raw_fast(sum, at, len) : raw_slow(sum, at, len); }
static uint32_t crc(const uint8_t *at, size_t len) { return ~raw(~0u, at, len); }

static void start_crc(void) {
    for (uint32_t byte = 0; byte < 256; byte++) {
        uint32_t sum = byte;
        for (int bit = 0; bit < 8; bit++) sum = sum >> 1 ^ (sum & 1 ? 0x82f63b78u : 0);
        table[byte] = sum;
    }
#ifdef __x86_64__
    fast = __builtin_cpu_supports("sse4.2") && !getenv("DISKCHECK_SLOW");
#endif
}

enum { SERVER, POOL };
static const char *const NAMES[] = {"server", "pool"};

// One copy of a segment: where it is, and what was read of it.
typedef struct {
    char *path;     // null where there is no such copy
    uint64_t base;  // where it starts in the file
    uint8_t *data;
    uint8_t *held;  // per block: 0 never written, 1 read, 2 the disk would not read it
} Copy;

typedef struct {
    char *layer;
    uint64_t tag;
    uint32_t ordinal;
    Copy copies[2];
} Segment;

typedef enum { MENDED_BY_COPY, MENDED_BY_CHOICE, LOST } Way;

typedef struct {
    int copy;
    uint32_t at, len;    // in the segment
    int64_t disk;        // byte of the disk, or -1 for virtax's own record
    bool held, missing;  // held: nothing after it in this copy is right yet
    Way way;
} Finding;

// Where the log says a stretch of the disk was written. A later place in the log wins.
typedef struct {
    uint64_t tag, place, sector;
    uint32_t sectors;
} Write;

typedef struct {
    Finding *all;
    Write *writes;
    size_t count, room, write_count, write_room;
    uint64_t runs, bytes;
} Found;

static void note(Found *found, Write one) {
    if (found->write_count == found->write_room && !(found->writes = realloc(found->writes, (found->write_room = found->write_room * 2 + 256) * sizeof one))) fail("out of memory");
    found->writes[found->write_count++] = one;
}

static void add(Found *found, Finding one) {
    if (found->count == found->room && !(found->all = realloc(found->all, (found->room = found->room * 2 + 64) * sizeof one))) fail("out of memory");
    found->all[found->count++] = one;
}

static void load(Copy *copy) {
    if (!copy->path) return;
    int file = open(copy->path, O_RDONLY | O_CLOEXEC);
    if (file < 0) {  // a segment virtax gave back a moment ago
        if (errno == ENOENT) { copy->path = NULL; return; }
        fail("%s: %s", copy->path, strerror(errno));
    }
    posix_fadvise(file, (off_t)copy->base, SEGMENT, POSIX_FADV_DONTNEED);
    memset(copy->data, 0, SEGMENT);
    memset(copy->held, 0, BLOCKS);
    off_t at = (off_t)copy->base, end = at + SEGMENT;
    while (at < end) {
        off_t from = lseek(file, at, SEEK_DATA);
        if (from < 0 && errno == ENXIO) break;
        if (from < 0) from = at;
        off_t to = lseek(file, from, SEEK_HOLE);
        if (to < 0 || to > end) to = end;
        if (from >= end) break;
        from -= from % BLOCK;
        for (at = from; at < to;) {
            size_t want = (size_t)(to - at), index = (size_t)(at - (off_t)copy->base);
            ssize_t got = pread(file, copy->data + index, want, at);
            if (got < 0 && errno == EINTR) continue;
            if (got < 0) {  // find the blocks that cannot be read, and go on past them
                want = BLOCK;
                got = pread(file, copy->data + index, want, at);
                if (got < 0) { memset(copy->data + index, 0xee, BLOCK), copy->held[index / BLOCK] = 2, at += BLOCK; continue; }
            }
            if (!got) break;
            memset(copy->held + index / BLOCK, 1, ((size_t)got + index % BLOCK + BLOCK - 1) / BLOCK);
            at += got;
        }
        at = to;
    }
    close(file);
}

static bool written(const Copy *copy, uint32_t at, uint32_t len) {
    if (!copy->path) return false;
    for (uint32_t block = at / BLOCK; block <= (at + len - 1) / BLOCK; block++)
        if (!copy->held[block]) return false;
    return true;
}

static uint32_t payload(const uint8_t *record) {
    uint64_t sectors = 0;
    for (unsigned i = 0; i < u16(record + 6); i++)
        if (record[ENTRIES_AT + i * ENTRY + 12] == 1) sectors += u32(record + ENTRIES_AT + i * ENTRY + 8);
    return sectors > SEGMENT / 512 ? SEGMENT : (uint32_t)((sectors * 512 + BLOCK - 1) / BLOCK * BLOCK);
}

// A record of one batch of writes, whole and this layer's. `seq` is the number it must have, or 0 for any.
static bool record_right(const Segment *segment, const uint8_t *record, uint32_t at, uint64_t seq, bool later) {
    if (memcmp(record, "VXLB", 4) || u16(record + 4) != 1 || u16(record + 6) > MAX_ENTRIES || u64(record + 8) != segment->tag) return false;
    if (seq && (later ? u64(record + 16) < seq : u64(record + 16) != seq)) return false;
    return crc(record, CRC_AT) == u32(record + CRC_AT) && at + BLOCK + (uint64_t)payload(record) <= SEGMENT;
}

// Both copies are damaged, in different places. Wherever they differ one of them is right, and
// the checksum says which: a CRC is linear, so each place flips a known set of its 32 bits, and
// the places to change are the one answer to 32 equations. With CHOICES places or fewer, a
// wrong answer passes once in 65,536 at most. Leaves the right bytes in both.
// A place is one bit where few differ, else one byte, else a row of bytes, as a ruined block is.
static bool choose(uint8_t *a, uint8_t *b, uint32_t len, uint32_t right) {
    struct { uint32_t from, to; uint8_t mask; } places[CHOICES];
    uint32_t count = CHOICES + 1, one = 0;
    for (int size = 0; size < 3 && count > CHOICES; size++) {
        count = 0;
        for (uint32_t i = 0; i < len && count <= CHOICES; i++) {
            uint8_t change = a[i] ^ b[i];
            if (size == 2 && change && count && places[count - 1].to == i) { places[count - 1].to++; continue; }
            while (change && count <= CHOICES) {
                uint8_t mask = size ? 255 : change & -change;
                if (count < CHOICES) places[count].from = i, places[count].to = i + 1, places[count].mask = mask;
                count++, change &= (uint8_t)~mask;
            }
        }
    }
    if (!count || count > CHOICES) return false;
    static const uint8_t none[BLOCK];
    uint32_t sums[CHOICES], picks[CHOICES], wanted = crc(a, len) ^ right, answer = 0;
    for (uint32_t i = 0; i < count; i++) {
        uint32_t sum = 0;
        for (uint32_t at = places[i].from; at < places[i].to; at++) {
            uint8_t change = (a[at] ^ b[at]) & places[i].mask;
            sum = raw(sum, &change, 1);
        }
        for (uint32_t left = len - places[i].to; left; left -= left < BLOCK ? left : BLOCK) sum = raw(sum, none, left < BLOCK ? left : BLOCK);
        sums[i] = sum, picks[i] = 1u << i;
    }
    for (uint32_t i = 0; i < count; i++) {  // each place in turn is the only one left with its lowest bit
        if (!sums[i]) return false;         // more than one answer
        one = sums[i] & -sums[i];
        for (uint32_t j = 0; j < count; j++)
            if (j != i && sums[j] & one) sums[j] ^= sums[i], picks[j] ^= picks[i];
        if (wanted & one) wanted ^= sums[i], answer ^= picks[i];
    }
    if (wanted) return false;
    for (uint32_t i = 0; i < count; i++)
        for (uint32_t at = places[i].from; answer >> i & 1 && at < places[i].to; at++) a[at] ^= (a[at] ^ b[at]) & places[i].mask;
    memcpy(b, a, len);
    return crc(a, len) == right;
}

static uint32_t differ(const uint8_t *a, const uint8_t *b, uint32_t len, uint32_t *first) {
    uint32_t count = 0;
    for (uint32_t i = 0; i < len; i++)
        if (a[i] != b[i] && !count++) *first = i;
    return count;
}

// Judges one run of bytes in both copies. `good` says which copies are right.
static void judge(Segment *segment, Found *found, uint32_t at, uint32_t len, int64_t disk, const bool good[2], const bool held[2], const uint32_t *sums, int ways) {
    Copy *copies = segment->copies;
    bool chosen = false, whole[2] = {written(&copies[0], at, len), written(&copies[1], at, len)};
    if (!good[0] && !good[1] && whole[0] && whole[1])
        for (int i = 0; i < ways && !chosen; i++) chosen = choose(copies[0].data + at, copies[1].data + at, disk < 0 ? CRC_AT : len, sums[i]);
    for (int c = 0; c < 2; c++) {
        if (good[c] || !copies[c].path) continue;
        uint32_t first = 0;
        Finding one = {.copy = c, .at = at, .len = len, .disk = disk, .held = held[c], .missing = !whole[c], .way = chosen ? MENDED_BY_CHOICE : good[!c] ? MENDED_BY_COPY : LOST};
        if (good[!c]) {
            differ(copies[c].data + at, copies[!c].data + at, len, &first);
            memcpy(copies[c].data + at, copies[!c].data + at, len);
            if (disk >= 0) one.disk += first;
        }
        add(found, one);
    }
}

// Whether a copy that lacks the other's record here holds no damaged record, but what was there before it.
static bool older(const uint8_t *bad, const uint8_t *good) {
    uint32_t first;
    return crc(bad, CRC_AT) == u32(bad + CRC_AT) || differ(bad, good, BLOCK, &first) > STALE || (!u64(bad) && !memcmp(bad, bad + 8, BLOCK - 8));
}

static void walk(Segment *segment, Found *found) {
    Copy *copies = segment->copies;
    uint64_t seq = 0;
    for (uint32_t at = BLOCK; at + BLOCK <= SEGMENT;) {
        bool good[2], held[2] = {false, false};
        for (int c = 0; c < 2; c++) {
            good[c] = copies[c].path && record_right(segment, copies[c].data + at, at, seq, false);
            if (!good[c]) continue;
            for (size_t i = 0; i < found->count; i++)
                if (found->all[i].copy == c) found->all[i].held = false;
        }
        if (good[0] && good[1] && memcmp(copies[0].data + at, copies[1].data + at, BLOCK)) fail("%s: two different records at %u of segment %u", segment->layer, at, segment->ordinal);
        if (!good[0] && !good[1]) {
            uint8_t *a = copies[0].data + at, *b = copies[1].data + at;
            uint32_t sums[2] = {u32(a + CRC_AT), u32(b + CRC_AT)};
            bool marked = !memcmp(a, "VXLB", 4) || !memcmp(b, "VXLB", 4);
            if (marked && written(&copies[0], at, BLOCK) && written(&copies[1], at, BLOCK)) {
                for (int i = 0; i < 2 && !good[0]; i++)
                    if (choose(a, b, CRC_AT, sums[i])) memcpy(a + CRC_AT, &sums[i], 4), memcpy(b + CRC_AT, &sums[i], 4), good[0] = good[1] = record_right(segment, a, at, seq, false);
                if (good[0])
                    for (int c = 0; c < 2; c++) add(found, (Finding){.copy = c, .at = at, .len = BLOCK, .disk = -1, .way = MENDED_BY_CHOICE});
            }
            if (!good[0]) {  // the end of the log, or a lost record with more behind it
                uint32_t next = at + BLOCK;
                for (; next + BLOCK <= SEGMENT; next += BLOCK)
                    if ((copies[0].path && record_right(segment, copies[0].data + next, next, seq + 1, true)) || (copies[1].path && record_right(segment, copies[1].data + next, next, seq + 1, true))) break;
                bool more = next + BLOCK <= SEGMENT && seq;
                bool torn[2];
                for (int c = 0; c < 2; c++) {
                    const uint8_t *record = copies[c].data + at;
                    torn[c] = copies[c].path && !memcmp(record, "VXLB", 4) && u64(record + 8) == segment->tag && crc(record, CRC_AT) != u32(record + CRC_AT);
                    if (copies[c].path && (more || torn[c])) add(found, (Finding){.copy = c, .at = at, .len = more ? next - at : BLOCK, .disk = -1, .missing = !written(&copies[c], at, BLOCK), .way = LOST});
                }
                if (!more) return;
                seq = 0, at = next;
                continue;
            }
        } else if (good[0] != good[1]) {
            int bad = good[0];
            held[bad] = copies[bad].path && older(copies[bad].data + at, copies[!bad].data + at);
            judge(segment, found, at, BLOCK, -1, good, held, NULL, 0);
        }
        const uint8_t *record = copies[!good[0]].data + at;
        uint32_t from = at + BLOCK, total = payload(record);
        for (unsigned i = 0; i < u16(record + 6); i++) {
            const uint8_t *entry = record + ENTRIES_AT + i * ENTRY;
            uint32_t len = u32(entry + 8) * 512, sum = u32(entry + 16);
            note(found, (Write){segment->tag, (uint64_t)segment->ordinal * SEGMENT + at, u64(entry), u32(entry + 8)});
            if (entry[12] != 1 || !len) continue;
            bool right[2];
            for (int c = 0; c < 2; c++) right[c] = copies[c].path && crc(copies[c].data + from, len) == sum;
            if (!right[0] || !right[1]) judge(segment, found, from, len, (int64_t)(u64(entry) * 512), right, held, &sum, 1);
            found->runs++, found->bytes += len, from += len;
        }
        seq = u64(record + 16) + 1, at += BLOCK + total;
        if (!seq) return;
    }
}

static Segment *segments;
static size_t segment_count, segment_room, next_segment;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static bool repair, as_json, failed_write;
static struct { uint64_t segments, runs, bytes, damaged[2], records, missing, by_copy, by_choice, lost, old, written; } sums;
static Found everything;  // the writes of all segments

// A run with no right copy, until it is known whether the disk still has any of it.
typedef struct {
    const Segment *segment;
    Finding one;
    Write write;
    uint8_t *over;  // per sector: written again later
} Loss;
static Loss *losses;
static size_t loss_count, loss_room;

static void say(const Segment *segment, const Finding *one) {
    static const char *const WAYS[] = {"the other copy is right", "both copies are damaged, and the checksum says which bytes of each are right", "no copy is right"};
    static const char *const SHORT[] = {"copy", "both", "lost"};
    const Copy *copy = &segment->copies[one->copy];
    if (as_json) {
        printf("{\"disk\": \"%s\", \"copy\": \"%s\", \"file\": \"%s\", \"at\": %llu, \"bytes\": %u, \"disk_byte\": %lld, \"right\": \"%s\"}\n", segment->layer, NAMES[one->copy], copy->path, (unsigned long long)(copy->base + one->at), one->len, (long long)one->disk, SHORT[one->way]);
        return;
    }
    printf("damaged: %s, the %s's copy, ", segment->layer, NAMES[one->copy]);
    if (one->disk < 0) printf("virtax's own record");
    else printf("near byte %lld of the disk", (long long)one->disk);
    printf(" (%s at %llu, %u bytes): %s\n", copy->path, (unsigned long long)(copy->base + one->at), one->len, WAYS[one->way]);
}

static bool put(const Copy *copy, const Finding *one) {
    int file = open(copy->path, O_WRONLY | O_CLOEXEC);
    bool done = file >= 0;
    for (uint32_t at = 0; done && at < one->len;) {
        ssize_t wrote = pwrite(file, copy->data + one->at + at, one->len - at, (off_t)(copy->base + one->at + at));
        if (wrote < 0 && errno == EINTR) continue;
        done = wrote > 0, at += done ? (uint32_t)wrote : 0;
    }
    done = done && !fsync(file);
    if (file >= 0) close(file);
    return done;
}

static void count(const Segment *segment, const Finding *one) {
    say(segment, one);
    sums.damaged[one->copy]++, sums.records += one->disk < 0;
    *(one->way == LOST ? &sums.lost : one->way == MENDED_BY_COPY ? &sums.by_copy : &sums.by_choice) += 1;
}

static int by_sector(const void *a, const void *b) {
    const Loss *x = a, *y = b;
    return (x->write.sector > y->write.sector) - (x->write.sector < y->write.sector);
}

// Old versions stay in the log, and in places of the pool that are free again. Nothing reads those.
static void judge_losses(void) {
    uint64_t longest = 0;
    if (loss_count) qsort(losses, loss_count, sizeof *losses, by_sector);
    for (size_t i = 0; i < loss_count; i++)
        if (losses[i].write.sectors > longest) longest = losses[i].write.sectors;
    for (size_t i = 0; loss_count && i < everything.write_count; i++) {
        const Write *later = &everything.writes[i];
        uint64_t end = later->sector + later->sectors;
        size_t low = 0, high = loss_count;
        while (low < high) {  // the first that can reach into this write
            size_t middle = (low + high) / 2;
            if (losses[middle].write.sector + longest <= later->sector) low = middle + 1;
            else high = middle;
        }
        for (; low < loss_count && losses[low].write.sector < end; low++) {
            const Write *lost = &losses[low].write;
            if (lost->tag != later->tag || lost->place >= later->place) continue;
            uint64_t from = lost->sector > later->sector ? lost->sector : later->sector, to = lost->sector + lost->sectors < end ? lost->sector + lost->sectors : end;
            if (from < to) memset(losses[low].over + (from - lost->sector), 1, to - from);
        }
    }
    for (size_t i = 0; i < loss_count; i++) {
        if (memchr(losses[i].over, 0, losses[i].write.sectors)) count(losses[i].segment, &losses[i].one);
        else sums.old++;
        free(losses[i].over);
    }
}

static void check(Segment *segment, Found *found) {
    memset(found, 0, sizeof *found);
    for (int c = 0; c < 2; c++) load(&segment->copies[c]);
    walk(segment, found);
}

static bool any(const Found *found) {
    for (size_t i = 0; i < found->count; i++)
        if (!found->all[i].held && !found->all[i].missing) return true;
    return false;
}

static void *work(void *unused) {
    (void)unused;
    uint8_t *data[2], *held[2];
    for (int c = 0; c < 2; c++) {
        data[c] = mmap(NULL, SEGMENT, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
        if (data[c] == MAP_FAILED || !(held[c] = calloc(BLOCKS, 1))) fail("out of memory");
    }
    for (size_t index; (index = __atomic_fetch_add(&next_segment, 1, __ATOMIC_RELAXED)) < segment_count;) {
        Segment *segment = &segments[index];
        for (int c = 0; c < 2; c++) {
            segment->copies[c].data = data[c], segment->copies[c].held = held[c];
            if (!segment->copies[c].path) memset(data[c], 0, SEGMENT), memset(held[c], 0, BLOCKS);
        }
        Found found;
        check(segment, &found);
        if (any(&found) && !repair) {  // a write may have been under way: what is still so a second later is damage
            sleep(1);
            free(found.all), free(found.writes);
            check(segment, &found);
        }
        pthread_mutex_lock(&lock);
        sums.segments++, sums.runs += found.runs, sums.bytes += found.bytes;
        for (size_t i = 0; i < found.count; i++) {
            const Finding *one = &found.all[i];
            if (one->held || one->missing) { sums.missing++; continue; }
            if (one->way == LOST && one->disk >= 0) {
                if (loss_count == loss_room && !(losses = realloc(losses, (loss_room = loss_room * 2 + 64) * sizeof *losses))) fail("out of memory");
                Loss *loss = &losses[loss_count++];
                *loss = (Loss){segment, *one, {segment->tag, (uint64_t)segment->ordinal * SEGMENT + one->at, (uint64_t)one->disk / 512, one->len / 512}, calloc(one->len / 512, 1)};
                if (!loss->over) fail("out of memory");
                continue;
            }
            count(segment, one);
            if (!repair || one->way == LOST) continue;
            if (put(&segment->copies[one->copy], one)) sums.written++;
            else failed_write = true, fprintf(stderr, "diskcheck: could not write %s: %s\n", segment->copies[one->copy].path, strerror(errno));
        }
        for (size_t i = 0; i < found.write_count; i++) note(&everything, found.writes[i]);
        pthread_mutex_unlock(&lock);
        free(found.all), free(found.writes);
    }
    for (int c = 0; c < 2; c++) munmap(data[c], SEGMENT), free(held[c]);
    return NULL;
}

static Segment *place(const char *layer, uint32_t ordinal, int copy) {
    for (size_t i = 0; copy == POOL && i < segment_count; i++)
        if (segments[i].ordinal == ordinal && !segments[i].copies[POOL].path && !strcmp(segments[i].layer, layer)) return &segments[i];
    if (segment_count == segment_room && !(segments = realloc(segments, (segment_room = segment_room * 2 + 64) * sizeof *segments))) fail("out of memory");
    uint64_t tag = 0xcbf29ce484222325u;
    for (const char *at = layer; *at; at++) tag = (tag ^ (uint8_t)*at) * 0x100000001b3u;
    segments[segment_count] = (Segment){.layer = strdup(layer), .tag = tag, .ordinal = ordinal};
    return &segments[segment_count++];
}

static void find_server(const char *store) {
    char root[PATH_MAX / 2], dir[PATH_MAX];
    snprintf(root, sizeof root, "%s/layers", store);
    DIR *layers = opendir(root);
    if (!layers) fail("%s: %s (is this the storage server's folder, and are you root?)", root, strerror(errno));
    for (struct dirent *layer; (layer = readdir(layers));) {
        if (layer->d_name[0] == '.') continue;
        char name[1100];
        size_t len = 0;
        for (const char *at = layer->d_name; *at && len < sizeof name - 1; at++) {
            unsigned byte = (uint8_t)*at;
            if (*at == '%' && sscanf(at + 1, "%2x", &byte) == 1) at += 2;
            name[len++] = (char)byte;
        }
        name[len] = 0;
        snprintf(dir, sizeof dir, "%s/%s", root, layer->d_name);
        DIR *parts = opendir(dir);
        if (!parts) continue;
        for (struct dirent *part; (part = readdir(parts));) {
            char *end;
            unsigned long ordinal = strtoul(part->d_name, &end, 10);
            if (*end || !isdigit((unsigned char)part->d_name[0])) continue;
            Segment *segment = place(name, (uint32_t)ordinal, SERVER);
            if (asprintf(&segment->copies[SERVER].path, "%s/%s", dir, part->d_name) < 0) fail("out of memory");
        }
        closedir(parts);
    }
    closedir(layers);
}

static uint64_t others;

// Each place in the pool starts with a block that names its layer. They lie at multiples of a segment.
static void find_pool(const char *path) {
    int file = open(path, O_RDONLY | O_CLOEXEC);
    if (file < 0) fail("%s: %s", path, strerror(errno));
    uint8_t head[BLOCK], ours[BLOCK];
    off_t size = lseek(file, 0, SEEK_END);
    for (off_t at = 0; at + SEGMENT <= size; at += SEGMENT) {
        if (pread(file, head, BLOCK, at) != BLOCK || memcmp(head, "VXSG", 4) || crc(head, CRC_AT) != u32(head + CRC_AT) || u64(head + 24) != (uint64_t)at) continue;
        if (u64(head + 16) != SEGMENT) fail("%s: segments of %llu bytes, and only 64 MiB is known", path, (unsigned long long)u64(head + 16));
        unsigned len = u16(head + 40);
        if (len > 1024) continue;
        if (head[6] != LOG) { others++; continue; }
        char name[1025];
        memcpy(name, head + 48, len), name[len] = 0;
        Segment *segment = place(name, u32(head + 8), POOL);
        // A place that was given back keeps its name. It is paired only if it starts as the server's copy does.
        if (segment->copies[SERVER].path) {
            int mine = open(segment->copies[SERVER].path, O_RDONLY | O_CLOEXEC);
            bool both = mine >= 0 && pread(mine, ours, BLOCK, BLOCK) == BLOCK && pread(file, head, BLOCK, at + BLOCK) == BLOCK && record_right(segment, ours, BLOCK, 0, false) && record_right(segment, head, BLOCK, 0, false);
            if (mine >= 0) close(mine);
            if (both && memcmp(ours, head, BLOCK)) segment = place(name, segment->ordinal, SERVER);
        }
        segment->copies[POOL].path = strdup(path), segment->copies[POOL].base = (uint64_t)at;
    }
    close(file);
}

// A repair under a running storage server could write to a place it has just given to another disk.
static void refuse_if_running(char *const *paths, int count) {
    DIR *all = opendir("/proc");
    if (!all) fail("/proc: %s", strerror(errno));
    for (struct dirent *process; (process = readdir(all));) {
        if (!isdigit((unsigned char)process->d_name[0]) || atoi(process->d_name) == getpid()) continue;
        char dir[300], link[600], to[PATH_MAX], real[PATH_MAX];
        snprintf(dir, sizeof dir, "/proc/%s/fd", process->d_name);
        DIR *files = opendir(dir);
        if (!files) continue;
        for (struct dirent *open_file; (open_file = readdir(files));) {
            snprintf(link, sizeof link, "%s/%s", dir, open_file->d_name);
            ssize_t len = readlink(link, to, sizeof to - 1);
            if (len <= 0) continue;
            to[len] = 0;
            for (int i = 0; i < count; i++) {
                if (!realpath(paths[i], real)) continue;
                size_t size = strlen(real);
                if (!strncmp(to, real, size) && (!to[size] || to[size] == '/')) fail("process %s has %s open. First stop virtax-worker and virtax-storage, on every server that uses this pool. Nothing was written.", process->d_name, to);
            }
        }
        closedir(files);
    }
    closedir(all);
}

int main(int count, char **words) {
    int first = 1;
    for (; first < count && !strncmp(words[first], "--", 2); first++) {
        if (!strcmp(words[first], "--repair")) repair = true;
        else if (!strcmp(words[first], "--json")) as_json = true;
        else fail("unknown option %s", words[first]);
    }
    if (count - first < 1) fail("usage: diskcheck [--repair] [--json] STORAGE_FOLDER [POOL_FILE...]");
    start_crc();
    if (repair) refuse_if_running(words + first, count - first);
    find_server(words[first]);
    for (int i = first + 1; i < count; i++) find_pool(words[i]);
    if (!segment_count) fail("no disks found");

    pthread_t threads[4];
    long cores = sysconf(_SC_NPROCESSORS_ONLN);
    int workers = cores > 4 ? 4 : cores < 1 ? 1 : (int)cores;
    for (int i = 0; i < workers; i++)
        if (pthread_create(&threads[i], NULL, work, NULL)) fail("could not start a thread");
    for (int i = 0; i < workers; i++) pthread_join(threads[i], NULL);

    judge_losses();
    uint64_t damaged = sums.damaged[0] + sums.damaged[1];
    if (as_json) {
        printf("{\"segments\": %llu, \"runs\": %llu, \"bytes\": %llu, \"damaged_server\": %llu, \"damaged_pool\": %llu, \"records\": %llu, \"right_by_copy\": %llu, \"right_by_checksum\": %llu, \"lost\": %llu, \"old\": %llu, \"not_written\": %llu, \"repaired\": %llu, \"not_checked\": %llu}\n",
               (unsigned long long)sums.segments, (unsigned long long)sums.runs, (unsigned long long)sums.bytes, (unsigned long long)sums.damaged[0], (unsigned long long)sums.damaged[1], (unsigned long long)sums.records, (unsigned long long)sums.by_copy, (unsigned long long)sums.by_choice, (unsigned long long)sums.lost, (unsigned long long)sums.old, (unsigned long long)sums.missing, (unsigned long long)sums.written, (unsigned long long)others);
    } else {
        printf("checked %.1f MiB in %llu runs of %llu segments\n", (double)sums.bytes / (1 << 20), (unsigned long long)sums.runs, (unsigned long long)sums.segments);
        if (!damaged) printf("nothing is damaged\n");
        else printf("%llu damaged in the server's copies, %llu in the pool's: %llu right in the other copy, %llu can be put together from both, %llu lost\n", (unsigned long long)sums.damaged[0], (unsigned long long)sums.damaged[1], (unsigned long long)sums.by_copy, (unsigned long long)sums.by_choice, (unsigned long long)sums.lost);
        if (repair) printf("repaired %llu\n", (unsigned long long)sums.written);
        else if (sums.by_copy + sums.by_choice) printf("to repair: systemctl stop virtax-worker virtax-storage, run this again with --repair, and start both\n");
        if (sums.old) printf("%llu more are old versions that were written over since, and no disk has them any more\n", (unsigned long long)sums.old);
        if (sums.missing) printf("%llu are in one copy only so far, which is normal while virtax is moving data\n", (unsigned long long)sums.missing);
        if (others) printf("%llu segments of the pool hold memory or maps, which this does not check\n", (unsigned long long)others);
    }
    if (failed_write) return 2;
    return damaged > sums.written;
}
