/* A small bank on SQLite. On every tic it moves some money between two accounts,
 * adds up all the money, and has SQLite check its own file. At the first error
 * SQLite reports, it says so and stops. So a bank that is still open and shows a
 * wrong sum was wrong with SQLite saying "ok".
 *
 * Nothing here comes from the clock or from chance: two copies of one machine
 * make the same transfers on the same tics. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include "font8x8_basic.h"
#include "sqlite3.h"
#include "stage.h"

enum { ACCOUNTS = 12000, EACH = 1000, WIDTH = 320, HEIGHT = 200, ROWS = 8 };
enum { NIGHT, INK, SOFT, GREEN };
enum { CACHED = 48, SLOT = 4096 + 512 }; /* pages; less than the file has, so reads go to Linux as well */

static const char *file = "/bank.db";
static sqlite3 *bank;
static uint8_t sqlite_page_cache[CACHED * 2 * SLOT] __attribute__((aligned(4096)));
static uint8_t pixels[WIDTH * HEIGHT];
static uint8_t palette[768] = {13, 15, 34, 236, 239, 248, 126, 132, 164, 92, 214, 140};
static struct { int from, to, amount; } latest[ROWS];

static void stop(const char *what) {
    fprintf(stderr, "SQLite: %s\n", what);
    fflush(stderr);
    _exit(1);
}

static void must(int code) {
    if (code != SQLITE_OK && code != SQLITE_DONE && code != SQLITE_ROW) stop(sqlite3_errmsg(bank));
}

static sqlite3_stmt *prepare(const char *text) {
    sqlite3_stmt *statement;
    must(sqlite3_prepare_v3(bank, text, -1, SQLITE_PREPARE_PERSISTENT, &statement, NULL));
    return statement;
}

static void run(sqlite3_stmt *statement, int count, const int64_t *values) {
    for (int i = 0; i < count; i++) must(sqlite3_bind_int64(statement, i + 1, values[i]));
    must(sqlite3_step(statement));
    must(sqlite3_reset(statement));
}

static void words(int x, int y, int size, int colour, const char *text) {
    for (; *text; text++, x += 8 * size)
        for (int row = 0; row < 8 * size; row++)
            for (int column = 0; column < 8 * size; column++)
                if (font8x8_basic[*text & 127][row / size] >> (column / size) & 1 && x + column < WIDTH && y + row < HEIGHT)
                    pixels[(y + row) * WIDTH + x + column] = (uint8_t)colour;
}

/* 1234567 as $1,234,567 */
static void money(char *out, int64_t value) {
    char digits[24];
    int length = snprintf(digits, sizeof digits, "%llu", value < 0 ? 0ULL - (unsigned long long)value : (unsigned long long)value);
    if (value < 0) *out++ = '-';
    *out++ = '$';
    for (int i = 0; i < length; i++) {
        if (i && (length - i) % 3 == 0) *out++ = ',';
        *out++ = digits[i];
    }
    *out = 0;
}

static void draw(int64_t transfers, int64_t total) {
    char text[64];
    memset(pixels, NIGHT, sizeof pixels);
    words(16, 14, 1, SOFT, "MONEY IN THE BANK");
    money(text, total);
    words(16, 32, strlen(text) <= 12 ? 3 : strlen(text) <= 18 ? 2 : 1, INK, text);
    for (int i = 0; i < ROWS && i < transfers; i++) {
        long long number = transfers - i;
        snprintf(text, sizeof text, "%6lld  %05d > %05d  $%d", number, latest[number % ROWS].from, latest[number % ROWS].to, latest[number % ROWS].amount);
        words(16, 74 + i * 12, 1, i ? SOFT : INK, text);
    }
    words(16, 180, 1, GREEN, "SQLite integrity check: ok");
}

/* The numbers themselves go to the host next to the colours, three times over: a
 * damaged screen can then be told from a wrong sum. */
static void answer(const int64_t sums[3]) {
    for (int copy = 0; copy < 3; copy++) memcpy(palette + 384 + copy * 24, sums, 24);
}

/* fingerprint(id, owner): FNV-1a, so that a changed name changes the sum of them all. */
static void fingerprint(sqlite3_context *context, int count, sqlite3_value **values) {
    (void)count;
    uint32_t sum = 2166136261u ^ (uint32_t)sqlite3_value_int(values[0]);
    const uint8_t *text = sqlite3_value_text(values[1]);
    for (int i = 0, length = sqlite3_value_bytes(values[1]); text && i < length; i++) sum = (sum ^ text[i]) * 16777619u;
    sqlite3_result_int64(context, sum);
}

/* For the wall, not for the bank: when the names no longer add up, the first one that
 * is wrong goes to the host as well. The bank carries on as if it had not looked. */
static void whose(sqlite3_stmt *changed) {
    memset(palette + 464, 0, 48);
    if (sqlite3_step(changed) == SQLITE_ROW) {
        int64_t id = sqlite3_column_int64(changed, 0);
        const void *owner = sqlite3_column_text(changed, 1);
        int length = sqlite3_column_bytes(changed, 1);
        memcpy(palette + 464, &id, 8);
        if (owner) memcpy(palette + 472, owner, (size_t)(length < 39 ? length : 39));
    }
    sqlite3_reset(changed);
}

static void tell_file(FILE *out, const char *path, const char *kind) {
    int from = open(path, O_RDONLY), pagemap = open("/proc/self/pagemap", O_RDONLY);
    struct stat size;
    if (from >= 0 && pagemap >= 0 && fstat(from, &size) == 0 && size.st_size) {
        const volatile uint8_t *all = mmap(NULL, (size_t)size.st_size, PROT_READ, MAP_SHARED, from, 0);
        if (all != MAP_FAILED) {
            for (off_t at = 0; at < size.st_size; at += 4096) {
                (void)all[at];
                fprintf(out, "file %llu %s %lld\n", (unsigned long long)physical(pagemap, (const void *)(all + at)) / 4096, kind, (long long)(at / 4096 + 1));
            }
            munmap((void *)all, (size_t)size.st_size);
        }
    }
    if (from >= 0) close(from);
    if (pagemap >= 0) close(pagemap);
}

static void tell_bank(FILE *out) {
    thing(out, sqlite_page_cache, sizeof sqlite_page_cache, "cache", "pages");
    tell_file(out, file, "database");
    tell_file(out, "/bank.db-wal", "log");
}

static void play(void *unused) {
    (void)unused;
    sqlite3_config(SQLITE_CONFIG_PAGECACHE, sqlite_page_cache, SLOT, CACHED * 2);
    must(sqlite3_open(file, &bank));
    char setup[512];
    snprintf(setup, sizeof setup, "PRAGMA journal_mode = WAL; PRAGMA synchronous = NORMAL; PRAGMA cache_size = %d;"
             "CREATE TABLE accounts (id INTEGER PRIMARY KEY, owner TEXT NOT NULL, balance INTEGER NOT NULL);"
             "CREATE TABLE transfers (id INTEGER PRIMARY KEY, payer INTEGER, payee INTEGER, amount INTEGER); BEGIN", CACHED);
    must(sqlite3_exec(bank, setup, NULL, NULL, NULL));
    sqlite3_stmt *add = prepare("INSERT INTO accounts VALUES (?1, printf('customer %05d', ?1), ?2)");
    for (int64_t i = 1; i <= ACCOUNTS; i++) run(add, 2, (int64_t[]){i, EACH});
    must(sqlite3_exec(bank, "COMMIT", NULL, NULL, NULL));

    sqlite3_stmt *begin = prepare("BEGIN IMMEDIATE"), *commit = prepare("COMMIT");
    sqlite3_stmt *move = prepare("UPDATE accounts SET balance = balance + ?2 WHERE id = ?1");
    sqlite3_stmt *note = prepare("INSERT INTO transfers VALUES (?1, ?2, ?3, ?4)");
    /* All the money, which accounts it is in, and whose they are. */
    must(sqlite3_create_function(bank, "fingerprint", 2, SQLITE_UTF8 | SQLITE_DETERMINISTIC, NULL, fingerprint, NULL, NULL));
    sqlite3_stmt *sum = prepare("SELECT sum(balance), sum(id * balance), sum(fingerprint(id, owner)) FROM accounts");
    sqlite3_stmt *check = prepare("PRAGMA integrity_check(1)");
    sqlite3_stmt *changed = prepare("SELECT id, owner FROM accounts WHERE owner IS NOT printf('customer %05d', id) LIMIT 1");
    int64_t names = 0;
    uint32_t state = 2463534242u;
    for (int64_t transfers = 1;; transfers++) {
        state ^= state << 13; state ^= state >> 17; state ^= state << 5; /* xorshift32 */
        int from = (int)(state % ACCOUNTS) + 1, to = (int)((state >> 8) % ACCOUNTS) + 1, amount = (int)(state >> 24) % 99 + 1;
        run(begin, 0, NULL);
        run(move, 2, (int64_t[]){from, -amount});
        run(move, 2, (int64_t[]){to, amount});
        run(note, 4, (int64_t[]){transfers, from, to, amount});
        run(commit, 0, NULL);
        latest[transfers % ROWS].from = from;
        latest[transfers % ROWS].to = to;
        latest[transfers % ROWS].amount = amount;

        if (sqlite3_step(check) != SQLITE_ROW) stop(sqlite3_errmsg(bank));
        const char *found = (const char *)sqlite3_column_text(check, 0);
        if (!found || strcmp(found, "ok") != 0) stop(found ? found : "no answer from the check");
        must(sqlite3_reset(check));
        if (sqlite3_step(sum) != SQLITE_ROW) stop(sqlite3_errmsg(bank));
        int64_t sums[3];
        for (int i = 0; i < 3; i++) sums[i] = sqlite3_column_int64(sum, i);
        must(sqlite3_reset(sum));
        answer(sums);
        if (transfers == 1) names = sums[2];
        if (sums[2] != names) whose(changed);
        draw(transfers, sums[0]);
        stage_show(pixels, palette);
    }
}

int main(void) {
    stage_open("bank");
    stage_run(play, NULL, tell_bank);
}
