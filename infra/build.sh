#!/usr/bin/env bash
# Builds the patched vmm and the guests, and fetches the game: infra/build.sh
# With the word test, runs the patch's own tests instead of building the vmm.
# Needs clang, git, curl, python3, patch, protoc and a Rust toolchain.
set -euo pipefail
version=${VIRTAX_VERSION:-0.1.30}
here=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$here/build"
cd "$here/build"

# One of another version is left alone: VIRTAX_VERSION says which to build.
if [ -d virtax ] && [ "$(git -C virtax describe --tags)" != "v$version" ]; then
    echo "build/virtax is $(git -C virtax describe --tags), not v$version: move it away first" >&2
    exit 1
fi
[ -d virtax ] || git clone -q --depth 1 -b "v$version" https://github.com/boxd-sh/virtax
if [ ! -d doomgeneric ]; then
    git clone -q https://github.com/ozkl/doomgeneric
    git -C doomgeneric checkout -q e257a09527062bfb986b6e5e0780839b6cbd5b71
fi
if [ ! -f freedoom1.wad ]; then
    curl -fsSLO https://github.com/freedoom/freedoom/releases/download/v0.13.0/freedoom-0.13.0.zip
    echo "3f9b264f3e3ce503b4fb7f6bdcb1f419d93c7b546f4df3e874dd878db9688f59  freedoom-0.13.0.zip" | sha256sum -c --quiet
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
if [ ! -f sqlite-checked/sqlite3.c ]; then
    mkdir -p sqlite-checked
    cp sqlite/*.[ch] sqlite-checked
    patch -s sqlite-checked/sqlite3.c "$here/patch/sqlite-check-log-reads.patch"
fi
# The same bank twice: on SQLite as it is, and on SQLite that checks what it reads from its log.
bash "$here/guest/build.sh" bank sqlite guest-bank &
bash "$here/guest/build.sh" bank sqlite-checked guest-bank-checked
wait $!
if [ "${1:-}" = test ]; then # the change to SQLite: no false alarm, and no silent error
    for which in sqlite sqlite-checked; do
        clang -O2 -std=gnu11 -I$which "$here/tests/log_check.c" $which/sqlite3.o -lm -o $which/log_check
        echo "$which" && $which/log_check "$(mktemp -d)"
    done
fi
python3 "$here/patch/apply.py" virtax
cd virtax
if [ "${1:-}" = test ]; then
    cargo test -p virtax-vmm --lib -- --nocapture --test-threads=2 brainmap guard:: # the guard's need /dev/kvm, and processors to themselves
    exit
fi
cargo build --release -p virtax-vmm
cp target/release/virtax-vmm ../virtax-vmm
