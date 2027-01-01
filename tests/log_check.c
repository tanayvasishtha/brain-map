/* Tests the change in patch/sqlite-check-log-reads.patch: log_check DIRECTORY
 * 1. Busy but healthy databases, with spilled, rolled back and checkpointed
 *    transactions and a second connection, must never see an error.
 * 2. One byte of the log is changed at 3,000 places in turn. Each time: was
 *    the next read right, wrong with no error, or refused?
 * 3. The same for checkpoints: does the damage reach the database file?
 * It prints the counts and what a read costs. It fails on a false alarm. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "sqlite3.h"

static char path[512], log_path[520];
static uint32_t state = 2463534242u;

static uint32_t chance(uint32_t below) {
    state ^= state << 13; state ^= state >> 17; state ^= state << 5;
    return state % below;
}

static void must(sqlite3 *db, int code, const char *what) {
    if (code == SQLITE_OK || code == SQLITE_ROW || code == SQLITE_DONE) return;
    fprintf(stderr, "FAIL: %s: %s (%d)\n", what, sqlite3_errmsg(db), sqlite3_extended_errcode(db));
    exit(1);
}

static void run(sqlite3 *db, const char *text) { must(db, sqlite3_exec(db, text, NULL, NULL, NULL), text); }

static sqlite3 *open_at(int page_size) {
    sqlite3 *db;
    must(NULL, sqlite3_open(path, &db), "open");
    char text[200];
    snprintf(text, sizeof text, "PRAGMA page_size=%d; PRAGMA journal_mode=WAL; PRAGMA synchronous=OFF; PRAGMA cache_size=4", page_size);
    run(db, text);
    return db;
}

static void clean(void) {
    char text[530];
    unlink(path); unlink(log_path);
    snprintf(text, sizeof text, "%s-shm", path);
    unlink(text);
}

/* Every byte of every row, as one number. 0 if it is right to call it an error. */
static int all(sqlite3 *db, int64_t *sum) {
    sqlite3_stmt *rows;
    uint64_t total = 1469598103934665603u;
    int code = sqlite3_prepare_v2(db, "SELECT id, text FROM rows ORDER BY id", -1, &rows, NULL);
    if (code == SQLITE_OK) {
        while ((code = sqlite3_step(rows)) == SQLITE_ROW) {
            total = (total ^ (uint64_t)sqlite3_column_int64(rows, 0)) * 1099511628211u;
            const unsigned char *text = sqlite3_column_text(rows, 1);
            for (int i = 0, length = sqlite3_column_bytes(rows, 1); text && i < length; i++) total = (total ^ text[i]) * 1099511628211u;
        }
    }
    sqlite3_finalize(rows);
    *sum = (int64_t)total;
    return code == SQLITE_DONE ? SQLITE_OK : code;
}

static void healthy(int page_size) {
    clean();
    sqlite3 *one = open_at(page_size), *two = open_at(page_size);
    run(one, "CREATE TABLE rows (id INTEGER PRIMARY KEY, text TEXT); PRAGMA wal_autocheckpoint=300");
    char text[300];
    for (int round = 0; round < 250; round++) {
        sqlite3 *writer = chance(2) ? one : two, *reader = writer == one ? two : one;
        sqlite3_stmt *held = NULL;
        if (chance(3) == 0) { /* a reader that stays on an old version meanwhile */
            must(reader, sqlite3_prepare_v2(reader, "SELECT id, text FROM rows", -1, &held, NULL), "held");
            must(reader, sqlite3_step(held), "held step");
        }
        run(writer, "BEGIN IMMEDIATE");
        for (int change = (int)chance(120); change >= 0; change--) { /* more than the cache: frames are written, and written again */
            snprintf(text, sizeof text, "INSERT OR REPLACE INTO rows VALUES (%u, hex(randomblob(%u)))", chance(900), chance(400) + 1);
            run(writer, text);
            if (chance(40) == 0) run(writer, chance(2) ? "SAVEPOINT s; DELETE FROM rows WHERE id % 7 = 3; ROLLBACK TO s; RELEASE s" : "SAVEPOINT s; UPDATE rows SET text = text || 'x' WHERE id % 50 = 1; RELEASE s");
        }
        run(writer, chance(5) ? "COMMIT" : "ROLLBACK");
        if (held) { int code; while ((code = sqlite3_step(held)) == SQLITE_ROW) {} must(reader, code, "old version"); sqlite3_finalize(held); }
        int64_t a, b;
        must(one, all(one, &a), "read"); must(two, all(two, &b), "read");
        if (a != b) { fprintf(stderr, "FAIL: two connections disagree\n"); exit(1); }
        if (chance(15) == 0) run(writer, chance(2) ? "PRAGMA wal_checkpoint(TRUNCATE)" : "PRAGMA wal_checkpoint(PASSIVE)");
    }
    sqlite3_stmt *check;
    must(one, sqlite3_prepare_v2(one, "PRAGMA integrity_check", -1, &check, NULL), "check");
    must(one, sqlite3_step(check), "check");
    if (strcmp((const char *)sqlite3_column_text(check, 0), "ok")) { fprintf(stderr, "FAIL: integrity\n"); exit(1); }
    sqlite3_finalize(check); sqlite3_close(one); sqlite3_close(two);
}

static sqlite3 *filled(void) {
    clean();
    sqlite3 *db = open_at(4096);
    run(db, "PRAGMA wal_autocheckpoint=0; CREATE TABLE rows (id INTEGER PRIMARY KEY, text TEXT);"
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM n WHERE i<4000) INSERT INTO rows SELECT i, printf('customer %05d owes nothing to anyone at all', i) FROM n");
    return db;
}

static void damaged(int checkpoint) {
    sqlite3 *db = filled();
    int file = open(log_path, O_RDWR);
    struct stat size;
    int64_t right, now;
    must(db, all(db, &right), "before");
    if (file < 0 || fstat(file, &size)) exit(1);
    int same = 0, wrong = 0, refused = 0, tries = checkpoint ? 200 : 3000;
    for (int i = 0; i < tries; i++) {
        if (checkpoint && i) { close(file); sqlite3_close(db); db = filled(); file = open(log_path, O_RDWR); }
        off_t at = (off_t)(chance((uint32_t)size.st_size - 32) + 32); /* the log's own header is read at recovery only */
        unsigned char was, is;
        if (pread(file, &was, 1, at) != 1) exit(1);
        is = was ^ (unsigned char)(1u << chance(8));
        if (pwrite(file, &is, 1, at) != 1) exit(1);
        sqlite3_db_release_memory(db);
        int code = SQLITE_OK;
        if (checkpoint) {
            code = sqlite3_exec(db, "PRAGMA wal_checkpoint(TRUNCATE)", NULL, NULL, NULL);
            if (code == SQLITE_OK) code = all(db, &now);
        } else {
            code = all(db, &now);
            if (pwrite(file, &was, 1, at) != 1) exit(1);
        }
        if (code != SQLITE_OK) refused++; else if (now == right) same++; else wrong++;
    }
    printf("%-28s right %4d   wrong, no error %4d   refused %4d\n", checkpoint ? "a byte, then a checkpoint:" : "a byte, then a read:", same, wrong, refused);
    close(file); sqlite3_close(db);
}

static double now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec + t.tv_nsec / 1e9; }

static void cost(void) {
    sqlite3 *db = filled();
    double best_read = 1e9, best_write = 1e9;
    int64_t sum;
    for (int i = 0; i < 300; i++) { double from = now(); must(db, all(db, &sum), "read"); double took = now() - from; if (took < best_read) best_read = took; }
    for (int part = 0; part < 10; part++) {
        double from = now();
        for (int i = 0; i < 200; i++) { char text[100]; snprintf(text, sizeof text, "UPDATE rows SET text = text WHERE id = %u", chance(4000) + 1); run(db, text); }
        double took = (now() - from) / 200; if (took < best_write) best_write = took;
    }
    printf("reading all rows from the log, none in the cache: %.0f us. One small transaction: %.1f us\n", best_read * 1e6, best_write * 1e6);
    sqlite3_close(db);
}

int main(int count, char **words) {
    if (count != 2) return 2;
    snprintf(path, sizeof path, "%s/log_check.db", words[1]);
    snprintf(log_path, sizeof log_path, "%s-wal", path);
    int sizes[] = {512, 4096, 65536};
    for (int i = 0; i < 3; i++) healthy(sizes[i]);
    puts("healthy databases: no error");
    damaged(0); damaged(1); cost();
    clean();
    return 0;
}
