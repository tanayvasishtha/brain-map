# Brain Map

**One running computer, copied 2,376 times. In each copy, a different page of memory is wrecked before its next instruction.**

[![The film: a computer playing Doom smears everything that moves after losing 4 KiB of memory. Then 2,376 copies of it fill a wall, each loses a different page, and the wall fills with colours: 97 glitched, 541 lost the game, 380 lost Linux, 217 stopped.](clips/doom.webp)](https://youtu.be/5xx6-aKpLRQ)

**[Open the wall in your browser](https://tanayvasishtha.github.io/brain-map/)** and click any screen to play it.

**[Watch the film on YouTube](https://youtu.be/5xx6-aKpLRQ)** (3 minutes, with sound): the map, the guard, the bank and the disks.

Brain Map does this on [virtax](https://github.com/boxd-sh/virtax), films every copy from outside, and draws a map of what a running computer can lose. Then it repairs them. A guard inside virtax finds damaged memory while the machine runs and puts it right: of 1,307 copies that damage had hurt, 64 were left. The same question was put to a bank on SQLite and to virtax's own disks. Both gave out wrong data with no error, and this repository has a change for each.

| | What was damaged | What happened | With the change |
|---|---|---|---|
| [Doom](#what-it-found-in-doom) | One page in each of 2,376 copies | Every page of Doom's code was fatal. 6 in 10 of Linux's changed nothing on screen | See the next row |
| [Doom, guarded](#the-guard-repairing-a-running-machine) | The same page in two copies, 2,430 times over | **1,307** copies hurt | **64**, with [a guard in virtax](patch/guard.rs) that repairs memory while the machine runs |
| [The bank, guarded](#the-guard-repairing-a-running-machine) | The same byte in two copies, 9,476 times over | **202** banks wrong, and SQLite said "ok" | **0**, with the same guard and SQLite as it comes |
| [A bank on SQLite](#what-it-found-in-a-bank) | One byte in each of 9,332 copies | **191** banks wrong, and SQLite said "ok" | **4**, with [about 40 lines](patch/sqlite-check-log-reads.patch) |
| [virtax's disks](#what-it-found-in-virtax) | One bit in a block, in one copy or both | **850** of 2,000 blocks read wrong, no error | **0** wrong, and 100 errors where both copies were bad, with [about 1,200 lines](patch/virtax-check-disk-reads.patch) |

**See it without virtax.** The recordings are at [tanayvasishtha.github.io/brain-map](https://tanayvasishtha.github.io/brain-map/). They are in the repository too, so the page also runs offline:

```sh
git clone https://github.com/tanayvasishtha/brain-map
python3 -m http.server -d brain-map/web 8391
```

Open `http://localhost:8391`. To make the maps yourself, see [Run it](#run-it).

Made for the virtax holiday hackathon by [@TanayVasishtha](https://x.com/TanayVasishtha).

## How it works

![A recorded run: the list of virtax machines as 60 damaged copies start, run and go, 6 at a time.](clips/live.webp)

*A recorded run of 60 pages on one free GitHub runner, 3 times as fast as it was.*

1. One virtax machine boots with 128 MiB of memory and plays Freedoom's built-in demo. The game's clock is its frame counter, so every copy draws the same frame at the same tic.
2. The runner captures a point of it, once.
3. Undamaged copies run first. A restored machine's memory starts unmapped, so `/proc/self/pagemap` in its vmm lists the pages a copy used. Pages no copy used cannot change the outcome, so they are left out.
4. For each page in use, the runner starts a machine from the point. A patched `virtax-vmm` claims a job and overwrites that page with noise while every processor is still held.
5. The vmm then reads the game's screen through its own mapping of the machine's memory. The guest takes no part in this, so a machine whose kernel has died is still read.
6. Each copy is compared with undamaged copies, frame by frame.
7. Just before the capture, the game lists which page holds which part of it: a sprite, a wall, a piece of its code. Linux's own tables name the rest. A page can hold several things, and the name is the biggest one. The wall shows it next to the damage, and "What matters most" ranks the parts by how often wrecking one of their pages killed something.

<details>
<summary><b>How each outcome is decided</b></summary>

| Outcome | How it is decided |
|---|---|
| No change | Every frame matches the undamaged copies |
| Glitched | A frame differs, and the game goes on |
| Game died | The game ended or stopped drawing, and a second process in the guest still counts |
| Linux died | That process stopped counting too |
| Machine stopped | virtax says the machine no longer runs |
| Wrong, no error (bank) | The bank runs on, but its totals or names differ from the undamaged copies on the same tic |
| SQLite reported it (bank) | The bank stopped with an error from SQLite |

</details>

## What it found in Doom

The maps were made on virtax 0.1.29, the newest version at the time. Version 0.1.30 came out on January 1, and `gate` passes on it too (`results/doom-gate-0.1.30.json`). The machine has 32,768 pages of memory. In two seconds of play it used 2,376 of them, so the map took 2,376 copies: 15 minutes on one free GitHub runner with 4 processors.

![The wall: 2,376 small screens of Doom, each coloured by what became of that copy. 1,141 show no change, 97 glitched, 541 lost the game, 380 lost Linux, and 217 stopped.](results/wall.png)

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

<details>
<summary><b>Does it repeat, and limits</b></summary>

**Does it repeat?** In each map, 100 pages were wrecked a second time. The same outcome came back 95 and 98 times, and the same frames 99 and 98 times. In a trial of 60 pages the frames matched only 51 times. A later trial matched 60 of 60, and its cause is not known. The output of those two trials was not kept.

**Limits.** Two seconds is short: a copy that shows no change may still fail later. A page counts as in use if one of the undamaged copies touched it.

</details>

## The guard: repairing a running machine

![One page of memory wrecked in two copies at the same instant. Without the guard, walls turn to coloured noise. With it, the game looks as it should. Below, every page tried, coloured by what became of it.](clips/guard.webp)

The map shows what one wrecked page does. So I built something that undoes it while the machine runs: [`patch/guard.rs`](patch/guard.rs), a thread in virtax's vmm that finds memory which changed with nobody writing it, and writes the right bytes back. The machine is not stopped, and nothing runs inside it.

On virtax 0.1.30, every page Doom used was wrecked twice from one capture, in a copy without the guard and in a copy with it:

| 2,430 pages, 4 KiB wrecked in each | Without the guard | With the guard |
|---|---|---|
| Every frame right | 1,123 | **2,366** |
| Glitched | 93 | 1 |
| Game died | 529 | 9 |
| Linux died | 483 | 33 |
| Machine stopped | 202 | 21 |
| **Hurt in any way** | **1,307** | **64** |

It saved 1,245 of the 1,307 copies that were hurt without it (95%). 2 were hurt only with it, and in those it had let go of the page and changed nothing. Damage to Doom's own pages hurt 538 copies without the guard and none with it. Half of the repairs were done 1.5 ms after the machine started, and 99% within 15 ms. In 40 undamaged copies it repaired nothing, and all 40 drew the right frames. A second full run from another capture gave 1,257 hurt without the guard and 56 with it. In neither run did it repair a page that was not damaged.

| Part | Pages | Hurt without | Hurt with |
|---|---|---|---|
| Doom's code | 61 | 61 | 0 |
| The rest of Doom | 584 | 477 | 0 |
| Linux's code | 778 | 324 | 21 |
| Page tables | 59 | 47 | 3 |
| The rest of Linux | 823 | 338 | 40 |
| Other programs and files | 125 | 60 | 0 |

**How it knows damage from a write.** KVM can log which pages a machine writes. The guard keeps a copy of memory and compares. If a page changed and is not in the log, the machine did not write it. Devices write without the log, so the guard also follows every queue they are served from, and knows which bytes each open request lets a device write. What changed over a pause is left alone too. If anything could have written the page, the guard does not touch it. Each 8 bytes are put back only if they still hold what was found wrong, so a write of the machine's is never undone. Its 15 tests run on a real virtual machine, and include devices that end requests out of order and use a descriptor again at once.

**The bug that the bank found.** The first version passed the Doom map without one wrong repair. Then it ran under the bank, on another server: [762 wrong repairs](results/guard-bank-first-version.json), and 91 copies that had been fine without the guard lost Linux. That server's processor (an Intel Xeon 6975P-C) queues the addresses it writes, and hands them to KVM only when it next leaves the machine. So the guard could see a write in memory before it was in the log, take it for damage and undo it. Now it puts nothing right until every processor is known to have handed over its queue. It interrupts them, and watches KVM's own counters for the proof ([`patch/guard_cpus.rs`](patch/guard_cpus.rs)). A test that writes without ever leaving the machine covers it. GitHub gives each job whatever server is free, so the tests run on four at a time, and that processor was among them.

**The bank again, with the guard as it is now.** One byte was changed in each of 9,476 places, in a copy without the guard and in a copy with it. SQLite is version 3.50.4, unchanged:

| 9,476 places, 1 byte changed in each | Without the guard | With the guard |
|---|---|---|
| No change | 8,947 | **9,457** |
| **Wrong, and SQLite said ok** | **202** | **0** |
| SQLite reported an error | 135 | 0 |
| Bank crashed | 73 | 2 |
| Linux died | 88 | 6 |
| Machine stopped | 27 | 11 |
| Screen damaged, data right | 4 | 0 |
| **Hurt in any way** | **529** | **19** |

It repaired no page that was not damaged, and no copy was hurt only with it. Half of the repairs were done within 5.7 ms of the machine starting, and 99% within 55 ms. All 19 that were left were hit in Linux's own memory. This run got an AMD EPYC 9V74, where KVM showed no such queue in use. On the Intel processor, the fix was checked by the tests and not by a full bank run. The counts are in [`results/guard-bank-run.json`](results/guard-bank-run.json), and every place is in [`results/guard-bank-pages.json`](results/guard-bank-pages.json).

<details>
<summary><b>What it cannot do, and what it costs</b></summary>

- It guards memory the machine is not writing. A page it writes is taken up again after it was left alone for half a second. Of the 64 copies still hurt, in 55 KVM's log had the page as written by the machine before the guard came round, in 7 a device might have written it, and in 2 the guard had not reached the page or had seen no change.
- Damage that is read before the guard comes round has already done its harm.
- In this trial it looked first at the pages that earlier copies of the same point had used. Without that list, a page is guarded once it has been left alone for half a second, and all of memory is gone over in 16 passes.
- It keeps a second copy of the machine's memory. Here it ran without a rest, and kept one processor busy. It can be told to rest between passes, and then finds damage later. What that saves was not measured.
- The damage here was made by this project, after the guard had taken its copy. Memory with error correction repairs single bits by itself. This is for what gets past it, or for servers without it.
- It is off unless `/run/brainmap/guard` exists.

`runner/brainmap.py guard` runs the comparison.

</details>

## What it found in a bank

The second program keeps 12,000 accounts in SQLite, $12,000,000 in all. About 35 times a second it moves some money, runs `PRAGMA integrity_check`, and adds everything up. It stops at the first error SQLite reports. Here the damage is one byte, in four places in every page used, with a copy for each place.

| Outcome | SQLite 3.50.4 | Second map | With the change | Second map |
|---|---|---|---|---|
| No change | 8,805 | 8,876 | 9,046 | 8,927 |
| **Wrong, and SQLite said ok** | **191** | **189** | **4** | **5** |
| SQLite reported an error | 145 | 148 | 350 | 347 |
| Bank crashed | 78 | 67 | 66 | 65 |
| Linux died | 82 | 76 | 76 | 83 |
| Machine stopped | 30 | 21 | 15 | 23 |
| Screen damaged, data right | 1 | 3 | 3 | 2 |
| Copies | 9,332 | 9,380 | 9,560 | 9,452 |

Each column is a capture of its own, so the pages in use differ a little. The first and third are on the wall.

Of the 191, 168 had a changed name in them, such as `customer 117X1`. In 22 the total was wrong: one byte created $25,344, and another lost $27,648. In one, the total was right and the money was in the wrong accounts.

**Where it happens.** 187 of the 191 were hit in the database's write-ahead log.

**Why nobody is told.** SQLite stores a checksum with every page in that log. It checks them when it recovers a log after a crash. An ordinary read, `sqlite3WalReadFrame`, takes the page from the log and does not look at the checksum. Neither does a checkpoint, which copies pages from the log into the database file. `integrity_check` looks for a broken structure and broken rules, and a different name or balance breaks neither.

**The change.** [`patch/sqlite-check-log-reads.patch`](patch/sqlite-check-log-reads.patch) checks the page in both places. The checksum runs on from one page of the log to the next, so the value to start from is in the header of the page before. What one byte in the log did, before and after:

| Hits on the log | SQLite 3.50.4 | Second map | With the change | Second map |
|---|---|---|---|---|
| Wrong, and SQLite said ok | 187 | 186 | 0 | 0 |
| SQLite reported an error | 96 | 110 | 293 | 297 |
| No change | 1,077 | 1,064 | 1,223 | 1,227 |

The errors that are left come from SQLite's page cache and from the bank's own code and memory, which hold no checksum.

<details>
<summary><b>Tests of the change, and what it costs</b></summary>

`tests/log_check.c` tests the change without virtax. It changes one bit of the log and reads everything again, 3,000 times. SQLite gave wrong data with no error 2,397 times, and with the change never. In 200 checkpoints, SQLite wrote the damage into the database file or read it back wrong 155 times with no error, and with the change never. Busy, healthy databases raised no error. `infra/build.sh test` prints these counts, here and on GitHub.

SQLite's own tests of its log, pager, crashes and corruption [run on both](.github/workflows/sqlite.yml): 103 files, about 217,000 tests. All pass without the change. With it, one differs: `wal6-4.4.2` wipes the log and expects "database disk image is malformed", and gets "disk I/O error". This is not SQLite's whole test suite.

**What it costs.** Reading 4,000 rows from the log with almost nothing cached took 496 microseconds instead of 414 on a GitHub runner, and one small transaction 8.4 instead of 6.8. Damage to the checksum itself is now reported too, though the data is right. SQLite's makers may have good reasons for not checking here. The change has not been sent to them.

</details>

<details>
<summary><b>Does it repeat, and limits</b></summary>

**Does it repeat?** In each of the four maps, 100 places were hit a second time. The outcome was the same all 400 times, and the frames 399 times.

**Limits.** Almost all of the bank's data was in the log, because it had just been written, so these numbers are high for that reason. Only two pages of the main file were in use, so these maps say nothing about how safe that file is. The damage here is deliberate. How often memory goes wrong by itself was not measured, and memory with error correction repairs many such faults. SQLite's documentation offers a [checksum extension](https://sqlite.org/cksumvfs.html), which was not tested.

</details>

## What it found in virtax

![The same damage on both sides. virtax 0.1.30 gives the machine 500 wrong blocks and no error. With the change, none are wrong and all 500 are repaired.](clips/disk.webp)

virtax writes each disk as a log. Every write gets a checksum, and the data is kept twice: on the server that runs the machine, and in the storage pool. The checksums are read when a log is read back after a stop. An ordinary read of a disk does not look at them. A machine's saved memory is different: virtax checks that whenever it comes from the pool.

`runner/disk.py` tries this on a real cluster. A machine writes 2,000 known blocks to its disk. The script flips one bit in some of them in the server's own files or in the pool, and compares what the machine then reads.

| Damage, one after the other | virtax 0.1.30 | With the change |
|---|---|---|
| 500 blocks, on the server | 500 wrong, no error | 0 wrong, all repaired |
| 500 others, after the storage server was started again | 500 wrong, no error. The restart repaired the first 500 | 0 wrong, all repaired |
| 250 in the pool only, and later the same 250 on the server | 750 wrong, no error | 0 wrong, all repaired |
| A new machine, from a point taken after that | the same 750 wrong | 0 wrong |
| 100 more, on the server and in the pool at once | 850 wrong, no error | 0 wrong, 100 errors |

The second row shows what virtax does well. When its storage server starts, it reads back what was written since its last checkpoint. It finds a checksum that does not match there, and goes on from the pool's copy. What lies before the checkpoint is not read back. In two earlier trials on 0.1.29 a point was taken first, and all 1,000 blocks stayed wrong after the restart (`results/disk-trial-0.1.29-*`).

The table is one trial (`results/disk-trial-4-*`). Three more with earlier versions of the change gave the same numbers in every row. In the four of them the pool was right again after 20, 12, 22 and 41 seconds.

**The change.** About 1,200 lines in virtax's storage server, and 19 tests.

- **Reads.** The first read of a piece of the log checks all of it against the checksum virtax wrote, and keeps a checksum for each 4 KiB block. Later reads check only the blocks they take. A block that does not match is read from the pool. If that copy matches, the machine gets it and the server's copy is written again. If neither matches, the read fails.
- **Two half-damaged copies.** virtax writes one checksum for up to 4 MiB. When neither copy of such a piece matches it, the two are compared, and the right blocks are picked from both by trying which mix gives the checksum. This is tried with up to 12 blocks that differ. If no mix gives it, all of that piece is refused.
- **The patrol.** A machine reads the server's copy, so damage in the pool stays unseen until it is the only copy left. A background thread reads both copies of each disk in use, one segment of at most 64 MiB every 10 seconds. What the pool has wrong is written to it again from the server's copy. It checks the blocks that hold the checksums as well: where the pool's is damaged, the data it speaks for is written again with a new one.
- **The cleaner.** virtax moves old data to free space, and would have given damaged data a new, valid checksum there. That path checks first.

**For virtax as it is.** Most people will not run a changed virtax, so the same checks are also in one C file that needs nothing else, [`diskcheck/diskcheck.c`](diskcheck/diskcheck.c):

```sh
cc -O2 -pthread diskcheck/diskcheck.c -o diskcheck-built
sudo ./diskcheck-built /var/lib/virtax/storage /var/lib/virtax/pool.img
```

It only reads, and can run beside a working virtax. It goes over every disk's log in both places, checks each write against virtax's own checksum, and says which byte of which disk is damaged and where a right copy is. With `--repair` it writes the right bytes back, after `systemctl stop virtax-worker virtax-storage`. It refuses while any process has the files open.

| On virtax 0.1.30 as released, one after the other | The machine read | diskcheck found | The machine read after `--repair` |
|---|---|---|---|
| 500 blocks damaged on the server | 500 wrong, no error | 500 | 0 wrong |
| 500 others damaged in the pool | 0 wrong: it reads the server's | 500 | 0 wrong, and the pool is whole again |
| 500 others damaged in **both**, in different bits | 500 wrong, no error | 1,000 | **0 wrong** |

The last row has no good copy to take. Where the two copies differ, one of them is right, and the checksum says which. A CRC is linear, so each place where they differ flips a known set of its 32 bits, and finding the right mix is solving 32 equations instead of trying every mix. It does this for up to 16 places in one write.

Three clusters gave the same numbers (`runner/disk_check.py`, `results/diskcheck-trial-*`). It looked 15 times while the machine was writing, and called nothing damaged. It went over 1.2 GB in 5.5 seconds. 19 tests run on stores made byte by byte, also under the address and undefined behaviour sanitizers.

**What the change costs.** A small read takes one microsecond more, and a small write 11. Reading a large file from end to end is where it shows, at 2.9 GB a second instead of 3.8.

<details>
<summary><b>All the costs</b></summary>

Medians of 8 rounds, timed inside a machine and past its cache. The two versions were built from the same source in the same way, and took turns on one server with the same disk and files (`runner/disk_cost.py`).

| | virtax 0.1.30 | With the change |
|---|---|---|
| 4 KiB reads at random, median and 99th percentile | 58.6 and 93.0 µs | 59.6 and 92.5 µs |
| The same, where the data was written 4 KiB at a time | 59.0 and 92.8 µs | 59.6 and 94.1 µs |
| 4 KiB writes at random, median and 99th percentile | 87.3 and 375.9 µs | 98.3 and 385.2 µs |
| Read 512 MiB from end to end | 0.143 s | 0.185 s |
| Read 64 MiB that was written 4 KiB at a time | 0.038 s | 0.047 s |
| Write 512 MiB | 4.14 s | 4.16 s |
| First read of the 512 MiB after the storage server was started | 0.156 s | 0.341 s |
| First read of the 64 MiB after the start | 0.039 s | 0.054 s |

The first read after a start checks each write whole, and takes about twice as long for the large file.

</details>

<details>
<summary><b>Limits</b></summary>

- Each trial ran on one server, with a pool in a file on the same server.
- A piece of a disk that is still on its way from the pool is passed on unchecked, as before. So is a piece whose checksums lie in a part that is not on the server yet, or are damaged there while the pool cannot be reached. This matters for disks that were moved or made from a point, whose data comes over as it is needed.
- A block that is wrong in both copies is refused alone only if the server read or wrote it since it was last started. After a start, up to 4 MiB around it is refused.
- Damage to a block before it has reached the pool cannot be repaired: no second copy exists yet. The read fails, and is never wrong.
- If the block with the checksums is damaged in both copies, the writes it describes are refused.
- The patrol reads only disks that a machine can write to. It leaves captured points alone. At its pace, 1 TiB in use takes about two days to go over once.
- The checksums stay in memory: about 1 GiB for each TiB read or written since the storage server started.
- virtax's documentation does not promise to find damage like this. Many disks and stores find most of it themselves before virtax would see it.
- The change has not been sent to virtax's makers.

</details>

<details>
<summary><b>virtax's own tests, and a leak they led to</b></summary>

**virtax's own tests.** The change comes with 19 tests, and all of them pass. The eight that need nothing new from virtax were also run on 0.1.30 as released, and all eight fail there. The largest group of storage tests has 475 others that run, and some of them fail on GitHub's runners without the change too. In three full runs each, 0.1.30 failed 2, 3 and 2 of them, and with the change it was 1, 0 and 1. `results/virtax-tests.txt` names them. One test, `a_place_kept_for_a_put_and_found_again`, failed only with the change there, so it was run 600 times on each side: 153 failures as released, 116 with the change (`results/repeat-place-kept.txt`).

**A leak it led to.** One of those tests, `a_region_written_over_and_over`, seemed to fail more often with an early version of this change. The cause was in virtax. When a segment of the log is no longer needed, its file on the server is deleted. A sync of that segment that was already on its way then made the file again, empty but at its full size, and nothing removed it after that. The change only made this more likely. Now a sync makes no file. The same test, 60 times on five runners: 20 failures on 0.1.30 as released, none with the change (`results/leak.txt`).

</details>

## Run it

You need x86-64 Linux with KVM, kernel 6.17 or later, sudo without a password, a running SSH server, clang, git, curl, patch, python3, protoc, jq and Rust.

```sh
infra/build.sh
infra/up.sh build/virtax-vmm
source .virtax/env
python3 runner/brainmap.py start build/guest-doom build/freedoom1.wad
python3 runner/brainmap.py gate
python3 runner/brainmap.py map
python3 -m http.server -d web 8391
```

Then open `http://localhost:8391`. The maps on the wall are in the repository, so the last line works on any computer.

Use a server you can throw away. virtax has no command that takes a whole cluster off again, and `infra/up.sh` refuses to start where virtax already runs. For the bank, start with `build/guest-bank` or `build/guest-bank-checked` and no second file, and add `--damage 1 --places 4 --out web/bank` to `map`.

`python3 runner/brainmap.py guard` runs every page in use with the guard and without it, and `runner/guard_page.py` makes the page from that. The guard's tests need `/dev/kvm`: `infra/build.sh test`.

`gate` runs 20 undamaged copies, tries four sizes of damage on a sample of pages, and checks 100 unused pages. `map` runs every page in use. The same steps run on a GitHub-hosted runner in [`.github/workflows/map.yml`](.github/workflows/map.yml).

The trial of virtax's disk needs a storage server with the change in it. [`.github/workflows/disk.yml`](.github/workflows/disk.yml) does all of it: in a fork, press "Run workflow". It builds virtax with the change, damages a disk on both versions, measures the cost, and runs virtax's own storage tests on both. The disk page shows its two result files, in `web/disk.json`.

`python3 results/tables.py` counts the tables of the maps above again from the maps themselves, the second ones included.

`tests/preview.py` makes data for the page without virtax, by damaging the game as a plain Linux process. The page labels that data as a preview.

## Put your own program through it

The change to virtax knows nothing of Doom or SQLite. It looks for one page in the machine with a screen, a counter and a heartbeat in it. `guest/stage.h` gives a C program those:

```c
int main(void) {
    stage_open("mine");
    stage_run(play, NULL, tell);   /* play draws with stage_show(pixels, palette), once a tic */
}
```

A program fits if undamaged copies of it draw the same thing on the same tic, so it must not read the clock or real randomness. `gate` checks that first. `guest/bank.c` is a whole example in under 200 lines.

`--damage BYTES` wrecks less than a page. `--places N` wrecks each page in N places, with a copy for each.

## Where things are

| Path | What it is |
|---|---|
| `patch/` | The change to `virtax-vmm` that wrecks and films a copy. The guard, in the files that start with `guard`. The change to virtax's storage server. The change to SQLite |
| `guest/` | `stage.c`: a screen, a clock and a watcher for any program. `doom.c` and `bank.c`: the two programs |
| `diskcheck/` | Checks and repairs the disks of virtax as released |
| `runner/` | Starts copies, decides outcomes, packs recordings |
| `web/` | The wall |
| `clips/` | The moving pictures on this page |
| `results/` | The second maps, what each run printed, and the test results behind the numbers above |
| `infra/` | Builds everything and installs a one-server cluster |

## What is new

Written during the hackathon: the patch that wrecks a copy's memory and films it from the host, the guard that repairs memory with its 15 tests, the change to virtax's disk reads with its 19 tests, diskcheck, the change to SQLite, the two guests, the runner, the experiments and the page.

## What is not new

Game corruptors have scrambled console memory for fun for years, and fault injection is an old research field. What this adds is doing it to a whole running computer, from one captured instant, once per page.

## Licences

`guest/doom.c` links [doomgeneric](https://github.com/ozkl/doomgeneric) and is GPL-2.0 (`guest/LICENSE-GPL-2.0.txt`). The changes to virtax in `patch/` are under the licence of virtax's core, PolyForm Noncommercial 1.0.0 with the Virtax Small Company Exception (`patch/LICENSE`). The change to SQLite is in the public domain, as SQLite and the font8x8 font are. The rest is MIT (`LICENSE`). Freedoom and Familjen Grotesk (`web/fonts/OFL.txt`) keep their own licences.
