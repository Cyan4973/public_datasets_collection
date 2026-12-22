#!/usr/bin/env bash
# Independent verification: re-decodes every pinned gzip file with its own
# FITS card reader (it does not import the recipe's scripts/), recomputes
# the GRADE offset from the TTYPE/TFORM list, re-reads every GRADE as a
# big-endian int16 with struct, and checks samples, index, stats and
# manifest under the same policy as build.sh: GRADE in [0, 32] (fatal
# otherwise, never clipped), NAXIS2 >= 1000, one PROCVER (3.17.04), one
# CALDBVER, pinned grade subspace / xrtpcgrade parameters / EVENTS layout,
# no duplicate obsids or duplicate sample content, no constant samples.
# A single grade covering >= 80% of a sample is expected (grade 0 dominates
# PC-mode events) and is reported, not rejected.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_swift_xrt_pc_unfiltered_event_grade_u8"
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
DATASET_ID = "heasarc_swift_xrt_pc_unfiltered_event_grade_u8"
PRIMARY = "swift_xrt_pc_w3_unfiltered_event_grade_u8"
PROCVER = "3.17.04"
MIN_EVENTS = 1000
LAYOUT = ["TIME:1D", "CCDFrame:1J", "X:1I", "Y:1I", "RAWX:1I", "RAWY:1I", "DETX:1I", "DETY:1I",
          "PHAS:9I", "Amp:1B", "PHA:1J", "PI:1J", "GRADE:1I", "PixsAbove:1I", "STATUS:16X", "PHASO:9I"]
GRADE_PARAMS = {"gradefile": "CALDB", "thrfile": "CALDB", "split": "40", "ascagrade": "no"}
evt_dir = data / "downloads" / DATASET_ID / "evt"
plan_path = data / "downloads" / DATASET_ID / "download_plan.tsv"
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "file_stats.json"
WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8, "C": 8, "M": 16}


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def hdr(raw: bytes, pos: int):
    cards, hist = {}, []
    while True:
        block = raw[pos:pos + 2880]
        if len(block) < 2880:
            fail("truncated FITS header")
        pos += 2880
        for k in range(36):
            c = block[80 * k:80 * k + 80].decode("ascii")
            if c.startswith("END") and not c[3:].strip():
                return cards, hist, pos
            if c.startswith("HISTORY"):
                hist.append(c[8:].strip())
            elif c[8:10] == "= ":
                v = c[10:].strip()
                v = v[1:].split("'")[0].rstrip() if v.startswith("'") else v.split("/")[0].strip()
                cards.setdefault(c[:8].strip(), v)


def datalen(c: dict) -> int:
    if int(c.get("NAXIS", "0")) == 0:
        return 0
    n = 1
    for i in range(1, int(c["NAXIS"]) + 1):
        n *= int(c[f"NAXIS{i}"])
    n = abs(int(c["BITPIX"])) // 8 * int(c.get("GCOUNT", "1")) * (int(c.get("PCOUNT", "0")) + n)
    return (n + 2879) // 2880 * 2880


def grade_params(hist: list[str]) -> dict:
    out = None
    for h in hist:
        if h.startswith("START PARAMETER list for xrtpcgrade_"):
            out = {}
            cur = out
        elif h.startswith("END PARAMETER list"):
            cur = None
        elif out is not None and cur is not None:
            m = re.match(r"P\d+\s+(\w+)\s*=\s*(.*)$", h)
            if m:
                cur[m.group(1)] = m.group(2).strip()
    return out or {}


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
if set(declared) != {PRIMARY} or declared[PRIMARY]["role"] != "primary":
    fail(f"manifest series {sorted(declared)} unexpected")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as fh:
    sources = list(csv.DictReader(fh, delimiter="\t"))
with plan_path.open(encoding="utf-8", newline="") as fh:
    plan = {r["file_name"]: r for r in csv.DictReader(fh, delimiter="\t")}
obsids = [s["obsid"] for s in sources]
if not sources or len(set(obsids)) != len(obsids):
    fail("sources.tsv empty or duplicate obsids")
for s in sources:
    if s["month"] != "2016_06" or not re.fullmatch(r"\d{11}", s["obsid"]):
        fail(f"{s['obsid']}: outside pinned month 2016_06")
    if s["file_name"] != f"sw{s['obsid']}xpcw3po_uf.evt.gz":
        fail(f"{s['obsid']}: not a PC w3 pointed unfiltered event file ({s['file_name']})")
    if s["url"] != f"https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs/2016_06/{s['obsid']}/xrt/event/{s['file_name']}":
        fail(f"{s['obsid']}: unexpected URL")

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
by_path = {}
for row in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in row:
            fail(f"index row missing {key}")
    if row["dataset_id"] != DATASET_ID or row["series_id"] != PRIMARY or row.get("role") != "primary":
        fail(f"bad index identity {row['sample_path']}")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != len(sources):
    fail(f"index has {len(rows)} rows, expected {len(sources)}")

stats = json.loads(stats_path.read_text(encoding="utf-8"))
expected, digests, counts, shares = set(), set(), [], []
caldb = set()
total_bytes = 0
hist_all = [0] * 33
for k, src in enumerate(sources, 1):
    name = src["file_name"]
    gzb = (evt_dir / name).read_bytes()
    if len(gzb) != int(src["size_bytes"]) or hashlib.sha256(gzb).hexdigest() != plan[name]["sha256"]:
        fail(f"{name}: size/sha256 differs from pin/download plan")
    raw = gzip.decompress(gzb)
    prim, _, pos = hdr(raw, 0)
    if prim.get("SIMPLE") != "T" or prim.get("PROCVER") != PROCVER:
        fail(f"{name}: not FITS or primary PROCVER != {PROCVER}")
    pos += datalen(prim)
    ev = None
    while pos < len(raw):
        c, hist, dpos = hdr(raw, pos)
        if c.get("EXTNAME") == "EVENTS":
            ev = c
            break
        pos = dpos + datalen(c)
    if ev is None:
        fail(f"{name}: no EVENTS HDU")
    for key, want in (("XTENSION", "BINTABLE"), ("TELESCOP", "SWIFT"), ("INSTRUME", "XRT"),
                      ("DATAMODE", "PHOTON"), ("OBS_MODE", "POINTING"), ("OBS_ID", src["obsid"]),
                      ("PROCVER", PROCVER), ("WHALFWD", "300"), ("WHALFHT", "300"),
                      ("DSTYP1", "GRADE"), ("DSVAL1", "0:32"), ("XRTPHA", "T"), ("PCOUNT", "0")):
        if ev.get(key) != want:
            fail(f"{name}: EVENTS {key}={ev.get(key)!r}, want {want!r}")
    if abs(float(ev["TIMEDEL"]) - 2.5073) > 1e-6:
        fail(f"{name}: TIMEDEL {ev['TIMEDEL']}")
    gp = grade_params(hist)
    if any(gp.get(k2) != v for k2, v in GRADE_PARAMS.items()):
        fail(f"{name}: last xrtpcgrade parameters {gp}")
    caldb.add(ev.get("CALDBVER"))
    sig, off, goff, gcol = [], 0, None, None
    for i in range(1, int(ev["TFIELDS"]) + 1):
        tf = ev[f"TFORM{i}"].strip()
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCM])", tf)
        if m is None:
            fail(f"{name}: unsupported TFORM{i}={tf}")
        ttype = ev.get(f"TTYPE{i}", "").strip()
        sig.append(f"{ttype}:{tf}")
        if ttype == "GRADE":
            if goff is not None or tf != "1I":
                fail(f"{name}: GRADE not a unique 1I column")
            goff, gcol = off, i
        rep = int(m.group(1) or 1)
        off += (rep + 7) // 8 if m.group(2) == "X" else rep * WIDTH[m.group(2)]
    naxis1, naxis2 = int(ev["NAXIS1"]), int(ev["NAXIS2"])
    if sig != LAYOUT or goff is None or off != naxis1:
        fail(f"{name}: EVENTS layout {sig} / TFORM sum {off} vs NAXIS1 {naxis1}")
    if any(f"{p}{gcol}" in ev for p in ("TZERO", "TSCAL", "TNULL")):
        fail(f"{name}: GRADE has scaling/null keywords")
    if (ev.get(f"TLMIN{gcol}"), ev.get(f"TLMAX{gcol}")) != ("0", "32"):
        fail(f"{name}: GRADE TLMIN/TLMAX not 0/32")
    if naxis2 < MIN_EVENTS or naxis2 != int(src["naxis2"]) or goff != int(src["grade_offset"]):
        fail(f"{name}: NAXIS2 {naxis2} below cut or geometry differs from pin")
    if dpos + naxis1 * naxis2 > len(raw):
        fail(f"{name}: EVENTS table truncated")
    g = [struct.unpack_from(">h", raw, dpos + i * naxis1 + goff)[0] for i in range(naxis2)]
    lo, hi = min(g), max(g)
    if lo < 0 or hi > 32:
        fail(f"{name}: GRADE outside [0, 32] (min {lo}, max {hi})")
    h = [0] * 33
    for v in g:
        h[v] += 1
    if sum(1 for c in h if c) < 2:
        fail(f"{name}: constant GRADE sample")
    rel = f"samples/{DATASET_ID}/{PRIMARY}/{name.removesuffix('.evt.gz')}.bin"
    expected.add(rel)
    row = by_path.get(rel)
    if row is None:
        fail(f"missing index row {rel}")
    stored = (data / rel).read_bytes()
    if stored != bytes(g):
        fail(f"{rel}: stored bytes differ from independent decode")
    if row["value_count"] != naxis2 or row["sample_size_bytes"] != len(stored) or row.get("shape") != [naxis2]:
        fail(f"{rel}: index counts/shape wrong")
    if row.get("min") != lo or row.get("max") != hi:
        fail(f"{rel}: index min/max differ from stored values")
    if row.get("obsid") != src["obsid"] or row.get("procver") != PROCVER:
        fail(f"{rel}: index obsid/procver wrong")
    st = stats.get(name)
    if st is None or st["rows"] != naxis2 or st["hist"] != h:
        fail(f"{name}: file_stats.json disagrees")
    d = hashlib.sha256(stored).hexdigest()
    if d in digests:
        fail(f"{rel}: duplicate primary sample")
    digests.add(d)
    counts.append(naxis2)
    shares.append(max(h) / naxis2)
    for i2 in range(33):
        hist_all[i2] += h[i2]
    total_bytes += len(stored)
    if k % 100 == 0:
        print(f"verified {k}/{len(sources)}", flush=True)

if len(caldb) != 1:
    fail(f"mixed CALDBVER {sorted(caldb)}")
if set(by_path) != expected:
    fail("index lists samples not derived from sources.tsv")
on_disk = {p.relative_to(data).as_posix() for p in samples_root.rglob("*") if p.is_file()}
if on_disk != expected:
    fail(f"unexpected files under samples/: {sorted(on_disk ^ expected)[:5]}")
total_values = sum(counts)
median = statistics.median(counts)
if total_values < 10_000 and total_bytes < 100_000:
    fail("below aggregate floor")
if median < 1000:
    fail(f"median sample {median} values below floor")
if total_bytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
if sum(1 for c in hist_all if c) < 30:
    fail("grade alphabet unexpectedly narrow across the dataset")
ser = declared[PRIMARY]
if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
    fail(f"manifest sample_count/total_size_bytes ({ser['sample_count']}, {ser['total_size_bytes']}) "
         f"!= realized ({len(rows)}, {total_bytes})")
fill = sum(1 for s in shares if s >= 0.80)
print(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median} "
      f"min_values={min(counts)} max_values={max(counts)} caldbver={next(iter(caldb))} "
      f"median_mode_share={statistics.median(shares):.3f} samples_with_mode_share>=0.80={fill} (expected, reported)")
PY
echo "[$(date -u -Is)] verify complete"
