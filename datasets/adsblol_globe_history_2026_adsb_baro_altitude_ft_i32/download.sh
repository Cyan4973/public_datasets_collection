#!/usr/bin/env bash
# Fetch a pinned leading byte-range prefix (bytes 0-1249999999) of part .tar.aa
# of the adsb.lol globe_history_2026 release v2026.12.21-planes-readsb-prod-0.
# The prefix starts at the tar's first header ("./"), carries README.txt and
# both licence texts, acas/ (unused), then ./traces/ (byte 294912 onward); it
# ends inside a trace member, which build.sh discards.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
DATASET_ID="adsblol_globe_history_2026_adsb_baro_altitude_ft_i32"
TAG="v2026.12.21-planes-readsb-prod-0"
AA_URL="https://github.com/adsblol/globe_history_2026/releases/download/$TAG/$TAG.tar.aa"
AA_SIZE=2000000000
AA_ETAG='"0x8DF5FDC37F993D4"'
AA_SHA256_PUBLISHED="df61e2a8996af98480a912b2e5fa7b13335b725539250134bd58dde59335e8cf"  # whole part; not checkable on a prefix
RANGE_END=1249999999
RANGE_BYTES=1250000000
TRACES_HEADER=294912           # ./traces/ directory header offset
# SHA-256 of the prefix, pinned from the first full fetch (2026-12-22). ADSBLOL_PREFIX_SHA256= disables.
PREFIX_SHA256="${ADSBLOL_PREFIX_SHA256-65bd39bd59a3c599acf19f6e24756912da6e7132674ee4bedeefea056ee64120}"
UA="openzl-public-datasets-adsblol-altitude/1.0"

DL="$REPO_ROOT/$DATA_DIR/downloads/$DATASET_ID"
LOG_DIR="$REPO_ROOT/$DATA_DIR/logs/$DATASET_ID"
mkdir -p "$DL" "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/download.$RUN_TS.log" "$LOG_DIR/download.latest.log") 2>&1
echo "[$(date -Is)] download start dataset=$DATASET_ID tag=$TAG range=0-$RANGE_END"

fsize() { stat -c %s "$1" 2>/dev/null || echo 0; }

# 1. Identity of part .aa (size is fatal; ETag drift is reported, structure is checked below).
head_out="$(curl -sS -I -L --max-time 120 --retry 5 --retry-delay 5 --retry-all-errors -A "$UA" "$AA_URL" | tr -d '\r')"
aa_len="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="content-length:"{v=$2} END{print v}')"
aa_etag="$(printf '%s\n' "$head_out" | awk 'tolower($1)=="etag:"{v=$2} END{print v}')"
echo "aa_head content_length=$aa_len etag=$aa_etag"
if [ "$aa_len" != "$AA_SIZE" ]; then
  echo "FATAL: part .aa size $aa_len != pinned $AA_SIZE" >&2
  exit 1
fi
if [ "$aa_etag" != "$AA_ETAG" ]; then
  echo "WARNING: part .aa ETag $aa_etag differs from pinned $AA_ETAG (structure, licence text and gzip CRCs still validated)"
fi

# 2. Leading byte range, resumed by appending explicit sub-ranges. Each attempt
#    re-resolves the signed CDN redirect (-L); a reply that is not 206 with the
#    requested start offset is rolled back. Stall-based abort, no --max-time.
PREFIX_FILE="$DL/$TAG.tar.aa.range_0-$RANGE_END"
HDR="$DL/.range_headers.txt"
if [ "$(fsize "$PREFIX_FILE")" = "$RANGE_BYTES" ] && [ "${FORCE_DOWNLOAD:-0}" != "1" ]; then
  echo "cache_hit $PREFIX_FILE"
else
  rm -f "$PREFIX_FILE"
  [ "${FORCE_DOWNLOAD:-0}" = "1" ] && rm -f "$PREFIX_FILE.part"
  touch "$PREFIX_FILE.part"
  if [ "$(fsize "$PREFIX_FILE.part")" -gt "$RANGE_BYTES" ]; then
    echo "partial file larger than the range; restarting"; : > "$PREFIX_FILE.part"
  fi
  attempt=0
  while :; do
    have="$(fsize "$PREFIX_FILE.part")"
    if [ "$have" -ge "$RANGE_BYTES" ]; then break; fi
    attempt=$((attempt + 1))
    if [ "$attempt" -gt 80 ]; then
      echo "FATAL: range download did not complete after 80 attempts (have=$have)" >&2
      exit 1
    fi
    echo "range attempt=$attempt request=$have-$RANGE_END"
    rm -f "$HDR"
    rc=0
    curl -sS -f -L -r "$have-$RANGE_END" --connect-timeout 60 \
      --speed-limit 1024 --speed-time 120 -A "$UA" -D "$HDR" "$AA_URL" >> "$PREFIX_FILE.part" || rc=$?
    status="$(tr -d '\r' < "$HDR" 2>/dev/null | awk '/^HTTP\//{s=$2} END{print s}')"
    crange="$(tr -d '\r' < "$HDR" 2>/dev/null | awk 'tolower($1)=="content-range:"{v=$3} END{print v}')"
    echo "range attempt=$attempt curl_rc=$rc http=$status content_range=$crange size=$(fsize "$PREFIX_FILE.part")"
    if [ "$status" != "206" ] || [ "${crange%%-*}" != "$have" ]; then
      echo "rolling back to $have bytes (unexpected reply)"
      truncate -s "$have" "$PREFIX_FILE.part"
    fi
    if [ "$(fsize "$PREFIX_FILE.part")" -lt "$RANGE_BYTES" ]; then sleep 5; fi
  done
  rm -f "$HDR"
  if [ "$(fsize "$PREFIX_FILE.part")" != "$RANGE_BYTES" ]; then
    echo "FATAL: prefix size $(fsize "$PREFIX_FILE.part") != $RANGE_BYTES; removing" >&2
    rm -f "$PREFIX_FILE.part"
    exit 1
  fi
  mv "$PREFIX_FILE.part" "$PREFIX_FILE"
fi
got_sha="$(sha256sum "$PREFIX_FILE" | cut -d' ' -f1)"
if [ -n "$PREFIX_SHA256" ]; then
  if [ "$got_sha" != "$PREFIX_SHA256" ]; then
    echo "FATAL: prefix SHA-256 $got_sha != pinned $PREFIX_SHA256" >&2; exit 1
  fi
  echo "prefix_sha256=ok $got_sha"
else
  echo "prefix_sha256=$got_sha (not pinned yet)"
fi

# 3. Semantic checks: header checksums and names of the leading members, the
#    ./traces/ position, the in-tar README licence statements, and a header-only
#    walk of the whole prefix (every member after ./traces/ is a trace file).
python3 -I - "$PREFIX_FILE" "$TRACES_HEADER" "$DL" <<'PY'
import os
import re
import sys
from pathlib import Path

path, traces_off, out_dir = sys.argv[1], int(sys.argv[2]), Path(sys.argv[3])
size_total = os.path.getsize(path)
trace_re = re.compile(r"^\./traces/[0-9a-f]{2}/(trace_full|trace_recent)_~?[0-9a-f]{6}\.json$")

def octal(f):
    t = f.replace(b"\0", b" ").strip()
    return int(t, 8) if t else 0

with open(path, "rb") as fh:
    off = 0
    names = []
    full = recent = dirs = 0
    while True:
        fh.seek(off)
        h = fh.read(512)
        if len(h) < 512:
            break
        if octal(h[148:156]) != sum(h[:148]) + 256 + sum(h[156:]):
            raise SystemExit(f"bad tar header checksum at offset {off}")
        name = h[:100].rstrip(b"\0").decode()
        size = octal(h[124:136])
        typ = h[156:157]
        if off + 512 + size > size_total:
            print(f"truncated_tail_member_offset={off}")
            break
        if off < traces_off:
            names.append(name)
            if name in ("./README.txt", "./LICENSE-ODbL.txt", "./LICENSE-cc0.txt"):
                fh.seek(off + 512)
                (out_dir / ("intar_" + name[2:])).write_bytes(fh.read(size))
        elif off == traces_off:
            if name != "./traces/" or typ != b"5":
                raise SystemExit(f"header at {off} is {name!r}, expected ./traces/ directory")
        else:
            if typ == b"5" and re.fullmatch(r"\./traces/[0-9a-f]{2}/", name):
                dirs += 1
            elif trace_re.match(name):
                if "trace_full_" in name:
                    full += 1
                else:
                    recent += 1
            else:
                raise SystemExit(f"unexpected member {name!r} at {off} inside ./traces/")
        off += 512 + (size + 511) // 512 * 512
        if off > traces_off and off - 512 - (size + 511) // 512 * 512 < traces_off:
            raise SystemExit("member walk skipped over the ./traces/ header")
expected = ["./", "./README.txt", "./LICENSE-cc0.txt", "./LICENSE-ODbL.txt", "./acas/"]
if names[:5] != expected:
    raise SystemExit(f"leading members {names[:5]} != {expected}")
readme = " ".join((out_dir / "intar_README.txt").read_text(encoding="utf-8").split())
for needle in ("This database is made available under the Open Database License",
               "day of 2026-12-21", "v2026.12.21-planes-readsb-prod-0",
               "Original Path: /var/globe_history/2026/12/21",
               "associating your work with the CC0 license"):
    if needle not in readme:
        raise SystemExit(f"in-tar README lacks {needle!r}")
odbl = (out_dir / "intar_LICENSE-ODbL.txt").read_text(encoding="utf-8")
if "ODC Open Database License (ODbL)" not in odbl:
    raise SystemExit("LICENSE-ODbL.txt is not the ODbL text")
if full < 10000:
    raise SystemExit(f"only {full} complete trace_full members in the prefix")
print(f"prefix_validation=ok leading={','.join(names)} trace_dirs={dirs} trace_full={full} trace_recent={recent}")
PY

echo "[$(date -Is)] download done dataset=$DATASET_ID prefix_bytes=$RANGE_BYTES"
