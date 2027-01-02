//! Tells when KVM's log of writes is complete.
//!
//! Some processors queue the addresses they wrote and hand them to KVM only
//! when they next leave the machine (Intel calls it page modification
//! logging). Until then a write can be seen in memory and is not in the log.
//! KVM's counters say when that is over: it counts an interrupt or a request
//! to a device only after it has emptied the queue.

use std::fs::File;
use std::os::fd::{AsRawFd, FromRawFd};
use std::os::unix::fs::FileExt;

use anyhow::{Context, ensure};
use kvm_ioctls::VcpuFd;

/// KVM_GET_STATS_FD, _IO(KVMIO, 0xce).
const GET_STATS_FD: libc::c_ulong = 0xAE << 8 | 0xce;
/// Counted after the queue was emptied. `exits` and `halt_exits` are not: KVM may count those first.
const LEFT: [&str; 3] = ["irq_exits", "io_exits", "mmio_exits"];

struct Cpu {
    stats: File,
    left: Vec<u64>,
    /// 0 until the processor has left the machine once.
    exits: Option<u64>,
    /// Not 0 while the processor sleeps, and then its queue is empty.
    asleep: Option<u64>,
}

pub struct Cpus(Vec<Cpu>);

fn number(bytes: &[u8], at: usize) -> u32 {
    bytes.get(at..at + 4).and_then(|four| four.try_into().ok()).map_or(0, u32::from_ne_bytes)
}

impl Cpu {
    fn of(vcpu: &VcpuFd) -> anyhow::Result<Self> {
        // SAFETY: takes no argument, and returns a new descriptor or -1.
        let stats = unsafe { libc::ioctl(vcpu.as_raw_fd(), GET_STATS_FD, 0) };
        ensure!(stats >= 0, "KVM counts nothing for a processor: {}", std::io::Error::last_os_error());
        // SAFETY: the descriptor is new, and nobody else has it.
        let stats = unsafe { File::from_raw_fd(stats) };
        // struct kvm_stats_header: flags, name_size, num_desc, id_offset, desc_offset, data_offset.
        let mut header = [0; 24];
        stats.read_exact_at(&mut header, 0)?;
        let [names, count, described, data] = [4, 8, 16, 20].map(|at| number(&header, at));
        let mut cpu = Self { stats, left: Vec::new(), exits: None, asleep: None };
        // struct kvm_stats_desc: flags, exponent and size, offset, bucket_size, then the name.
        let long = 16 + u64::from(names);
        let mut one = vec![0; long as usize];
        for at in 0..count {
            cpu.stats.read_exact_at(&mut one, u64::from(described) + u64::from(at) * long)?;
            let name = one[16..].split(|byte| *byte == 0).next().unwrap_or_default();
            let place = u64::from(data) + u64::from(number(&one, 8));
            if LEFT.iter().any(|left| left.as_bytes() == name) {
                cpu.left.push(place);
            } else if name == b"exits" {
                cpu.exits = Some(place);
            } else if name == b"blocking" {
                cpu.asleep = Some(place);
            }
        }
        ensure!(!cpu.left.is_empty(), "KVM does not count when a processor leaves the machine");
        Ok(cpu)
    }

    fn read(&self, at: u64) -> Option<u64> {
        let mut eight = [0; 8];
        self.stats.read_exact_at(&mut eight, at).ok().map(|()| u64::from_ne_bytes(eight))
    }

    fn left(&self) -> u64 {
        self.left.iter().fold(0, |sum, at| sum.wrapping_add(self.read(*at).unwrap_or(0)))
    }
}

impl Cpus {
    pub fn of<'a>(vcpus: impl IntoIterator<Item = &'a VcpuFd>) -> anyhow::Result<Self> {
        // SAFETY: takes only numbers. Where it is refused, a processor leaves when it next has to.
        unsafe { libc::syscall(libc::SYS_membarrier, libc::MEMBARRIER_CMD_REGISTER_PRIVATE_EXPEDITED, 0, 0) };
        vcpus.into_iter().map(Cpu::of).collect::<anyhow::Result<_>>().context("the guard cannot tell when the log of writes is complete").map(Self)
    }

    /// How often each processor has left the machine and emptied its queue.
    pub fn left(&self) -> Vec<u64> {
        self.0.iter().map(Cpu::left).collect()
    }

    /// Makes each processor that is in the machine leave it for a moment: the
    /// kernel interrupts every thread of this program that is running.
    pub fn interrupt(&self) {
        // SAFETY: takes only numbers.
        unsafe { libc::syscall(libc::SYS_membarrier, libc::MEMBARRIER_CMD_PRIVATE_EXPEDITED, 0, 0) };
    }

    /// Whether each processor emptied its queue since `before`, or sleeps, or
    /// never ran: one that was in the machine when it was interrupted has
    /// left it by now. To be asked a little after `interrupt`.
    pub fn emptied(&self, before: &[u64]) -> bool {
        self.0.iter().zip(before).all(|(cpu, before)| {
            cpu.left() != *before || cpu.asleep.is_some_and(|at| cpu.read(at) == Some(1)) || cpu.exits.is_some_and(|at| cpu.read(at) == Some(0))
        })
    }
}
