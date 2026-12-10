#!/usr/bin/env python3
"""UCSC hg38 phyloP100way wiggle table + .wib byte-range helper (pure stdlib).

Subcommands
  plan      parse the wiggle table, assert per-chromosome offset contiguity,
            print "chrom start_offset byte_length row_count" for the selected
            chromosomes and check them against the pinned plan
  validate  validate every wiggle block of the downloaded per-chromosome
            .wib byte ranges against its table row
  build     emit one uint8 code sample per contiguous aligned region, plus
            auxiliary per-block scale/coordinate series and the sample index

The UCSC wiggle encoding (span=1, at most 1024 bases per block) stores one
byte per base: code = trunc(127 * (value - lowerLimit) / dataRange), 0..127,
and 128 = WIG_NO_DATA.  score ~= lowerLimit + dataRange * code / 127.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import struct
import sys
from pathlib import Path

DATASET_ID = "ucsc_hg38_phylop100way_wib_conservation_codes_u8"
WIB_FILE = "/gbdb/hg38/multiz100way/phyloP100way.wib"
WIB_TOTAL_BYTES = 2944991967
SELECTED = ["chr17", "chr18", "chr19", "chr20", "chr21", "chr22"]
# chrom -> (first .wib offset, byte length, table rows); derived from the pinned table
PINNED_PLAN = {
    "chr17": (978515987, 78332403, 77106),
    "chr18": (1066226946, 74114020, 72799),
    "chr19": (1141956490, 54393750, 53723),
    "chr20": (1448750926, 60410078, 59467),
    "chr21": (1509643809, 37211610, 36620),
    "chr22": (1547690194, 36218018, 35773),
}
MIN_REGION_BASES = 1000
NO_DATA = 128
PRIMARY = "phylop100way_wib_code_u8"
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
            lo, hi = coverage.get(chrom, (off, off))
            coverage[chrom] = (min(lo, off), max(hi, off + cnt))
            if chroms is None or chrom in chroms:
                rows.setdefault(chrom, []).append(Row(f))
    for chrom in rows:
        rows[chrom].sort(key=lambda r: r.offset)
    return rows, {"rows": nrows, "coverage": coverage}


def check_chrom(chrom: str, rows: list[Row]) -> None:
    prev = None
    for r in rows:
        if not (1 <= r.count <= 1024):
            raise SystemExit(f"{r.name}: count {r.count} outside 1..1024")
        if r.end - r.start != r.count:
            raise SystemExit(f"{r.name}: chromEnd-chromStart {r.end - r.start} != count {r.count}")
        if r.valid != r.count:
            raise SystemExit(f"{r.name}: validCount {r.valid} != count {r.count} (no-data bases present)")
        if r.drange < 0:
            raise SystemExit(f"{r.name}: negative dataRange")
        if prev is not None:
            if r.offset != prev.offset + prev.count:
                raise SystemExit(f"{chrom}: .wib offsets not contiguous at {r.name}")
            if r.start < prev.end:
                raise SystemExit(f"{chrom}: genomic order broken at {r.name}")
        prev = r


def regions(rows: list[Row]) -> list[list[Row]]:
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


def validate_block(r: Row, b: bytes) -> tuple[float, float]:
    """Return (deficit, step) after asserting the block matches its table row."""
    if len(b) != r.count:
        raise SystemExit(f"{r.name}: got {len(b)} bytes, expected {r.count}")
    mx = max(b)
    if mx > NO_DATA:
        raise SystemExit(f"{r.name}: code {mx} > 128")
    if b.count(NO_DATA) != r.count - r.valid:
        raise SystemExit(f"{r.name}: WIG_NO_DATA count disagrees with validCount")
    step = r.drange / 127.0
    rec = r.count * r.lower + step * sum(b)
    deficit = r.sum - rec
    tol = 0.002 * r.count + 1e-5 * abs(r.sum) + 0.02 * r.count * step + 1e-6
    if deficit < -tol or deficit > r.count * step + tol:
        raise SystemExit(
            f"{r.name}: reconstructed sum {rec:.4f} vs sumData {r.sum} outside truncation window "
            f"[0, {r.count * step:.4f}] +- {tol:.4f}"
        )
    return deficit, step


def cmd_plan(args: argparse.Namespace) -> None:
    rows, meta = load_table(Path(args.table), set(SELECTED))
    cov = meta["coverage"]
    # whole-file coverage: every chromosome's range is disjoint and they tile the .wib exactly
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
    print(f"# table_rows={meta['rows']} chromosomes={len(cov)} wib_bytes_covered={pos}", file=sys.stderr)
    Path(args.out).write_text("\n".join(lines) + "\n", encoding="ascii")
    print("\n".join(lines))


def cmd_validate(args: argparse.Namespace) -> None:
    rows, _ = load_table(Path(args.table), set(SELECTED))
    report = {}
    for chrom in SELECTED:
        rs = rows[chrom]
        check_chrom(chrom, rs)
        data = Path(args.wib_dir, f"{chrom}.wib.bin").read_bytes()
        base = rs[0].offset
        if len(data) != PINNED_PLAN[chrom][1]:
            raise SystemExit(f"{chrom}: range file has {len(data)} bytes, expected {PINNED_PLAN[chrom][1]}")
        def_sum = 0.0
        step_n = 0.0
        zero_range_nonzero = 0
        for r in rs:
            b = data[r.offset - base : r.offset - base + r.count]
            deficit, step = validate_block(r, b)
            if step > 0:
                def_sum += deficit / step
                step_n += r.count
            elif max(b) != 0:
                zero_range_nonzero += 1
        mean_frac = def_sum / step_n
        if not (0.2 <= mean_frac <= 0.8):
            raise SystemExit(f"{chrom}: mean truncation deficit {mean_frac:.3f} code steps outside [0.2, 0.8]")
        report[chrom] = {
            "blocks": len(rs),
            "bytes": len(data),
            "mean_truncation_deficit_code_steps": round(mean_frac, 4),
            "zero_range_blocks_with_nonzero_codes": zero_range_nonzero,
        }
        print(f"validated {chrom} blocks={len(rs)} bytes={len(data)} mean_deficit_steps={mean_frac:.4f} "
              f"zero_range_nonzero={zero_range_nonzero}")
    Path(args.out).write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="ascii")


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    samples_root = Path(args.samples_dir)
    rows, _ = load_table(Path(args.table), set(SELECTED))
    index_rows = []
    stats = {"chromosomes": {}, "dropped_regions": 0, "dropped_bases": 0, "code_histogram": [0] * 129}
    for sid in [PRIMARY, *AUX]:
        (samples_root / sid).mkdir(parents=True, exist_ok=True)
    for chrom in SELECTED:
        rs = rows[chrom]
        check_chrom(chrom, rs)
        data = Path(args.wib_dir, f"{chrom}.wib.bin").read_bytes()
        if len(data) != PINNED_PLAN[chrom][1]:
            raise SystemExit(f"{chrom}: range file size mismatch")
        base = rs[0].offset
        kept = dropped = 0
        for reg in regions(rs):
            n = sum(r.count for r in reg)
            if n < MIN_REGION_BASES:
                stats["dropped_regions"] += 1
                stats["dropped_bases"] += n
                dropped += 1
                continue
            kept += 1
            parts = []
            for r in reg:
                b = data[r.offset - base : r.offset - base + r.count]
                validate_block(r, b)
                parts.append(b)
            codes = b"".join(parts)
            if len(codes) != n or codes.count(NO_DATA):
                raise SystemExit(f"{chrom}:{reg[0].start}: unexpected region content")
            hist = stats["code_histogram"]
            for c, k in enumerate(_histogram(codes)):
                hist[c] += k
            stem = f"{chrom}_{reg[0].start:09d}_{reg[-1].end:09d}"
            series_payloads = {
                PRIMARY: codes,
                "block_lower_limit_f64": struct.pack(f"<{len(reg)}d", *[r.lower for r in reg]),
                "block_data_range_f64": struct.pack(f"<{len(reg)}d", *[r.drange for r in reg]),
                "block_chrom_start_u32": struct.pack(f"<{len(reg)}I", *[r.start for r in reg]),
                "block_count_u16": struct.pack(f"<{len(reg)}H", *[r.count for r in reg]),
            }
            for sid, payload in series_payloads.items():
                path = samples_root / sid / f"{stem}.bin"
                path.write_bytes(payload)
                if sid == PRIMARY:
                    kind, width, fmt = "uint", 8, "<B"
                    vmin, vmax = min(codes), max(codes)
                else:
                    kind, width, fmt = AUX[sid]
                    vals = struct.unpack(f"<{len(reg)}{fmt[1]}", payload)
                    vmin, vmax = min(vals), max(vals)
                esz = width // 8
                index_rows.append({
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
                    "chrom_start": reg[0].start,
                    "chrom_end": reg[-1].end,
                    "block_count": len(reg),
                    "min": vmin,
                    "max": vmax,
                    "sha256": hashlib.sha256(payload).hexdigest(),
                })
        stats["chromosomes"][chrom] = {"regions_kept": kept, "regions_dropped": dropped, "blocks": len(rs)}
        print(f"built {chrom} regions_kept={kept} regions_dropped_lt{MIN_REGION_BASES}={dropped}")
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    prim = [r for r in index_rows if r["series_id"] == PRIMARY]
    counts = sorted(r["value_count"] for r in prim)
    stats["primary_samples"] = len(prim)
    stats["primary_bytes"] = sum(counts)
    stats["primary_median_values"] = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    for sid in AUX:
        rs_ = [r for r in index_rows if r["series_id"] == sid]
        stats[f"{sid}_bytes"] = sum(r["sample_size_bytes"] for r in rs_)
    hist = stats["code_histogram"]
    total = sum(hist)
    mode = max(range(129), key=lambda c: hist[c])
    stats["mode_code"] = mode
    stats["mode_share"] = round(hist[mode] / total, 6)
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="ascii")
    print(json.dumps({k: v for k, v in stats.items() if k not in ("code_histogram", "chromosomes")}, sort_keys=True))


def _histogram(b: bytes) -> list[int]:
    return [b.count(bytes([c])) for c in range(129)]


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
