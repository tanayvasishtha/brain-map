#!/usr/bin/env bash
# Builds the guest as one static program: guest/build.sh DOOMGENERIC OUT
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
engine=$1/doomgeneric
out=$2
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
# The engine without its window systems and sound cards.
sources=$(find "$engine" -maxdepth 1 -name '*.c' ! -name 'doomgeneric_*.c' ! -name 'i_sdl*.c' ! -name 'i_allegro*.c')
flags=(-O2 -w -std=gnu11 -DCMAP256 -DDOOMGENERIC_RESX=320 -DDOOMGENERIC_RESY=200 -DNORMALUNIX -DLINUX -D_DEFAULT_SOURCE -I"$engine" -I"$here")
export CC=${CC:-clang}
printf '%s\n' $sources "$here/main.c" |
    xargs -P "$(nproc)" -I{} sh -c '"$CC" "$@" -c "{}" -o "$0/$(basename "{}" .c).o"' "$work" "${flags[@]}"
"$CC" -static -o "$out" "$work"/*.o -lm
