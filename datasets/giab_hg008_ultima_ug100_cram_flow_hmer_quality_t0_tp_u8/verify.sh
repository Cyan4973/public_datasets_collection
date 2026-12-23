#!/usr/bin/env bash
# Independently re-derive every sample with the record-free block-level
# extractor (ultima_streams.extract_blocks: BF flags + QS block split by the tp
# array counts + t0 split on its BYTE_ARRAY_STOP byte; no read-feature walk),
# then check bytes, order, index fields, value domains, degeneracy, scope and
# manifest totals.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="giab_hg008_ultima_ug100_cram_flow_hmer_quality_t0_tp_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" MANIFEST="$RECIPE_DIR/manifest.toml" SCRIPTS="$RECIPE_DIR/scripts" python3 -I -B - <<'PY'
import collections, csv, hashlib, json, os, statistics, sys, tomllib
from pathlib import Path

sys.path.insert(0, os.environ["SCRIPTS"])
import cram30 as c
import ultima_streams as u

DATASET_ID = "giab_hg008_ultima_ug100_cram_flow_hmer_quality_t0_tp_u8"
SERIES = [("ug100_hmer_qual_qs_u8", "uint"), ("ug100_zero_hmer_qual_t0_u8", "uint"), ("ug100_hmer_offset_tp_i8", "int")]
NRK = "cram30_data_container_primary_records"
root = Path(os.environ["DATA_ROOT"])
scripts = Path(os.environ["SCRIPTS"])
ddir = root / "downloads" / DATASET_ID
manifest = tomllib.loads(Path(os.environ["MANIFEST"]).read_text(encoding="utf-8"))
pins = list(csv.DictReader(open(scripts / "containers.tsv", encoding="utf-8"), delimiter="\t"))
crams = list(csv.DictReader(open(scripts / "crams.tsv", encoding="utf-8"), delimiter="\t"))
assert len(pins) == 60 and len(crams) == 2
assert all("GRCh38-GIABv3" in cr["file_name"] for cr in crams), "only GRCh38-GIABv3 CRAMs may be used"
readme = (ddir / "README_Ultima.md").read_text(encoding="utf-8")
assert "You may improve, modify, and create derivative works of the data" in readme
md5_text = (ddir / "checksum.md5").read_text(encoding="ascii")
for cr in crams:
    assert f"{cr['md5']}  {cr['file_name']}" in md5_text
inv = {r["sample_id"]: r for r in csv.DictReader(open(ddir / "container_inventory.tsv", encoding="utf-8"), delimiter="\t")}

rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
by_path = {r["sample_path"]: r for r in rows}
assert len(by_path) == len(rows) == 3 * len(pins), f"index has {len(rows)} rows"
for sid, _ in SERIES:
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / sid).iterdir())
    assert on_disk == sorted(f"{p['sample_id']}.bin" for p in pins), f"{sid}: sample files differ from the pins"

totals = collections.Counter()
hist = {sid: collections.Counter() for sid, _ in SERIES}
counts = []
for p in pins:
    sample = p["sample_id"]
    buf = (ddir / "containers" / f"{sample}.cram_container").read_bytes()
    assert len(buf) == int(p["byte_length"])
    sha = hashlib.sha256(buf).hexdigest()
    assert sha == inv[sample]["sha256"], f"{sample}: sha256 != inventory"
    if p["sha256"] not in ("", "-"):
        assert sha == p["sha256"], f"{sample}: sha256 != pin"
    ch, qs, t0, tp, st = u.extract_blocks(buf)
    assert (ch["ref_id"], ch["start"], ch["span"], ch["n_records"]) == (int(p["ref_id"]), int(p["ref_start"]), int(p["span"]), int(p["n_records"]))
    n = len(qs)
    assert n == len(t0) == len(tp) >= 1000, f"{sample}: value counts {len(qs)}/{len(t0)}/{len(tp)}"
    assert max(qs) <= u.QS_MAX and max(t0) <= u.T0_MAX
    tps = {b - 256 if b > 127 else b for b in set(tp)}
    assert min(tps) < 0 < max(tps), f"{sample}: tp lacks both signs"
    for (sid, kind), blob in zip(SERIES, (qs, t0, tp)):
        rel = f"samples/{DATASET_ID}/{sid}/{sample}.bin"
        assert (root / rel).read_bytes() == blob, f"{rel}: bytes differ from the block-level re-derivation"
        row = by_path[rel]
        h = collections.Counter(blob)
        vals = [k - 256 if k > 127 else k for k in h] if kind == "int" else list(h)
        for k, want in (("dataset_id", DATASET_ID), ("series_id", sid), ("role", "primary"), ("numeric_kind", kind),
                        ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                        ("sample_size_bytes", n), ("value_count", n), ("natural_record_kind", NRK),
                        ("chrom", p["chrom"]), ("cram", p["cram"]), ("primary_reads_kept", st["kept_reads"]),
                        ("value_min", min(vals)), ("value_max", max(vals)), ("distinct_values", len(h))):
            assert row.get(k) == want, f"{rel}: index {k}={row.get(k)!r} != {want!r}"
        assert len(h) >= 3, f"{rel}: degenerate ({len(h)} distinct values)"
        assert max(h.values()) / n < 0.995, f"{rel}: near-constant"
        hist[sid].update(h)
        totals[sid] += n
    counts.append(n)
    print(f"rederived {sample}: values={n} kept_reads={st['kept_reads']} supplementary_skipped={st['supplementary']}")

assert len({p["cram"] for p in pins}) == 2 and sum(p["cram"] == "N" for p in pins) == 30
assert statistics.median(counts) >= 1000
grand = sum(totals.values())
assert grand <= 1_000_000_000
mseries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
assert sorted(mseries) == sorted(sid for sid, _ in SERIES), sorted(mseries)
for sid, kind in SERIES:
    s = mseries[sid]
    assert s["numeric_kind"] == kind and s["bit_width"] == 8
    assert s["sample_count"] == len(pins), f"{sid}: manifest sample_count {s['sample_count']} != {len(pins)}"
    assert s["total_size_bytes"] == totals[sid], f"{sid}: manifest total_size_bytes {s['total_size_bytes']} != {totals[sid]}"
summary = {}
for sid, kind in SERIES:
    tot = totals[sid]
    key = (lambda k: k - 256 if k > 127 else k) if kind == "int" else (lambda k: k)
    summary[sid] = {"values": tot, "top_fraction": round(max(hist[sid].values()) / tot, 4),
                    "distinct": len(hist[sid]),
                    "values_seen": sorted(key(k) for k in hist[sid])}
print(json.dumps({"samples": len(rows), "primary_bytes": grand, "median_values": statistics.median(counts),
                  "series": summary}, indent=1))
print("verify=ok")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
