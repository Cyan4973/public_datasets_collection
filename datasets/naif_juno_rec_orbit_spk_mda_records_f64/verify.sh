#!/usr/bin/env bash
# Independent verification: re-reads every pinned kernel with a separate
# struct-based DAF/SPK reader (it does not import the build modules), and
# checks samples, index, stats and manifest against that decode.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
DATA_DIR="${DATA_DIR:-${REPO_ROOT}/.data}"
DATASET_ID="naif_juno_rec_orbit_spk_mda_records_f64"
LOG_DIR="${DATA_DIR}/logs/${DATASET_ID}"
export PYTHONDONTWRITEBYTECODE=1

mkdir -p "${LOG_DIR}"
RUN_TS="$(date -u +%Y%m%dT%H%M%SZ)"
exec > >(tee "${LOG_DIR}/verify.${RUN_TS}.log" "${LOG_DIR}/verify.latest.log") 2>&1
echo "[$(date -u -Is)] verify start dataset=${DATASET_ID}"

python3 -I - "${SCRIPT_DIR}" "${DATA_DIR}" <<'PY'
from __future__ import annotations

import csv
import hashlib
import json
import math
import statistics
import struct
import sys
import tomllib
from pathlib import Path

recipe = Path(sys.argv[1])
data = Path(sys.argv[2]).resolve()
DATASET_ID = "naif_juno_rec_orbit_spk_mda_records_f64"
MDA, EPOCH = "juno_spk_type1_mda_record_f64", "juno_spk_type1_record_epoch_f64"
dl = data / "downloads" / DATASET_ID
index_path = data / "index" / DATASET_ID / "samples.jsonl"
stats_path = data / "filtered" / DATASET_ID / "segment_stats.json"
samples_root = data / "samples" / DATASET_ID


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def tsv(path: Path) -> list[dict]:
    with path.open(encoding="ascii", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
if manifest.get("dataset_id") != DATASET_ID:
    fail("manifest dataset_id mismatch")
declared = {s["id"]: s for s in manifest["series"]}
if set(declared) != {MDA, EPOCH} or declared[MDA]["role"] != "primary" or declared[EPOCH]["role"] != "auxiliary":
    fail("manifest series/roles changed")

sources = tsv(recipe / "sources.tsv")
pins = tsv(recipe / "segments.tsv")
if len(sources) != 85 or len(pins) != 280:
    fail(f"pin tables have {len(sources)} files / {len(pins)} segments, expected 85 / 280")
for p in pins:
    if (p["type"], p["target"], p["center"], p["frame"]) != ("1", "-61", "5", "1"):
        fail(f"pinned segment outside the keep rule: {p}")

recorded = {}
for line in (dl / "checksums.sha256").read_text(encoding="ascii").splitlines():
    digest, rel = line.split("  ", 1)
    recorded[rel] = digest

rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
by_path = {}
for r in rows:
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"):
        if key not in r:
            fail(f"index row missing {key}")
    if r["dataset_id"] != DATASET_ID or r["series_id"] not in declared:
        fail(f"bad index identity {r['sample_path']}")
    if (r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != ("float", 64, "little", 8):
        fail(f"bad numeric metadata {r['sample_path']}")
    if r["sample_path"] in by_path:
        fail(f"duplicate index path {r['sample_path']}")
    by_path[r["sample_path"]] = r

expected_paths, mda_digests = set(), set()
records_total = tl_eq = 0
zero_shares = []
for src in sources:
    name = src["file_name"]
    blob = (dl / "spk" / name).read_bytes()
    if len(blob) != int(src["size_bytes"]) or hashlib.md5(blob).hexdigest() != src["md5"]:
        fail(f"{name}: size/MD5 differ from PDS pins")
    if recorded.get(f"spk/{name}") != hashlib.sha256(blob).hexdigest():
        fail(f"{name}: sha256 differs from download record")
    if blob[0:8] != b"DAF/SPK " or blob[88:96] != b"BIG-IEEE":
        fail(f"{name}: not a BIG-IEEE DAF/SPK")
    nd, ni = struct.unpack(">2i", blob[8:16])
    fward, bward, free = struct.unpack(">3i", blob[76:88])
    if (nd, ni) != (2, 6):
        fail(f"{name}: ND/NI {nd}/{ni}")
    # Summary chain, forward with PREV back-links.
    rec, prev, seen, summ = fward, 0, set(), []
    while rec:
        if rec in seen or rec < 2 or rec * 1024 > len(blob):
            fail(f"{name}: bad summary record {rec}")
        seen.add(rec)
        base = (rec - 1) * 1024
        nxt, prv, nsum = struct.unpack(">3d", blob[base : base + 24])
        if int(prv) != prev or nsum > 25:
            fail(f"{name}: summary record {rec} PREV/NSUM inconsistent")
        for k in range(int(nsum)):
            o = base + 24 + 40 * k
            et0, et1 = struct.unpack(">2d", blob[o : o + 16])
            summ.append((len(summ), rec, et0, et1) + struct.unpack(">6i", blob[o + 16 : o + 40]))
        prev, rec = rec, int(nxt)
    if prev != bward or len(summ) != int(src["n_summaries"]):
        fail(f"{name}: summary chain ends at {prev} (BWARD {bward}) with {len(summ)} summaries")
    kept = [s for s in summ if s[4:8] == (-61, 5, 1, 1)]
    mine = [p for p in pins if p["file_name"] == name]
    if [(s[0], s[1], s[8], s[9], repr(s[2]), repr(s[3])) for s in kept] != \
       [(int(p["ordinal"]), int(p["summary_record"]), int(p["begin_word"]), int(p["end_word"]), p["et_begin"], p["et_end"]) for p in mine]:
        fail(f"{name}: kept segment descriptors differ from pins")
    for s in kept:
        ordinal, et1, b, e = s[0], s[3], s[8], s[9]
        nw = e - b + 1
        w = struct.unpack(f">{nw}d", blob[(b - 1) * 8 : e * 8])
        n = int(w[-1])
        if w[-1] != n or nw != 72 * n + n // 100 + 1 or n != int(next(p["n_records"] for p in mine if int(p["ordinal"]) == ordinal)):
            fail(f"{name}#{ordinal}: type-1 length/trailer inconsistent")
        if not all(math.isfinite(v) for v in w):
            fail(f"{name}#{ordinal}: non-finite words")
        ep = w[71 * n : 72 * n]
        if any(y <= x for x, y in zip(ep, ep[1:])) or ep[-1] < et1 or ep[0] > et1:
            fail(f"{name}#{ordinal}: epochs not increasing or not covering the segment")
        if list(w[72 * n : 72 * n + n // 100]) != [ep[100 * (j + 1) - 1] for j in range(n // 100)]:
            fail(f"{name}#{ordinal}: epoch directory mismatch")
        for i in range(n):
            r = w[71 * i : 71 * i + 71]
            kqm = r[67]
            if kqm != int(kqm) or not 2 <= kqm <= 16 or any(q != int(q) or not 1 <= q <= kqm - 1 for q in r[68:71]):
                fail(f"{name}#{ordinal}: record {i} order words invalid")
            if math.sqrt(r[16] ** 2 + r[18] ** 2 + r[20] ** 2) <= 66000.0:  # Jupiter polar radius 66,854 km minus barycenter margin
                fail(f"{name}#{ordinal}: record {i} position inside Jupiter")
            tl_eq += r[0] == ep[i]
        mda = struct.pack(f"<{71 * n}d", *w[: 71 * n])
        epochs = struct.pack(f"<{n}d", *ep)
        dg = hashlib.sha256(mda).hexdigest()
        if dg in mda_digests:
            continue  # build emits byte-identical MDA blocks once (none expected)
        mda_digests.add(dg)
        records_total += n
        stem = name[:-4]
        for series, payload, shape in ((MDA, mda, [n, 71]), (EPOCH, epochs, [n])):
            rel = f"samples/{DATASET_ID}/{series}/{stem}_s{ordinal:02d}.bin"
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                fail(f"missing index row {rel}")
            stored = (data / rel).read_bytes()
            if stored != payload:
                fail(f"{rel}: stored bytes differ from independent decode")
            vals = struct.unpack(f"<{len(stored) // 8}d", stored)
            if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(stored) or row.get("shape") != shape:
                fail(f"{rel}: index counts/shape wrong")
            if row.get("min") != min(vals) or row.get("max") != max(vals) or min(vals) == max(vals):
                fail(f"{rel}: min/max wrong or constant sample")
            if row.get("role") != declared[series]["role"]:
                fail(f"{rel}: role differs from manifest")
            if series == MDA:
                # Structural words (G padding beyond KQMAX1-1, DT entries above
                # order KQ+1) are format-mandated fill. They must hold only
                # 0.0/-1.0 (G) or 0.0 (DT); dominance is judged on the other words.
                informative = []
                for i in range(n):
                    rec = vals[71 * i : 71 * i + 71]
                    k1 = int(rec[67])
                    kq = [int(q) for q in rec[68:71]]
                    informative.append(rec[0])
                    informative.extend(rec[1:k1])
                    for gx in rec[k1:16]:
                        if gx not in (0.0, -1.0):
                            fail(f"{rel}: record {i} G padding word {gx} is not 0.0/-1.0")
                    informative.extend(rec[16:22])
                    for c in range(3):
                        col = rec[22 + 15 * c : 37 + 15 * c]
                        informative.extend(col[: kq[c] + 1])
                        if any(x != 0.0 for x in col[kq[c] + 1 :]):
                            fail(f"{rel}: record {i} DT column {c} non-zero above order KQ+1")
                    informative.extend(rec[67:71])
                most = statistics.mode(informative)
                share = informative.count(most) / len(informative)
                if share > 0.5:
                    fail(f"{rel}: value {most} fills {share:.2%} of the informative words")
                zero_share = vals.count(0.0) / len(vals)
                zero_shares.append(zero_share)
                if zero_share > 0.6:
                    fail(f"{rel}: 0.0 fills {zero_share:.2%} of the sample (structural cap 60%)")
                if n > 1 and len({vals[71 * i + 16] for i in range(n)}) < 2:
                    fail(f"{rel}: reference x position constant across records")

if set(by_path) != expected_paths:
    fail("index rows differ from the independently derived sample set")
on_disk = {p.relative_to(data).as_posix() for p in samples_root.rglob("*") if p.is_file()}
if on_disk != expected_paths:
    fail(f"stray or missing sample files: {sorted(on_disk ^ expected_paths)[:5]}")

prim = [r for r in rows if r["role"] == "primary"]
counts = [r["value_count"] for r in prim]
pbytes = sum(r["sample_size_bytes"] for r in prim)
if sum(counts) < 10_000 and pbytes < 102_400:
    fail("primary aggregate floor not met")
if statistics.median(counts) < 1_000:
    fail("median primary sample below 1,000 values")
if pbytes > 1_000_000_000:
    fail("primary output exceeds 1 GB")
for series, spec in declared.items():
    chosen = [r for r in rows if r["series_id"] == series]
    size = sum(r["sample_size_bytes"] for r in chosen)
    if spec.get("sample_count") != len(chosen) or spec.get("total_size_bytes") != size:
        fail(f"manifest {series}: {spec.get('sample_count')}/{spec.get('total_size_bytes')} != realized {len(chosen)}/{size}")
stats = json.loads(stats_path.read_text(encoding="utf-8"))
if stats.get("primary_value_count") != sum(counts) or stats.get("primary_sample_bytes") != pbytes or stats.get("records") != records_total:
    fail("build stats disagree with the verified output")
print(f"verified files={len(sources)} primary_samples={len(prim)} records={records_total} primary_values={sum(counts)} "
      f"primary_bytes={pbytes} median_values={statistics.median(counts)} tl_equals_epoch={tl_eq}"
      f" zero_share_median={statistics.median(zero_shares):.4f} zero_share_max={max(zero_shares):.4f}")
PY
echo "[$(date -u -Is)] verify complete"
