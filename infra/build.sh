#!/usr/bin/env bash
# Builds the patched vmm and the guest, and fetches the game: infra/build.sh
# With the word test, runs the patch's own tests instead of building the vmm.
# Needs clang, git, curl, python3, protoc and a Rust toolchain.
set -euo pipefail
version=${VIRTAX_VERSION:-0.1.29}
here=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$here/build"
cd "$here/build"

[ -d virtax ] || git clone -q --depth 1 -b "v$version" https://github.com/boxd-sh/virtax
[ -d doomgeneric ] || git clone -q --depth 1 https://github.com/ozkl/doomgeneric
if [ ! -f freedoom1.wad ]; then
    curl -fsSLO https://github.com/freedoom/freedoom/releases/download/v0.13.0/freedoom-0.13.0.zip
    python3 -m zipfile -e freedoom-0.13.0.zip .
    mv freedoom-0.13.0/freedoom1.wad .
fi
bash "$here/guest/build.sh" doomgeneric guest
python3 "$here/patch/apply.py" virtax
cd virtax
if [ "${1:-}" = test ]; then
    cargo test -p virtax-vmm --lib brainmap
    exit
fi
cargo build --release -p virtax-vmm
cp target/release/virtax-vmm ../virtax-vmm
