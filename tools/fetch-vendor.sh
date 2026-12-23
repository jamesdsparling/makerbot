#!/bin/sh
# Download every file in vendor.tsv into vendor/ and check it against the published hash.
cd "$(dirname "$0")/.." || exit 1
grep -v '^#' vendor.tsv | tr '\t' ' ' | xargs -P 5 -L 1 sh -c '
  f="vendor/$3"; mkdir -p "$(dirname "$f")"
  [ -f "$f" ] || { curl -fsSL --retry 3 -o "$f.part" "$4" && mv "$f.part" "$f"; } || { echo "FAIL download $3"; exit 0; }
  case "$1" in
    md5:*) got="md5:$(openssl md5 -r "$f" | cut -d" " -f1)" ;;
    sha256:*) got="sha256:$(shasum -a 256 "$f" | cut -d" " -f1)" ;;
    *) echo "nohash $3"; exit 0 ;;
  esac
  [ "$got" = "$1" ] && echo "ok $3" || echo "FAIL hash $3"' _
