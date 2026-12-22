#!/usr/bin/env bash
# Independently re-derive every haplotype-allele sample from the downloaded
# ranges (own gzip-member walk and own per-token GT parser, not
# scripts/hc_phased.py) and check the emitted samples, the index and the
# manifest totals. Same record policy as build.sh: multiallelic, '.'-allele,
# allele-index>=2 and monomorphic records are skipped; anything else that is
# not a phased 0/1 genotype is fatal.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="igsr_1kgp_hc_phased_panel_haplotype_alleles_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

export RECIPE_DIR DATA_ROOT DATASET_ID
python3 -I - <<'PY'
from __future__ import annotations

import hashlib
import json
import os
import re
import statistics
import tomllib
import zlib
from pathlib import Path

N = 3202
NH = 2 * N
SERIES_ID = "haplotype_allele_u8"
DATASET_ID = os.environ["DATASET_ID"]
CHROM_SHA = "34fdaf91a476d05faa1a073a887b70646dd6ca4b55022439c940000b09d7eaad"
recipe_dir = Path(os.environ["RECIPE_DIR"])
data_root = Path(os.environ["DATA_ROOT"])
dl = data_root / "downloads" / DATASET_ID
sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
GT = {b"0|0": b"\x00\x00", b"0|1": b"\x00\x01", b"1|0": b"\x01\x00", b"1|1": b"\x01\x01"}
SKIP_TOKEN = re.compile(rb"(?:[0-9]+|\.)\|(?:[0-9]+|\.)")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def members(data: bytes):
    """Yield decompressed gzip members; stop at the member cut by the range end."""
    rest = data
    while rest:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            out = d.decompress(rest)
        except zlib.error:
            return
        if not d.eof:
            return  # truncated final member
        yield out
        rest = d.unused_data


def info_int(info: bytes, key: bytes) -> int:
    for kv in info.split(b";"):
        if kv.startswith(key + b"="):
            return int(kv[len(key) + 1:])
    fail(f"INFO lacks {key!r}")


def expected_records(rng: Path, chrom: str):
    """Yield (line_no, pos, bytes | None) with the same record policy as build."""
    text = b"".join(members(rng.read_bytes()))
    lines = text.split(b"\n")[1:-1]  # drop leading fragment and trailing cut record
    for li, line in enumerate(lines):
        cols = line.split(b"\t")
        if len(cols) != 9 + N:
            fail(f"{rng.name} line {li}: {len(cols)} columns")
        if cols[0].decode() != chrom:
            fail(f"{rng.name} line {li}: chrom {cols[0]!r}")
        pos = int(cols[1])
        if cols[8] != b"GT":
            fail(f"{rng.name} pos {pos}: FORMAT {cols[8]!r}")
        if b"," in cols[4]:
            yield li, pos, None
            continue
        parts = []
        skip = False
        for tok in cols[9:]:
            v = GT.get(tok)
            if v is None:
                if SKIP_TOKEN.fullmatch(tok):
                    skip = True  # '.' allele or allele index >= 2: record skipped
                    break
                fail(f"{rng.name} pos {pos}: GT token {tok!r} is not a phased diploid genotype")
            parts.append(v)
        if skip:
            yield li, pos, None
            continue
        hap = b"".join(parts)
        ones = hap.count(b"\x01")
        if info_int(cols[7], b"AC") != ones or info_int(cols[7], b"AN") != NH:
            fail(f"{rng.name} pos {pos}: INFO AC/AN disagree with genotypes (ALT count {ones})")
        if ones in (0, NH):
            yield li, pos, None  # monomorphic: skipped
            continue
        yield li, pos, hap


# ------------------------------------------------------------------ headers
chrom_rows = (recipe_dir / "chromosomes.tsv").read_text(encoding="ascii").splitlines()[1:]
if len(chrom_rows) != 22:
    fail("chromosomes.tsv must list 22 autosomes")
for row in chrom_rows:
    chrom, _L, hb, hsha = row.split("\t")
    raw = (dl / "header" / f"{chrom}.header_0_{int(hb) - 1}.bgzf").read_bytes()
    if hashlib.sha256(raw).hexdigest() != hsha:
        fail(f"{chrom}: header range sha256 mismatch")
    text = b"".join(members(raw))
    line = next((ln for ln in text.split(b"\n") if ln.startswith(b"#CHROM\t")), None)
    if line is None or hashlib.sha256(line).hexdigest() != CHROM_SHA or len(line.split(b"\t")) != 9 + N:
        fail(f"{chrom}: #CHROM sample order differs from the pinned 3,202-sample order")
    if b"\n##source=shapeit4.2.2\n" not in text:
        # File-identity check: this header line reflects the final SHAPEIT4 SV-scaffold
        # step; SNVs/indels were phased upstream with SHAPEIT2-duohmm.
        fail(f"{chrom}: ##source=shapeit4.2.2 header line missing (not the pinned phased-panel file)")

# ------------------------------------------------------------------ samples
rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
by_path = {r["sample_path"]: r for r in rows}
if len(by_path) != len(rows):
    fail("duplicate sample paths in index")
if sorted(p.name for p in sample_dir.parent.iterdir()) != [SERIES_ID]:
    fail(f"samples/{DATASET_ID}/ must contain only the {SERIES_ID} series directory")
on_disk = {p.relative_to(data_root).as_posix() for p in sample_dir.iterdir()}
if on_disk != set(by_path):
    fail(f"sample files and index differ ({len(on_disk)} files, {len(rows)} rows)")

tsv = (recipe_dir / "windows.tsv").read_text(encoding="ascii").splitlines()
head = tsv[0].split("\t")
windows = [dict(zip(head, row.split("\t"))) for row in tsv[1:] if row.strip()]
if len(windows) != 44 or len({(w["chrom"], w["k"]) for w in windows}) != 44:
    fail("windows.tsv must list 44 distinct (chrom, k) windows")
seen = set()
ones_total = 0
values_total = 0
payload_shas = set()
min_mac = NH
for w in windows:
    rng = dl / "ranges" / f"{w['chrom']}_k{w['k']}_{w['block_offset']}.bgzf"
    raw = rng.read_bytes()
    if len(raw) != int(w["range_bytes"]):
        fail(f"{rng.name}: wrong size")
    if raw[:4] != b"\x1f\x8b\x08\x04":
        fail(f"{rng.name}: does not start on a BGZF block")
    if w["sha256"] != hashlib.sha256(raw).hexdigest():
        fail(f"{rng.name}: sha256 does not match windows.tsv pin")
    n_win = 0
    for li, pos, hap in expected_records(rng, w["chrom"]):
        if li == 0 and pos != int(w["first_pos"]):
            fail(f"{rng.name}: first pos {pos} != {w['first_pos']}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{w['chrom']}_k{w['k']}_l{li:04d}_pos{pos}.u8"
        if hap is None:
            if rel in by_path:
                fail(f"{rel}: emitted but should have been skipped")
            continue
        row = by_path.get(rel)
        if row is None:
            fail(f"{rel}: expected sample missing")
        got = (data_root / rel).read_bytes()
        if got != hap:
            fail(f"{rel}: bytes differ from independent re-derivation")
        if (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != ("uint", 8, "little", 1):
            fail(f"{rel}: wrong numeric representation in index")
        if row["value_count"] != NH or row["sample_size_bytes"] != NH or row["role"] != "primary":
            fail(f"{rel}: wrong size/role in index")
        if row["series_id"] != SERIES_ID or row["dataset_id"] != DATASET_ID:
            fail(f"{rel}: wrong ids in index")
        sha = hashlib.sha256(got).hexdigest()
        if row["sha256"] != sha or row["pos"] != pos:
            fail(f"{rel}: index sha256/pos mismatch")
        ones = got.count(b"\x01")
        if got.count(b"\x00") + ones != NH:
            fail(f"{rel}: values outside {{0, 1}}")
        if ones in (0, NH) or row["min"] != 0 or row["max"] != 1:
            fail(f"{rel}: constant sample or wrong min/max in index")
        if row["alt_allele_count"] != ones:
            fail(f"{rel}: alt_allele_count mismatch")
        mac = min(ones, NH - ones)
        if mac < 2:
            fail(f"{rel}: minor allele count {mac} < 2 (upstream panel filter is MAC >= 2)")
        min_mac = min(min_mac, mac)
        ones_total += ones
        values_total += NH
        payload_shas.add(sha)
        seen.add(rel)
        n_win += 1
    if n_win < 100 or n_win != int(w["kept_records"]):
        fail(f"{rng.name}: {n_win} samples (pinned {w['kept_records']})")
if seen != set(by_path):
    fail("index rows not accounted for by re-derivation")

n = len(rows)
total = sum(r["sample_size_bytes"] for r in rows)
median = statistics.median(r["value_count"] for r in rows)
if n < 1000 or total < 100 * 1024 or median < 1000 or total > 1_000_000_000:
    fail(f"floor/cap: samples={n} bytes={total} median={median}")
share_one = ones_total / values_total
distinct_share = len(payload_shas) / n
# The panel is a sparse REF-majority matrix (~96% zeros expected); reject an
# all-REF-like or inverted/garbled aggregate and mass duplication (about 22%
# of site rows are exact duplicates of another row: perfect-LD rare variants
# carried by the same haplotypes, kept as genuine data).
if not (0.005 <= share_one <= 0.5) or distinct_share < 0.6:
    fail(f"degenerate distribution: share_one={share_one:.4f} distinct_payload_share={distinct_share:.3f}")

manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
prim = [s for s in manifest["series"] if s.get("role") == "primary"]
if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
    fail("manifest must declare exactly one primary series")
if prim[0]["sample_count"] != n or prim[0]["total_size_bytes"] != total:
    fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {n}/{total}")

print(json.dumps({"verified_samples": n, "total_bytes": total, "median_values": median,
                  "share_one": round(share_one, 5), "share_zero": round(1 - share_one, 5),
                  "distinct_payload_share": round(distinct_share, 4), "min_minor_allele_count": min_mac}))
PY
echo "[$(date -Is)] verify done dataset=$DATASET_ID"
