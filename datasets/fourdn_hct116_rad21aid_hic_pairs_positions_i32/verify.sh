#!/usr/bin/env bash
# Independently re-derive and check the 4DN Hi-C pos1 int32 samples (pos2 range-checked only). Decoding uses
# the stdlib gzip module (multi-member reader), not scripts/pairs.py, and a separate
# row parser; the re-derived bytes must equal every sample file and its index sha256.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="fourdn_hct116_rad21aid_hic_pairs_positions_i32"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" RECIPE_DIR="$RECIPE_DIR" python3 -I -B - <<'PY'
import gzip
import hashlib
import json
import os
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "fourdn_hct116_rad21aid_hic_pairs_positions_i32"
S1 = "hic_contact_pos1_i32"  # pos2 is re-parsed and range-checked but not emitted
root = Path(os.environ["DATA_ROOT"])
recipe = Path(os.environ["RECIPE_DIR"])
manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
lines = (recipe / "scripts" / "selection.tsv").read_text(encoding="utf-8").splitlines()
hdr = lines[0].split("\t")
sel = [dict(zip(hdr, l.split("\t"))) for l in lines[1:] if l.strip()]
index = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
fail = []

def check(cond, msg):
    if not cond:
        fail.append(msg)
        print("FAIL:", msg)

check(len(sel) == 31, f"selection has {len(sel)} rows")
check(len({s['condition'] for s in sel}) == len(sel), "conditions not unique")
by = {(r["series_id"], r["accession"]): r for r in index}
check(len(by) == len(index) == len(sel), f"index rows {len(index)} != {len(sel)}")
check({r["series_id"] for r in index} == {S1}, "unexpected series in index")
for r in index:
    for k in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"):
        check(k in r, f"index row missing {k}")
    check(r["numeric_kind"] == "int" and r["bit_width"] == 32 and r["endianness"] == "little"
          and r["element_size_bytes"] == 4, f"{r['sample_path']}: dtype fields")
    check(r["sample_size_bytes"] == 4 * r["value_count"], f"{r['sample_path']}: size/count mismatch")

# chromosome sizes re-declared here (GRCh38 primary assembly) rather than imported
SIZES = dict(zip(
    ["chr%d" % i for i in range(1, 23)] + ["chrX", "chrY"],
    [248956422, 242193529, 198295559, 190214555, 181538259, 170805979, 159345973, 145138636,
     138394717, 133797422, 135086622, 133275309, 114364328, 107043718, 101991189, 90338345,
     83257441, 80373285, 58617616, 64444167, 46709983, 50818468, 156040895, 57227415]))

disk = {p.relative_to(root).as_posix() for p in (root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
check(disk == {r["sample_path"] for r in index}, "sample files on disk differ from the index")

for s in sel:
    acc = s["accession"]
    src = root / "downloads" / DATASET_ID / "pairs" / f"{acc}.pairs.gz"
    h = hashlib.md5()
    with open(src, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 24), b""):
            h.update(chunk)
    check(h.hexdigest() == s["md5sum"], f"{acc}: source md5 mismatch")
    a1, a2 = array("i"), array("i")
    seen_cols = False
    chroms = set()
    nonmono = 0
    last = None
    with gzip.open(src, "rb") as fh:
        first = fh.readline()
        check(first.startswith(b"## pairs format v1.0"), f"{acc}: bad first line")
        for line in fh:
            if line.startswith(b"#"):
                check(not a1, f"{acc}: header after data")
                if line.startswith(b"#columns:"):
                    seen_cols = line.split() == [b"#columns:", b"readID", b"chrom1", b"pos1", b"chrom2",
                                                 b"pos2", b"strand1", b"strand2", b"pair_type", b"mapq1", b"mapq2"]
                continue
            parts = line.rstrip(b"\n").split(b"\t")
            if len(parts) != 10:
                check(False, f"{acc}: malformed row {line[:80]!r}")
                break
            c1, c2 = parts[1].decode(), parts[3].decode()
            x, y = int(parts[2]), int(parts[4])
            if c1 not in SIZES or c2 not in SIZES or not (1 <= x <= SIZES[c1]) or not (1 <= y <= SIZES[c2]) \
                    or not (x <= 250_000_000 and y <= 250_000_000):
                check(False, f"{acc}: out-of-domain row {line[:80]!r}")
                break
            if (c1, c2) == last and x < a1[-1]:
                nonmono += 1
            last = (c1, c2)
            chroms.add(c1)
            chroms.add(c2)
            a1.append(x)
            a2.append(y)
    check(seen_cols, f"{acc}: #columns line missing or different")
    check(nonmono == 0, f"{acc}: pos1 decreases inside a chromosome-pair block ({nonmono} rows)")
    check(len(chroms) >= 20, f"{acc}: only {len(chroms)} chromosomes present")
    check(a1 != a2, f"{acc}: pos1 identical to pos2")
    for sid, arr in ((S1, a1),):
        r = by.get((sid, acc))
        if r is None:
            check(False, f"{acc}: no index row for {sid}")
            continue
        if sys.byteorder != "little":
            arr.byteswap()
        data = arr.tobytes()
        if sys.byteorder != "little":
            arr.byteswap()
        path = root / r["sample_path"]
        disk_bytes = path.read_bytes()
        check(disk_bytes == data, f"{r['sample_path']}: bytes differ from independent re-derivation")
        check(hashlib.sha256(data).hexdigest() == r["sha256"], f"{r['sample_path']}: sha256 mismatch")
        check(r["value_count"] == len(arr) >= 1000, f"{r['sample_path']}: value_count")
        check(len(arr) == int(s["pairsqc_total_reads"] or -1), f"{r['sample_path']}: rows != portal pairsqc Total reads")
        check(r["min"] == min(arr) and r["max"] == max(arr), f"{r['sample_path']}: min/max")
        distinct = len(set(arr[: 1_000_000]))
        check(distinct >= 1000, f"{r['sample_path']}: degenerate ({distinct} distinct values)")
    print(f"ok {acc} rows={len(a1)} chroms={len(chroms)}")

for ser in manifest["series"]:
    rs = [r for r in index if r["series_id"] == ser["id"]]
    check(len(rs) == ser["sample_count"], f"{ser['id']}: manifest sample_count {ser['sample_count']} != {len(rs)}")
    tot = sum(r["sample_size_bytes"] for r in rs)
    check(tot == ser["total_size_bytes"], f"{ser['id']}: manifest total_size_bytes {ser['total_size_bytes']} != {tot}")
    vals = sorted(r["value_count"] for r in rs)
    print(f"series {ser['id']}: samples={len(rs)} bytes={tot} median_values={vals[len(vals) // 2]}")
total = sum(r["sample_size_bytes"] for r in index)
check(total <= 1_000_000_000, f"primary bytes {total} exceed 1e9")
if fail:
    raise SystemExit(f"verify FAILED with {len(fail)} problem(s)")
print(f"verify ok: {len(index)} samples, {total} bytes")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
