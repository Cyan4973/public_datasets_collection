#!/usr/bin/env bash
# Independent verification: re-decodes every pinned gzip file with its own
# FITS card reader (it does not import the recipe's scripts/), recomputes
# the TIME offset from the TFORMs, re-extracts TIME, and checks samples,
# index, stats and manifest under the same policy as build.sh: TIME finite,
# non-decreasing and inside [TSTART, TSTOP]; NAXIS2 >= 1000; one PROCVER;
# no duplicate obsids or duplicate sample content; no constant samples and
# no single value covering >= 80% of a sample.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_swift_xrt_pc_cleaned_event_frame_time_f64"
LOG_DIR="${DATA_ROOT}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 -I - "${SCRIPT_DIR}" "${DATA_ROOT}" <<'PY'
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import re
import statistics
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
DATASET_ID = "heasarc_swift_xrt_pc_cleaned_event_frame_time_f64"
PRIMARY = "swift_xrt_pc_w3_cleaned_event_time_met_f64"
PROCVER = "3.20.02"
MIN_EVENTS = 1000
evt_dir = data / "downloads" / DATASET_ID / "evt"
plan_path = data / "downloads" / DATASET_ID / "download_plan.tsv"
samples_root = data / "samples" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "file_stats.json"
WIDTH = {"L": 1, "B": 1, "A": 1, "I": 2, "J": 4, "K": 8, "E": 4, "D": 8, "C": 8, "M": 16, "P": 8, "Q": 16}


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def hdr(raw: bytes, pos: int):
    cards = {}
    while True:
        block = raw[pos:pos + 2880]
        if len(block) < 2880:
            fail("truncated FITS header")
        pos += 2880
        for k in range(36):
            c = block[80 * k:80 * k + 80].decode("ascii")
            if c.startswith("END") and not c[3:].strip():
                return cards, pos
            if c[8:10] == "= ":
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
months = sorted({s["month"] for s in sources})
for s in sources:
    if not re.fullmatch(r"\d{11}", s["obsid"]) or s["file_name"] != f"sw{s['obsid']}xpcw3po_cl.evt.gz":
        fail(f"{s['obsid']}: not a PC w3 cleaned event file name ({s['file_name']})")
    if s["url"] != f"https://heasarc.gsfc.nasa.gov/FTP/swift/data/obs/{s['month']}/{s['obsid']}/xrt/event/{s['file_name']}":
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
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"],
            row.get("float_format")) != ("float", 64, "little", 8, "ieee754"):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != len(sources):
    fail(f"index has {len(rows)} rows, expected {len(sources)}")

stats = json.loads(stats_path.read_text(encoding="utf-8"))
expected, digests, counts, zfs = set(), set(), [], []
total_bytes = 0
for k, src in enumerate(sources, 1):
    name = src["file_name"]
    gzb = (evt_dir / name).read_bytes()
    if len(gzb) != int(src["size_bytes"]) or hashlib.sha256(gzb).hexdigest() != plan[name]["sha256"]:
        fail(f"{name}: size/sha256 differs from pin/download plan")
    raw = gzip.decompress(gzb)
    prim, pos = hdr(raw, 0)
    if prim.get("SIMPLE") != "T":
        fail(f"{name}: not FITS")
    pos += datalen(prim)
    ev = None
    while pos < len(raw):
        c, dpos = hdr(raw, pos)
        if c.get("EXTNAME") == "EVENTS":
            ev = c
            break
        pos = dpos + datalen(c)
    if ev is None:
        fail(f"{name}: no EVENTS HDU")
    for key, want in (("XTENSION", "BINTABLE"), ("TELESCOP", "SWIFT"), ("INSTRUME", "XRT"),
                      ("DATAMODE", "PHOTON"), ("OBS_MODE", "POINTING"), ("OBS_ID", src["obsid"]),
                      ("PROCVER", PROCVER), ("WHALFWD", "300"), ("WHALFHT", "300"), ("DSVAL1", "0:12")):
        if ev.get(key) != want:
            fail(f"{name}: EVENTS {key}={ev.get(key)!r}, want {want!r}")
    if abs(float(ev["TIMEDEL"]) - 2.5073) > 1e-6:
        fail(f"{name}: TIMEDEL {ev['TIMEDEL']}")
    off, toff, tcol = 0, None, None
    for i in range(1, int(ev["TFIELDS"]) + 1):
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])", ev[f"TFORM{i}"].strip())
        if m is None:
            fail(f"{name}: unsupported TFORM{i}")
        rep = int(m.group(1) or 1)
        if ev.get(f"TTYPE{i}", "").strip() == "TIME":
            if toff is not None or ev[f"TFORM{i}"].strip() != "1D":
                fail(f"{name}: TIME not a unique 1D column")
            toff, tcol = off, i
        off += -(-rep // 8) if m.group(2) == "X" else rep * WIDTH[m.group(2)]
    naxis1, naxis2 = int(ev["NAXIS1"]), int(ev["NAXIS2"])
    if toff is None or off != naxis1:
        fail(f"{name}: TIME missing or TFORMs do not sum to NAXIS1")
    if any(f"{p}{tcol}" in ev for p in ("TZERO", "TSCAL", "TNULL")):
        fail(f"{name}: TIME has scaling/null keywords")
    if naxis2 < MIN_EVENTS or naxis2 != int(src["naxis2"]):
        fail(f"{name}: NAXIS2 {naxis2} below cut or differs from pin")
    t0, t1 = float(ev["TSTART"]), float(ev["TSTOP"])
    t = [struct.unpack_from(">d", raw, dpos + i * naxis1 + toff)[0] for i in range(naxis2)]
    if not all(math.isfinite(x) and t0 <= x <= t1 for x in t):
        fail(f"{name}: TIME non-finite or outside [TSTART, TSTOP]")
    if any(b < a for a, b in zip(t, t[1:])):
        fail(f"{name}: TIME decreases")
    cnt = Counter(t)
    if len(cnt) < 2 or cnt.most_common(1)[0][1] / naxis2 >= 0.80:
        fail(f"{name}: degenerate TIME (distinct={len(cnt)})")
    rel = f"samples/{DATASET_ID}/{PRIMARY}/{name.removesuffix('.evt.gz')}.bin"
    expected.add(rel)
    row = by_path.get(rel)
    if row is None:
        fail(f"missing index row {rel}")
    stored = (data / rel).read_bytes()
    if stored != struct.pack(f"<{naxis2}d", *t):
        fail(f"{rel}: stored bytes differ from independent decode")
    back = struct.unpack(f"<{naxis2}d", stored)
    if row["value_count"] != naxis2 or row["sample_size_bytes"] != len(stored) or row.get("shape") != [naxis2]:
        fail(f"{rel}: index counts/shape wrong")
    if row.get("min") != min(back) or row.get("max") != max(back):
        fail(f"{rel}: index min/max differ from stored float64 values")
    if row.get("obsid") != src["obsid"] or row.get("procver") != PROCVER:
        fail(f"{rel}: index obsid/procver wrong")
    zero = sum(1 for a, b in zip(t, t[1:]) if a == b) / (naxis2 - 1)
    st = stats.get(name)
    if (st is None or st["rows"] != naxis2 or st["distinct"] != len(cnt) or st["min"] != min(t)
            or st["max"] != max(t) or abs(st["zero_delta_fraction"] - zero) > 1e-6):
        fail(f"{name}: file_stats.json disagrees")
    d = hashlib.sha256(stored).hexdigest()
    if d in digests:
        fail(f"{rel}: duplicate primary sample")
    digests.add(d)
    counts.append(naxis2)
    zfs.append(zero)
    total_bytes += len(stored)
    if k % 250 == 0:
        print(f"verified {k}/{len(sources)}", flush=True)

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
ser = declared[PRIMARY]
if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
    fail(f"manifest sample_count/total_size_bytes ({ser['sample_count']}, {ser['total_size_bytes']}) "
         f"!= realized ({len(rows)}, {total_bytes})")
print(f"verify ok: samples={len(rows)} months={months[0]}..{months[-1]} values={total_values} "
      f"bytes={total_bytes} median_values={median} min_values={min(counts)} max_values={max(counts)} "
      f"median_zero_delta_fraction={statistics.median(zfs):.4f}")
PY
echo "[$(date -u -Is)] verify complete"
