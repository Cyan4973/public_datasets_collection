#!/usr/bin/env python3
"""EBI eQTL Catalogue r7 GTEx chr21 nominal p-value recipe helper (pure stdlib).

Subcommands
  tbi-range    parse a tabix .tbi index and print the BGZF range of one contig
  check-head   validate the first BGZF block of an all.tsv.gz (column header)
  check-range  validate a downloaded chr21 BGZF byte range (block structure)
  build        decode every chr21 range to little-endian float64 p-value samples
  verify       independently re-decode and check the samples and index
  selftest     run parser self-tests on synthetic BGZF/TBI inputs

All inputs are treated as untrusted; run with ``python3 -I``.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics
import struct
import sys
import tempfile
import zlib

DATASET_ID = "ebi_eqtl_catalogue_gtex_chr21_nominal_pvalue_f64"
SERIES_ID = "gtex_ge_chr21_nominal_pvalue_f64"
CHROM = "21"
PSEUDO_BIN = 37450
MAX_BGZF_BLOCK = 65536
PRIMARY_CAP_BYTES = 1_000_000_000
FLT_MIN_NORMAL = 1.1754943508222875e-38
EXPECTED_HEADER = [
    "molecular_trait_id", "chromosome", "position", "ref", "alt", "variant",
    "ma_samples", "maf", "pvalue", "beta", "se", "type", "ac", "an", "r2",
    "molecular_trait_object_id", "gene_id", "median_tpm", "rsid",
]
N_COLS = len(EXPECTED_HEADER)
COL_CHROM = 1
COL_POS = 2
COL_PVALUE = 8
COL_TRAIT = 0
COL_VARIANT = 5
N_KEY_COLS = 18  # columns 1-18; column 19 (rsid) is the only one allowed to differ
NA_TOKENS = frozenset({"NA"})


# --------------------------------------------------------------------------
# BGZF / TBI primitives
# --------------------------------------------------------------------------

def bgzf_block_size(buf: bytes, pos: int) -> int | None:
    """Return the total size of the BGZF block at ``pos`` or None if truncated.

    Raises ValueError when the bytes at ``pos`` are not a BGZF block header.
    """
    if pos + 18 > len(buf):
        return None
    if buf[pos:pos + 4] != b"\x1f\x8b\x08\x04":
        raise ValueError(f"no BGZF gzip header at offset {pos}")
    xlen = struct.unpack_from("<H", buf, pos + 10)[0]
    if pos + 12 + xlen > len(buf):
        return None
    p = pos + 12
    end = p + xlen
    bsize = None
    while p + 4 <= end:
        si1, si2 = buf[p], buf[p + 1]
        slen = struct.unpack_from("<H", buf, p + 2)[0]
        if si1 == 66 and si2 == 67 and slen == 2:
            bsize = struct.unpack_from("<H", buf, p + 4)[0] + 1
        p += 4 + slen
    if bsize is None:
        raise ValueError(f"BGZF block at offset {pos} lacks the BC extra subfield")
    if bsize < 12 + xlen + 8 or bsize > MAX_BGZF_BLOCK:
        raise ValueError(f"BGZF block at offset {pos} has invalid BSIZE {bsize}")
    if pos + bsize > len(buf):
        return None
    return bsize


def bgzf_inflate(buf: bytes, pos: int, bsize: int) -> bytes:
    xlen = struct.unpack_from("<H", buf, pos + 10)[0]
    cdata = buf[pos + 12 + xlen: pos + bsize - 8]
    crc, isize = struct.unpack_from("<II", buf, pos + bsize - 8)
    d = zlib.decompressobj(-15)
    data = d.decompress(cdata, MAX_BGZF_BLOCK + 1)
    if d.unconsumed_tail or not d.eof:
        raise ValueError(f"BGZF block at offset {pos} has a malformed deflate stream")
    if len(data) != isize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
        raise ValueError(f"BGZF block at offset {pos} fails ISIZE/CRC32 check")
    return data


def parse_tbi(raw: bytes) -> dict:
    data = gzip.decompress(raw)
    if data[:4] != b"TBI\x01":
        raise ValueError("bad TBI magic")
    n_ref, fmt, col_seq, col_beg, col_end, meta, skip, l_nm = struct.unpack_from("<8i", data, 4)
    if not (0 < n_ref < 10000) or l_nm <= 0:
        raise ValueError("implausible TBI header")
    p = 36
    names = [n.decode("ascii") for n in data[p:p + l_nm].split(b"\0")[:-1]]
    p += l_nm
    if len(names) != n_ref:
        raise ValueError("TBI name count mismatch")
    refs = []
    for _ in range(n_ref):
        (n_bin,) = struct.unpack_from("<i", data, p)
        p += 4
        mn = mx = None
        pseudo = None
        for _b in range(n_bin):
            bn, n_chunk = struct.unpack_from("<Ii", data, p)
            p += 8
            chunks = [struct.unpack_from("<QQ", data, p + 16 * i) for i in range(n_chunk)]
            p += 16 * n_chunk
            if bn == PSEUDO_BIN:
                pseudo = chunks
                continue
            for beg, end in chunks:
                if end <= beg:
                    raise ValueError("TBI chunk with end <= beg")
                mn = beg if mn is None or beg < mn else mn
                mx = end if mx is None or end > mx else mx
        (n_intv,) = struct.unpack_from("<i", data, p)
        p += 4 + 8 * n_intv
        refs.append({"min_voff": mn, "max_voff": mx, "pseudo": pseudo})
    if p > len(data):
        raise ValueError("TBI truncated")
    return {
        "n_ref": n_ref, "format": fmt, "col_seq": col_seq, "col_beg": col_beg,
        "col_end": col_end, "meta": chr(meta), "skip": skip, "names": names, "refs": refs,
    }


def tbi_contig_range(raw: bytes, chrom: str, file_size: int) -> dict:
    idx = parse_tbi(raw)
    if (idx["format"], idx["col_seq"], idx["col_beg"], idx["col_end"]) != (0, 2, 3, 3):
        raise ValueError(f"unexpected tabix preset: {idx}")
    if idx["meta"] != "#" or idx["skip"] != 1:
        raise ValueError("unexpected tabix meta/skip settings")
    if chrom not in idx["names"]:
        raise ValueError(f"contig {chrom} missing from TBI")
    i = idx["names"].index(chrom)
    ref = idx["refs"][i]
    beg, end = ref["min_voff"], ref["max_voff"]
    if beg is None:
        raise ValueError(f"contig {chrom} has no chunks")
    pseudo = ref["pseudo"]
    n_mapped = None
    if pseudo:
        if len(pseudo) != 2 or tuple(pseudo[0]) != (beg, end):
            raise ValueError(f"pseudo-bin range {pseudo} disagrees with bin chunks {(beg, end)}")
        n_mapped = pseudo[1][0]
    beg_c, beg_u = beg >> 16, beg & 0xFFFF
    end_c, end_u = end >> 16, end & 0xFFFF
    if not (0 <= beg_c <= end_c < file_size):
        raise ValueError("contig range outside the file")
    # Neighbouring contigs must not overlap this one (sorted, contiguous file).
    for j, other in enumerate(idx["refs"]):
        if j == i or other["min_voff"] is None:
            continue
        if other["min_voff"] < end and other["max_voff"] > beg:
            raise ValueError(f"contig {idx['names'][j]} overlaps contig {chrom}")
    fetch_start = beg_c
    fetch_end = min(end_c + MAX_BGZF_BLOCK - 1, file_size - 1)
    return {
        "chrom": chrom, "beg_voff": beg, "end_voff": end,
        "beg_coffset": beg_c, "beg_uoffset": beg_u,
        "end_coffset": end_c, "end_uoffset": end_u,
        "tbi_n_mapped": n_mapped, "fetch_start": fetch_start,
        "fetch_end_inclusive": fetch_end, "file_size": file_size,
        "contigs": idx["names"],
    }


def iter_range_text(buf: bytes, meta: dict):
    """Yield decompressed text pieces covering exactly [beg_voff, end_voff)."""
    start = meta["fetch_start"]
    beg_c, beg_u = meta["beg_coffset"], meta["beg_uoffset"]
    end_c, end_u = meta["end_coffset"], meta["end_uoffset"]
    pos = 0
    while True:
        off = start + pos
        if off > end_c:
            raise ValueError("block chain skipped over the end virtual offset")
        if off == end_c and end_u == 0:
            return
        bsize = bgzf_block_size(buf, pos)
        if bsize is None:
            raise ValueError(f"range truncated at block offset {off}")
        data = bgzf_inflate(buf, pos, bsize)
        lo = beg_u if off == beg_c else 0
        hi = end_u if off == end_c else len(data)
        if lo > len(data) or hi > len(data):
            raise ValueError("virtual offset beyond block payload")
        yield data[lo:hi]
        if off == end_c:
            return
        pos += bsize


# --------------------------------------------------------------------------
# Row parsing (build path: streaming per-block)
# --------------------------------------------------------------------------

class RowStats:
    def __init__(self) -> None:
        self.rows = 0
        self.dup = 0
        self.na = 0
        self.kept = 0
        self.zeros = 0
        self.below_flt_min = 0
        self.min_pos = None
        self.max_pos = None
        # rsID fan-out dedupe state: (trait, variant) -> columns 1-18, reset on
        # every position change (the variant id embeds the position).
        self.cur_pos = None
        self.seen: dict[tuple[str, str], list[str]] = {}


def parse_lines(lines, out_vals: list, st: RowStats, last_pos: list) -> None:
    for line in lines:
        if line.endswith("\r"):
            line = line[:-1]
        f = line.split("\t")
        if len(f) != N_COLS:
            raise ValueError(f"row with {len(f)} fields: {line[:120]!r}")
        if f[COL_CHROM] != CHROM:
            raise ValueError(f"non-chr{CHROM} row inside the chr{CHROM} range: {line[:120]!r}")
        pos = int(f[COL_POS])
        if pos < last_pos[0]:
            raise ValueError("rows not sorted by position")
        last_pos[0] = pos
        st.rows += 1
        if pos != st.cur_pos:
            st.cur_pos = pos
            st.seen = {}
        key = (f[COL_TRAIT], f[COL_VARIANT])
        first = st.seen.get(key)
        if first is not None:
            if f[:N_KEY_COLS] != first:
                raise ValueError(f"repeated (trait, variant) {key} disagrees in columns 1-18")
            st.dup += 1
            continue
        st.seen[key] = f[:N_KEY_COLS]
        # NA check comes after the dedupe
        tok = f[COL_PVALUE]
        if tok in NA_TOKENS:
            st.na += 1
            continue
        v = float(tok)
        if not (math.isfinite(v) and 0.0 <= v <= 1.0):
            raise ValueError(f"p-value out of [0,1]: {tok!r}")
        if v == 0.0:
            st.zeros += 1
        elif v < FLT_MIN_NORMAL:
            st.below_flt_min += 1
        out_vals.append(v)


def decode_range_to_file(range_path: Path, meta: dict, out_path: Path) -> tuple[RowStats, str]:
    buf = range_path.read_bytes()
    if len(buf) != meta["fetch_end_inclusive"] - meta["fetch_start"] + 1:
        raise ValueError(f"{range_path}: size does not match the recorded fetch range")
    st = RowStats()
    carry = ""
    last_pos = [0]
    h = hashlib.sha256()
    vmin = math.inf
    vmax = -math.inf
    with out_path.open("wb") as fh:
        for piece in iter_range_text(buf, meta):
            text = carry + piece.decode("ascii")
            lines = text.split("\n")
            carry = lines.pop()
            vals: list[float] = []
            parse_lines(lines, vals, st, last_pos)
            if vals:
                b = struct.pack(f"<{len(vals)}d", *vals)
                fh.write(b)
                h.update(b)
                st.kept += len(vals)
                vmin = min(vmin, min(vals))
                vmax = max(vmax, max(vals))
    if carry:
        raise ValueError("chr range does not end on a line boundary")
    if meta.get("tbi_n_mapped") is not None and st.rows != meta["tbi_n_mapped"]:
        raise ValueError(f"row count {st.rows} != TBI n_mapped {meta['tbi_n_mapped']}")
    if st.kept != st.rows - st.dup - st.na:
        raise ValueError(f"value count {st.kept} != rows {st.rows} - dup {st.dup} - na {st.na}")
    st.min_pos = vmin
    st.max_pos = vmax
    return st, h.hexdigest()


# --------------------------------------------------------------------------
# Commands
# --------------------------------------------------------------------------

def cmd_tbi_range(a: argparse.Namespace) -> None:
    meta = tbi_contig_range(Path(a.tbi).read_bytes(), a.chrom, a.file_size)
    meta["qtd_id"] = a.qtd
    if a.out:
        Path(a.out).write_text(json.dumps(meta, indent=1) + "\n")
    print(f"{meta['fetch_start']} {meta['fetch_end_inclusive']} {meta['tbi_n_mapped']}")


def cmd_check_head(a: argparse.Namespace) -> None:
    buf = Path(a.file).read_bytes()
    bsize = bgzf_block_size(buf, 0)
    if bsize is None:
        raise SystemExit("head block truncated")
    text = bgzf_inflate(buf, 0, bsize).decode("ascii")
    header = text.split("\n", 1)[0].rstrip("\r").split("\t")
    if header != EXPECTED_HEADER:
        raise SystemExit(f"unexpected header: {header}")
    print("header_ok=1")


def cmd_check_range(a: argparse.Namespace) -> None:
    meta = json.loads(Path(a.meta).read_text())
    buf = Path(a.file).read_bytes()
    if len(buf) != meta["fetch_end_inclusive"] - meta["fetch_start"] + 1:
        raise SystemExit("range size mismatch")
    if buf[:4] != b"\x1f\x8b\x08\x04":
        raise SystemExit("range does not start with a BGZF header")
    pos = 0
    blocks = 0
    end_rel = meta["end_coffset"] - meta["fetch_start"]
    while True:
        bsize = bgzf_block_size(buf, pos)
        if bsize is None:
            raise SystemExit(f"range truncated before the end block (rel {pos})")
        if pos == 0 or pos == end_rel:
            bgzf_inflate(buf, pos, bsize)
        blocks += 1
        if pos == end_rel:
            break
        pos += bsize
        if pos > end_rel:
            raise SystemExit("block chain does not land on the end virtual offset block")
    print(f"range_ok=1 blocks={blocks}")


def load_selection(path: Path) -> list[dict]:
    rows = []
    with path.open() as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    return rows


def rel(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def apply_cap(counts: dict[str, int]) -> list[str]:
    """Deterministic size cap: drop whole tissues, largest value count first."""
    total = sum(counts.values()) * 8
    dropped = []
    for qtd in sorted(counts, key=lambda q: (-counts[q], q)):
        if total <= PRIMARY_CAP_BYTES:
            break
        total -= counts[qtd] * 8
        dropped.append(qtd)
    return dropped


def cmd_build(a: argparse.Namespace) -> None:
    root = Path(a.data_root)
    dl = Path(a.downloads)
    sel = load_selection(Path(a.selection))
    if len(sel) != 49:
        raise SystemExit("selection must list 49 GTEx ge datasets")
    samples_dir = Path(a.samples_dir) / SERIES_ID
    stage = Path(a.samples_dir) / f".{SERIES_ID}.tmp"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    results = {}
    for row in sel:
        qtd = row["dataset_id"]
        meta = json.loads((dl / "chr21" / f"{qtd}.chr21.json").read_text())
        if meta["qtd_id"] != qtd:
            raise SystemExit(f"{qtd}: range metadata belongs to {meta['qtd_id']}")
        out = stage / f"{qtd}_{row['sample_group']}.f64"
        st, digest = decode_range_to_file(dl / "chr21" / f"{qtd}.chr21.bgzf", meta, out)
        if st.kept < 1000:
            raise SystemExit(f"{qtd}: only {st.kept} values")
        results[qtd] = (row, st, digest, out)
        print(f"{qtd} {row['sample_group']} rows={st.rows} rsid_dup={st.dup} na={st.na} kept={st.kept} "
              f"zeros={st.zeros} below_flt_min={st.below_flt_min} min={st.min_pos!r} max={st.max_pos!r}",
              flush=True)
    dropped = apply_cap({q: r[1].kept for q, r in results.items()})
    for q in dropped:
        results[q][3].unlink()
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    stage.rename(samples_dir)
    index_rows = []
    for row in sel:
        qtd = row["dataset_id"]
        if qtd in dropped:
            continue
        _, st, digest, out = results[qtd]
        final = samples_dir / out.name
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": rel(final, root), "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": st.kept * 8, "value_count": st.kept,
            "qtd_id": qtd, "study_id": row["study_id"], "sample_group": row["sample_group"],
            "donor_sample_size": int(row["sample_size"]), "chromosome": CHROM,
            "tbi_rows": st.rows, "rsid_duplicate_rows_skipped": st.dup,
            "na_pvalues_skipped": st.na, "zero_pvalues": st.zeros,
            "pvalues_below_float32_min_normal": st.below_flt_min,
            "min": st.min_pos, "max": st.max_pos, "sha256": digest,
        })
    idx = Path(a.index)
    idx.parent.mkdir(parents=True, exist_ok=True)
    with idx.open("w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    vc = [r["value_count"] for r in index_rows]
    stats = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "selected_datasets": len(sel), "dropped_for_cap": dropped,
        "sample_count": len(index_rows), "total_values": sum(vc),
        "total_size_bytes": sum(vc) * 8, "median_values": statistics.median(vc),
        "total_rows": sum(r["tbi_rows"] for r in index_rows),
        "rsid_duplicate_rows_skipped": sum(r["rsid_duplicate_rows_skipped"] for r in index_rows),
        "na_pvalues_skipped": sum(r["na_pvalues_skipped"] for r in index_rows),
        "zero_pvalues": sum(r["zero_pvalues"] for r in index_rows),
        "pvalues_below_float32_min_normal": sum(r["pvalues_below_float32_min_normal"] for r in index_rows),
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
    }
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))


def verify_decode(range_path: Path, meta: dict) -> tuple[bytes, int, int, int]:
    """Independent decoder: multi-member gzip over the whole block span, then
    slice by virtual offsets, then whole-text line parsing."""
    buf = range_path.read_bytes()
    end_rel = meta["end_coffset"] - meta["fetch_start"]
    # locate the end of the end block using only the BC subfield
    pos = 0
    sizes = []
    while pos <= end_rel:
        bs = bgzf_block_size(buf, pos)
        if bs is None:
            raise ValueError("truncated")
        sizes.append((pos, bs))
        pos += bs
    last_pos, last_bs = sizes[-1]
    if last_pos != end_rel:
        raise ValueError("end block not found")
    # Each BGZF block is a complete gzip member: decode it with the gzip
    # wrapper (zlib wbits=31 checks the header, CRC32 and ISIZE itself), which
    # is independent of the build's raw-deflate + manual CRC path. Decoding per
    # member avoids gzip.decompress's quadratic re-slicing on multi-member
    # input; the trailing-garbage check below enforces exact member framing.
    mv = memoryview(buf)
    parts = []
    for bpos, bs in sizes:
        d = zlib.decompressobj(wbits=31)
        parts.append(d.decompress(mv[bpos:bpos + bs]))
        if not d.eof or d.unused_data or d.unconsumed_tail:
            raise ValueError(f"block at {bpos} is not exactly one gzip member")
    text = b"".join(parts)
    del parts
    last_isize = struct.unpack_from("<I", buf, last_pos + last_bs - 4)[0]
    stop = len(text) - last_isize + meta["end_uoffset"]
    body = text[meta["beg_uoffset"]:stop].decode("ascii")
    del text
    if not body.endswith("\n"):
        raise ValueError("body does not end on a newline")
    vals = []
    na = 0
    dup = 0
    rows = 0
    prev = 0
    prev_f = None
    for line in body[:-1].split("\n"):
        f = line.rstrip("\r").split("\t")
        if len(f) != N_COLS or f[COL_CHROM] != CHROM:
            raise ValueError(f"bad row {line[:100]!r}")
        p = int(f[COL_POS])
        if p < prev:
            raise ValueError("unsorted")
        prev = p
        rows += 1
        # rsID fan-out: a row repeating the immediately preceding row's
        # (molecular_trait_id, variant) is a copy; all but the last column
        # (rsid) must match. Non-adjacent copies would surface as a byte
        # mismatch against the build output.
        if prev_f is not None and f[0] == prev_f[0] and f[5] == prev_f[5]:
            if f[:-1] != prev_f[:-1]:
                raise ValueError(f"adjacent duplicate disagrees outside rsid: {line[:100]!r}")
            dup += 1
            continue
        prev_f = f
        if f[COL_PVALUE] == "NA":
            na += 1
            continue
        v = float(f[COL_PVALUE])
        if not (0.0 <= v <= 1.0):
            raise ValueError("p out of range")
        vals.append(v)
    if len(vals) != rows - dup - na:
        raise ValueError("value count != rows - duplicates - NA")
    return struct.pack(f"<{len(vals)}d", *vals), rows, na, dup


def cmd_verify(a: argparse.Namespace) -> None:
    root = Path(a.data_root)
    dl = Path(a.downloads)
    sel = load_selection(Path(a.selection))
    rows = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    stats = json.loads(Path(a.stats).read_text())
    by_qtd = {r["qtd_id"]: r for r in rows}
    if len(by_qtd) != len(rows):
        raise SystemExit("duplicate index rows")
    counts = {}
    for s in sel:
        qtd = s["dataset_id"]
        meta = json.loads((dl / "chr21" / f"{qtd}.chr21.json").read_text())
        payload, nrows, na, dup = verify_decode(dl / "chr21" / f"{qtd}.chr21.bgzf", meta)
        if meta.get("tbi_n_mapped") is not None and nrows != meta["tbi_n_mapped"]:
            raise SystemExit(f"{qtd}: rows {nrows} != TBI n_mapped")
        n = len(payload) // 8
        counts[qtd] = n
        if qtd not in by_qtd:
            continue
        r = by_qtd[qtd]
        path = root / r["sample_path"]
        got = path.read_bytes()
        if got != payload:
            raise SystemExit(f"{qtd}: sample bytes differ from independent decode")
        exp = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
            "value_count": n, "sample_size_bytes": n * 8, "tbi_rows": nrows,
            "na_pvalues_skipped": na, "rsid_duplicate_rows_skipped": dup,
            "sha256": hashlib.sha256(got).hexdigest(),
            "sample_group": s["sample_group"],
        }
        for k, v in exp.items():
            if r.get(k) != v:
                raise SystemExit(f"{qtd}: index field {k}={r.get(k)!r} expected {v!r}")
        vals = struct.unpack(f"<{n}d", got)
        if min(vals) != r["min"] or max(vals) != r["max"]:
            raise SystemExit(f"{qtd}: min/max mismatch")
        distinct = len(set(vals[:200000]))
        if distinct < 1000 or min(vals) == max(vals):
            raise SystemExit(f"{qtd}: degenerate series (distinct={distinct})")
        if n != r["tbi_rows"] - r["rsid_duplicate_rows_skipped"] - r["na_pvalues_skipped"]:
            raise SystemExit(f"{qtd}: value_count != tbi_rows - rsid duplicates - NA")
        if r["zero_pvalues"] != sum(1 for v in vals if v == 0.0):
            raise SystemExit(f"{qtd}: zero_pvalues mismatch")
        if r["pvalues_below_float32_min_normal"] != sum(1 for v in vals if 0.0 < v < FLT_MIN_NORMAL):
            raise SystemExit(f"{qtd}: pvalues_below_float32_min_normal mismatch")
        if r["max"] < 0.9 or r["min"] > 1e-3:
            raise SystemExit(f"{qtd}: implausible p-value span {r['min']}..{r['max']}")
        print(f"{qtd} ok values={n} rsid_dup={dup} na={na} distinct_first200k={distinct}", flush=True)
    dropped = apply_cap(counts)
    if sorted(dropped) != sorted(stats["dropped_for_cap"]):
        raise SystemExit("cap policy mismatch")
    if set(by_qtd) != set(counts) - set(dropped):
        raise SystemExit("index does not hold exactly the non-dropped datasets")
    total = sum(r["sample_size_bytes"] for r in rows)
    if total > PRIMARY_CAP_BYTES or total != stats["total_size_bytes"]:
        raise SystemExit("total size mismatch or over cap")
    if stats["sample_count"] != len(rows):
        raise SystemExit("sample count mismatch")
    for k in ("rsid_duplicate_rows_skipped", "na_pvalues_skipped", "zero_pvalues",
              "pvalues_below_float32_min_normal", "tbi_rows"):
        sk = "total_rows" if k == "tbi_rows" else k
        if stats.get(sk) != sum(r[k] for r in rows):
            raise SystemExit(f"build_stats {sk} != sum of index field {k}")
    if stats["total_values"] != sum(r["value_count"] for r in rows):
        raise SystemExit("build_stats total_values mismatch")
    on_disk = sorted(p.name for p in (Path(a.samples_dir) / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise SystemExit("stray or missing sample files")
    if a.manifest:
        import tomllib
        man = tomllib.loads(Path(a.manifest).read_text())
        ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
        if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
            raise SystemExit(
                f"manifest sample_count/total_size_bytes ({ser['sample_count']}/{ser['total_size_bytes']})"
                f" != realized ({len(rows)}/{total})")
    print(f"verify_ok samples={len(rows)} total_bytes={total} dropped={dropped}")


# --------------------------------------------------------------------------
# Self-test on synthetic data
# --------------------------------------------------------------------------

def make_bgzf_block(payload: bytes) -> bytes:
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    cdata = c.compress(payload) + c.flush()
    bsize = 12 + 6 + len(cdata) + 8
    hdr = b"\x1f\x8b\x08\x04" + b"\0\0\0\0" + b"\0\xff" + struct.pack("<H", 6) + b"BC" + struct.pack("<HH", 2, bsize - 1)
    return hdr + cdata + struct.pack("<II", zlib.crc32(payload) & 0xFFFFFFFF, len(payload))


def cmd_selftest(_a: argparse.Namespace) -> None:
    import random
    rng = random.Random(7)
    hdr = "\t".join(EXPECTED_HEADER) + "\r\n"

    def row(ch, pos, p, gene="ENSG1", rsid="rs1"):
        f = [gene, ch, str(pos), "A", "G", f"chr{ch}_{pos}_A_G", "5", "0.1", p, "0.1", "0.2",
             "SNP", "7", "100", "NA", gene, gene, "1.0", rsid]
        return "\t".join(f) + "\r\n"

    pre = [row("20", 100 + i, "0.5") for i in range(300)]
    mid_vals = []
    mid = []
    n_dup = 0
    for i in range(5000):
        if i % 997 == 3:
            mid.append(row("21", 1000 + i, "NA"))
            continue
        p = "%.6g" % (10 ** -rng.uniform(0, 45))
        mid_vals.append(float(p))
        mid.append(row("21", 1000 + i, p))
        if i % 211 == 5:
            # rsID fan-out copy: same gene/variant, different rsid -> collapsed
            mid.append(row("21", 1000 + i, p, rsid="rs2"))
            n_dup += 1
        if i % 307 == 7:
            # second gene at the same variant: a distinct test, kept
            p2 = "%.6g" % (10 ** -rng.uniform(0, 5))
            mid_vals.append(float(p2))
            mid.append(row("21", 1000 + i, p2, gene="ENSG2"))
    n_mid = len(mid)
    post = [row("22", 50 + i, "0.25") for i in range(300)]
    text = (hdr + "".join(pre + mid + post)).encode()
    # cut into uneven blocks
    blocks = []
    raw_offsets = []
    p = 0
    while p < len(text):
        n = rng.randint(3000, 60000)
        blocks.append(text[p:p + n])
        raw_offsets.append(p)
        p += n
    comp = [make_bgzf_block(b) for b in blocks] + [make_bgzf_block(b"")]
    coffs = []
    c = 0
    for b in comp:
        coffs.append(c)
        c += len(b)
    blob = b"".join(comp)

    def voff(upos):
        for i in range(len(blocks) - 1, -1, -1):
            if raw_offsets[i] <= upos:
                return (coffs[i] << 16) | (upos - raw_offsets[i])
        raise AssertionError

    beg_u = len(hdr) + sum(len(x) for x in pre)
    end_u = beg_u + sum(len(x) for x in mid)
    bv, ev = voff(beg_u), voff(end_u)
    meta = {"fetch_start": bv >> 16, "beg_coffset": bv >> 16, "beg_uoffset": bv & 0xFFFF,
            "end_coffset": ev >> 16, "end_uoffset": ev & 0xFFFF, "tbi_n_mapped": n_mid,
            "fetch_end_inclusive": min((ev >> 16) + MAX_BGZF_BLOCK - 1, len(blob) - 1)}
    rng_bytes = blob[meta["fetch_start"]:meta["fetch_end_inclusive"] + 1]
    with tempfile.TemporaryDirectory() as td:
        rp = Path(td) / "r.bgzf"
        rp.write_bytes(rng_bytes)
        st, _ = decode_range_to_file(rp, meta, Path(td) / "o.f64")
        got = struct.unpack(f"<{st.kept}d", (Path(td) / "o.f64").read_bytes())
        assert list(got) == mid_vals, "build decoder mismatch"
        assert st.na == sum(1 for i in range(5000) if i % 997 == 3) and st.dup == n_dup > 0 and st.rows == n_mid
        payload, rows, na, dup = verify_decode(rp, meta)
        assert payload == (Path(td) / "o.f64").read_bytes() and rows == n_mid and na == st.na
        assert dup == n_dup
        # a duplicate whose pvalue differs from the first copy must be fatal
        bad_mid = list(mid)
        bad_mid.insert(1, row("21", 1000, "0.123457", rsid="rs9"))
        bad_text = (hdr + "".join(bad_mid)).encode()
        bad_blob = b"".join(make_bgzf_block(bad_text[k:k + 40000]) for k in range(0, len(bad_text), 40000))
        bad_blob += make_bgzf_block(b"")
        cpos = 0
        for k in range(0, len(bad_text), 40000):
            cpos += len(make_bgzf_block(bad_text[k:k + 40000]))
        bad_meta = {"fetch_start": 0, "beg_coffset": 0, "beg_uoffset": len(hdr),
                    "end_coffset": cpos, "end_uoffset": 0, "tbi_n_mapped": n_mid + 1,
                    "fetch_end_inclusive": len(bad_blob) - 1}
        bp = Path(td) / "bad.bgzf"
        bp.write_bytes(bad_blob)
        for fn in (lambda: decode_range_to_file(bp, bad_meta, Path(td) / "bad.f64"),
                   lambda: verify_decode(bp, bad_meta)):
            try:
                fn()
                raise AssertionError("conflicting duplicate not detected")
            except ValueError as e:
                assert "disagree" in str(e), e
        # head block check
        hp = Path(td) / "h.bgzf"
        hp.write_bytes(blob[:MAX_BGZF_BLOCK])
        a = argparse.Namespace(file=str(hp))
        cmd_check_head(a)
        # truncated range must fail
        rp.write_bytes(rng_bytes[:-len(rng_bytes) // 3])
        meta2 = dict(meta, fetch_end_inclusive=meta["fetch_start"] + len(rng_bytes) - len(rng_bytes) // 3 - 1)
        try:
            decode_range_to_file(rp, meta2, Path(td) / "o2.f64")
            raise AssertionError("truncation not detected")
        except ValueError:
            pass
    # synthetic TBI with two refs and pseudo-bins
    def ref_block(beg, end, n):
        b = struct.pack("<i", 2)
        b += struct.pack("<Ii", 4681, 1) + struct.pack("<QQ", beg, end)
        b += struct.pack("<Ii", PSEUDO_BIN, 2) + struct.pack("<QQ", beg, end) + struct.pack("<QQ", n, 0)
        b += struct.pack("<i", 1) + struct.pack("<Q", beg)
        return b
    names = b"20\x0021\x00"
    tbi = b"TBI\x01" + struct.pack("<8i", 2, 0, 2, 3, 3, ord("#"), 1, len(names)) + names
    tbi += ref_block(voff(len(hdr)), bv, 300) + ref_block(bv, ev, 5000) + struct.pack("<Q", 0)
    r = tbi_contig_range(gzip.compress(tbi), "21", len(blob))
    assert (r["beg_voff"], r["end_voff"], r["tbi_n_mapped"]) == (bv, ev, 5000)
    assert apply_cap({"a": 60_000_000, "b": 70_000_000, "c": 10}) == ["b"]
    assert apply_cap({"a": 10, "b": 20}) == []
    print("selftest_ok")


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("tbi-range")
    s.add_argument("--tbi", required=True)
    s.add_argument("--chrom", default=CHROM)
    s.add_argument("--file-size", type=int, required=True)
    s.add_argument("--qtd", required=True)
    s.add_argument("--out")
    s = sub.add_parser("check-head")
    s.add_argument("--file", required=True)
    s = sub.add_parser("check-range")
    s.add_argument("--file", required=True)
    s.add_argument("--meta", required=True)
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--data-root", required=True)
        s.add_argument("--downloads", required=True)
        s.add_argument("--selection", required=True)
        s.add_argument("--samples-dir", required=True)
        s.add_argument("--index", required=True)
        s.add_argument("--stats", required=True)
        if name == "verify":
            s.add_argument("--manifest")
    sub.add_parser("selftest")
    a = ap.parse_args()
    {"tbi-range": cmd_tbi_range, "check-head": cmd_check_head, "check-range": cmd_check_range,
     "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
