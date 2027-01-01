//! What else writes a virtax machine's memory, for the guard.

use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex};

use super::guard::{Others, Ring};
use super::{Running, lock, pci};

pub struct Devices {
    pub root: Arc<Mutex<pci::Root>>,
    pub running: Arc<Running>,
}

impl Others for Devices {
    fn rings(&self) -> Vec<Ring> {
        lock(&self.root).rings()
    }

    fn pauses(&self) -> Option<u64> {
        // Counted before it is asked whether the machine runs, so a pause in between is seen.
        let pauses = self.running.pauses.load(Ordering::SeqCst);
        self.running.runs().then_some(pauses)
    }
}
