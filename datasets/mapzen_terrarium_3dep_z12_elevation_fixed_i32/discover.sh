#!/usr/bin/env bash
# Documents how sources.tsv was resolved. Metadata only: one HTTP HEAD per grid
# tile, no tile bodies are downloaded. Not part of the download/build path.
#
# Usage: bash discover.sh <out_dir>
#   writes <out_dir>/head_probe.tsv (every grid tile) and
#          <out_dir>/sources.tsv    (selected tiles, same schema as the recipe)
#
# Selection rule (deterministic):
#   1. Zoom 12 Web-Mercator grid, x = 628 + 16*i (x <= 1292), y = 1400 + 16*j
#      (y <= 1752): a regular 16-tile lattice over the CONUS bounding box
#      (about 0.94 deg of longitude between columns).
#   2. HTTP 200 and the tile's x-amz-meta-x-imagery-sources header lists ONLY
#      `ned13/` source images (USGS NED/3DEP 1/3 arc-second). Tiles touching any
#      other source (ned/ned19_* 1/9 arc-second, ned_topobathy, srtm, gmted,
#      etopo1, mx_lidar/INEGI, NRCAN, ...) are dropped. This removes every tile
#      touching ocean, the Canadian/Mexican borders, or 1/9" lidar patches.
#   3. Content-Length >= 50000 bytes: drops tiles dominated by hydro-flattened
#      constant water surfaces (e.g. a Lake Michigan tile is a 1001-byte PNG).
#   4. Interior buffer: all four lattice neighbours (x+-16, y+-16, about 1 deg
#      away) must exist and be US NED land, i.e. list only `ned13/` or
#      `ned/ned19` sources and have Content-Length >= 50000. This keeps roughly
#      a one-lattice-step buffer from coasts, the Canadian and Mexican borders
#      and the Great Lakes (whose NED surfaces are flat, tiny PNGs).
#   5. Border-proximity exclusions (added at build time, after inspecting the
#      decoded tiles): NED 1/3" source cells along the Rio Grande extend into
#      Mexico, so rule 4 does not buffer the Mexican border everywhere. Two
#      tiles are excluded by an explicit list: 12/836/1672 (31.28-31.35 N,
#      106.52-106.43 W, ~45 km south of Ciudad Juarez, i.e. inside Mexico;
#      11% of its pixels are whole-metre flats, unlike US NED) and 12/916/1720
#      (27.61-27.68 N, 99.49-99.40 W, within ~10 km of the Rio Grande at
#      Laredo). Every other selected tile is >= ~50 km from the international
#      borders (checked against tile-centre coordinates).
#   6. ETag must be a plain 32-hex MD5 (single-part upload); the S3 versionId is
#      pinned in the download URL.
set -euo pipefail
OUT="${1:?usage: discover.sh <out_dir>}"
mkdir -p "$OUT"
BASE="https://s3.amazonaws.com/elevation-tiles-prod/terrarium/12"

: > "$OUT/grid.txt"
for ((x = 628; x <= 1292; x += 16)); do
  for ((y = 1400; y <= 1752; y += 16)); do
    echo "$x $y" >> "$OUT/grid.txt"
  done
done

probe_one() {
  local x="$1" y="$2" base="$3" hdr
  hdr="$(curl -sS -I --max-time 30 --retry 3 --retry-delay 2 "$base/$x/$y.png" | tr -d '\r')" || hdr=""
  local code len etag ver lm src
  code="$(printf '%s\n' "$hdr" | awk '/^HTTP\//{c=$2} END{print c}')"
  len="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
  etag="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="etag:"{v=$2} END{gsub(/"/,"",v); print v}')"
  ver="$(printf '%s\n' "$hdr" | awk 'tolower($1)=="x-amz-version-id:"{v=$2} END{print v}')"
  lm="$(printf '%s\n' "$hdr" | sed -n 's/^[Ll]ast-[Mm]odified: //p' | tail -1)"
  src="$(printf '%s\n' "$hdr" | sed -n 's/^x-amz-meta-x-imagery-sources: //Ip' | tail -1)"
  printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$x" "$y" "${code:-}" "${len:-}" "${etag:-}" "${ver:-}" "${lm:-}" "${src:-}"
}
export -f probe_one

xargs -P 12 -L 1 bash -c 'probe_one "$0" "$1" '"$BASE" < "$OUT/grid.txt" \
  | sort -t$'\t' -k1,1n -k2,2n > "$OUT/head_probe.tsv"

python3 -I - "$OUT" <<'PY'
import re, sys
from pathlib import Path
out = Path(sys.argv[1])
rows = [l.split("\t") for l in (out / "head_probe.tsv").read_text().splitlines()]
by_xy = {(int(r[0]), int(r[1])): r for r in rows}

def srcs_of(r):
    return [s.strip() for s in r[7].split(",") if s.strip()]

def us_land(r):
    s = srcs_of(r)
    return r[2] == "200" and bool(s) and int(r[3] or 0) >= 50000 and all(
        t.startswith(("ned13/", "ned/ned19")) for t in s)

BORDER_EXCLUDE = {(836, 1672), (916, 1720)}  # rule 5
sel = []
stats = {"grid": len(rows), "http_200": 0, "ned13_only": 0, "big_enough": 0, "interior": 0,
         "after_border_exclusion": 0}
for x, y, code, length, etag, ver, lm, src in rows:
    if code != "200":
        continue
    stats["http_200"] += 1
    srcs = [s.strip() for s in src.split(",") if s.strip()]
    if not srcs or not all(s.startswith("ned13/") for s in srcs):
        continue
    stats["ned13_only"] += 1
    if int(length) < 50000:
        continue
    stats["big_enough"] += 1
    xi, yi = int(x), int(y)
    nbrs = [by_xy.get((xi + dx, yi + dy)) for dx, dy in ((16, 0), (-16, 0), (0, 16), (0, -16))]
    if not all(n is not None and us_land(n) for n in nbrs):
        continue
    stats["interior"] += 1
    if (xi, yi) in BORDER_EXCLUDE:
        continue
    stats["after_border_exclusion"] += 1
    if not re.fullmatch(r"[0-9a-f]{32}", etag) or not ver:
        raise SystemExit(f"unexpected etag/version for {x}/{y}: {etag!r} {ver!r}")
    url = f"https://s3.amazonaws.com/elevation-tiles-prod/terrarium/12/{x}/{y}.png?versionId={ver}"
    sel.append((12, int(x), int(y), int(length), etag, ver, lm, ";".join(srcs), url))
with open(out / "sources.tsv", "w") as f:
    f.write("z\tx\ty\tsize_bytes\tmd5\tversion_id\tlast_modified\timagery_sources\turl\n")
    for r in sel:
        f.write("\t".join(map(str, r)) + "\n")
print(stats, "selected", len(sel), "bytes", sum(r[3] for r in sel))
PY
