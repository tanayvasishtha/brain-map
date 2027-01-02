//! Follows what the devices of a machine were given to write.
//!
//! A device writes only where a chain of descriptors lets it, from when the
//! machine publishes the chain until the device ends it. This looks at the
//! queues often and keeps, for each chain, what it let the device write.
//! Where a chain was published and ended between two looks, the machine may
//! have used its descriptors again, and what they said is lost: that is a
//! moment of doubt, and no change from around it is taken for damage.

use std::collections::{HashMap, VecDeque};
use std::ops::Range;

use vm_memory::{ByteValued, Bytes, GuestAddress, GuestMemoryBackend, GuestMemoryMmap};

const NEXT: u16 = 1;
pub const WRITABLE: u16 = 2;
pub const INDIRECT: u16 = 4;

/// A queue a device serves: how many entries, and where its parts lie.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Ring {
    pub size: u16,
    pub table: u64,
    pub avail: u64,
    pub used: u64,
}

struct Followed {
    ring: Ring,
    published: u16,
    ended: u16,
    /// What each chain that is not ended lets the device write, by its head.
    open: HashMap<u16, Vec<Range<u64>>>,
    /// What any descriptor named when this queue was taken up, if a request was open then.
    /// Requests end in any order, so which of them it was cannot be told.
    first: Vec<Range<u64>>,
}

pub struct Rings {
    guest: GuestMemoryMmap,
    followed: Vec<Followed>,
    /// Which look this is. Looks are how this tells time.
    look: u64,
    /// What ended chains let be written, with the look that found them ended.
    past: VecDeque<(u64, Range<u64>)>,
    doubt: u64,
}

/// Something in a queue that cannot be: out of the memory, or longer than it may be.
struct Broken;

impl Rings {
    pub fn new(guest: &GuestMemoryMmap, rings: &[Ring]) -> Self {
        let mut all = Self { guest: guest.clone(), followed: Vec::new(), look: 1, past: VecDeque::new(), doubt: 0 };
        all.follow(rings);
        all
    }

    fn get<T: ByteValued>(&self, at: u64) -> Result<T, Broken> {
        self.guest.read_obj(GuestAddress(at)).map_err(|_| Broken)
    }

    fn follow(&mut self, rings: &[Ring]) {
        self.doubt = self.look;
        self.followed = rings
            .iter()
            .map(|ring| {
                let ended = self.get(ring.used + 2).unwrap_or(0);
                // All that is published and not ended is found at the next look.
                // With nothing open, the descriptors are left from requests that ended, and may point at anything.
                let open = self.get(ring.avail + 2).unwrap_or(ended) != ended;
                let heads = if open { 0..ring.size } else { 0..0 };
                let first = heads.flat_map(|head| self.chain(*ring, head).unwrap_or_default()).collect();
                Followed { ring: *ring, published: ended, ended, open: HashMap::new(), first }
            })
            .collect();
    }

    /// Takes up queues that were set going or reset since.
    pub fn now(&mut self, rings: &[Ring]) {
        if !self.followed.iter().map(|followed| &followed.ring).eq(rings) {
            self.look += 1;
            self.follow(rings);
        }
        self.look();
    }

    /// Looks at every queue, and returns which look it was.
    pub fn look(&mut self) -> u64 {
        self.look += 1;
        let mut followed = std::mem::take(&mut self.followed);
        for queue in &mut followed {
            if self.look_at(queue).is_err() {
                self.doubt = self.look;
            }
        }
        self.followed = followed;
        self.look
    }

    fn look_at(&mut self, queue: &mut Followed) -> Result<(), Broken> {
        let size = queue.ring.size.max(1);
        // The ended first: a chain that ends after this is still open here, which is the safe way round.
        let ended: u16 = self.get(queue.ring.used + 2)?;
        std::sync::atomic::fence(std::sync::atomic::Ordering::Acquire);
        let published: u16 = self.get(queue.ring.avail + 2)?;
        if ended == queue.ended && published == queue.published {
            return Ok(());
        }
        std::sync::atomic::fence(std::sync::atomic::Ordering::Acquire);
        let (new, over) = (published.wrapping_sub(queue.published), ended.wrapping_sub(queue.ended));
        let (from, done) = (queue.published, queue.ended);
        (queue.published, queue.ended) = (published, ended);
        if new > size || over > size {
            // What is open can no longer be told: from here on any page may be a device's.
            queue.open.clear();
            queue.first = vec![0..u64::MAX];
            return Err(Broken);
        }
        let mut heads = Vec::with_capacity(over.into());
        for at in 0..over {
            let head: u32 = self.get(queue.ring.used + 4 + 8 * u64::from(done.wrapping_add(at) % size))?;
            heads.push(head as u16);
        }
        let mut sure = true;
        for head in &heads {
            match queue.open.remove(head) {
                Some(ranges) => self.past.extend(ranges.into_iter().map(|range| (self.look, range))),
                None => sure = false, // published and ended since the last look
            }
        }
        for at in 0..new {
            let head: u16 = self.get(queue.ring.avail + 4 + 2 * u64::from(from.wrapping_add(at) % size))?;
            // One that cannot be right is served by no device, and hides none of those behind it.
            let ranges = self.chain(queue.ring, head);
            sure &= ranges.is_ok();
            sure &= queue.open.insert(head, ranges.unwrap_or_default()).is_none();
        }
        if sure { Ok(()) } else { Err(Broken) }
    }

    /// What one chain lets the device write.
    fn chain(&self, ring: Ring, head: u16) -> Result<Vec<Range<u64>>, Broken> {
        let mut ranges = Vec::new();
        let (mut table, mut size, mut at) = (ring.table, u32::from(ring.size), u32::from(head));
        let mut left = 2 * u32::from(ring.size).max(1024);
        loop {
            if at >= size || left == 0 {
                return Err(Broken);
            }
            left -= 1;
            let entry = table.checked_add(u64::from(at) * 16).ok_or(Broken)?;
            let (start, rest): (u64, u64) = (self.get(entry)?, self.get(entry + 8)?);
            let (length, flags, next) = (rest as u32, (rest >> 32) as u16, (rest >> 48) as u16);
            if flags & INDIRECT != 0 {
                (table, size, at) = (start, length / 16, 0);
                continue;
            }
            if !self.guest.check_range(GuestAddress(start), length as usize) {
                return Err(Broken);
            }
            if flags & WRITABLE != 0 {
                ranges.push(start..start + u64::from(length));
            }
            if flags & NEXT == 0 {
                return Ok(ranges);
            }
            at = next.into();
        }
    }

    /// Whether a device may have written the page at `start` since the look `since`.
    pub fn may_have_written(&self, start: u64, since: u64) -> bool {
        let page = start..start + 4096;
        let over = |range: &Range<u64>| range.start < page.end && range.end > page.start;
        self.doubt >= since
            || self.past.iter().rev().take_while(|(look, _)| *look >= since).any(|(_, range)| over(range))
            || self.followed.iter().any(|queue| {
                let used = queue.ring.used..queue.ring.used + 6 + 8 * u64::from(queue.ring.size);
                over(&used) || queue.open.values().flatten().chain(&queue.first).any(over)
            })
    }

    /// Drops what nobody will ask about again.
    pub fn forget(&mut self, before: u64) {
        while self.past.front().is_some_and(|(look, _)| *look < before) {
            self.past.pop_front();
        }
    }
}
