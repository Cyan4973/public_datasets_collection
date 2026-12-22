#!/usr/bin/env bash
# Independent verification: re-decodes every pinned gzip FS46 file with its
# own FITS card reader (it does not import the recipe's scripts/), recomputes
# the XeCntPcu2 offset from the TTYPE/TFORM list, re-reads every bin as a
# big-endian int16 + TZERO 32768, applies the same row policy as build.sh
# (drop 128 s rows whose 1024 PCU2 bins are all 0 or 1; skip files with no
# live row; skip content duplicates) and checks samples byte-for-byte, the
# index, the stats file and the manifest totals.  Rejects constant samples,
# regime/layout mismatches, sha256 mismatches and floor violations.  A
# single value covering >= 80% of a sample is reported, not rejected.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_rxte_pca_grs1915_standard1b_pcu2_counts_u16"
LOG_DIR="${DATA_ROOT}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 -I -B - "${SCRIPT_DIR}" "${DATA_ROOT}" <<'PY'
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import re
import statistics
import struct
import sys
import tomllib
from pathlib import Path

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
DATASET_ID = "heasarc_rxte_pca_grs1915_standard1b_pcu2_counts_u16"
SERIES = "rxte_pca_grs1915_std1b_xecntpcu2_u16"
TDDES = "D[2] & E[X1L^X1R^X2L^X2R^X3L^X3R] & C[0~255] & T[0.0;0.125;1024]"
SIZES = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8, "C": 8, "M": 16}
dl_dir = data / "downloads" / DATASET_ID / "fs46"
plan_path = data / "downloads" / DATASET_ID / "download_plan.tsv"
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "file_stats.json"


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def headers(raw: bytes):
    """Yield (cards, data_offset, data_len) per HDU; own minimal reader."""
    pos = 0
    while pos < len(raw):
        cards = {}
        prev = None
        done = False
        while not done:
            block = raw[pos:pos + 2880]
            if len(block) < 2880:
                fail("truncated FITS header")
            pos += 2880
            for i in range(36):
                c = block[80 * i:80 * i + 80].decode("ascii", "replace")
                k = c[:8].rstrip()
                if k == "END":
                    done = True
                    break
                if k == "CONTINUE" and prev:
                    m = re.match(r"\s*'(.*?)'", c[8:])
                    cards[prev] = cards[prev].rstrip("&") + (m.group(1).rstrip() if m else "")
                    continue
                if c[8:10] != "= ":
                    prev = None
                    continue
                v = c[10:].strip()
                if v.startswith("'"):
                    m = re.match(r"'((?:[^']|'')*)'", v)
                    v = m.group(1).replace("''", "'").rstrip() if m else v
                else:
                    v = v.split("/")[0].strip()
                cards[k] = v
                prev = k
        n = 0
        if int(cards.get("NAXIS", 0)):
            n = abs(int(cards["BITPIX"])) // 8
            for a in range(1, int(cards["NAXIS"]) + 1):
                n *= int(cards[f"NAXIS{a}"])
            n += int(cards.get("PCOUNT", 0))
        yield cards, pos, n
        pos += -(-n // 2880) * 2880


def pcu2_layout(c: dict) -> int:
    off = 0
    col = None
    for i in range(1, int(c["TFIELDS"]) + 1):
        f = c[f"TFORM{i}"]
        m = re.fullmatch(r"(\d*)([A-Z])", f)
        rep, code = int(m.group(1) or 1), m.group(2)
        if c[f"TTYPE{i}"] == "XeCntPcu2":
            if f != "1024I" or c.get(f"TZERO{i}") != "32768" or c.get(f"TDDES{i}") != TDDES:
                fail(f"XeCntPcu2 column form {f} TZERO {c.get(f'TZERO{i}')} TDDES {c.get(f'TDDES{i}')}")
            if i != 4 or f"TSCAL{i}" in c or f"TNULL{i}" in c:
                fail("XeCntPcu2 not column 4 or carries TSCAL/TNULL")
            col = off
        off += -(-rep // 8) if code == "X" else rep * SIZES[code]
    if col is None or off != int(c["NAXIS1"]) or int(c["NAXIS1"]) != 31754 or int(c["TFIELDS"]) != 41:
        fail("XTE_SA layout mismatch")
    if c.get("TTYPE1") != "Time" or c.get("TFORM1") != "D":
        fail("XTE_SA column 1 is not Time D")
    return col


manifest = tomllib.loads((recipe / "manifest.toml").read_text())
if manifest["dataset_id"] != DATASET_ID:
    fail("manifest dataset_id")
series = {s["id"]: s for s in manifest["series"]}
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if [s["id"] for s in prim] != [SERIES]:
    fail(f"expected exactly one primary series {SERIES}")
ms = series[SERIES]
for key, want in (("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little")):
    if ms[key] != want:
        fail(f"manifest {key}={ms[key]!r}")

with (recipe / "sources.tsv").open(newline="") as fh:
    pins = list(csv.DictReader(fh, delimiter="\t"))
with plan_path.open(newline="") as fh:
    plan = {r["local_name"]: r for r in csv.DictReader(fh, delimiter="\t")}
pins.sort(key=lambda p: (p["obsid"], p["file_name"]))
if len(plan) != len(pins):
    fail("download plan / sources mismatch")

expected = {}
skipped = []
digests = {}
for k, p in enumerate(pins, 1):
    name = f"{p['obsid']}_{p['file_name']}"
    gz = (dl_dir / name).read_bytes()
    if len(gz) != int(p["size_bytes"]) or hashlib.sha256(gz).hexdigest() != plan[name]["sha256"]:
        fail(f"{name}: size/sha256 mismatch")
    raw = gzip.decompress(gz)
    sa = [(c, o, n) for c, o, n in headers(raw) if c.get("EXTNAME") == "XTE_SA"]
    if len(sa) != 1:
        fail(f"{name}: expected one XTE_SA HDU")
    c, off, n = sa[0]
    if c.get("DATAMODE") != "Standard1b" or c.get("TELESCOP") != "XTE" or c.get("INSTRUME") != "PCA":
        fail(f"{name}: not PCA Standard1b")
    if c.get("OBS_ID") != p["obsid"] or not re.sub(r"[\s_]", "", c.get("OBJECT", "")).upper().startswith("GRS1915"):
        fail(f"{name}: OBS_ID/OBJECT mismatch")
    if float(c.get("TIMEDEL", 0)) != 128.0:
        fail(f"{name}: TIMEDEL")
    col = pcu2_layout(c)
    naxis1, naxis2 = int(c["NAXIS1"]), int(c["NAXIS2"])
    if n != naxis1 * naxis2 or naxis2 != int(p["naxis2"]):
        fail(f"{name}: table size")
    out = bytearray()
    for r in range(naxis2):
        vals = struct.unpack_from(">1024h", raw, off + r * naxis1 + col)
        if max(vals) <= -32768 + 1:
            continue
        out += struct.pack("<1024H", *[v + 32768 for v in vals])
    if not out:
        skipped.append((name, "pcu2_off"))
        continue
    d = hashlib.sha256(out).hexdigest()
    if d in digests:
        skipped.append((name, "duplicate_content"))
        continue
    digests[d] = name
    expected[f"samples/{DATASET_ID}/{SERIES}/{name.removesuffix('.gz')}.u16"] = (bytes(out), p)
    if k % 500 == 0:
        print(f"verified source {k}/{len(pins)}", flush=True)

rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
if len(rows) != len(expected):
    fail(f"index rows {len(rows)} != expected samples {len(expected)}")
on_disk = sorted(str(q.relative_to(data)) for q in samples_root.rglob("*") if q.is_file())
if on_disk != sorted(expected):
    fail("sample files on disk differ from the expected set")
need = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
        "element_size_bytes", "sample_size_bytes", "value_count"]
total_values = total_bytes = 0
sizes = []
dominant = 0
zeros = 0
for r in rows:
    for key in need:
        if key not in r:
            fail(f"index row missing {key}")
    if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
            r["element_size_bytes"]) != (DATASET_ID, SERIES, "uint", 16, "little", 2):
        fail(f"index row fields {r['sample_path']}")
    if r["sample_path"] not in expected:
        fail(f"unexpected sample {r['sample_path']}")
    want, p = expected[r["sample_path"]]
    have = (data / r["sample_path"]).read_bytes()
    if have != want:
        fail(f"{r['sample_path']}: bytes differ from independent decode")
    nval = len(have) // 2
    if r["sample_size_bytes"] != len(have) or r["value_count"] != nval or nval % 1024:
        fail(f"{r['sample_path']}: size fields")
    vals = struct.unpack(f"<{nval}H", have)
    lo, hi = min(vals), max(vals)
    if lo == hi:
        fail(f"{r['sample_path']}: constant sample")
    if (r["min"], r["max"]) != (lo, hi):
        fail(f"{r['sample_path']}: min/max mismatch")
    if r["obsid"] != p["obsid"] or r["source_file"] != p["file_name"]:
        fail(f"{r['sample_path']}: provenance mismatch")
    top = max(statistics.multimode(vals), key=lambda v: v)
    if vals.count(top) / nval >= 0.8:
        dominant += 1
    zeros += vals.count(0)
    total_values += nval
    total_bytes += len(have)
    sizes.append(nval)

median = statistics.median(sizes)
if total_values < 10000 and total_bytes < 100000:
    fail("below aggregate floor")
if median < 1000:
    fail(f"median sample size {median} below 1000")
if ms["sample_count"] != len(rows) or ms["total_size_bytes"] != total_bytes:
    fail(f"manifest totals sample_count={ms['sample_count']} total_size_bytes={ms['total_size_bytes']} "
         f"realized {len(rows)} / {total_bytes}")
stats = json.loads(stats_path.read_text())
if sorted((s["local_name"], s["reason"]) for s in stats["skipped"]) != sorted(skipped):
    fail("skipped-file list differs from build stats")
print(f"verify_ok samples={len(rows)} values={total_values} bytes={total_bytes} median={median} "
      f"skipped={len(skipped)} zero_fraction={zeros / total_values:.6f} dominant_ge_80pct={dominant}")
PY
echo "[$(date -u -Is)] verify complete"
