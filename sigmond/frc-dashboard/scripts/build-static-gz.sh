#!/bin/bash
# Put a .gz beside each large text file under static/, for nginx gzip_static.
# Run by frc-dashboard's install.sh; safe to run again (it skips fresh .gz files).
#   scripts/build-static-gz.sh [static-dir]
set -euo pipefail
DIR="${1:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd -P)/static}"
[ -d "$DIR" ] || { echo "no such directory: $DIR" >&2; exit 1; }
n=0
while IFS= read -r -d '' f; do
  if [ ! -e "$f.gz" ] || [ "$f" -nt "$f.gz" ]; then
    gzip -9 -n -c "$f" > "$f.gz.tmp" && mv -f "$f.gz.tmp" "$f.gz"
    n=$((n+1))
  fi
done < <(find "$DIR" -type f -size +1k \
           \( -name '*.js' -o -name '*.css' -o -name '*.json' -o -name '*.geojson' -o -name '*.svg' \) -print0)
echo "build-static-gz: $n file(s) compressed under $DIR"
