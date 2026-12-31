# Brain Map

Brain Map copies one running computer thousands of times, wrecks a different page of memory in each copy before its next instruction, and records what happens. The result is a wall of screens: some copies never notice, some glitch, some lose the game, some lose Linux.

It runs on [virtax](https://github.com/boxd-sh/virtax) and was made for the virtax holiday hackathon by [@TanayVasishtha](https://x.com/TanayVasishtha).

**Status, 31 December 2026:** the guest, the patch, the runner and the page are written and pass their tests. The first run on a real virtax cluster is under way. Results go here once they are measured.

## How it works

1. One virtax machine boots with 128 MiB of memory and plays Freedoom's built-in demo. The game's clock is its frame counter, so every copy draws the same frame at the same tic.
2. The runner captures a point of it, once.
3. Undamaged copies run first. A restored machine's memory starts unmapped, so `/proc/self/pagemap` in its vmm lists the pages a copy used. Pages no copy used cannot change the outcome, so they are left out.
4. For each page in use, the runner starts a machine from the point. A patched `virtax-vmm` claims a job and overwrites that page with noise while every processor is still held.
5. The vmm then reads the game's screen through its own mapping of the machine's memory. The guest takes no part in this, so a machine whose kernel has died is still read.
6. Each copy is compared with undamaged copies, frame by frame.
7. Just before the capture, the game lists which page holds which part of it: a sprite, a wall, a piece of its code. Linux's own tables name the rest. The page shows that name next to the damage, and "What matters most" ranks the parts by how often wrecking one of their pages killed something.

| Outcome | How it is decided |
|---|---|
| No change | Every frame matches the undamaged copies |
| Glitched | A frame differs, and the game goes on |
| Game died | The game ended or stopped drawing, and a second process in the guest still counts |
| Linux died | That process stopped counting too |
| Machine stopped | virtax says the machine no longer runs |

## Run it

You need x86-64 Linux with KVM, kernel 6.17 or later, sudo without a password, clang, protoc, jq and Rust.

```sh
infra/build.sh
infra/up.sh build/virtax-vmm
source .virtax/env
python3 runner/brainmap.py start build/guest build/freedoom1.wad
python3 runner/brainmap.py gate
python3 runner/brainmap.py map
python3 -m http.server -d web 8391
```

`gate` runs 20 undamaged copies, tries three sizes of damage on a sample of pages, and checks 100 unused pages. `map` runs every page in use. The same steps run on a GitHub-hosted runner in [`.github/workflows/map.yml`](.github/workflows/map.yml).

`tests/preview.py` makes data for the page without virtax, by damaging the game as a plain Linux process. The page labels that data as a preview.

## Where things are

| Path | What it is |
|---|---|
| `patch/` | The change to `virtax-vmm`: one module and one hook |
| `guest/` | The game's screen, clock and watcher inside the machine |
| `runner/` | Starts copies, decides outcomes, packs recordings |
| `web/` | The wall |
| `infra/` | Builds everything and installs a one-server cluster |

## What is not new

Game corruptors have scrambled console memory for fun for years, and fault injection is an old research field. What this adds is doing it to a whole running computer, from one captured instant, once per page.

## Licences

`guest/` links [doomgeneric](https://github.com/ozkl/doomgeneric) and is GPL-2.0. `patch/` changes virtax and falls under virtax's own licence. The rest is MIT. Freedoom and Familjen Grotesk (OFL) keep their own licences.
