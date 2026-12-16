#!/usr/bin/env python3
"""UCSC hg38 phastCons100way wiggle table + .wib byte-range helper (pure stdlib).

Subcommands
  plan      parse the wiggle table, assert that the per-sequence .wib ranges
            tile the whole file, assert per-chromosome offset contiguity, and
            write "chrom start_offset byte_length row_count" for the selected
            chromosomes after checking them against the pinned plan
  validate  validate every wiggle block of the downloaded per-chromosome
            .wib byte ranges against its table row
  build     emit one uint8 code sample per contiguous aligned region, plus
            auxiliary per-block scale/coordinate series and the sample index

UCSC wiggle encoding (wigEncode, span=1, at most 1024 bases per block): one
byte per base, code = trunc(127 * (value - lowerLimit) / dataRange), 0..127;
code 128 = WIG_NO_DATA.  value ~= lowerLimit + dataRange * code / 127.

Missing-value policy: a code-128 byte is never emitted.  A region is split at
every run of 128 bytes; each piece is then subject to the same >=1000-base
and non-constant rules.  In the pinned table validCount == count on every row,
so the split never fires in practice; the number of 128 bytes seen is still
counted and reported.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import struct
import sys
from pathlib import Path

DATASET_ID = "ucsc_hg38_phastcons100way_wib_conservation_codes_u8"
WIB_FILE = "/gbdb/hg38/multiz100way/phastCons100way.wib"
WIB_TOTAL_BYTES = 2944992024
SELECTED = ["chr15", "chr16", "chr17", "chr18", "chr19", "chr20", "chr21", "chr22"]
# chrom -> (first .wib offset, byte length, table rows); derived from the pinned table
PINNED_PLAN = {
    "chr15": (806133642, 81274967, 79899),
    "chr16": (895145275, 78760239, 77541),
    "chr17": (978515987, 78332403, 77073),
    "chr18": (1066226946, 74114021, 72761),
    "chr19": (1141956491, 54393750, 53696),
    "chr20": (1448750927, 60410078, 59439),
    "chr21": (1509643810, 37211610, 36607),
    "chr22": (1547690195, 36218018, 35759),
}
MIN_REGION_BASES = 1000
NO_DATA = 128
DEFICIT_WINDOW = (0.1, 0.9)  # per-chromosome mean truncation deficit, in code steps
PRIMARY = "phastcons100way_wib_code_u8"
AUX = {
    "block_lower_limit_f64": ("float", 64, "<d"),
    "block_data_range_f64": ("float", 64, "<d"),
    "block_chrom_start_u32": ("uint", 32, "<I"),
    "block_count_u16": ("uint", 16, "<H"),
}


class Row:
    __slots__ = ("chrom", "start", "end", "name", "count", "offset", "lower", "drange", "valid", "sum")

    def __init__(self, f: list[str]):
        self.chrom = f[1]
        self.start = int(f[2])
        self.end = int(f[3])
        self.name = f[4]
        self.count = int(f[6])
        self.offset = int(f[7])
        self.lower = float(f[9])
        self.drange = float(f[10])
        self.valid = int(f[11])
        self.sum = float(f[12])


def load_table(path: Path, chroms: set[str] | None) -> tuple[dict[str, list[Row]], dict]:
    rows: dict[str, list[Row]] = {}
    coverage: dict[str, tuple[int, int]] = {}
    nrows = 0
    invalid_rows = 0
    with gzip.open(path, "rt", encoding="ascii") as fh:
        for line in fh:
            f = line.rstrip("\n").split("\t")
            if len(f) != 14:
                raise SystemExit(f"table row has {len(f)} columns, expected 14: {line[:120]!r}")
            nrows += 1
            if f[5] != "1":
                raise SystemExit(f"unexpected span {f[5]} in row {f[4]}")
            if f[8] != WIB_FILE:
                raise SystemExit(f"unexpected wib file {f[8]} in row {f[4]}")
            chrom = f[1]
            off, cnt = int(f[7]), int(f[6])
            if int(f[11]) != cnt:
                invalid_rows += 1
            lo, hi = coverage.get(chrom, (off, off))
            coverage[chrom] = (min(lo, off), max(hi, off + cnt))
            if chroms is None or chrom in chroms:
                rows.setdefault(chrom, []).append(Row(f))
    for chrom in rows:
        rows[chrom].sort(key=lambda r: r.offset)
    return rows, {"rows": nrows, "coverage": coverage, "rows_with_no_data": invalid_rows}


def check_chrom(chrom: str, rows: list[Row]) -> None:
    prev = None
    for r in rows:
        if not (1 <= r.count <= 1024):
            raise SystemExit(f"{r.name}: count {r.count} outside 1..1024")
        if r.end - r.start != r.count:
            raise SystemExit(f"{r.name}: chromEnd-chromStart {r.end - r.start} != count {r.count}")
        if not (0 <= r.valid <= r.count):
            raise SystemExit(f"{r.name}: validCount {r.valid} outside 0..count")
        if r.drange < 0 or r.lower < 0 or r.lower + r.drange > 1.0 + 1e-9:
            # phastCons posteriors live in [0, 1]
            raise SystemExit(f"{r.name}: lowerLimit {r.lower} / dataRange {r.drange} outside the [0,1] posterior range")
        if prev is not None:
            if r.offset != prev.offset + prev.count:
                raise SystemExit(f"{chrom}: .wib offsets not contiguous at {r.name}")
            if r.start < prev.end:
                raise SystemExit(f"{chrom}: genomic order broken at {r.name}")
        prev = r


def regions(rows: list[Row]) -> list[list[Row]]:
    """Maximal runs of rows contiguous in the genome (chromEnd == next chromStart) and in the .wib."""
    out: list[list[Row]] = []
    cur: list[Row] = []
    for r in rows:
        if cur and r.start == cur[-1].end and r.offset == cur[-1].offset + cur[-1].count:
            cur.append(r)
        else:
            if cur:
                out.append(cur)
            cur = [r]
    if cur:
        out.append(cur)
    return out


def split_no_data(codes: bytes) -> list[tuple[int, int]]:
    """Half-open [i, j) runs of codes containing no WIG_NO_DATA byte."""
    out = []
    i = 0
    n = len(codes)
    while i < n:
        if codes[i] == NO_DATA:
            i += 1
            continue
        j = codes.find(NO_DATA, i)
        if j < 0:
            j = n
        out.append((i, j))
        i = j
    return out


def validate_block(r: Row, b: bytes) -> tuple[float, float, int]:
    """Assert the block matches its table row; return (deficit, step, valid_bases)."""
    if len(b) != r.count:
        raise SystemExit(f"{r.name}: got {len(b)} bytes, expected {r.count}")
    mx = max(b)
    if mx > NO_DATA:
        raise SystemExit(f"{r.name}: code {mx} > 128")
    nd = b.count(NO_DATA)
    if nd != r.count - r.valid:
        raise SystemExit(f"{r.name}: {nd} WIG_NO_DATA bytes disagree with validCount {r.valid}/{r.count}")
    step = r.drange / 127.0
    total = sum(b) - NO_DATA * nd
    rec = r.valid * r.lower + step * total
    deficit = r.sum - rec
    tol = 0.002 * r.valid + 1e-5 * abs(r.sum) + 0.02 * r.valid * step + 1e-6
    if deficit < -tol or deficit > r.valid * step + tol:
        raise SystemExit(
            f"{r.name}: reconstructed sum {rec:.4f} vs sumData {r.sum} outside truncation window "
            f"[0, {r.valid * step:.4f}] +- {tol:.4f}"
        )
    return deficit, step, r.valid


def cmd_plan(args: argparse.Namespace) -> None:
    rows, meta = load_table(Path(args.table), set(SELECTED))
    cov = meta["coverage"]
    spans = sorted(cov.values())
    pos = 0
    for lo, hi in spans:
        if lo != pos:
            raise SystemExit(f"table chromosome ranges do not tile the .wib at offset {pos}")
        pos = hi
    if pos != WIB_TOTAL_BYTES:
        raise SystemExit(f"table covers {pos} bytes, .wib has {WIB_TOTAL_BYTES}")
    lines = []
    for chrom in SELECTED:
        rs = rows.get(chrom) or []
        if not rs:
            raise SystemExit(f"no rows for {chrom}")
        check_chrom(chrom, rs)
        first = rs[0].offset
        length = rs[-1].offset + rs[-1].count - first
        got = (first, length, len(rs))
        if got != PINNED_PLAN[chrom]:
            raise SystemExit(f"{chrom}: table plan {got} != pinned {PINNED_PLAN[chrom]}")
        lines.append(f"{chrom} {first} {length} {len(rs)}")
    print(f"# table_rows={meta['rows']} chromosomes={len(cov)} wib_bytes_covered={pos} "
          f"rows_with_no_data={meta['rows_with_no_data']}", file=sys.stderr)
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="ascii")
    print("\n".join(lines))


def _read_range(wib_dir: str, chrom: str) -> bytes:
    data = Path(wib_dir, f"{chrom}.wib.bin").read_bytes()
    if len(data) != PINNED_PLAN[chrom][1]:
        raise SystemExit(f"{chrom}: range file has {len(data)} bytes, expected {PINNED_PLAN[chrom][1]}")
    return data


def cmd_validate(args: argparse.Namespace) -> None:
    rows, _ = load_table(Path(args.table), set(SELECTED))
    report = {}
    for chrom in SELECTED:
        rs = rows[chrom]
        check_chrom(chrom, rs)
        data = _read_range(args.wib_dir, chrom)
        base = rs[0].offset
        def_sum = 0.0
        step_n = 0
        zero_range_nonzero = 0
        no_data = 0
        for r in rs:
            b = data[r.offset - base : r.offset - base + r.count]
            deficit, step, valid = validate_block(r, b)
            no_data += r.count - valid
            if step > 0:
                def_sum += deficit / step
                step_n += valid
            elif any(c not in (0, NO_DATA) for c in b):
                zero_range_nonzero += 1
        mean_frac = def_sum / step_n
        if not (DEFICIT_WINDOW[0] <= mean_frac <= DEFICIT_WINDOW[1]):
            raise SystemExit(f"{chrom}: mean truncation deficit {mean_frac:.3f} code steps outside {DEFICIT_WINDOW}")
        report[chrom] = {
            "blocks": len(rs),
            "bytes": len(data),
            "no_data_bytes": no_data,
            "mean_truncation_deficit_code_steps": round(mean_frac, 4),
            "zero_range_blocks_with_nonzero_codes": zero_range_nonzero,
        }
        print(f"validated {chrom} blocks={len(rs)} bytes={len(data)} no_data={no_data} "
              f"mean_deficit_steps={mean_frac:.4f} zero_range_nonzero={zero_range_nonzero}")
    Path(args.out).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="ascii")


def _histogram(b: bytes) -> list[int]:
    return [b.count(bytes([c])) for c in range(129)]


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    samples_root = Path(args.samples_dir)
    rows, _ = load_table(Path(args.table), set(SELECTED))
    index_rows = []
    hist = [0] * 129
    stats = {
        "chromosomes": {},
        "dropped_short_pieces": 0,
        "dropped_short_bases": 0,
        "dropped_constant_pieces": 0,
        "dropped_constant_bases": 0,
        "no_data_bytes_seen": 0,
        "no_data_splits": 0,
    }
    for sid in [PRIMARY, *AUX]:
        (samples_root / sid).mkdir(parents=True, exist_ok=True)
    for chrom in SELECTED:
        rs = rows[chrom]
        check_chrom(chrom, rs)
        data = _read_range(args.wib_dir, chrom)
        base = rs[0].offset
        kept = 0
        chrom_hist = [0] * 129
        for reg in regions(rs):
            parts = []
            for r in reg:
                b = data[r.offset - base : r.offset - base + r.count]
                validate_block(r, b)
                parts.append(b)
            codes = b"".join(parts)
            nd = codes.count(NO_DATA)
            stats["no_data_bytes_seen"] += nd
            pieces = split_no_data(codes)
            if nd:
                stats["no_data_splits"] += max(0, len(pieces) - 1)
            rstart = reg[0].start
            for i, j in pieces:
                piece = codes[i:j]
                if len(piece) < MIN_REGION_BASES:
                    stats["dropped_short_pieces"] += 1
                    stats["dropped_short_bases"] += len(piece)
                    continue
                if min(piece) == max(piece):
                    stats["dropped_constant_pieces"] += 1
                    stats["dropped_constant_bases"] += len(piece)
                    continue
                kept += 1
                pstart, pend = rstart + i, rstart + j
                blocks = [r for r in reg if r.start < pend and r.end > pstart]
                h = _histogram(piece)
                for c in range(129):
                    hist[c] += h[c]
                    chrom_hist[c] += h[c]
                stem = f"{chrom}_{pstart:09d}_{pend:09d}"
                payloads = {
                    PRIMARY: piece,
                    "block_lower_limit_f64": struct.pack(f"<{len(blocks)}d", *[r.lower for r in blocks]),
                    "block_data_range_f64": struct.pack(f"<{len(blocks)}d", *[r.drange for r in blocks]),
                    "block_chrom_start_u32": struct.pack(f"<{len(blocks)}I", *[r.start for r in blocks]),
                    "block_count_u16": struct.pack(f"<{len(blocks)}H", *[r.count for r in blocks]),
                }
                for sid, payload in payloads.items():
                    path = samples_root / sid / f"{stem}.bin"
                    path.write_bytes(payload)
                    if sid == PRIMARY:
                        kind, width = "uint", 8
                        vals = piece
                    else:
                        kind, width, fmt = AUX[sid]
                        vals = struct.unpack(f"<{len(blocks)}{fmt[1]}", payload)
                    esz = width // 8
                    row = {
                        "dataset_id": DATASET_ID,
                        "series_id": sid,
                        "role": "primary" if sid == PRIMARY else "auxiliary",
                        "sample_path": str(path.relative_to(data_root)),
                        "numeric_kind": kind,
                        "bit_width": width,
                        "endianness": "little",
                        "element_size_bytes": esz,
                        "sample_size_bytes": len(payload),
                        "value_count": len(payload) // esz,
                        "chrom": chrom,
                        "chrom_start": pstart,
                        "chrom_end": pend,
                        "block_count": len(blocks),
                        "min": min(vals),
                        "max": max(vals),
                        "sha256": hashlib.sha256(payload).hexdigest(),
                    }
                    if sid == PRIMARY:
                        row["code0_fraction"] = round(h[0] / len(piece), 6)
                        row["code127_fraction"] = round(h[127] / len(piece), 6)
                    index_rows.append(row)
        ctot = sum(chrom_hist)
        stats["chromosomes"][chrom] = {
            "regions_kept": kept,
            "blocks": len(rs),
            "bases_kept": ctot,
            "code0_fraction": round(chrom_hist[0] / ctot, 6) if ctot else None,
        }
        print(f"built {chrom} samples={kept} bases={ctot} code0_fraction={stats['chromosomes'][chrom]['code0_fraction']}")
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    prim = [r for r in index_rows if r["series_id"] == PRIMARY]
    counts = sorted(r["value_count"] for r in prim)
    m = len(counts)
    total = sum(hist)
    mode = max(range(129), key=lambda c: hist[c])
    z = sorted(r["code0_fraction"] for r in prim)
    stats.update({
        "primary_samples": m,
        "primary_bytes": sum(counts),
        "primary_median_values": counts[m // 2] if m % 2 else (counts[m // 2 - 1] + counts[m // 2]) / 2,
        "primary_min_values": counts[0],
        "primary_max_values": counts[-1],
        "code_histogram": hist,
        "distinct_codes": sum(1 for c in hist if c),
        "mode_code": mode,
        "mode_share": round(hist[mode] / total, 6),
        "fill_warning_ge_0_80": hist[mode] / total >= 0.80,
        "code0_fraction_overall": round(hist[0] / total, 6),
        "code127_fraction_overall": round(hist[127] / total, 6),
        "code0_fraction_per_sample_min_median_max": [z[0], z[m // 2], z[-1]],
        "samples_with_code0_fraction_ge_0_80": sum(1 for v in z if v >= 0.80),
    })
    for sid in AUX:
        stats[f"{sid}_bytes"] = sum(r["sample_size_bytes"] for r in index_rows if r["series_id"] == sid)
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="ascii")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("code_histogram", "chromosomes")}, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--table", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--table", required=True)
    p.add_argument("--wib-dir", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("build")
    p.add_argument("--table", required=True)
    p.add_argument("--wib-dir", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"plan": cmd_plan, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
