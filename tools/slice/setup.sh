#!/usr/bin/env bash
# Download, check and unpack MakerBot's slicer and the Ubuntu 16.04 libraries it needs. No root, nothing installed.
# Usage: setup.sh [DIR]   (default: $MAKERBOT_SLICER_DIR or ~/makerbot-slicer)
# The packages' install scripts are not run. To remove everything, delete DIR/root and DIR/debs.
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
dir=${1:-${MAKERBOT_SLICER_DIR:-$HOME/makerbot-slicer}}

if [ "$(uname -sm)" != "Linux x86_64" ]; then
  echo "setup.sh: needs Linux on x86_64" >&2
  exit 1
fi
for tool in ar curl sha256sum tar xz; do
  command -v "$tool" >/dev/null || { echo "setup.sh: missing tool: $tool" >&2; exit 1; }
done

stamp=$(sha256sum "$here/packages.tsv" | cut -d' ' -f1)
if [ "$(cat "$dir/root/.packages" 2>/dev/null || true)" = "$stamp" ]; then
  echo "already set up: $dir/root"
  exit 0
fi

# An older setup is replaced below, so make sure that is what root is.
if { [ -e "$dir/root" ] || [ -L "$dir/root" ]; } && [ ! -f "$dir/root/.packages" ]; then
  echo "setup.sh: $dir/root exists but was not made by setup.sh; move it or choose another DIR" >&2
  exit 1
fi

mkdir -p "$dir/debs"
new=$(mktemp -d "$dir/root.XXXXXX")
trap 'rm -rf "${new:?}"' EXIT
while IFS=$'\t' read -r sha _size url; do
  case $sha in \#* | '') continue ;; esac
  deb=$dir/debs/$(basename "$url")
  if ! echo "$sha  $deb" | sha256sum --check --status 2>/dev/null; then
    curl -fsSL --retry 3 -o "$deb.part" "$url"
    echo "$sha  $deb.part" | sha256sum --check --status || { echo "setup.sh: wrong hash: $url" >&2; exit 1; }
    mv "$deb.part" "$deb"
  fi
  member=$(ar t "$deb" | grep '^data\.tar')
  case $member in
    *.xz) ar p "$deb" "$member" | tar -xJ -C "$new" ;;
    *.gz) ar p "$deb" "$member" | tar -xz -C "$new" ;;
    *) echo "setup.sh: unexpected archive $member in $deb" >&2; exit 1 ;;
  esac
done <"$here/packages.tsv"

echo "$stamp" >"$new/.packages"
chmod 755 "$new"
if [ -e "$dir/root" ]; then rm -rf "${dir:?}/root"; fi
mv "$new" "$dir/root"
trap - EXIT
echo "set up: $dir/root"
