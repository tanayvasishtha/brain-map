#!/usr/bin/env bash
# Builds a guest as one static program: guest/build.sh doom DOOMGENERIC OUT
#                                       guest/build.sh bank SQLITE OUT
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
which=$1 library=$2 out=$3
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
export CC=${CC:-clang}
if [ "$which" = doom ]; then
    engine=$library/doomgeneric
    # The engine without its window systems and sound cards.
    sources=$(find "$engine" -maxdepth 1 -name '*.c' ! -name 'doomgeneric_*.c' ! -name 'i_sdl*.c' ! -name 'i_allegro*.c')
    flags=(-O2 -w -std=gnu11 -DCMAP256 -DDOOMGENERIC_RESX=320 -DDOOMGENERIC_RESY=200 -DNORMALUNIX -DLINUX -D_DEFAULT_SOURCE -I"$engine")
else
    sources=
    flags=(-O2 -std=gnu11 -DSQLITE_THREADSAFE=0 -DSQLITE_OMIT_LOAD_EXTENSION -DSQLITE_DQS=0 -I"$library")
fi
if [ "$which" = bank ]; then # slow to compile and never changed: once is enough
    [ -f "$library/sqlite3.o" ] || "$CC" "${flags[@]}" -w -c "$library/sqlite3.c" -o "$library/sqlite3.o"
    cp "$library/sqlite3.o" "$work"
fi
printf '%s\n' $sources "$here/$which.c" "$here/stage.c" |
    xargs -P "$(nproc)" -I{} sh -c '"$CC" "$@" -c "{}" -o "$0/$(basename "{}" .c).o"' "$work" "${flags[@]}" -I"$here"
"$CC" -static -o "$out" "$work"/*.o -lm
