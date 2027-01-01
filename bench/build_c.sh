#!/usr/bin/env bash
# Build every C accelerator in crawl/_internal: the normal build plus the
# ASAN build (scratch) for the memory checks. One command per port instead
# of retyping clang invocations.
set -e
cd "$(dirname "$0")/../crawl/_internal"
SCRATCH="${1:-${BUILD_SCRATCH:-build-scratch}}"
mkdir -p "$SCRATCH"

for src in collapse_core content_region_c link_density_accel; do
  if [ -f "$src.c" ]; then
    # the canonical .so name per module (each loader opens this exact name)
    case "$src" in
      collapse_core) out="collapse_core.so" ;;
      content_region_c) out="content_region_c.so" ;;
      link_density_accel) out="_link_density_bin.so" ;;
      *) out="_${src}_bin.so" ;;
    esac
    echo "building $src.c -> $out"
    clang -O3 -shared -fPIC -o "$out" "$src.c" -lutf8proc
    asan="$SCRATCH/${src}_asan.so"
    echo "building ASAN -> $asan"
    clang -O1 -g -fsanitize=address -shared -fPIC -o "$asan" "$src.c" -lutf8proc
  fi
done
echo "done. ASAN usage:"
echo "  ASAN_OPTIONS=detect_leaks=0 LD_PRELOAD=/usr/lib/clang/22/lib/x86_64-redhat-linux-gnu/libclang_rt.asan.so .venv/bin/python <differential>"
