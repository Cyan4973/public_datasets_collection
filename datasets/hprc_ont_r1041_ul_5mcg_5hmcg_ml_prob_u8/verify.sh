#!/usr/bin/env bash
# Independently re-derive every 5mC / 5hmC ML sample from the downloaded
# prefixes (own gzip-member inflater, string-level header checks, skip-only
# aux walker, MM splitter and C counter; does not import scripts/ont_modbam.py)
# and check samples, index, order, scope, manifest totals, floors, CpG context
# of the MM positions (spot check) and degeneracy.
set -euo pipefail

RECIPE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$RECIPE_DIR/../.." && pwd)"
DATA_DIR="${DATA_DIR:-.data}"
case "$DATA_DIR" in /*) DATA_ROOT="$DATA_DIR" ;; *) DATA_ROOT="$REPO_ROOT/$DATA_DIR" ;; esac
DATASET_ID="hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8"
LOG_DIR="$DATA_ROOT/logs/$DATASET_ID"
mkdir -p "$LOG_DIR"
RUN_TS="$(date +%Y%m%d_%H%M%S)"
exec > >(tee "$LOG_DIR/verify.$RUN_TS.log" "$LOG_DIR/verify.latest.log") 2>&1
echo "[$(date -Is)] verify start dataset=$DATASET_ID"

DATA_ROOT="$DATA_ROOT" MANIFEST="$RECIPE_DIR/manifest.toml" BAMS="$RECIPE_DIR/scripts/bams.tsv" python3 -I -B - <<'PY'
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

DATASET_ID = "hprc_ont_r1041_ul_5mcg_5hmcg_ml_prob_u8"
SERIES = {"m": "ont_cpg_5mc_ml_prob_u8", "h": "ont_cpg_5hmc_ml_prob_u8"}
PREFIX_BYTES = 58720256
MIN_CALLS = 1000
EXPECTED_FILES = 66
EXPECTED_INDIVIDUALS = 66
PG_NEEDLE = "\tPN:dorado\tVN:0.9.1+c8c2c9f\tCL:dorado basecaller sup@v5.0.0,5mCG_5hmCG "
RG_NEEDLE = "\tDS:basecall_model=dna_r10.4.1_e8.2_400bps_sup@v5.0.0 modbase_models=dna_r10.4.1_e8.2_400bps_sup@v5.0.0_5mCG_5hmCG@v3 runid="
SM_ALIASES = {"NA18983": "NA10983"}  # upstream @RG typo in that BAM
CPG_SPOT_READS_PER_FILE = 3

root = Path(os.environ["DATA_ROOT"])
download_dir = root / "downloads" / DATASET_ID
index_path = root / "index" / DATASET_ID / "samples.jsonl"
manifest = tomllib.loads(Path(os.environ["MANIFEST"]).read_text(encoding="utf-8"))
pinned = list(csv.DictReader(open(os.environ["BAMS"], encoding="utf-8"), delimiter="\t"))
inventory = list(csv.DictReader(open(download_dir / "prefix_inventory.tsv", encoding="utf-8"), delimiter="\t"))
assert len(pinned) == EXPECTED_FILES and len({r["individual"] for r in pinned}) == EXPECTED_INDIVIDUALS
assert [(r["key"], r["etag"], r["size_bytes"]) for r in pinned] == [(r["key"], r["etag"], r["full_size_bytes"]) for r in inventory]
assert all("_dorado0.9.1_sup5.0.0_5mCG_5hmCG.bam" in r["key"] and "_1_dorado" in r["key"] for r in pinned)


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
# Byte values of packed SEQ that contain one or two 'C' (4-bit code 2) nibbles.
C_BYTES = [(bytes([b]), ((b >> 4) == 2) + ((b & 15) == 2)) for b in range(256) if (b >> 4) == 2 or (b & 15) == 2]
HEAD = re.compile(r"([ACGTUN])([-+])([a-z]+|[0-9]+)([.?]?)")
NIB = "=ACMGRSVTWYHKDBN"


def header_ok(header, n_ref, individual):
    pg = [l for l in header.split("\n") if l.startswith("@PG")]
    rg = [l for l in header.split("\n") if l.startswith("@RG")]
    name = SM_ALIASES.get(individual, individual)
    if n_ref != 0 or len(pg) != 1 or PG_NEEDLE not in pg[0] or not rg:
        return None
    for line in rg:
        if RG_NEEDLE not in line or "\tPL:ONT" not in line:
            return None
        if not re.search(r"\tSM:\S*_UL_HPRC_" + name + r"_1(\t|$)", line) or not re.search(r"\tLB:\S*_UL_HPRC_" + name + r"_1(\t|$)", line):
            return None
    return {re.search(r"\tID:(\S+)", l).group(1) for l in rg}


def split(mm, ml):
    """Return (h, m, skips, order) or None (read skipped), same policy as build."""
    if not mm.endswith(";"):
        return None
    got = {}
    order = []
    pos = 0
    for blk in mm[:-1].split(";"):
        parts = blk.split(",")
        m = HEAD.fullmatch(parts[0])
        if not m or not all(x.isdigit() for x in parts[1:]):
            return None
        base, strand, code, mode = m.groups()
        width = 1 if code.isdigit() else len(code)
        n = (len(parts) - 1) * width
        if (base, strand, code) not in (("C", "+", "h"), ("C", "+", "m")) or code in got:
            pos += n
            got[code + "#bad"] = None
            continue
        got[code] = ([int(x) for x in parts[1:]], ml[pos : pos + n])
        order.append(parts[0])
        pos += n
    if pos != len(ml) or set(got) != {"h", "m"}:
        return None
    if got["h"][0] != got["m"][0]:
        return None
    return got["h"][1], got["m"][1], got["m"][0], ";".join(order)


def c_count(seq):
    return sum(seq.count(b) * w for b, w in C_BYTES)


def cpg_context(seq, l_seq, skips):
    bases = "".join(NIB[b >> 4] + NIB[b & 15] for b in seq)[:l_seq]
    cpos = [i for i, ch in enumerate(bases) if ch == "C"]
    good = total = 0
    k = -1
    for s in skips:
        k += s + 1
        i = cpos[k]
        total += 1
        good += i + 1 < l_seq and bases[i + 1] == "G"
    return good, total


def derive(data, individual):
    stream = b"".join(inflate_members(data))
    assert stream[:4] == b"BAM\x01"
    (l_text,) = struct.unpack_from("<i", stream, 4)
    header = stream[8 : 8 + l_text].split(b"\x00")[0].decode("ascii")
    p = 8 + l_text
    (n_ref,) = struct.unpack_from("<i", stream, p)
    p += 4
    rgids = header_ok(header, n_ref, individual)
    if rgids is None:
        return None, None
    out = []
    cpg = [0, 0]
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
        got = split(mm[1], ml[1])
        if got is None:
            continue
        h, m, skips, order = got
        if sum(skips) + len(skips) > c_count(seq):
            continue
        if len(m) < MIN_CALLS:
            continue
        kept_before = len({r for _, r, _, _ in out})
        if kept_before < CPG_SPOT_READS_PER_FILE:
            g, t = cpg_context(seq, l_seq, skips)
            cpg[0] += g
            cpg[1] += t
        for code, arr in (("m", m), ("h", h)):
            if arr.count(arr[0]) == len(arr):
                continue  # constant array: dropped (same policy as build)
            out.append((code, rec_no, arr, order))
    return out, cpg


expected = []  # (series_id, ordinal, individual, record_ordinal, bytes, order)
files_used = set()
cpg_total = [0, 0]
for inv in inventory:
    data = (download_dir / inv["prefix_file"]).read_bytes()
    assert len(data) == PREFIX_BYTES, f"{inv['prefix_file']}: size"
    assert hashlib.sha256(data).hexdigest() == inv["prefix_sha256"], f"{inv['prefix_file']}: sha256"
    got, cpg = derive(data, inv["individual"])
    if got is None:
        print(f"skip nonconforming {inv['ordinal']} {inv['individual']}")
        continue
    files_used.add(inv["ordinal"])
    cpg_total[0] += cpg[0]
    cpg_total[1] += cpg[1]
    for code, rec_no, arr, order in got:
        expected.append((SERIES[code], int(inv["ordinal"]), inv["individual"], rec_no, arr, order))

assert cpg_total[1] > 0
cpg_share = cpg_total[0] / cpg_total[1]
print(f"cpg_context_spot_check: {cpg_total[0]}/{cpg_total[1]} called positions are C followed by G ({cpg_share:.5f})")
assert cpg_share >= 0.99, "MM positions do not land on CpG sites: MM decode is wrong"

rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
assert len(rows) == len(expected), f"index has {len(rows)} rows, re-derived {len(expected)}"
per_series = {sid: {"n": 0, "bytes": 0, "lengths": [], "counts": [0] * 256, "individuals": set(), "files": set()} for sid in SERIES.values()}
indexed = set()
for row, (sid, ordn, individual, rec_no, arr, order) in zip(rows, expected):
    for key in ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness", "element_size_bytes", "sample_size_bytes", "value_count", "role", "natural_record_kind"):
        assert key in row, f"index row lacks {key}"
    assert row["dataset_id"] == DATASET_ID and row["series_id"] == sid, f"series/order mismatch at {row['sample_path']}"
    assert (row["source_file_ordinal"], row["individual"], row["record_ordinal"], row["mm_block_order"]) == (ordn, individual, rec_no, order), f"order mismatch at {row['sample_path']}"
    assert (row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"], row["role"]) == ("uint", 8, "little", 1, "primary")
    payload = (root / row["sample_path"]).read_bytes()
    assert payload == arr, f"sample bytes differ: {row['sample_path']}"
    assert row["value_count"] == row["sample_size_bytes"] == len(payload) >= MIN_CALLS
    assert row["value_min"] == min(arr) and row["value_max"] == max(arr) and row["value_distinct"] == len(set(arr))
    assert row["value_distinct"] >= 2, "constant sample"
    indexed.add(row["sample_path"])
    s = per_series[sid]
    s["n"] += 1
    s["bytes"] += len(payload)
    s["lengths"].append(len(payload))
    s["individuals"].add(individual)
    s["files"].add(ordn)
    if s["n"] % 20 == 1:
        for b in payload:
            s["counts"][b] += 1

on_disk = {p.relative_to(root).as_posix() for sid in SERIES.values() for p in (root / "samples" / DATASET_ID / sid).iterdir()}
assert on_disk == indexed, f"stale or missing sample files: {len(on_disk ^ indexed)}"
assert len(files_used) == EXPECTED_FILES, f"only {len(files_used)} conforming files (manifest claims {EXPECTED_FILES})"
total = 0
mseries = {s["id"]: s for s in manifest["series"]}
for sid, s in per_series.items():
    assert len(s["files"]) == EXPECTED_FILES and len(s["individuals"]) == EXPECTED_INDIVIDUALS, f"{sid}: scope {len(s['files'])} files / {len(s['individuals'])} individuals"
    med = statistics.median(s["lengths"])
    assert med >= 1000, f"{sid}: median {med} below floor"
    distinct = sum(1 for c in s["counts"] if c)
    assert distinct >= 200, f"{sid}: degenerate value alphabet in spot check ({distinct})"
    top = max(s["counts"]) / sum(s["counts"])
    assert top < 0.5, f"{sid}: one value dominates the spot check ({top:.3f})"
    assert mseries[sid]["sample_count"] == s["n"], f"{sid}: manifest sample_count {mseries[sid]['sample_count']} != {s['n']}"
    assert mseries[sid]["total_size_bytes"] == s["bytes"], f"{sid}: manifest total_size_bytes {mseries[sid]['total_size_bytes']} != {s['bytes']}"
    total += s["bytes"]
    print(f"{sid}: samples={s['n']} values={s['bytes']} median={med} min={min(s['lengths'])} max={max(s['lengths'])} spot_distinct={distinct} spot_top_share={top:.4f}")
assert total <= 1_000_000_000
print(f"verify ok files={len(files_used)} samples={len(rows)} primary_bytes={total}")
PY

echo "[$(date -Is)] verify done dataset=$DATASET_ID"
