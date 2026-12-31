#!/usr/bin/env bash
# Builds the patched vmm and both guests, and fetches the game: infra/build.sh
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
if [ ! -f sqlite/sqlite3.c ]; then
    curl -fsSL -o sqlite.zip https://sqlite.org/2025/sqlite-amalgamation-3500400.zip
    echo "1d3049dd0f830a025a53105fc79fd2ab9431aea99e137809d064d8ee8356b032  sqlite.zip" | sha256sum -c --quiet
    python3 -m zipfile -e sqlite.zip .
    mv sqlite-amalgamation-3500400 sqlite
    curl -fsSL -o sqlite/font8x8_basic.h https://raw.githubusercontent.com/dhepper/font8x8/8e279d2d864e79128e96188a6b9526cfa3fbfef9/font8x8_basic.h
    echo "49d8df366296b203ca3211bc0672cf2a762135bf12710735b6292756b19dffd5  sqlite/font8x8_basic.h" | sha256sum -c --quiet
fi
bash "$here/guest/build.sh" doom doomgeneric guest-doom
bash "$here/guest/build.sh" bank sqlite guest-bank
python3 "$here/patch/apply.py" virtax
cd virtax
if [ "${1:-}" = test ]; then
    cargo test -p virtax-vmm --lib brainmap
    exit
fi
cargo build --release -p virtax-vmm
cp target/release/virtax-vmm ../virtax-vmm
