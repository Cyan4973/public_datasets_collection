#!/usr/bin/env bash
# Independently re-derive every gene sample from the downloaded ranges (zlib
# gzip-mode member walk + string-split row parser, not scripts/gpn.py's
# decoder) and check the emitted samples, the index and the manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hf_songlab_gpn_msa_hg38_snv_score_centi_i16"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
DL="$DATA_ROOT/downloads/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

# Gene list and byte ranges re-derive from the pinned refGene + tabix index.
python3 -I "$RECIPE_DIR/discover.py" --check "$DL/refGene.txt.gz" "$DL/scores.tsv.bgz.tbi" "$RECIPE_DIR/genes.tsv"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import array
import collections
import hashlib
import json
import multiprocessing
import os
import statistics
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = os.environ["DATASET_ID"]
SERIES_ID = "gpn_msa_snv_score_centi_i16"
recipe_dir = Path(os.environ["RECIPE_DIR"])
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
CHROMS = [str(i) for i in range(1, 23)] + ["X", "Y"]
BASES = {b"A", b"C", b"G", b"T"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def gunzip_complete_members(buf: bytes) -> bytes:
    """Concatenated payload of all complete gzip members; drops a truncated tail."""
    out = []
    rest = buf
    while rest:
        d = zlib.decompressobj(31)
        chunk = d.decompress(rest)
        if not d.eof:
            break  # trailing member cut by the range end
        out.append(chunk)
        rest = d.unused_data
    return b"".join(out)


def score_centi(tok: bytes) -> int:
    s = tok.decode("ascii")
    neg = s.startswith("-")
    body = s[1:] if neg else s
    ip, dot, fp = body.partition(".")
    if dot != "." or len(fp) != 2 or not ip.isdigit() or not fp.isdigit():
        fail(f"score {s!r} is not a plain 2-decimal number")
    v = int(ip + fp)
    return -v if neg else v


def rederive(g: dict) -> dict:
    stem = f"{g['chrom']}_{g['start']}_{g['end']}_{g['gene']}"
    rng = dl / "ranges" / f"{stem}.bgzf"
    buf = rng.read_bytes()
    if len(buf) != int(g["range_end"]) - int(g["range_start"]):
        fail(f"{rng.name}: wrong size")
    sha_rng = hashlib.sha256(buf).hexdigest()
    text = gunzip_complete_members(buf)[int(g["lo_voffset"]) & 0xFFFF:]
    del buf
    chrom = g["chrom"].encode()
    start, end = int(g["start"]), int(g["end"])
    vals = array.array("h")
    beyond = False
    cur_pos = None
    cur_alts: list[bytes] = []
    cur_ref = None
    positions = 0
    prev_pos = 0
    lines = text.split(b"\n")
    lines.pop()  # partial (or empty) last line
    for line in lines:
        f = line.split(b"\t")
        if len(f) != 5:
            fail(f"{stem}: malformed row {line[:80]!r}")
        pos = int(f[1])
        if f[0] != chrom or pos > end:
            beyond = True
            break
        if pos < start:
            continue
        ref, alt = f[2], f[3]
        if ref not in BASES or alt not in BASES or ref == alt:
            fail(f"{stem}: bad ref/alt at {pos}")
        if pos != cur_pos:
            if cur_pos is not None and len(cur_alts) != 3:
                fail(f"{stem}: position {cur_pos} has {len(cur_alts)} rows (expected 3)")
            if pos <= prev_pos:
                fail(f"{stem}: positions not increasing at {pos}")
            prev_pos = pos
            cur_pos, cur_ref, cur_alts = pos, ref, []
            positions += 1
        elif ref != cur_ref or alt in cur_alts or (cur_alts and alt < cur_alts[-1]):
            fail(f"{stem}: inconsistent alt rows at {pos}")
        cur_alts.append(alt)
        v = score_centi(f[4])
        if not -32768 <= v <= 32767:
            fail(f"{stem}: score {v} overflows int16")
        vals.append(v)
    if not beyond:
        fail(f"{stem}: range ends inside the gene (incomplete)")
    if cur_pos is not None and len(cur_alts) != 3:
        fail(f"{stem}: position {cur_pos} has {len(cur_alts)} rows (expected 3)")
    if sys.byteorder != "little":
        vals.byteswap()
    expect = vals.tobytes()
    if sys.byteorder != "little":
        vals.byteswap()
    out = sample_dir / f"{stem}.i16"
    got = out.read_bytes()
    if got != expect:
        fail(f"{out.name}: bytes differ from independent re-derivation")
    n = len(vals)
    if n % 3 or n != 3 * positions:
        fail(f"{stem}: {n} values is not 3 per scored position ({positions})")
    counts = collections.Counter(vals)
    distinct = len(counts)
    mode_frac = counts.most_common(1)[0][1] / n if n else 1.0
    return {"stem": stem, "path": out.relative_to(data_root).as_posix(), "n": n,
            "positions": positions, "bytes": len(got), "sha256": hashlib.sha256(got).hexdigest(),
            "range_name": rng.name, "range_sha256": sha_rng,
            "min": min(vals) if n else None, "max": max(vals) if n else None, "distinct": distinct,
            "gt127": sum(1 for v in vals if v > 127 or v < -128),
            "mode_frac": mode_frac}


lines = (recipe_dir / "genes.tsv").read_text(encoding="ascii").splitlines()
head = lines[0].split("\t")
genes = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
prev = None
for g in genes:
    key = (CHROMS.index(g["chrom"]), int(g["start"]), int(g["end"]))
    if not 30000 <= key[2] - key[1] + 1 <= 1500000:
        fail(f"{g['gene']}: span outside 30 kb..1.5 Mb")
    if prev and (key[0] < prev[0] or (key[0] == prev[0] and key[1] <= prev[2])):
        fail(f"genes.tsv loci overlap or are unsorted at {g['gene']}")
    prev = key

# download-time range checksums (and committed pins, when present)
recorded = dict(ln.split("\t") for ln in (dl / "ranges.sha256").read_text().splitlines() if ln.strip())
pins_path = recipe_dir / "range_sha256.tsv"
pins = {}
if pins_path.exists():
    pins = dict(ln.split("\t") for ln in pins_path.read_text().splitlines()[1:] if ln.strip())
    if len(pins) != len(genes):
        fail(f"range_sha256.tsv has {len(pins)} pins for {len(genes)} genes")

rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
by_path = {r["sample_path"]: r for r in rows}
if len(by_path) != len(rows) or len(rows) != len(genes):
    fail(f"index has {len(rows)} rows ({len(by_path)} unique) for {len(genes)} genes")
on_disk = {p.relative_to(data_root).as_posix() for p in sample_dir.iterdir()}
if on_disk != set(by_path):
    fail(f"sample files and index differ ({len(on_disk)} files, {len(rows)} rows)")


def safe(g: dict) -> dict:
    try:
        return rederive(g)
    except SystemExit as e:
        raise RuntimeError(str(e)) from None


with multiprocessing.get_context("fork").Pool(min(8, os.cpu_count() or 1)) as pool:
    results = pool.map(safe, genes, chunksize=1)

total_vals = total_gt127 = 0
for res in results:
    if recorded.get(res["range_name"]) != res["range_sha256"]:
        fail(f"{res['range_name']}: sha256 differs from download record")
    if pins and pins.get(res["range_name"]) != res["range_sha256"]:
        fail(f"{res['range_name']}: sha256 differs from range_sha256.tsv pin")
    row = by_path.get(res["path"])
    if row is None:
        fail(f"{res['path']}: missing from index")
    if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("int", 16, "little", 2):
        fail(f"{res['path']}: wrong numeric representation in index")
    if row["dataset_id"] != DATASET_ID or row["series_id"] != SERIES_ID or row["role"] != "primary":
        fail(f"{res['path']}: wrong ids/role in index")
    if row["value_count"] != res["n"] or row["sample_size_bytes"] != res["bytes"] or res["bytes"] != 2 * res["n"]:
        fail(f"{res['path']}: index size mismatch")
    if row["sha256"] != res["sha256"] or row["min"] != res["min"] or row["max"] != res["max"]:
        fail(f"{res['path']}: index sha256/min/max mismatch")
    if row["scored_positions"] != res["positions"]:
        fail(f"{res['path']}: index scored_positions mismatch")
    if res["n"] < 1000 or res["distinct"] < 100 or res["min"] == res["max"] or res["mode_frac"] >= 0.5:
        fail(f"{res['path']}: degenerate sample n={res['n']} distinct={res['distinct']} "
             f"min={res['min']} max={res['max']} mode_frac={res['mode_frac']:.3f}")
    total_vals += res["n"]
    total_gt127 += res["gt127"]

n = len(rows)
total = sum(r["sample_size_bytes"] for r in rows)
median = statistics.median(r["value_count"] for r in rows)
if total < 100 * 1024 or total_vals < 10000 or median < 1000 or total > 1_000_000_000:
    fail(f"floor/cap: samples={n} bytes={total} median={median}")
if total_gt127 / total_vals < 0.10:
    fail(f"only {total_gt127 / total_vals:.3f} of values outside int8 range (hollow 16-bit)")

manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
    fail("manifest must declare exactly one primary series")
if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total:
    fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {n}/{total}")

print(json.dumps({"verified_samples": n, "total_bytes": total, "total_values": total_vals,
                  "median_values": median, "min": min(r["min"] for r in results),
                  "max": max(r["max"] for r in results),
                  "outside_int8_fraction": round(total_gt127 / total_vals, 4)}))
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
