//! The guard: finds memory of a running machine that changed with nobody
//! writing it, and puts it right while the machine runs.
//!
//! KVM keeps a log of the pages a machine writes. A page that is not in the
//! log and that no device was given cannot change. If it does, its memory was
//! damaged. The guard keeps a copy of each such page, compares them again and
//! again, and writes the right bytes back.
//!
//! What may write a page, and how each is told from damage:
//!
//! - The machine's processors, and KVM for them: the dirty log. A write can be
//!   in memory before it is in the log, so nothing is put right until every
//!   processor has handed over what it wrote (`guard_cpus.rs`).
//! - A device: it writes only where a descriptor of its queues lets it
//!   (`guard_rings.rs`). A page that one was given since it was last seen
//!   right is let go of and never put right.
//! - The vmm itself, around a pause: what changed over one is let go of.
//! - A page the machine gave back reads as zeros, and is let go of.
//!
//! A page that is let go of is taken up again once it was left alone for a
//! while. Bytes are put back a word at a time, and only if the word still
//! holds what was found wrong, so a write of the machine's is never undone.
//!
//! Off unless `/run/brainmap/guard` exists. It holds the rest between two
//! passes, in microseconds. `/run/brainmap/hot` may name pages to look at
//! first, as frame numbers.

use std::collections::HashMap;
use std::fs;
use std::os::fd::AsRawFd;
use std::path::Path;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use anyhow::Context;
use kvm_bindings::{KVM_CAP_MANUAL_DIRTY_LOG_PROTECT2, kvm_enable_cap};
use kvm_ioctls::{VcpuFd, VmFd};
use vm_memory::{GuestMemoryBackend, GuestMemoryMmap, GuestMemoryRegion};

pub use super::guard_cpus::Cpus;
pub use super::guard_rings::Ring;
use super::guard_rings::Rings;

const ROOT: &str = "/run/brainmap";
const PAGE: usize = 4096;
const WORDS: usize = PAGE / 8;
/// KVM_CLEAR_DIRTY_LOG, _IOWR(KVMIO, 0xc0, struct kvm_clear_dirty_log).
const CLEAR_DIRTY_LOG: libc::c_ulong = 3 << 30 | 24 << 16 | 0xAE << 8 | 0xc0;
/// How long a page must be left alone before it is taken up again.
const QUIET: Duration = Duration::from_millis(500);
/// The pages that are not hot are gone over in this many parts, one a pass.
const PARTS: usize = 16;
/// How many pages are gone over between two looks at the devices' queues.
const STRETCH: usize = 32;
/// How long a change is looked into before it is left for the next pass.
const PATIENCE: Duration = Duration::from_millis(1);
/// KVM writes a little of the machine's memory itself, and logs it right after. It does so without being interrupted.
const KVM_LOGS: Duration = Duration::from_micros(20);

type Copy = Box<[u64; WORDS]>;

fn lock<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex.lock().unwrap_or_else(PoisonError::into_inner)
}

/// What can write a machine's memory besides its processors.
pub trait Others: Send {
    fn rings(&self) -> Vec<Ring>;
    /// How often the machine was paused, or None while it is.
    fn pauses(&self) -> Option<u64>;
}

pub fn wanted() -> bool {
    Path::new(ROOT).join("guard").exists()
}

/// Has KVM log writes, and leave the log as it is when it is read: each page
/// then costs one fault, at its first write.
pub fn log_writes(vm: &VmFd) -> anyhow::Result<()> {
    let mut cap = kvm_enable_cap {
        cap: KVM_CAP_MANUAL_DIRTY_LOG_PROTECT2,
        ..Default::default()
    };
    cap.args[0] = 1;
    vm.enable_cap(&cap).context("KVM keeps no log of writes that can be read without clearing it")
}

/// What the guard did, for who asks.
#[derive(Debug, Default, Clone)]
pub struct Told {
    /// Each page put right: its address, and when, since the guard started.
    pub mended: Vec<(u64, Duration)>,
    /// The first pages let go of: their addresses, and whether that was because nobody can say who wrote them.
    pub let_go: Vec<(u64, bool)>,
    /// Pages kept a copy of now.
    pub guarded: usize,
    /// Changes that a device or a pause may have made.
    pub unsure: u64,
    /// Writes of the machine's that were seen before they were in the log.
    pub late: u64,
    /// Changes left for the next pass: a processor had not handed over what it wrote.
    pub put_off: u64,
    pub passes: u64,
}

struct Slot {
    number: u32,
    first: usize,
    start: u64,
    pages: usize,
    host: *const AtomicU64,
}

// SAFETY: the pointer is into the mapping that `Guard` holds, and is only used for atomic reads and writes.
unsafe impl Send for Slot {}

/// A look at the queues, and how often the machine was paused before it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Moment {
    look: u64,
    pauses: u64,
}

/// What became of a page that was looked at.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Verdict {
    /// It holds what its copy holds, now if not before.
    Right,
    Written,
    Unsure,
    /// It changed, and it is too early to say why.
    Early,
}

/// Pages gone over in turn. `before` was taken before the last look at any of
/// them that this round has not reached yet.
struct Round {
    pages: Vec<usize>,
    at: usize,
    before: Option<Moment>,
    began: Option<Moment>,
}

impl Round {
    fn of(pages: Vec<usize>) -> Self {
        Self { pages, at: 0, before: None, began: None }
    }
}

struct Worker<O> {
    vm: Arc<VmFd>,
    /// Keeps the memory mapped.
    _guest: GuestMemoryMmap,
    others: O,
    cpus: Cpus,
    rings: Rings,
    slots: Vec<Slot>,
    copies: Vec<Option<Copy>>,
    /// Pages let go of, with what they held when their log was last cleared.
    loose: Vec<(usize, Option<Copy>)>,
    /// Pages whose change was put off, with the last moment before which they were right.
    early: HashMap<usize, Option<Moment>>,
    hot: Round,
    rest: Round,
    told: Arc<Mutex<Told>>,
    began: Instant,
}

/// Ends the guard and waits for it when dropped.
pub struct Guard {
    stop: Arc<AtomicBool>,
    thread: Option<std::thread::JoinHandle<()>>,
}

impl Drop for Guard {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
        if let Some(thread) = self.thread.take() {
            let _ = thread.join();
        }
    }
}

/// A guard whose hot pages are copied, and that looks at none yet.
pub struct Ready {
    run: Box<dyn FnOnce(&AtomicBool) + Send>,
    pub told: Arc<Mutex<Told>>,
}

impl Ready {
    pub fn start(self) -> anyhow::Result<Guard> {
        let stop = Arc::new(AtomicBool::new(false));
        let ended = Arc::clone(&stop);
        let thread = std::thread::Builder::new()
            .name("virtax-guard".into())
            .spawn(move || (self.run)(&ended))?;
        Ok(Guard { stop, thread: Some(thread) })
    }
}

/// Copies the hot pages. Called with every processor held, so what is copied
/// is what the machine starts with.
pub fn ready<'a>(vm: &Arc<VmFd>, guest: &GuestMemoryMmap, vcpus: impl IntoIterator<Item = &'a VcpuFd>, others: impl Others + 'static) -> Option<Ready> {
    if !wanted() {
        return None;
    }
    // A vmm that was made ahead may be from before the guard was turned on.
    if let Err(error) = vm.get_dirty_log(0, guest.iter().next()?.len() as usize) {
        tracing::error!(%error, "this machine has no guard: KVM keeps no log of what it writes");
        return None;
    }
    let cpus = match Cpus::of(vcpus) {
        Ok(cpus) => cpus,
        Err(error) => {
            tracing::error!(%error, "this machine has no guard");
            return None;
        }
    };
    let root = Path::new(ROOT);
    let words = |name: &str| fs::read_to_string(root.join(name)).unwrap_or_default();
    let rest = Duration::from_micros(words("guard").trim().parse().unwrap_or(1000));
    let hot: Vec<u64> = words("hot").split_whitespace().filter_map(|word| word.parse().ok()).collect();
    Some(prepare(vm, guest, cpus, others, &hot, rest))
}

fn prepare(vm: &Arc<VmFd>, guest: &GuestMemoryMmap, cpus: Cpus, others: impl Others + 'static, hot: &[u64], rest: Duration) -> Ready {
    let mut worker = Worker::new(vm, guest, cpus, others, hot);
    let told = Arc::clone(&worker.told);
    let run = Box::new(move |stop: &AtomicBool| {
        worker.began = Instant::now();
        let mut looked = Instant::now();
        while !stop.load(Ordering::Relaxed) {
            if worker.others.pauses().is_none() {
                std::thread::sleep(Duration::from_micros(100));
                continue;
            }
            worker.pass();
            if looked.elapsed() >= QUIET {
                worker.take_up();
                looked = Instant::now();
            }
            if !rest.is_zero() {
                std::thread::sleep(rest);
            }
        }
    });
    Ready { run, told }
}

impl<O: Others> Worker<O> {
    fn new(vm: &Arc<VmFd>, guest: &GuestMemoryMmap, cpus: Cpus, others: O, hot: &[u64]) -> Self {
        let rings = Rings::new(guest, &others.rings());
        let mut slots = Vec::new();
        let mut first = 0;
        // In the order memory::register numbered them.
        for (number, region) in (0u32..).zip(guest.iter()) {
            let pages = region.len() as usize / PAGE;
            slots.push(Slot { number, first, start: region.start_addr().0, pages, host: region.as_ptr().cast::<AtomicU64>().cast_const() });
            first += pages;
        }
        let mut worker = Self {
            vm: Arc::clone(vm),
            _guest: guest.clone(),
            others,
            cpus,
            rings,
            slots,
            copies: (0..first).map(|_| None).collect(),
            loose: Vec::new(),
            early: HashMap::new(),
            hot: Round::of(Vec::new()),
            rest: Round::of(Vec::new()),
            told: Arc::default(),
            began: Instant::now(),
        };
        let now = worker.moment();
        let hot: Vec<usize> = hot.iter().filter_map(|frame| worker.index(frame * PAGE as u64)).collect();
        for page in &hot {
            worker.copies[*page] = Some(worker.read(*page));
        }
        worker.loose = (0..first).filter(|page| worker.copies[*page].is_none()).map(|page| (page, None)).collect();
        worker.rest = Round::of(worker.loose.iter().map(|(page, _)| *page).collect());
        worker.hot = Round { pages: hot, at: 0, before: now, began: now };
        lock(&worker.told).guarded = worker.hot.pages.len();
        worker
    }

    fn index(&self, address: u64) -> Option<usize> {
        let slot = self.slots.iter().find(|slot| address >= slot.start && address < slot.start + (slot.pages * PAGE) as u64)?;
        Some(slot.first + ((address - slot.start) / PAGE as u64) as usize)
    }

    fn slot(&self, page: usize) -> &Slot {
        let after = self.slots.partition_point(|slot| slot.first <= page);
        &self.slots[after - 1]
    }

    fn address(&self, page: usize) -> u64 {
        let slot = self.slot(page);
        slot.start + ((page - slot.first) * PAGE) as u64
    }

    fn words(&self, page: usize) -> &[AtomicU64; WORDS] {
        let slot = self.slot(page);
        // SAFETY: the page lies in the slot's mapping, which `guest` keeps, and is read and written by whole aligned words that are atomic.
        unsafe { &*slot.host.add((page - slot.first) * WORDS).cast() }
    }

    fn read(&self, page: usize) -> Copy {
        let mut copy = Box::new([0; WORDS]);
        for (to, from) in copy.iter_mut().zip(self.words(page)) {
            *to = from.load(Ordering::Relaxed);
        }
        copy
    }

    fn same(&self, page: usize, copy: &[u64; WORDS]) -> bool {
        // No early end: a loop without one is turned into wide instructions, and nearly all pages are the same.
        self.words(page).iter().zip(copy).fold(0, |changed, (now, was)| changed | (now.load(Ordering::Relaxed) ^ was)) == 0
    }

    /// Where the devices and the pauses stand, or None while the machine is paused.
    fn moment(&mut self) -> Option<Moment> {
        let pauses = self.others.pauses()?;
        let rings = self.others.rings();
        self.rings.now(&rings);
        Some(Moment { look: self.rings.look(), pauses })
    }

    fn log(&self, slot: &Slot) -> Option<Vec<u64>> {
        self.vm.get_dirty_log(slot.number, slot.pages * PAGE).ok()
    }

    fn wrote(&self, page: usize) -> bool {
        let slot = self.slot(page);
        let bit = page - slot.first;
        self.log(slot).is_none_or(|log| log[bit / 64] >> (bit % 64) & 1 == 1)
    }

    /// Whether the machine wrote what was just read from the page, or None if that cannot be told yet.
    fn wrote_by_now(&mut self, page: usize) -> Option<bool> {
        let (before, began) = (self.cpus.left(), Instant::now());
        let mut complete = false;
        loop {
            self.cpus.interrupt();
            let asked = Instant::now();
            if began.elapsed() > 3 * KVM_LOGS && !complete {
                // A processor that waits for its turn may be waiting for this one.
                std::thread::sleep(KVM_LOGS);
            }
            while asked.elapsed() < KVM_LOGS {
                std::hint::spin_loop();
            }
            self.rings.look(); // a request that comes and goes unseen would put all in doubt
            // The log is read once more after the processors are known to be done.
            if self.wrote(page) {
                return Some(true);
            }
            if complete {
                return Some(false);
            }
            complete = self.cpus.emptied(&before);
            if !complete && began.elapsed() > PATIENCE {
                return None;
            }
        }
    }

    fn pass(&mut self) {
        let mut hot = std::mem::replace(&mut self.hot, Round::of(Vec::new()));
        let mut rest = std::mem::replace(&mut self.rest, Round::of(Vec::new()));
        let (all, part) = (hot.pages.len(), rest.pages.len().div_ceil(PARTS));
        self.look(&mut hot, all);
        self.look(&mut rest, part);
        let oldest = [hot.before, rest.before].into_iter().chain(self.early.values().copied()).flatten().map(|before| before.look).min();
        self.rings.forget(oldest.unwrap_or(0));
        (self.hot, self.rest) = (hot, rest);
        lock(&self.told).passes += 1;
    }

    fn look(&mut self, round: &mut Round, count: usize) {
        for done in 0..count {
            if round.at == 0 {
                round.before = std::mem::replace(&mut round.began, self.moment());
            }
            if done % STRETCH == 0 {
                self.rings.look();
            }
            let page = round.pages[round.at];
            round.at = (round.at + 1) % round.pages.len();
            if let Some(copy) = self.copies[page].take() {
                // What happened since it was last right counts, and not only since it was last looked at.
                let before = self.early.remove(&page).unwrap_or(round.before);
                let verdict = match self.same(page, &copy) {
                    true => Verdict::Right,
                    false => self.settle(page, &copy, before),
                };
                if verdict == Verdict::Early {
                    self.early.insert(page, before);
                }
                match verdict {
                    Verdict::Right | Verdict::Early => self.copies[page] = Some(copy),
                    Verdict::Written | Verdict::Unsure => {
                        self.loose.push((page, None));
                        let mut told = lock(&self.told);
                        told.unsure += u64::from(verdict == Verdict::Unsure);
                        if told.let_go.len() < 4096 {
                            told.let_go.push((self.address(page), verdict == Verdict::Unsure));
                        }
                    }
                }
            }
        }
    }

    /// Finds out why a page changed, and puts it right if it was damaged.
    fn settle(&mut self, page: usize, copy: &[u64; WORDS], before: Option<Moment>) -> Verdict {
        // First what it holds, then who may have written that: a write that was seen is in the log by now.
        let found = self.read(page);
        std::sync::atomic::fence(Ordering::SeqCst);
        if self.wrote(page) {
            return Verdict::Written;
        }
        match self.wrote_by_now(page) {
            Some(false) => {}
            Some(true) => {
                lock(&self.told).late += 1;
                return Verdict::Written;
            }
            None => {
                lock(&self.told).put_off += 1;
                return Verdict::Early;
            }
        }
        let now = self.moment();
        let (Some(now), Some(before)) = (now, before) else {
            return Verdict::Unsure;
        };
        if now.pauses != before.pauses || self.rings.may_have_written(self.address(page), before.look) {
            return Verdict::Unsure;
        }
        if found.iter().all(|word| *word == 0) {
            return Verdict::Written;
        }
        let mut words = 0;
        for ((memory, wrong), right) in self.words(page).iter().zip(found.iter()).zip(copy) {
            if wrong != right {
                words += usize::from(memory.compare_exchange(*wrong, *right, Ordering::SeqCst, Ordering::Relaxed).is_ok());
            }
        }
        if words > 0 {
            let address = self.address(page);
            tracing::warn!(address, words, "memory of the machine changed with nobody writing it, and was put right");
            lock(&self.told).mended.push((address, self.began.elapsed()));
        }
        Verdict::Right
    }

    /// Takes up pages that were left alone since the last time, and clears
    /// the log of the others to see whether they are from now on.
    fn take_up(&mut self) {
        let loose = std::mem::take(&mut self.loose);
        let logs: Vec<Option<Vec<u64>>> = self.slots.iter().map(|slot| self.log(slot)).collect();
        let mut clear: Vec<Vec<u64>> = self.slots.iter().map(|slot| vec![0; slot.pages.div_ceil(64)]).collect();
        let mut still = Vec::new();
        for (page, was) in loose {
            let number = self.slots.partition_point(|slot| slot.first <= page) - 1;
            let bit = page - self.slots[number].first;
            let wrote = logs[number].as_ref().is_none_or(|log| log[bit / 64] >> (bit % 64) & 1 == 1);
            match was {
                Some(copy) if !wrote && self.same(page, &copy) => self.copies[page] = Some(copy),
                _ => {
                    clear[number][bit / 64] |= 1 << (bit % 64);
                    still.push(page);
                }
            }
        }
        let cleared: Vec<bool> = self.slots.iter().zip(&clear).map(|(slot, bits)| self.clear(slot, bits)).collect();
        // Copied after the log was cleared: a write between the two is in both.
        self.loose = still
            .into_iter()
            .map(|page| (page, cleared[self.slots.partition_point(|slot| slot.first <= page) - 1].then(|| self.read(page))))
            .collect();
        lock(&self.told).guarded = self.copies.len() - self.loose.len();
    }

    fn clear(&self, slot: &Slot, bits: &[u64]) -> bool {
        #[repr(C)]
        struct Clear {
            slot: u32,
            pages: u32,
            first: u64,
            bits: u64,
        }
        let Ok(pages) = u32::try_from(slot.pages) else { return false };
        let asked = Clear { slot: slot.number, pages, first: 0, bits: bits.as_ptr().addr() as u64 };
        // SAFETY: the descriptor is a VM's, and KVM reads one bit for each page of the slot, which `bits` has.
        unsafe { libc::ioctl(self.vm.as_raw_fd(), CLEAR_DIRTY_LOG, &raw const asked) == 0 }
    }
}

#[cfg(test)]
#[path = "guard_tests.rs"]
mod tests;
