//! Brain Map: overwrites one block of a restored machine's memory before its
//! first instruction, then watches the machine from outside.
//!
//! Off unless `/run/brainmap/jobs` exists. Each machine carried on from a
//! point claims the oldest job there. Everything is read through the vmm's own
//! mapping of the machine's memory, so a dead guest is read like a live one.

use std::collections::BTreeMap;
use std::fs;
use std::io::Write;
use std::os::unix::fs::{FileExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, PoisonError};
use std::time::{Duration, Instant};

use anyhow::Context;
use super::guard::Told;
use vm_memory::{Bytes, GuestAddress, GuestMemoryBackend, GuestMemoryMmap, GuestMemoryRegion};

const ROOT: &str = "/run/brainmap";
const PAGE: u64 = 4096;
const MAGIC: &[u8; 16] = b"BRAINMAP-SCREEN\0";
const PIXEL_PAGES: usize = 16;
const PIXELS: usize = 320 * 200;
const PALETTE: usize = 768;
const LOOK_EVERY: Duration = Duration::from_millis(3);

/// `id header start length seed run_ms keep touched`: one line, one job.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Job {
    id: String,
    /// The guest-physical address of the guest's header page.
    header: u64,
    start: u64,
    /// Bytes to overwrite; 0 for a control.
    length: u64,
    seed: u64,
    run: Duration,
    /// Keep every frame, and not the last alone.
    keep: bool,
    /// List the pages that were touched.
    touched: bool,
}

impl Job {
    fn parse(line: &str) -> anyhow::Result<Self> {
        let words: Vec<&str> = line.split_whitespace().collect();
        let [id, header, start, length, seed, run, keep, touched] = words[..] else {
            anyhow::bail!("a job has 8 words, this one {}", words.len());
        };
        anyhow::ensure!(
            id.bytes().all(|byte| byte.is_ascii_alphanumeric() || byte == b'-'),
            "a job's id is letters, digits and dashes"
        );
        Ok(Self {
            id: id.into(),
            header: header.parse()?,
            start: start.parse()?,
            length: length.parse()?,
            seed: seed.parse()?,
            run: Duration::from_millis(run.parse()?),
            keep: keep == "1",
            touched: touched == "1",
        })
    }

    /// Takes the oldest job and files it under the machine's id. A rename is
    /// atomic, so two vmms never share one.
    fn claim(root: &Path, machine: &str) -> anyhow::Result<Option<Self>> {
        let Ok(entries) = fs::read_dir(root.join("jobs")) else {
            return Ok(None);
        };
        let mut waiting: Vec<_> = entries
            .filter_map(Result::ok)
            .map(|entry| entry.file_name())
            .filter(|name| !name.to_string_lossy().starts_with('.'))
            .collect();
        waiting.sort();
        for name in waiting {
            let taken = root.join("claimed").join(machine);
            if fs::rename(root.join("jobs").join(&name), &taken).is_ok() {
                return Self::parse(&fs::read_to_string(taken)?).map(Some);
            }
        }
        Ok(None)
    }
}

/// Where the guest draws, read before the damage so it can be trusted after.
#[derive(Debug, Clone)]
struct Screen {
    pixels: [u64; PIXEL_PAGES],
    palette: u64,
    status: u64,
}

fn number(guest: &GuestMemoryMmap, at: u64) -> anyhow::Result<u64> {
    let mut bytes = [0; 8];
    guest.read_slice(&mut bytes, GuestAddress(at))?;
    Ok(u64::from_le_bytes(bytes))
}

impl Screen {
    fn read(guest: &GuestMemoryMmap, header: u64) -> anyhow::Result<Self> {
        let mut magic = [0; 16];
        guest.read_slice(&mut magic, GuestAddress(header))?;
        anyhow::ensure!(&magic == MAGIC, "no Brain Map header at {header:#x}");
        let mut pixels = [0; PIXEL_PAGES];
        for (index, page) in (0u64..).zip(pixels.iter_mut()) {
            *page = number(guest, header + 32 + index * 8)?;
        }
        Ok(Self {
            pixels,
            palette: number(guest, header + 160)?,
            status: number(guest, header + 168)?,
        })
    }

    /// The frame on screen, if it is whole and newer than `after`.
    fn frame(&self, guest: &GuestMemoryMmap, after: u64) -> anyhow::Result<Option<(u64, Vec<u8>)>> {
        let ended = number(guest, self.status + 8)?;
        if ended == after || number(guest, self.status)? != ended {
            return Ok(None);
        }
        let mut frame = vec![0; PALETTE + PIXELS];
        guest.read_slice(&mut frame[..PALETTE], GuestAddress(self.palette))?;
        for (page, piece) in self.pixels.iter().zip(frame[PALETTE..].chunks_mut(PAGE as usize)) {
            guest.read_slice(piece, GuestAddress(*page))?;
        }
        let whole = number(guest, self.status)? == ended && number(guest, self.status + 8)? == ended;
        Ok(whole.then_some((ended, frame)))
    }
}

/// The vmm runs as root and lets nobody read what it writes. The runner does
/// not run as root, and has to read these.
fn leave(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    fs::write(path, bytes)?;
    fs::set_permissions(path, fs::Permissions::from_mode(0o644))
}

fn hash(bytes: &[u8]) -> u64 {
    bytes.iter().fold(0xcbf2_9ce4_8422_2325, |sum, byte| {
        (sum ^ u64::from(*byte)).wrapping_mul(0x0100_0000_01b3)
    })
}

/// xorshift64*: the same seed writes the same damage.
fn noise(seed: u64, length: usize) -> Vec<u8> {
    let mut state = seed.wrapping_mul(0x9e37_79b9_7f4a_7c15) | 1;
    let mut bytes = Vec::with_capacity(length + 8);
    while bytes.len() < length {
        state ^= state >> 12;
        state ^= state << 25;
        state ^= state >> 27;
        bytes.extend(state.wrapping_mul(0x2545_f491_4f6c_dd1d).to_le_bytes());
    }
    bytes.truncate(length);
    bytes
}

/// The guest pages this process has mapped. A restored memory starts with
/// none, and each first touch, by the guest or by us, maps one.
fn mapped(guest: &GuestMemoryMmap) -> anyhow::Result<Vec<u64>> {
    let pagemap = fs::File::open("/proc/self/pagemap")?;
    let mut pages = Vec::new();
    for region in guest.iter() {
        let count = usize::try_from(region.len() / PAGE)?;
        let mut entries = vec![0; count * 8];
        let first = region.as_ptr().addr() as u64 / PAGE;
        pagemap.read_exact_at(&mut entries, first * 8)?;
        for (index, entry) in (0u64..).zip(entries.chunks_exact(8)) {
            if u64::from_le_bytes(entry.try_into()?) >> 63 == 1 {
                pages.push(region.start_addr().0 / PAGE + index);
            }
        }
    }
    Ok(pages)
}

pub struct Watch {
    job: Job,
    screen: Screen,
    machine: String,
    root: PathBuf,
    first: u64,
    /// What the guard did, where there is one.
    told: Option<Arc<Mutex<Told>>>,
}

/// Claims a job and does its damage. Called with every processor still held.
pub fn before_first_instruction(guest: &GuestMemoryMmap, machine: &str, told: Option<Arc<Mutex<Told>>>) -> Option<Watch> {
    let root = Path::new(ROOT);
    match begin(guest, machine, root) {
        Ok(watch) => watch.map(|watch| Watch { told, ..watch }),
        Err(error) => {
            tracing::error!(error = format!("{error:#}"), "brain map: the job is not done");
            None
        }
    }
}

fn begin(guest: &GuestMemoryMmap, machine: &str, root: &Path) -> anyhow::Result<Option<Watch>> {
    let Some(job) = Job::claim(root, machine)? else {
        return Ok(None);
    };
    let screen = Screen::read(guest, job.header)?;
    let first = number(guest, screen.status + 8)?;
    if job.length > 0 {
        guest
            .write_slice(&noise(job.seed, usize::try_from(job.length)?), GuestAddress(job.start))
            .context("the damage is outside the machine's memory")?;
    }
    Ok(Some(Watch {
        job,
        screen,
        machine: machine.into(),
        root: root.into(),
        first,
        told: None,
    }))
}

impl Watch {
    /// Watches from a thread of its own. The thread keeps the memory mapped,
    /// also when the machine ends before its time is up.
    pub fn start(self, guest: GuestMemoryMmap) {
        let spawned = std::thread::Builder::new()
            .name("brain-map".into())
            .spawn(move || {
                if let Err(error) = self.watch(&guest) {
                    tracing::error!(error = format!("{error:#}"), "brain map: the watch failed");
                }
            });
        if let Err(error) = spawned {
            tracing::error!(%error, "brain map: no thread to watch from");
        }
    }

    fn watch(&self, guest: &GuestMemoryMmap) -> anyhow::Result<()> {
        let began = Instant::now();
        let mut seen = self.first;
        let mut hashes = BTreeMap::new();
        let mut frames: Vec<(u64, Vec<u8>)> = Vec::new();
        let mut heart = number(guest, self.screen.status + 16)?;
        let (mut last_heart, mut last_frame) = (Duration::ZERO, Duration::ZERO);
        while began.elapsed() < self.job.run {
            if let Some((tic, frame)) = self.screen.frame(guest, seen)? {
                seen = tic;
                last_frame = began.elapsed();
                hashes.insert(tic, hash(&frame));
                if !self.job.keep {
                    frames.clear();
                }
                frames.push((tic, frame));
            }
            let now = number(guest, self.screen.status + 16)?;
            if now != heart {
                heart = now;
                last_heart = began.elapsed();
            }
            std::thread::sleep(LOOK_EVERY);
        }
        self.report(guest, &hashes, &frames, last_heart, last_frame)
    }

    fn report(
        &self,
        guest: &GuestMemoryMmap,
        hashes: &BTreeMap<u64, u64>,
        frames: &[(u64, Vec<u8>)],
        last_heart: Duration,
        last_frame: Duration,
    ) -> anyhow::Result<()> {
        let mut end = [0; 16];
        guest.read_slice(&mut end, GuestAddress(self.screen.status + 24))?;
        let word = |at: usize| u32::from_le_bytes([end[at], end[at + 1], end[at + 2], end[at + 3]]);
        let mut message = vec![0; word(12).min(512) as usize];
        guest.read_slice(&mut message, GuestAddress(self.screen.status + 40))?;

        let done = self.root.join("done");
        let mut bytes = Vec::new();
        for (tic, frame) in frames {
            bytes.extend(tic.to_le_bytes());
            bytes.extend(frame);
        }
        leave(&done.join(format!("{}.frames", self.machine)), &bytes)?;

        // Text for the runner: hex keeps the guest's words from ending a line.
        let mut text = Vec::new();
        writeln!(text, "job {}", self.job.id)?;
        writeln!(text, "first {}", self.first)?;
        writeln!(text, "last_heart_ms {}", last_heart.as_millis())?;
        writeln!(text, "last_frame_ms {}", last_frame.as_millis())?;
        writeln!(text, "game_over {}", word(0))?;
        writeln!(text, "signal {}", word(4).cast_signed())?;
        writeln!(text, "code {}", word(8).cast_signed())?;
        let hex: String = message.iter().map(|byte| format!("{byte:02x}")).collect();
        writeln!(text, "message {hex}")?;
        if let Some(told) = &self.told {
            let told = told.lock().unwrap_or_else(PoisonError::into_inner).clone();
            writeln!(text, "guard {} {} {} {} {}", told.guarded, told.passes, told.unsure, told.late, told.put_off)?;
            for (at, when) in told.mended.iter().take(1000) {
                writeln!(text, "mended {at} {}", when.as_micros())?;
            }
            for (at, unsure) in &told.let_go {
                writeln!(text, "letgo {at} {}", u8::from(*unsure))?;
            }
        }
        for (tic, sum) in hashes {
            writeln!(text, "frame {tic} {sum:016x}")?;
        }
        if self.job.touched {
            let pages: Vec<String> = mapped(guest)?.iter().map(u64::to_string).collect();
            writeln!(text, "touched {}", pages.join(","))?;
        }
        // Renamed into place, so the runner never reads half a report.
        let part = done.join(format!(".{}", self.machine));
        leave(&part, &text)?;
        fs::rename(part, done.join(format!("{}.txt", self.machine)))?;
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const HEADER: u64 = 0x10000;

    fn guest() -> GuestMemoryMmap {
        let guest = GuestMemoryMmap::from_ranges(&[(GuestAddress(0), 4 << 20)]).unwrap();
        guest.write_slice(MAGIC, GuestAddress(HEADER)).unwrap();
        for index in 0..16u64 {
            let page: u64 = 0x40000 + index * 2 * PAGE; // scattered, as a guest's pages are
            guest.write_slice(&page.to_le_bytes(), GuestAddress(HEADER + 32 + index * 8)).unwrap();
            guest.write_slice(&[index as u8 + 1; PAGE as usize], GuestAddress(page)).unwrap();
        }
        guest.write_slice(&0x20000u64.to_le_bytes(), GuestAddress(HEADER + 160)).unwrap();
        guest.write_slice(&0x30000u64.to_le_bytes(), GuestAddress(HEADER + 168)).unwrap();
        count(&guest, 7, 7);
        guest
    }

    fn count(guest: &GuestMemoryMmap, begun: u64, ended: u64) {
        guest.write_slice(&begun.to_le_bytes(), GuestAddress(0x30000)).unwrap();
        guest.write_slice(&ended.to_le_bytes(), GuestAddress(0x30008)).unwrap();
    }

    fn root(name: &str) -> PathBuf {
        let root = std::env::temp_dir().join(format!("brainmap-{name}-{}", std::process::id()));
        for part in ["jobs", "claimed", "done"] {
            fs::create_dir_all(root.join(part)).unwrap();
        }
        root
    }

    #[test]
    fn a_frame_is_put_together_from_scattered_pages() {
        let guest = guest();
        let screen = Screen::read(&guest, HEADER).unwrap();
        let (tic, frame) = screen.frame(&guest, 0).unwrap().unwrap();
        assert_eq!((tic, frame.len()), (7, PALETTE + PIXELS));
        assert_eq!((frame[PALETTE], frame[PALETTE + 4096], frame[PALETTE + PIXELS - 1]), (1, 2, 16));
    }

    #[test]
    fn a_half_drawn_or_old_frame_is_not_taken() {
        let guest = guest();
        let screen = Screen::read(&guest, HEADER).unwrap();
        assert!(screen.frame(&guest, 7).unwrap().is_none());
        count(&guest, 9, 8);
        assert!(screen.frame(&guest, 7).unwrap().is_none());
    }

    #[test]
    fn a_job_damages_its_block_alone_and_is_claimed_once() {
        let (guest, root) = (guest(), root("claim"));
        fs::write(root.join("jobs/1"), format!("a {HEADER} 2097152 4096 5 0 0 0")).unwrap();
        let watch = begin(&guest, "mch_1", &root).unwrap().unwrap();
        let mut around = vec![0; 3 * PAGE as usize];
        guest.read_slice(&mut around, GuestAddress(2_097_152 - PAGE)).unwrap();
        assert!(around[..4096].iter().chain(&around[8192..]).all(|byte| *byte == 0));
        assert_eq!(&around[4096..8192], &noise(5, 4096)[..]);
        assert!(begin(&guest, "mch_2", &root).unwrap().is_none());
        watch.watch(&guest).unwrap();
        let report = fs::read_to_string(root.join("done/mch_1.txt")).unwrap();
        assert!(report.starts_with("job a\nfirst 7\n"), "{report}");
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn damage_outside_the_memory_is_refused() {
        let (guest, root) = (guest(), root("outside"));
        fs::write(root.join("jobs/1"), format!("a {HEADER} {} 4096 5 0 0 0", 4u64 << 20)).unwrap();
        assert!(begin(&guest, "mch_1", &root).is_err());
        fs::remove_dir_all(root).unwrap();
    }

    #[test]
    fn only_touched_pages_are_listed() {
        let guest = GuestMemoryMmap::from_ranges(&[(GuestAddress(0), 1 << 20)]).unwrap();
        guest.write_slice(&[1], GuestAddress(5 * PAGE)).unwrap();
        guest.write_slice(&[1], GuestAddress(9 * PAGE)).unwrap();
        assert_eq!(mapped(&guest).unwrap(), [5, 9]);
    }
}
