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


def main() -> None:
    source = pathlib.Path(sys.argv[1]) / "worker/vmm/src/vm"
    module = source / "mod.rs"
    text = module.read_text(encoding="utf-8")
    if "mod brainmap;" in text:
        print("apply: already in")
    else:
        text = once(text, "pub mod memory;\n", "mod brainmap;\npub mod memory;\n")
        # As late as it can be: all is set, and no processor has run yet.
        text = once(
            text,
            "        let processors = Processors::start(gate, vcpus, buses.clone(), endings)?;\n",
            "        let watch = match how {\n"
            "            How::Booted => None,\n"
            "            How::Carried | How::Restored => {\n"
            "                brainmap::before_first_instruction(&guest, machine.id.as_str())\n"
            "            }\n"
            "        };\n"
            "        let processors = Processors::start(gate, vcpus, buses.clone(), endings)?;\n"
            "        if let Some(watch) = watch {\n"
            "            watch.start(guest.clone());\n"
            "        }\n",
        )
        module.write_text(text, encoding="utf-8", newline="\n")
    shutil.copyfile(HERE / "brainmap.rs", source / "brainmap.rs")
    # The vmm only talks to the host module, which virtax-install builds on the
    # server. Building it again here would need Zig and the kernel's headers.
    build = source.parents[2] / "kernel/build.rs"
    build.write_text("fn main() {}\n", encoding="utf-8", newline="\n")


main()
