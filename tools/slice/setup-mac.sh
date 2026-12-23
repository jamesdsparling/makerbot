#!/usr/bin/env bash
# Unpack the macOS slicer from MakerBot's disk image. No root, nothing installed: the image's installer is not run.
# Usage: setup-mac.sh [DIR]   (default: $MAKERBOT_SLICER_DIR or ~/.local/share/makerbot-slicer)
# Running it again changes nothing. To remove everything, delete DIR. See docs/mac.md.
set -euo pipefail
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
dir=${1:-${MAKERBOT_SLICER_DIR:-$HOME/.local/share/makerbot-slicer}}
pkg="MakerBot Bundle BETA 3.10.1.1746.pkg"

if [ "$(uname -s)" != Darwin ]; then
  echo "setup-mac.sh: needs macOS; on Linux use setup.sh" >&2
  exit 1
fi

# What the slicer uses of the 407 MB in the package (docs/mac.md says how this list was made).
top=./Library/MakerBot
files=(python3.4m sliceconfig miracle_grue mbacceleration miracle_grue_version.txt LICENSE.txt default_configs
  python/slice_library-0.1.0-py2.7.egg lib/python3.4)
for name in python3.4m tinything thing jsoncpp geomutils meshutils OpenMeshCore fopen_hack boost_chrono boost_date_time \
  boost_filesystem boost_log boost_program_options boost_regex boost_serialization boost_system boost_thread; do
  files+=("lib/lib$name.dylib")
done
skip=(test idlelib tkinter ensurepip lib2to3 site-packages/pip site-packages/setuptools site-packages/wheel)

IFS=$'\t' read -r hash _size file _url < <(grep $'\tmakerbot-desktop/macos/' "$repo/vendor.tsv")
stamp=$(printf '%s\n' "$hash" "${files[@]}" "${skip[@]}" | shasum -a 256 | cut -d' ' -f1)
if [ "$(cat "$dir/root/.packages" 2>/dev/null || true)" = "$stamp" ]; then
  echo "already set up: $dir/root"
  exit 0
fi

# An older setup is replaced below, so make sure that is what root is.
if { [ -e "$dir/root" ] || [ -L "$dir/root" ]; } && [ ! -f "$dir/root/.packages" ]; then
  echo "setup-mac.sh: $dir/root exists but was not made by setup-mac.sh; move it or choose another DIR" >&2
  exit 1
fi

image=$repo/vendor/$file
[ -f "$image" ] || { echo "setup-mac.sh: $image is missing: run tools/fetch-vendor.sh first" >&2; exit 1; }
[ "$hash" = "md5:$(md5 -q "$image")" ] || { echo "setup-mac.sh: wrong hash: $image" >&2; exit 1; }

# Both names are known before the folders exist, so that cleanup can always remove them.
new=$dir/root.$$.$RANDOM
work=${TMPDIR:-/tmp}/makerbot-image.$$.$RANDOM
attaching=''
cleanup() {
  trap '' INT TERM HUP
  if [ -n "$attaching" ]; then wait || true; fi
  if [ -f "$work/image/$pkg" ]; then hdiutil detach -quiet "$work/image" || hdiutil detach -quiet -force "$work/image" || true; fi
  rm -f "$work/Payload"
  if [ -n "$attaching" ]; then
    # macOS may still mount the image here. Without the folder it could not be ejected any more, only by a restart.
    echo "setup-mac.sh: interrupted while mounting the disk image, so this folder was kept: $work/image" >&2
    echo "If 'mount' lists it, eject it with: hdiutil detach '$work/image'" >&2
    echo "After that the folder can be deleted: rmdir '$work/image' '$work'" >&2
  elif [ -d "$work" ]; then
    # rmdir, not rm -r: if the image can't be ejected, nothing in it is touched.
    rmdir "$work/image" "$work" || true
  fi
  rm -rf "${new:?}"
}

mkdir -p "$dir"
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM HUP
mkdir -m 700 "$new" "$work" "$work/image"
# In a process group of its own (set -m), so that Ctrl-C does not stop hdiutil halfway. An interrupted setup waits for it in cleanup.
attaching=1
set -m
hdiutil attach -quiet -readonly -nobrowse -noautoopen -mountpoint "$work/image" "$image" </dev/null &
set +m
status=0
wait $! || status=$?
if [ "$status" -le 128 ]; then attaching=''; fi  # above 128: a signal stopped hdiutil
if [ ! -f "$work/image/$pkg" ]; then
  echo "setup-mac.sh: can't mount $image" >&2
  echo "If it is mounted already, find its /dev/disk name with 'hdiutil info' and eject it with 'hdiutil detach /dev/diskN'." >&2
  exit 1
fi

excludes=()
for name in "${skip[@]}"; do excludes+=(--exclude "$top/lib/python3.4/$name"); done
# Through a file and not a pipe: an interrupted pipe has left bash waiting forever.
tar -xOf "$work/image/$pkg" Core.pkg/Payload >"$work/Payload"
tar -xf "$work/Payload" -C "$new" --strip-components 3 "${excludes[@]}" "${files[@]/#/$top/}"

trap '' INT TERM HUP  # finish the exchange below
echo "$stamp" >"$new/.packages"
chmod 755 "$new"
if [ -e "$dir/root" ]; then rm -rf "${dir:?}/root"; fi
mv "$new" "$dir/root"
echo "set up: $dir/root"
