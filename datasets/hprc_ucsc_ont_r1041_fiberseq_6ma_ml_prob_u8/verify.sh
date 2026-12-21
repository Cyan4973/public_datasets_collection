#!/usr/bin/env bash
# Independently re-derive every 6mA ML sample from the downloaded prefixes
# (own gzip-member inflater, string-level header checks, skip-only aux walker,
# MM splitter and A counter; does not import scripts/ont_modbam.py) and check
# samples, index, order, scope, manifest totals, floors, the implicit-mode
# value floor and degeneracy.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_ucsc_ont_r1041_fiberseq_6ma_ml_prob_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" MANIFEST="$RECIPE_DIR/manifest.toml" BAMS="$RECIPE_DIR/scripts/bams.tsv" python3 -I -B - <<'PY'
import collections
import csv
import hashlib
import json
import os
import re
import statistics
import struct
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "hprc_ucsc_ont_r1041_fiberseq_6ma_ml_prob_u8"
SERIES_ID = "ont_fiberseq_6ma_ml_prob_u8"
PREFIX_BYTES = 50331648
MIN_CALLS = 1000
EXPECTED_FILES = 26
EXPECTED_INDIVIDUALS = 23
# dorado implicit '.' mode with its default 0.05 threshold: no stored code below 12.
IMPLICIT_FLOOR_CODE = 12
PG_NEEDLE = '\tPN:dorado\tVN:1.0.0+4a76f8aa\tCL:dorado "basecaller" "sup@v5.2.0,6mA" '
RG_NEEDLE = "\tDS:basecall_model=dna_r10.4.1_e8.2_400bps_sup@v5.2.0 modbase_models=dna_r10.4.1_e8.2_400bps_sup@v5.2.0_6mA@v1 runid="

root = Path(os.environ["DATA_ROOT"])
download_dir = root / "downloads" / DATASET_ID
index_path = root / "index" / DATASET_ID / "samples.jsonl"
manifest = tomllib.loads(Path(os.environ["MANIFEST"]).read_text(encoding="utf-8"))
pinned = list(csv.DictReader(open(os.environ["BAMS"], encoding="utf-8"), delimiter="\t"))
inventory = list(csv.DictReader(open(download_dir / "prefix_inventory.tsv", encoding="utf-8"), delimiter="\t"))
assert len(pinned) == EXPECTED_FILES and len({r["individual"] for r in pinned}) == EXPECTED_INDIVIDUALS
assert [(r["key"], r["etag"], r["size_bytes"]) for r in pinned] == [(r["key"], r["etag"], r["full_size_bytes"]) for r in inventory]
assert all(r["key"].startswith(r["individual"] + "/dorado1.0.0_sup5.2.0_6mA/") and r["key"].endswith("_dorado1.0.0_sup5.2.0_6mA.bam") for r in pinned)


def inflate_members(buf):
    """Inflate concatenated gzip members; stop at an incomplete final member."""
    pos, n, view = 0, len(buf), memoryview(buf)
    while pos < n:
        d = zlib.decompressobj(31)
        parts, p = [], pos
        while not d.eof and p < n:
            chunk = view[p : p + 65536]
            parts.append(d.decompress(chunk))
            p += len(chunk)
        if not d.eof:
            return
        yield b"".join(parts)
        pos = p - len(d.unused_data)


FIXED = {ord(c): s for c, s in zip("AcCsSiIf", (1, 1, 1, 2, 2, 4, 4, 4))}
INTFMT = {ord("c"): "<b", ord("C"): "<B", ord("s"): "<h", ord("S"): "<H", ord("i"): "<i", ord("I"): "<I"}
BW = {ord(c): s for c, s in zip("cCsSiIf", (1, 1, 2, 2, 4, 4, 4))}
# Byte values of packed SEQ that contain one or two 'A' (4-bit code 1) nibbles.
A_BYTES = [(bytes([b]), ((b >> 4) == 1) + ((b & 15) == 1)) for b in range(256) if (b >> 4) == 1 or (b & 15) == 1]


def header_ok(header, n_ref, individual, run):
    lines = header.split("\n")
    pg = [l for l in lines if l.startswith("@PG")]
    rg = [l for l in lines if l.startswith("@RG")]
    if n_ref != 0 or len(pg) != 1 or PG_NEEDLE not in pg[0] or not rg:
        return None
    for line in rg:
        if RG_NEEDLE not in line or "\tPL:ONT" not in line:
            return None
        sm = re.search(r"\tSM:(\S+)", line)
        lb = re.search(r"\tLB:(\S+)", line)
        if not sm or not lb or sm.group(1) != lb.group(1):
            return None
        name = sm.group(1)
        if not name.startswith(run[:8] + "_R1041_") or not re.search("_" + individual + r"(_\d)?$", name):
            return None
    return {re.search(r"\tID:(\S+)", l).group(1) for l in rg}


def a_count(seq):
    return sum(seq.count(b) * w for b, w in A_BYTES)


def derive(data, individual, run):
    stream = b"".join(inflate_members(data))
    assert stream[:4] == b"BAM\x01"
    (l_text,) = struct.unpack_from("<i", stream, 4)
    header = stream[8 : 8 + l_text].split(b"\x00")[0].decode("ascii")
    p = 8 + l_text
    (n_ref,) = struct.unpack_from("<i", stream, p)
    p += 4
    rgids = header_ok(header, n_ref, individual, run)
    if rgids is None:
        return None
    out = []
    rec_no = 0
    while p + 4 <= len(stream):
        (bs,) = struct.unpack_from("<i", stream, p)
        assert 32 <= bs < (1 << 26), f"bad block size {bs}"
        if p + 4 + bs > len(stream):
            break  # truncated final record
        rec = stream[p + 4 : p + 4 + bs]
        p += 4 + bs
        rec_no += 1
        flag = struct.unpack_from("<H", rec, 14)[0]
        if flag & 0x900:
            continue
        l_name = rec[8]
        n_cig = struct.unpack_from("<H", rec, 12)[0]
        (l_seq,) = struct.unpack_from("<i", rec, 16)
        s0 = 32 + l_name + 4 * n_cig
        seq = rec[s0 : s0 + (l_seq + 1) // 2]
        q = s0 + (l_seq + 1) // 2 + l_seq
        tags = {}
        while q < bs:
            tag, t = rec[q : q + 2], rec[q + 2]
            q += 3
            if t in INTFMT:
                if tag == b"MN":
                    tags[tag] = struct.unpack_from(INTFMT[t], rec, q)[0]
                q += FIXED[t]
            elif t in FIXED:
                q += FIXED[t]
            elif t in (ord("Z"), ord("H")):
                e = rec.index(b"\x00", q)
                if tag in (b"MM", b"RG"):
                    tags[tag] = (t, rec[q:e].decode("ascii"))
                q = e + 1
            elif t == ord("B"):
                sub = rec[q]
                (cnt,) = struct.unpack_from("<I", rec, q + 1)
                if tag == b"ML":
                    tags[tag] = (sub, rec[q + 5 : q + 5 + cnt])
                q += 5 + cnt * BW[sub]
            else:
                raise AssertionError(f"record {rec_no}: unknown aux type {t}")
        assert q == bs, f"record {rec_no}: aux walk overran"
        assert tags.get(b"RG", (0, None))[1] in rgids, f"record {rec_no}: read group not in header"
        mm, ml = tags.get(b"MM"), tags.get(b"ML")
        if mm is None or ml is None or mm[0] != ord("Z") or ml[0] != ord("C"):
            continue
        if b"MN" in tags and tags[b"MN"] != l_seq:
            continue
        heads = [blk.split(",", 1)[0] for blk in mm[1].split(";") if blk]
        assert all(h.startswith("A+a") for h in heads), f"record {rec_no}: foreign MM block in {heads}"
        if not mm[1].endswith(";") or heads != ["A+a."]:
            continue
        skips = mm[1][len("A+a.") : -1].split(",")[1:] if mm[1] != "A+a.;" else []
        if not all(s.isdigit() for s in skips):
            continue
        arr = ml[1]
        if len(skips) != len(arr):  # comma count of the A+a block must equal len(ML)
            continue
        if sum(int(s) for s in skips) + len(skips) > a_count(seq):
            continue
        if len(arr) < MIN_CALLS:
            continue
        if arr.count(arr[0]) == len(arr):
            continue  # constant array: dropped (same policy as build)
        out.append((rec_no, arr))
    return out


expected = []  # (ordinal, individual, flowcell, record_ordinal, bytes)
files_used = set()
for inv in inventory:
    data = (download_dir / inv["prefix_file"]).read_bytes()
    assert len(data) == PREFIX_BYTES, f"{inv['prefix_file']}: size"
    assert hashlib.sha256(data).hexdigest() == inv["prefix_sha256"], f"{inv['prefix_file']}: sha256"
    got = derive(data, inv["individual"], inv["run"])
    if got is None:
        print(f"skip nonconforming {inv['ordinal']} {inv['individual']}")
        continue
    files_used.add(inv["ordinal"])
    for rec_no, arr in got:
        expected.append((int(inv["ordinal"]), inv["individual"], int(inv["flowcell"]), rec_no, arr))

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(rows) == len(expected), f"index has {len(rows)} rows, re-derived {len(expected)}"
counts = collections.Counter()
lengths = []
individuals = set()
files = set()
indexed = set()
for row, (ordn, individual, flowcell, rec_no, arr) in zip(rows, expected):
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness", "element_size_bytes", "sample_size_bytes", "value_count", "role", "natural_record_kind"):
        assert key in row, f"index row lacks {key}"
    assert row["dataset_id"] == DATASET_ID and row["series_id"] == SERIES_ID
    assert (row["source_file_ordinal"], row["individual"], row["flowcell"], row["record_ordinal"]) == (ordn, individual, flowcell, rec_no), f"order mismatch at {row['sample_path']}"
    assert (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"], row["role"]) == ("uint", 8, "little", 1, "primary")
    payload = (root / row["sample_path"]).read_bytes()
    assert payload == arr, f"sample bytes differ: {row['sample_path']}"
    assert row["value_count"] == row["sample_size_bytes"] == len(payload) >= MIN_CALLS
    assert row["value_min"] == min(arr) and row["value_max"] == max(arr) and row["value_distinct"] == len(set(arr))
    assert row["value_distinct"] >= 2, "constant sample"
    indexed.add(row["sample_path"])
    counts.update(payload)
    lengths.append(len(payload))
    individuals.add(individual)
    files.add(ordn)

on_disk = {p.relative_to(root).as_posix() for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir()}
extra_dirs = [p.name for p in (root / "samples" / DATASET_ID).iterdir() if p.name != SERIES_ID]
assert not extra_dirs, f"unexpected series directories {extra_dirs}"
assert on_disk == indexed, f"stale or missing sample files: {len(on_disk ^ indexed)}"
assert len(files_used) == EXPECTED_FILES, f"only {len(files_used)} conforming files (manifest claims {EXPECTED_FILES})"
assert len(files) == EXPECTED_FILES and len(individuals) == EXPECTED_INDIVIDUALS, f"scope {len(files)} files / {len(individuals)} individuals"
med = statistics.median(lengths)
assert med >= 1000, f"median {med} below floor"
total = sum(lengths)
distinct = len(counts)
top_value, top_n = counts.most_common(1)[0]
top = top_n / total
assert distinct >= 200, f"degenerate value alphabet ({distinct})"
assert top < 0.5, f"one value dominates ({top_value}: {top:.3f})"
assert min(counts) >= IMPLICIT_FLOOR_CODE, f"value {min(counts)} below the implicit-mode floor code {IMPLICIT_FLOOR_CODE}"
mseries = {s["id"]: s for s in manifest["series"]}
assert set(mseries) == {SERIES_ID}
assert mseries[SERIES_ID]["sample_count"] == len(rows), f"manifest sample_count {mseries[SERIES_ID]['sample_count']} != {len(rows)}"
assert mseries[SERIES_ID]["total_size_bytes"] == total, f"manifest total_size_bytes {mseries[SERIES_ID]['total_size_bytes']} != {total}"
assert total <= 1_000_000_000
print(f"{SERIES_ID}: samples={len(rows)} values={total} median={med} min={min(lengths)} max={max(lengths)} "
      f"distinct={distinct} value_range={min(counts)}..{max(counts)} top={top_value} ({top:.4f})")
print(f"verify ok files={len(files_used)} individuals={len(individuals)} samples={len(rows)} primary_bytes={total}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
