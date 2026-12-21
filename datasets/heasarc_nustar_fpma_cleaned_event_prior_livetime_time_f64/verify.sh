#!/usr/bin/env bash
# Independent verification: re-decodes every pinned gzip file with its own
# FITS card reader (it does not import the recipe's scripts/), recomputes the
# TIME and PRIOR offsets from the TTYPE/TFORM lists, re-extracts both
# columns, and checks samples, index, stats and manifest under the same
# policy as build.sh: TIME finite, non-decreasing and inside [TSTART, TSTOP];
# PRIOR finite and >= 0 (no TNULL exists; nothing filtered or imputed);
# NAXIS2 >= 1000; one SOFTVER/CALDBVER/CLOCKAPP; FPMA science mode only;
# no duplicate obsids or duplicate sample content; no constant samples and no
# single value covering >= 80% of a sample.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="heasarc_nustar_fpma_cleaned_event_prior_livetime_time_f64"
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
DATASET_ID = "heasarc_nustar_fpma_cleaned_event_prior_livetime_time_f64"
SERIES = {"PRIOR": "nustar_fpma_cleaned_event_prior_livetime_f64",
          "TIME": "nustar_fpma_cleaned_event_time_met_f64"}
SOFTVER = "Hea_12Mar2025_V6.35_nustardas_11Mar25_v2.1.5"
CALDBVER = "20250317"
MIN_EVENTS = 1000
MAX_GZ = 50_000_000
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
if set(declared) != set(SERIES.values()) or any(declared[s]["role"] != "primary" for s in SERIES.values()):
    fail(f"manifest series {sorted(declared)} unexpected")

with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as fh:
    sources = list(csv.DictReader(fh, delimiter="\t"))
with plan_path.open(encoding="utf-8", newline="") as fh:
    plan = {r["file_name"]: r for r in csv.DictReader(fh, delimiter="\t")}
obsids = [s["obsid"] for s in sources]
if not sources or len(set(obsids)) != len(obsids):
    fail("sources.tsv empty or duplicate obsids")
for s in sources:
    o = s["obsid"]
    if not re.fullmatch(r"\d{11}", o) or s["file_name"] != f"nu{o}A01_cl.evt.gz":
        fail(f"{o}: not an FPMA mode-01 cleaned event file name ({s['file_name']})")
    if s["url"] != f"https://heasarc.gsfc.nasa.gov/FTP/nustar/data/obs/{o[1:3]}/{o[0]}/{o}/event_cl/{s['file_name']}":
        fail(f"{o}: unexpected URL")
    if int(s["size_bytes"]) > MAX_GZ:
        fail(f"{o}: pinned gzip size above the {MAX_GZ}-byte bound")

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
by_path = {}
for row in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in row:
            fail(f"index row missing {key}")
    if row["dataset_id"] != DATASET_ID or row["series_id"] not in SERIES.values() or row.get("role") != "primary":
        fail(f"bad index identity {row['sample_path']}")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"],
            row.get("float_format")) != ("float", 64, "little", 8, "ieee754"):
        fail(f"bad numeric metadata {row['sample_path']}")
    if row["sample_path"] in by_path:
        fail(f"duplicate index path {row['sample_path']}")
    by_path[row["sample_path"]] = row
if len(rows) != 2 * len(sources):
    fail(f"index has {len(rows)} rows, expected {2 * len(sources)}")

stats = json.loads(stats_path.read_text(encoding="utf-8"))
expected = set()
digests = {c: set() for c in SERIES}
counts = {c: [] for c in SERIES}
nbytes = {c: 0 for c in SERIES}
rates, prior_meds = [], []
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
    for key, want in (("XTENSION", "BINTABLE"), ("TELESCOP", "NuSTAR"), ("INSTRUME", "FPMA"),
                      ("OBS_ID", src["obsid"]), ("SOFTVER", SOFTVER), ("CALDBVER", CALDBVER),
                      ("OBSMODE", "SCIENCE"), ("DEPTHCUT", "NOMINAL"), ("DSVAL1", "0:26"),
                      ("CLOCKAPP", "F"), ("TIMESYS", "TT"), ("TSORTKEY", "TIME"), ("HDUCLAS1", "EVENTS")):
        if ev.get(key) != want:
            fail(f"{name}: EVENTS {key}={ev.get(key)!r}, want {want!r}")
    for key, want in (("INSTRUME", "FPMA"), ("SOFTVER", SOFTVER), ("CALDBVER", CALDBVER), ("CLOCKAPP", "F")):
        if prim.get(key) != want:
            fail(f"{name}: primary {key}={prim.get(key)!r}, want {want!r}")
    off, colpos = 0, {}
    for i in range(1, int(ev["TFIELDS"]) + 1):
        tform = ev[f"TFORM{i}"].strip()
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])", tform)
        if m is None:
            fail(f"{name}: unsupported TFORM{i}")
        rep = int(m.group(1) or 1)
        tt = ev.get(f"TTYPE{i}", "").strip()
        if tt in SERIES:
            if tt in colpos or tform != "1D" or ev.get(f"TUNIT{i}", "").strip() != "s":
                fail(f"{name}: {tt} not a unique 1D column in s")
            if any(f"{p}{i}" in ev for p in ("TZERO", "TSCAL", "TNULL")):
                fail(f"{name}: {tt} has scaling/null keywords")
            colpos[tt] = off
        off += -(-rep // 8) if m.group(2) == "X" else rep * WIDTH[m.group(2)]
    naxis1, naxis2 = int(ev["NAXIS1"]), int(ev["NAXIS2"])
    if set(colpos) != set(SERIES) or off != naxis1:
        fail(f"{name}: TIME/PRIOR missing or TFORMs do not sum to NAXIS1")
    if naxis2 < MIN_EVENTS or naxis2 != int(src["naxis2"]):
        fail(f"{name}: NAXIS2 {naxis2} below cut or differs from pin")
    t0, t1 = float(ev["TSTART"]), float(ev["TSTOP"])
    vals = {c: [struct.unpack_from(">d", raw, dpos + i * naxis1 + colpos[c])[0] for i in range(naxis2)]
            for c in SERIES}
    t, p = vals["TIME"], vals["PRIOR"]
    if not all(math.isfinite(x) and t0 <= x <= t1 for x in t):
        fail(f"{name}: TIME non-finite or outside [TSTART, TSTOP]")
    if any(b < a for a, b in zip(t, t[1:])):
        fail(f"{name}: TIME decreases")
    if not all(math.isfinite(x) and x >= 0.0 for x in p):
        fail(f"{name}: PRIOR non-finite or negative")
    stem = name.removesuffix(".evt.gz")
    for col, sid in SERIES.items():
        v = vals[col]
        cnt = Counter(v)
        if len(cnt) < 2 or cnt.most_common(1)[0][1] / naxis2 >= 0.80:
            fail(f"{name}: degenerate {col} (distinct={len(cnt)})")
        rel = f"samples/{DATASET_ID}/{sid}/{stem}.bin"
        expected.add(rel)
        row = by_path.get(rel)
        if row is None:
            fail(f"missing index row {rel}")
        stored = (data / rel).read_bytes()
        if stored != struct.pack(f"<{naxis2}d", *v):
            fail(f"{rel}: stored bytes differ from independent decode")
        back = struct.unpack(f"<{naxis2}d", stored)
        if row["value_count"] != naxis2 or row["sample_size_bytes"] != len(stored) or row.get("shape") != [naxis2]:
            fail(f"{rel}: index counts/shape wrong")
        if row.get("min") != min(back) or row.get("max") != max(back):
            fail(f"{rel}: index min/max differ from stored float64 values")
        if (row.get("obsid") != src["obsid"] or row.get("softver") != SOFTVER
                or row.get("source_column") != col):
            fail(f"{rel}: index obsid/softver/source_column wrong")
        d = hashlib.sha256(stored).hexdigest()
        if d in digests[col]:
            fail(f"{rel}: duplicate sample content")
        digests[col].add(d)
        counts[col].append(naxis2)
        nbytes[col] += len(stored)
    st = stats.get(name)
    if (st is None or st["rows"] != naxis2 or st["prior_min"] != min(p) or st["prior_max"] != max(p)
            or st["prior_median"] != statistics.median(p) or st["prior_zero_count"] != sum(1 for x in p if x == 0.0)
            or st["time_min"] != min(t) or st["time_max"] != max(t)
            or st["prior_distinct"] != len(set(p)) or st["time_distinct"] != len(set(t))):
        fail(f"{name}: file_stats.json disagrees")
    exposure = float(ev["EXPOSURE"])
    if exposure > 0:
        rates.append(naxis2 / exposure)
    prior_meds.append(statistics.median(p))
    if k % 20 == 0:
        print(f"verified {k}/{len(sources)}", flush=True)

if set(by_path) != expected:
    fail("index lists samples not derived from sources.tsv")
on_disk = {q.relative_to(data).as_posix() for q in samples_root.rglob("*") if q.is_file()}
if on_disk != expected:
    fail(f"unexpected files under samples/: {sorted(on_disk ^ expected)[:5]}")
grand = 0
for col, sid in SERIES.items():
    total_values = sum(counts[col])
    median = statistics.median(counts[col])
    if total_values < 10_000 and nbytes[col] < 100_000:
        fail(f"{sid}: below aggregate floor")
    if median < 1000:
        fail(f"{sid}: median sample {median} values below floor")
    ser = declared[sid]
    if ser["sample_count"] != len(counts[col]) or ser["total_size_bytes"] != nbytes[col]:
        fail(f"{sid}: manifest sample_count/total_size_bytes ({ser['sample_count']}, {ser['total_size_bytes']}) "
             f"!= realized ({len(counts[col])}, {nbytes[col]})")
    grand += nbytes[col]
    print(f"verify ok {sid}: samples={len(counts[col])} values={total_values} bytes={nbytes[col]} "
          f"median_values={median} min_values={min(counts[col])} max_values={max(counts[col])}")
if grand > 1_000_000_000:
    fail("primary output exceeds 1 GB")
rates.sort()
prior_meds.sort()
print(f"verify ok: files={len(sources)} primary_bytes={grand} rate_cps min={rates[0]:.4g} "
      f"median={statistics.median(rates):.4g} max={rates[-1]:.4g}; per-file PRIOR median "
      f"min={prior_meds[0]:.4g} median={statistics.median(prior_meds):.4g} max={prior_meds[-1]:.4g}")
PY
echo "[$(date -u -Is)] verify complete"
