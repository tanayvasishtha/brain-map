#!/usr/bin/env python3
"""Puts Brain Map's hook into a virtax source tree: patch/apply.py VIRTAX"""
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).parent


def once(text: str, old: str, new: str) -> str:
    if text.count(old) != 1:
        sys.exit(f"apply: expected one {old!r}, found {text.count(old)}: this virtax release needs a new patch")
    return text.replace(old, new)


def edit(path: pathlib.Path, old: str, new: str) -> None:
    path.write_text(once(path.read_text(encoding="utf-8"), old, new), encoding="utf-8", newline="\n")


def main() -> None:
    source = pathlib.Path(sys.argv[1]) / "worker/vmm/src/vm"
    module = source / "mod.rs"
    text = module.read_text(encoding="utf-8")
    if "mod brainmap;" in text:
        print("apply: already in")
    else:
        text = once(text, "pub mod memory;\n", "mod brainmap;\nmod guard;\npub mod memory;\n")
        # As late as it can be: all is set, and no processor has run yet.
        text = once(
            text,
            "        let processors = Processors::start(gate, vcpus, buses.clone(), endings)?;\n",
            "        let guard = guard::ready(&vm, &guest, &vcpus, guard_others::Devices { root: root.clone(), running: running.clone() });\n"
            "        let guard_told = guard.as_ref().map(|guard| guard.told.clone());\n"
            "        let watch = match how {\n"
            "            How::Booted => None,\n"
            "            How::Carried | How::Restored => {\n"
            "                brainmap::before_first_instruction(&guest, machine.id.as_str(), guard_told)\n"
            "            }\n"
            "        };\n"
            "        let processors = Processors::start(gate, vcpus, buses.clone(), endings)?;\n"
            "        if let Some(watch) = watch {\n"
            "            watch.start(guest.clone());\n"
            "        }\n"
            "        let guard = guard.map(guard::Ready::start).transpose()?;\n",
        )
        text = once(text, "mod guard;\n", "mod guard;\nmod guard_cpus;\nmod guard_others;\nmod guard_rings;\n")
        text = once(text, "pub struct Vm {\n", "pub struct Vm {\n    /// Ended first: it looks at all that follows.\n    _guard: Option<guard::Guard>,\n")
        text = once(text, "        Ok(Vm {\n            paused_us:", "        Ok(Vm {\n            _guard: guard,\n            paused_us:")
        # How often the machine was paused: what the vmm writes around a pause is no damage.
        text = once(text, "    changed: std::sync::Condvar,\n}\n", "    changed: std::sync::Condvar,\n    pauses: std::sync::atomic::AtomicU64,\n}\n")
        text = once(text, "            changed: std::sync::Condvar::new(),\n", "            changed: std::sync::Condvar::new(),\n            pauses: std::sync::atomic::AtomicU64::new(0),\n")
        text = once(text, "        lock(&self.state).0 = running;\n", "        let mut state = lock(&self.state);\n        state.0 = running;\n        self.pauses.fetch_add(1, std::sync::atomic::Ordering::SeqCst);\n        drop(state);\n")
        text = once(text, "        memory::register(&vm, &guest)?;\n", "        if guard::wanted() {\n            guard::log_writes(&vm)?;\n        }\n        memory::register(&vm, &guest)?;\n")
        edit(source / "memory.rs", "            flags: 0,\n", "            flags: if super::guard::wanted() { kvm_bindings::KVM_MEM_LOG_DIRTY_PAGES } else { 0 },\n")
        edit(source / "pci.rs", "    fn queues(&self) -> usize {\n        0\n    }\n", "    fn queues(&self) -> usize {\n        0\n    }\n    /// The queues its driver has set going.\n    fn rings(&self) -> Vec<super::guard::Ring> {\n        Vec::new()\n    }\n")
        edit(source / "pci.rs", "    pub fn quiesce(&mut self) -> anyhow::Result<()> {\n", "    pub fn rings(&self) -> Vec<super::guard::Ring> {\n        self.functions.iter().flatten().flat_map(|function| function.rings()).collect()\n    }\n\n    pub fn quiesce(&mut self) -> anyhow::Result<()> {\n")
        edit(source / "virtio/mod.rs", "    fn queues(&self) -> usize {\n        self.settings.len()\n    }\n", "    fn queues(&self) -> usize {\n        self.settings.len()\n    }\n\n    fn rings(&self) -> Vec<crate::vm::guard::Ring> {\n        self.settings\n            .iter()\n            .filter(|queue| queue.enabled)\n            .map(|queue| crate::vm::guard::Ring { size: queue.size, table: queue.desc, avail: queue.avail, used: queue.used })\n            .collect()\n    }\n")
        module.write_text(text, encoding="utf-8", newline="\n")
    for name in ("brainmap.rs", "guard.rs", "guard_cpus.rs", "guard_others.rs", "guard_rings.rs", "guard_tests.rs"):
        shutil.copyfile(HERE / name, source / name)
    # The vmm only talks to the host module, which virtax-install builds on the
    # server. Building it again here would need Zig and the kernel's headers.
    build = source.parents[2] / "kernel/build.rs"
    build.write_text("fn main() {}\n", encoding="utf-8", newline="\n")


main()
