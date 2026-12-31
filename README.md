# Brain Map

Brain Map copies one running computer thousands of times, wrecks a different page of memory in each copy before its next instruction, and records what happens. The result is a wall of screens: some copies never notice, some glitch, some lose the game, some lose Linux.

The computer plays Doom. Then the same thing is done to a bank running on SQLite, one byte at a time. In 191 of 9,332 copies the bank's data went wrong while SQLite's own check said "ok".

It runs on [virtax](https://github.com/boxd-sh/virtax) and was made for the virtax holiday hackathon by [@TanayVasishtha](https://x.com/TanayVasishtha).

## What it found in Doom

The machine has 32,768 pages of memory. In two seconds of play it used 2,376 of them, so the map took 2,376 copies: 15 minutes on one free GitHub runner with 4 processors.

| Outcome | Copies |
|---|---|
| No change | 1,141 |
| Game died, Linux kept going | 541 |
| Linux died | 380 |
| Machine stopped | 217 |
| Glitched and kept playing | 97 |

How often wrecking one page killed the game, Linux or the machine within those two seconds, in two maps made from two separate captures:

| Part | Map on the wall | Second map |
|---|---|---|
| Doom's code | 100% of 60 pages | 100% of 59 |
| The level | 96% of 164 | 95% of 164 |
| Page tables | 75% of 57 | 78% of 58 |
| Doom's other data | 58% of 257 | 58% of 256 |
| Doom's pictures | 57% of 173 | 53% of 172 |
| Other programs | 51% of 88 | 57% of 77 |
| Linux's code | 39% of 761 | 41% of 776 |
| Linux's data | 37% of 783 | 42% of 810 |
| Files | 15% of 33 | 21% of 33 |

Wrecked one at a time, 6 in 10 of the pages of Linux's code in use changed nothing on screen. Every page of Doom's code in use was fatal.

**Does it repeat?** In each map, 100 pages were wrecked a second time. The same outcome came back 95 and 98 times, and the same frames 99 and 98 times. In a trial of 60 pages the frames matched only 51 times. A later trial matched 60 of 60, and its cause is not known.

**Limits.** Two seconds is short: a copy that shows no change may still fail later. A page counts as in use if one of the undamaged copies touched it.

## What it found in a bank

The second program keeps 12,000 accounts in SQLite, $12,000,000 in all. About 35 times a second it moves some money, runs `PRAGMA integrity_check`, and adds everything up. It stops at the first error SQLite reports. Here the damage is one byte, in four places in every page used, with a copy for each place.

| Outcome | Map on the wall | Second map |
|---|---|---|
| No change | 8,805 | 8,876 |
| **Wrong, and SQLite said ok** | **191** | **189** |
| Bank crashed | 144 | 140 |
| Linux died | 82 | 76 |
| SQLite reported an error | 79 | 75 |
| Machine stopped | 30 | 21 |
| Screen damaged, data right | 1 | 3 |
| Copies | 9,332 | 9,380 |

Of the 191, 168 had a changed name in them, such as `customer 117X1`. In 22 the total was wrong: one byte created $25,344, and another lost $27,648. In one, the total was right and the money was in the wrong accounts.

**Where it happens.** 187 of the 191 were hit in the database's write-ahead log. One byte there made the data silently wrong in 14% of 1,360 places in both maps. SQLite reported it in 5% of them on the wall, and in 5% in the second map.

**Why nobody is told.** SQLite stores a checksum with every page in that log. It checks them when it recovers a log after a crash. An ordinary read, `sqlite3WalReadFrame` in 3.50.4, takes the page from the log and does not look at the checksum. `integrity_check` looks for a broken structure and broken rules, and a different name or balance breaks neither.

**Does it repeat?** In each map, 100 places were hit a second time. The outcome was the same all 200 times, and the frames 199 times.

**Limits.** Almost all of the bank's data was in the log, because it had just been written. Only two pages of the main file were in use, so these maps say nothing about how safe that file is. The damage here is deliberate. How often memory goes wrong by itself was not measured, and memory with error correction repairs many such faults. SQLite's documentation offers a [checksum extension](https://sqlite.org/cksumvfs.html), which was not tested.

## How it works

1. One virtax machine boots with 128 MiB of memory and plays Freedoom's built-in demo. The game's clock is its frame counter, so every copy draws the same frame at the same tic.
2. The runner captures a point of it, once.
3. Undamaged copies run first. A restored machine's memory starts unmapped, so `/proc/self/pagemap` in its vmm lists the pages a copy used. Pages no copy used cannot change the outcome, so they are left out.
4. For each page in use, the runner starts a machine from the point. A patched `virtax-vmm` claims a job and overwrites that page with noise while every processor is still held.
5. The vmm then reads the game's screen through its own mapping of the machine's memory. The guest takes no part in this, so a machine whose kernel has died is still read.
6. Each copy is compared with undamaged copies, frame by frame.
7. Just before the capture, the game lists which page holds which part of it: a sprite, a wall, a piece of its code. Linux's own tables name the rest. A page can hold several things, and the name is the biggest one. The wall shows it next to the damage, and "What matters most" ranks the parts by how often wrecking one of their pages killed something.

| Outcome | How it is decided |
|---|---|
| No change | Every frame matches the undamaged copies |
| Glitched | A frame differs, and the game goes on |
| Game died | The game ended or stopped drawing, and a second process in the guest still counts |
| Linux died | That process stopped counting too |
| Machine stopped | virtax says the machine no longer runs |
| Wrong, no error (bank) | The bank runs on, but its totals or names differ from the undamaged copies on the same tic |
| SQLite reported it (bank) | The bank stopped with an error from SQLite |

## Run it

You need x86-64 Linux with KVM, kernel 6.17 or later, sudo without a password, clang, protoc, jq and Rust.

```sh
infra/build.sh
infra/up.sh build/virtax-vmm
source .virtax/env
python3 runner/brainmap.py start build/guest-doom build/freedoom1.wad
python3 runner/brainmap.py gate
python3 runner/brainmap.py map
python3 -m http.server -d web 8391
```

Then open `http://localhost:8391`. Both maps from this page are in the repository, so the last line works on any computer. For the bank, start with `build/guest-bank` and no second file, and add `--damage 1 --places 4 --out web/bank` to `map`.

`gate` runs 20 undamaged copies, tries four sizes of damage on a sample of pages, and checks 100 unused pages. `map` runs every page in use. The same steps run on a GitHub-hosted runner in [`.github/workflows/map.yml`](.github/workflows/map.yml).

`tests/preview.py` makes data for the page without virtax, by damaging the game as a plain Linux process. The page labels that data as a preview.

## Put your own program through it

The change to virtax knows nothing of Doom or SQLite. It looks for one page in the machine with a screen, a counter and a heartbeat in it. `guest/stage.h` gives a C program those:

```c
int main(void) {
    stage_open("mine");
    stage_run(play, NULL, tell);   /* play draws with stage_show(pixels, palette), once a tic */
}
```

A program fits if undamaged copies of it draw the same thing on the same tic, so it must not read the clock or real randomness. `gate` checks that first. `guest/bank.c` is a whole example in about 170 lines.

`--damage BYTES` wrecks less than a page. `--places N` wrecks each page in N places, with a copy for each.

## Where things are

| Path | What it is |
|---|---|
| `patch/` | The change to `virtax-vmm`: one module and one hook |
| `guest/` | `stage.c`: a screen, a clock and a watcher for any program. `doom.c` and `bank.c`: the two programs |
| `runner/` | Starts copies, decides outcomes, packs recordings |
| `web/` | The wall |
| `infra/` | Builds everything and installs a one-server cluster |

## What is not new

Game corruptors have scrambled console memory for fun for years, and fault injection is an old research field. What this adds is doing it to a whole running computer, from one captured instant, once per page.

## Licences

`guest/doom.c` links [doomgeneric](https://github.com/ozkl/doomgeneric) and is GPL-2.0. `guest/bank.c` links SQLite and uses the font8x8 font, both in the public domain. `patch/` changes virtax and falls under virtax's own licence. The rest is MIT. Freedoom and Familjen Grotesk (OFL) keep their own licences.
