//! The guard on a real machine of KVM's, whose one processor runs a few bytes of code.

use kvm_bindings::{KVM_MEM_LOG_DIRTY_PAGES, kvm_userspace_memory_region};
use kvm_ioctls::{Kvm, VcpuExit};

use super::*;
use crate::vm::guard_rings::{INDIRECT, WRITABLE};
use vm_memory::{Bytes, GuestAddress};

const CODE: u64 = 0x1000;
const COUNT: u64 = 0x2000;
const LEFT: u64 = 0x3000;
const BESIDE: u64 = 0x4000;
const TABLE: u64 = 0x6000;
const USED: u64 = 0x7000;
const AVAIL: u64 = 0xa000;

#[derive(Clone, Default)]
struct Fake(Arc<Mutex<(Vec<Ring>, u64, bool)>>);

impl Others for Fake {
    fn rings(&self) -> Vec<Ring> {
        lock(&self.0).0.clone()
    }
    fn pauses(&self) -> Option<u64> {
        let state = lock(&self.0);
        (!state.2).then_some(state.1)
    }
}

struct Machine {
    guest: GuestMemoryMmap,
    told: Arc<Mutex<Told>>,
    guard: Option<Guard>,
    others: Fake,
    stop: Arc<AtomicBool>,
    /// Keeps the processor from running, as a busy server may.
    held: Arc<AtomicBool>,
    runs: Option<std::thread::JoinHandle<()>>,
}

impl Machine {
    /// Counts up at COUNT for ever, and at the start of BESIDE every time too.
    fn start(others: Fake) -> Self {
        // again: inc dword [0x2000]; inc dword [0x4000]; out 0x80, al; jmp again
        Self::run(others, &[0x66, 0xff, 0x06, 0x00, 0x20, 0x66, 0xff, 0x06, 0x00, 0x40, 0xe6, 0x80, 0xeb, 0xf2], &[1, 2, 3])
    }

    fn run(others: Fake, code: &[u8], hot: &[u64]) -> Self {
        let kvm = Kvm::new().expect("these tests need /dev/kvm");
        let vm = Arc::new(kvm.create_vm().unwrap());
        log_writes(&vm).unwrap();
        let guest = GuestMemoryMmap::from_ranges(&[(GuestAddress(0), 1 << 20)]).unwrap();
        let region = guest.iter().next().unwrap();
        let slot = kvm_userspace_memory_region { slot: 0, flags: KVM_MEM_LOG_DIRTY_PAGES, guest_phys_addr: 0, memory_size: region.len(), userspace_addr: region.as_ptr().addr() as u64 };
        // SAFETY: the mapping outlives the processor and the guard, which hold it.
        unsafe { vm.set_user_memory_region(slot) }.unwrap();
        guest.write_slice(code, GuestAddress(CODE)).unwrap();
        for at in (LEFT..LEFT + 4096).step_by(8) {
            guest.write_obj(at * 0x0101_0101, GuestAddress(at)).unwrap();
        }
        let mut cpu = vm.create_vcpu(0).unwrap();
        let mut special = cpu.get_sregs().unwrap();
        (special.cs.base, special.cs.selector) = (0, 0);
        cpu.set_sregs(&special).unwrap();
        let mut plain = cpu.get_regs().unwrap();
        (plain.rip, plain.rflags) = (CODE, 2);
        cpu.set_regs(&plain).unwrap();
        let ready = prepare(&vm, &guest, Cpus::of([&cpu]).unwrap(), others.clone(), hot, Duration::from_micros(100));
        let told = Arc::clone(&ready.told);
        let stop = Arc::new(AtomicBool::new(false));
        let held = Arc::new(AtomicBool::new(false));
        let (ended, waits, memory) = (Arc::clone(&stop), Arc::clone(&held), guest.clone());
        let runs = std::thread::spawn(move || {
            let _memory = memory;
            while !ended.load(Ordering::Relaxed) {
                if waits.load(Ordering::Relaxed) {
                    std::thread::sleep(Duration::from_micros(100));
                    continue;
                }
                assert!(matches!(cpu.run().unwrap(), VcpuExit::IoOut(0x80, _)));
            }
        });
        Self { guest, told, guard: Some(ready.start().unwrap()), others, stop, held, runs: Some(runs) }
    }

    fn number(&self, at: u64) -> u64 {
        self.guest.read_obj(GuestAddress(at)).unwrap()
    }

    fn mended(&self) -> Vec<u64> {
        lock(&self.told).mended.iter().map(|(at, _)| *at).collect()
    }

    fn until(&self, what: impl Fn() -> bool) -> bool {
        let began = Instant::now();
        while began.elapsed() < Duration::from_secs(5) {
            if what() {
                return true;
            }
            std::thread::sleep(Duration::from_millis(1));
        }
        false
    }
}

impl Drop for Machine {
    fn drop(&mut self) {
        self.guard = None;
        self.stop.store(true, Ordering::Relaxed);
        if let Some(runs) = self.runs.take() {
            let ended = runs.join();
            assert!(std::thread::panicking() || ended.is_ok());
        }
    }
}

#[test]
fn damage_is_put_right_while_the_machine_runs() {
    let machine = Machine::start(Fake::default());
    for round in 0..50 {
        let at = LEFT + 8 * (round * 7 % 512);
        machine.guest.write_obj(!machine.number(at), GuestAddress(at)).unwrap();
        assert!(machine.until(|| machine.number(at) == at * 0x0101_0101), "round {round}");
    }
    assert!(machine.until(|| machine.mended() == [LEFT; 50]));
}

#[test]
fn the_machines_own_writes_are_left_alone() {
    let machine = Machine::start(Fake::default());
    let mut last = 0;
    for _ in 0..200 {
        let now = machine.number(COUNT) & 0xffff_ffff;
        assert!(now >= last, "the count went from {last} back to {now}");
        last = now;
        std::thread::sleep(Duration::from_millis(5)); // over two rounds of taking up
    }
    assert!(last > 1000, "{last}");
    assert_eq!(machine.mended(), Vec::<u64>::new());
}

/// What a processor writes can be in memory before it is in KVM's log, for as long as it stays in the machine.
/// This one leaves only when it is made to, and writes to each of 128 pages after they were left alone.
#[test]
fn a_write_that_is_not_logged_yet_is_left_alone() {
    const GO: u64 = 0x5000;
    #[rustfmt::skip]
    let code = [
        0x30, 0xdb,                   //       xor bl, bl
        0x3a, 0x1e, 0x00, 0x50,       // wait: cmp bl, [0x5000]
        0x74, 0xfa,                   //       je wait
        0x8a, 0x1e, 0x00, 0x50,       //       mov bl, [0x5000]
        0x80, 0xfb, 0xff,             //       cmp bl, 0xff
        0x74, 0x14,                   //       je end
        0xb8, 0x00, 0x10,             //       mov ax, 0x1000
        0x8e, 0xc0,                   // page: mov es, ax
        0x26, 0xff, 0x06, 0x00, 0x00, //       inc word es:[0]
        0x05, 0x00, 0x01,             //       add ax, 0x100
        0x3d, 0x00, 0x90,             //       cmp ax, 0x9000
        0x75, 0xf1,                   //       jne page
        0xeb, 0xdd,                   //       jmp wait
        0xe6, 0x80,                   // end:  out 0x80, al
        0xeb, 0xfc,                   //       jmp end
    ];
    let pages: Vec<u64> = (0x10..0x90).collect();
    let machine = Machine::run(device(), &code, &pages);
    // A device may write the page that says go, so that the test may.
    descriptor(&machine, TABLE, GO, 4096, WRITABLE);
    publish(&machine, 0);
    for round in 1..=8u8 {
        std::thread::sleep(Duration::from_millis(1200)); // each page is taken up again
        machine.guest.write_obj(round, GuestAddress(GO)).unwrap();
        std::thread::sleep(Duration::from_millis(50));
        let counts: Vec<u64> = pages.iter().map(|page| machine.number(page * 4096)).collect();
        assert_eq!(counts, [u64::from(round); 128], "round {round}");
    }
    let told = lock(&machine.told).clone();
    println!("seen before they were logged: {}, put off: {}", told.late, told.put_off);
    // And damage is still put right in a machine that never leaves by itself.
    std::thread::sleep(Duration::from_millis(1200));
    machine.guest.write_obj(99u64, GuestAddress(0x2_0008)).unwrap();
    assert!(machine.until(|| machine.number(0x2_0008) == 0), "{told:?}");
    assert_eq!(machine.mended(), [0x2_0000]);
    machine.guest.write_obj(0xffu8, GuestAddress(GO)).unwrap();
}

#[test]
fn a_page_that_is_not_hot_is_taken_up_and_guarded() {
    let machine = Machine::start(Fake::default());
    assert!(machine.until(|| lock(&machine.told).guarded > 250));
    machine.guest.write_obj(7u64, GuestAddress(0x9_0000)).unwrap();
    // It held only zeros, and holds them again.
    assert!(machine.until(|| machine.number(0x9_0000) == 0));
    assert_eq!(machine.mended(), [0x9_0000]);
}

#[test]
fn damage_beside_what_the_machine_writes_is_not_touched() {
    let machine = Machine::start(Fake::default());
    std::thread::sleep(Duration::from_millis(50));
    machine.guest.write_obj(99u64, GuestAddress(BESIDE + 64)).unwrap();
    std::thread::sleep(Duration::from_millis(200));
    assert_eq!((machine.number(BESIDE + 64), machine.mended().len()), (99, 0));
}

fn device() -> Fake {
    Fake(Arc::new(Mutex::new((vec![Ring { size: 4, table: TABLE, avail: AVAIL, used: USED }], 0, false))))
}

fn descriptor(machine: &Machine, table: u64, at: u64, length: u32, flags: u16) {
    machine.guest.write_obj(length, GuestAddress(table + 8)).unwrap();
    machine.guest.write_obj(flags, GuestAddress(table + 12)).unwrap();
    machine.guest.write_obj(at, GuestAddress(table)).unwrap();
}

/// The machine hands the device the chain that starts at `head`.
fn publish(machine: &Machine, head: u16) {
    let index: u16 = machine.guest.read_obj(GuestAddress(AVAIL + 2)).unwrap();
    machine.guest.write_obj(head, GuestAddress(AVAIL + 4 + 2 * u64::from(index % 4))).unwrap();
    machine.guest.write_obj(index.wrapping_add(1), GuestAddress(AVAIL + 2)).unwrap();
}

/// The device says it is done with it.
fn end(machine: &Machine, head: u16) {
    let index: u16 = machine.guest.read_obj(GuestAddress(USED + 2)).unwrap();
    machine.guest.write_obj(u32::from(head), GuestAddress(USED + 4 + 8 * u64::from(index % 4))).unwrap();
    machine.guest.write_obj(index.wrapping_add(1), GuestAddress(USED + 2)).unwrap();
}

#[test]
fn what_a_device_may_write_is_left_alone() {
    for indirect in [false, true] {
        let machine = Machine::start(device());
        if indirect {
            descriptor(&machine, 0x8000, LEFT + 4000, 200, WRITABLE);
            descriptor(&machine, TABLE + 16, 0x8000, 16, INDIRECT);
        } else {
            descriptor(&machine, TABLE + 16, LEFT - 100, 200, WRITABLE);
        }
        publish(&machine, 1);
        std::thread::sleep(Duration::from_millis(20));
        machine.guest.write_obj(5u64, GuestAddress(LEFT)).unwrap();
        std::thread::sleep(Duration::from_millis(100));
        assert_eq!((machine.number(LEFT), machine.mended().contains(&LEFT)), (5, false), "indirect: {indirect}");
        assert!(lock(&machine.told).unsure > 0);
    }
}

#[test]
fn a_request_that_ends_and_whose_descriptor_is_used_again_is_left_alone() {
    let machine = Machine::start(device());
    for value in 1..300u64 {
        // Every third time the whole of it is over before the guard can look.
        let wait = || if value % 3 != 0 { std::thread::sleep(Duration::from_micros(300)) };
        descriptor(&machine, TABLE, LEFT, 4096, WRITABLE);
        publish(&machine, 0);
        wait();
        machine.guest.write_obj(value, GuestAddress(LEFT)).unwrap();
        end(&machine, 0);
        descriptor(&machine, TABLE, 0x5000, 4096, WRITABLE);
        publish(&machine, 0);
        wait();
        end(&machine, 0);
        std::thread::sleep(Duration::from_micros(500));
        assert_eq!(machine.number(LEFT), value);
    }
}

#[test]
fn a_request_from_before_the_guard_is_left_alone() {
    let others = Fake::default();
    let machine = Machine::start(others.clone());
    std::thread::sleep(Duration::from_millis(20));
    // Two requests, and the second has ended first: the queue's numbers look as if the first had.
    descriptor(&machine, TABLE, LEFT, 4096, WRITABLE);
    descriptor(&machine, TABLE + 16, 0x5000, 4096, WRITABLE);
    publish(&machine, 0);
    publish(&machine, 1);
    end(&machine, 1);
    *lock(&others.0) = lock(&device().0).clone();
    std::thread::sleep(Duration::from_millis(50));
    machine.guest.write_obj(5u64, GuestAddress(LEFT)).unwrap();
    std::thread::sleep(Duration::from_millis(50));
    assert_eq!(machine.number(LEFT), 5);
}

#[test]
fn what_is_left_of_ended_requests_hides_no_damage() {
    let others = Fake::default();
    let machine = Machine::start(others.clone());
    std::thread::sleep(Duration::from_millis(20));
    // A request that ended, whose list of descriptors now holds something else: all of the memory, it seems.
    descriptor(&machine, TABLE, 0x8000, 16, INDIRECT);
    descriptor(&machine, 0x8000, 0, 1 << 20, WRITABLE);
    publish(&machine, 0);
    end(&machine, 0);
    *lock(&others.0) = lock(&device().0).clone();
    std::thread::sleep(Duration::from_millis(50));
    machine.guest.write_obj(5u64, GuestAddress(LEFT)).unwrap();
    assert!(machine.until(|| machine.number(LEFT) == LEFT * 0x0101_0101));
}

#[test]
fn a_broken_request_hides_none_behind_it() {
    let machine = Machine::start(device());
    descriptor(&machine, TABLE, u64::MAX - 5, 4096, WRITABLE);
    descriptor(&machine, TABLE + 16, LEFT, 4096, WRITABLE);
    // Both at once, so that one look finds the two.
    machine.guest.write_obj(1u16, GuestAddress(AVAIL + 6)).unwrap();
    machine.guest.write_obj(2u16, GuestAddress(AVAIL + 2)).unwrap();
    std::thread::sleep(Duration::from_millis(50));
    machine.guest.write_obj(5u64, GuestAddress(LEFT)).unwrap();
    std::thread::sleep(Duration::from_millis(50));
    assert_eq!(machine.number(LEFT), 5);
}

#[test]
fn a_device_busy_elsewhere_hides_no_damage() {
    let machine = Machine::start(device());
    descriptor(&machine, TABLE, 0x5000, 4096, WRITABLE);
    descriptor(&machine, TABLE + 16, LEFT, 4096, 0); // it may only read this one
    std::thread::sleep(Duration::from_millis(20)); // a request from before the guard's first look would be in doubt
    machine.guest.write_obj(5u64, GuestAddress(LEFT)).unwrap();
    for turn in 0..2000u16 {
        publish(&machine, turn % 2);
        std::thread::sleep(Duration::from_micros(400));
        end(&machine, turn % 2);
        if machine.number(LEFT) == LEFT * 0x0101_0101 {
            return;
        }
    }
    panic!("the page was let go of");
}

#[test]
fn a_queue_that_cannot_be_right_stops_all_repairs() {
    let machine = Machine::start(device());
    descriptor(&machine, TABLE, u64::MAX - 5, 4096, INDIRECT);
    publish(&machine, 0);
    std::thread::sleep(Duration::from_millis(1));
    machine.guest.write_obj(u16::MAX, GuestAddress(AVAIL + 2)).unwrap();
    std::thread::sleep(Duration::from_millis(50));
    assert!(!machine.mended().contains(&TABLE));
}

#[test]
fn what_changed_over_a_pause_is_left_alone() {
    let machine = Machine::start(Fake::default());
    std::thread::sleep(Duration::from_millis(20));
    lock(&machine.others.0).2 = true;
    std::thread::sleep(Duration::from_millis(20));
    machine.guest.write_obj(5u64, GuestAddress(LEFT)).unwrap();
    let mut state = lock(&machine.others.0);
    (state.1, state.2) = (1, false);
    drop(state);
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!((machine.number(LEFT), machine.mended().len()), (5, 0));
}

#[test]
fn a_change_that_was_put_off_is_still_judged_by_all_that_happened() {
    for paused in [true, false] {
        let machine = Machine::start(Fake::default());
        std::thread::sleep(Duration::from_millis(20));
        machine.held.store(true, Ordering::Relaxed);
        std::thread::sleep(Duration::from_millis(5));
        lock(&machine.others.0).2 = paused;
        std::thread::sleep(Duration::from_millis(20));
        machine.guest.write_obj(5u64, GuestAddress(LEFT)).unwrap();
        if paused {
            let mut state = lock(&machine.others.0);
            (state.1, state.2) = (1, false);
        }
        std::thread::sleep(Duration::from_millis(50));
        // The processor did not run, so nobody can say yet that it wrote nothing.
        assert_eq!((machine.number(LEFT), machine.mended().len()), (5, 0));
        assert!(lock(&machine.told).put_off > 1);
        machine.held.store(false, Ordering::Relaxed);
        std::thread::sleep(Duration::from_millis(100));
        let (right, mended) = if paused { (5, 0) } else { (LEFT * 0x0101_0101, 1) };
        assert_eq!((machine.number(LEFT), machine.mended().len()), (right, mended), "paused: {paused}");
    }
}

#[test]
fn a_page_given_back_is_left_alone() {
    let machine = Machine::start(Fake::default());
    std::thread::sleep(Duration::from_millis(20));
    machine.guest.write_slice(&[0; 4096], GuestAddress(LEFT)).unwrap();
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!((machine.number(LEFT), machine.number(LEFT + 4088)), (0, 0));
}
