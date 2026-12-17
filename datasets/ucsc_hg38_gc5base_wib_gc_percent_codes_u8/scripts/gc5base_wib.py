#!/usr/bin/env python3
"""UCSC hg38 gc5Base wiggle table + .wib byte-range helper (pure stdlib).

Subcommands
  plan      parse the pinned wiggle table (hg38.gc5Base.wig.gz), assert that
            the per-sequence .wib ranges tile the whole 619,235,481-byte file,
            assert per-chromosome offset contiguity and genomic ordering, and
            write "chrom start_offset byte_length row_count" for chr1-22, X, Y
            after checking them against the pinned plan
  validate  validate every wiggle block of the downloaded per-chromosome .wib
            byte ranges against its table row
  build     emit one uint8 code sample per main chromosome (its complete .wib
            byte range, verbatim), auxiliary per-block scale/coordinate series,
            the sample index and build statistics

UCSC wiggle encoding (wigEncode; gc5Base: span=5, at most 1024 windows per
block): one byte per 5-bp window, code = trunc(127 * (value - lowerLimit) /
dataRange), 0..127; code 128 = WIG_NO_DATA.  value ~= lowerLimit +
dataRange * code / 127 with value in percent GC.

Missing-value policy: code 128 (WIG_NO_DATA, a window inside a block for which
hgGcPercent produced no value) is KEPT in place as the documented sentinel,
because the sample is the chromosome's .wib byte range copied verbatim.  The
number of 128 bytes in every block must equal count - validCount.  Genomic
stretches with no table row (assembly gaps) are absent from the .wib and are
not emitted or imputed.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import struct
import sys
from pathlib import Path

DATASET_ID = "ucsc_hg38_gc5base_wib_gc_percent_codes_u8"
WIB_FILE = "hg38.gc5Base.wib"
WIB_TOTAL_BYTES = 619235481
TABLE_ROWS = 605224
TABLE_SEQUENCES = 595
SELECTED = [f"chr{i}" for i in range(1, 23)] + ["chrX", "chrY"]
# chrom -> (first .wib offset, byte length, table rows); derived from the pinned table
PINNED_PLAN = {
    "chr1": (0, 46098573, 45023),
    "chr2": (242487572, 48110434, 46986),
    "chr3": (319510408, 39620784, 38696),
    "chr4": (359162271, 37950626, 37068),
    "chr5": (397154838, 36255584, 35409),
    "chr6": (433428959, 34015992, 33223),
    "chr7": (467444951, 31795201, 31054),
    "chr8": (499240152, 28953731, 28280),
    "chr9": (528193883, 24360691, 23803),
    "chr10": (46098573, 26654235, 26036),
    "chr11": (72752808, 26906990, 26280),
    "chr12": (99679861, 26628256, 26008),
    "chr13": (126308117, 19596870, 19141),
    "chr14": (145904987, 18114590, 17693),
    "chr15": (164238098, 16928435, 16535),
    "chr16": (181256182, 16362343, 15982),
    "chr17": (197933081, 16585282, 16200),
    "chr18": (214632078, 16018758, 15645),
    "chr19": (230650836, 11688234, 11416),
    "chr20": (290598006, 12791737, 12497),
    "chr21": (303389743, 8018018, 7846),
    "chr22": (311407761, 7833508, 7662),
    "chrX": (573626853, 30978894, 30258),
    "chrY": (604605747, 5288425, 5173),
}
PINNED_TOTAL = 587556191
PINNED_NO_DATA = 27739
NO_DATA = 128
SPAN = 5
DEFICIT_WINDOW = (0.05, 0.95)  # per-chromosome mean truncation deficit, in code steps
PRIMARY = "gc5base_wib_code_u8"
AUX = {
    "block_lower_limit_f64": ("float", 64, "<d"),
    "block_data_range_f64": ("float", 64, "<d"),
    "block_chrom_start_u32": ("uint", 32, "<I"),
    "block_count_u16": ("uint", 16, "<H"),
}


class Row:
    __slots__ = ("chrom", "start", "end", "name", "count", "offset", "lower", "drange", "valid", "sum")

    def __init__(self, f: list[str]):
        if len(f) != 13:
            raise SystemExit(f"FATAL: table row has {len(f)} columns, expected 13: {f[:4]}")
        self.chrom = f[0]
        self.start = int(f[1])
        self.end = int(f[2])
        self.name = f[3]
        span = int(f[4])
        self.count = int(f[5])
        self.offset = int(f[6])
        wib = f[7]
        self.lower = float(f[8])
        self.drange = float(f[9])
        self.valid = int(f[10])
        self.sum = float(f[11])
        float(f[12])
        if span != SPAN:
            raise SystemExit(f"FATAL: {self.name} span {span} != {SPAN}")
        if wib != WIB_FILE:
            raise SystemExit(f"FATAL: {self.name} points at {wib!r}, expected {WIB_FILE}")
        if not (1 <= self.count <= 1024):
            raise SystemExit(f"FATAL: {self.name} count {self.count} outside 1..1024")
        if self.end - self.start != SPAN * self.count:
            raise SystemExit(f"FATAL: {self.name} end-start != span*count")
        if not (0 <= self.valid <= self.count):
            raise SystemExit(f"FATAL: {self.name} validCount {self.valid} outside 0..count")
        if not (0.0 <= self.lower <= 100.0 and 0.0 <= self.drange and self.lower + self.drange <= 100.0 + 1e-6):
            raise SystemExit(f"FATAL: {self.name} scale lower={self.lower} range={self.drange} outside [0,100] percent")


def load_table(path: Path) -> tuple[dict[str, list[Row]], dict]:
    rows: dict[str, list[Row]] = {}
    nrows = 0
    with gzip.open(path, "rt", encoding="ascii", newline="\n") as fh:
        for line in fh:
            r = Row(line.rstrip("\n").split("\t"))
            rows.setdefault(r.chrom, []).append(r)
            nrows += 1
    return rows, {"rows": nrows, "sequences": len(rows)}


def check_structure(rows: dict[str, list[Row]], meta: dict) -> dict[str, tuple[int, int, int]]:
    if meta["rows"] != TABLE_ROWS or meta["sequences"] != TABLE_SEQUENCES:
        raise SystemExit(f"FATAL: table has {meta['rows']} rows / {meta['sequences']} sequences, "
                         f"expected {TABLE_ROWS} / {TABLE_SEQUENCES}")
    spans = []
    for chrom, rs in rows.items():
        for a, b in zip(rs, rs[1:]):
            if b.offset != a.offset + a.count:
                raise SystemExit(f"FATAL: {chrom} .wib offsets not contiguous at {b.name}")
            if b.start < a.end:
                raise SystemExit(f"FATAL: {chrom} rows not in genomic order / overlapping at {b.name}")
        spans.append((rs[0].offset, rs[-1].offset + rs[-1].count, chrom))
    spans.sort()
    pos = 0
    for a, b, chrom in spans:
        if a != pos:
            raise SystemExit(f"FATAL: .wib ranges do not tile the file at {chrom} ({a} != {pos})")
        pos = b
    if pos != WIB_TOTAL_BYTES:
        raise SystemExit(f"FATAL: .wib ranges end at {pos}, expected {WIB_TOTAL_BYTES}")
    plan = {}
    for chrom in SELECTED:
        rs = rows.get(chrom)
        if not rs:
            raise SystemExit(f"FATAL: {chrom} missing from table")
        got = (rs[0].offset, sum(r.count for r in rs), len(rs))
        if got != PINNED_PLAN[chrom]:
            raise SystemExit(f"FATAL: {chrom} plan {got} != pinned {PINNED_PLAN[chrom]}")
        plan[chrom] = got
    return plan


# Admissible gc5Base window values: percent GC of a 5-bp window with k counted
# (non-N) bases, 100*j/k for k = 1..5 (full windows give 0/20/40/60/80/100).
ADMISSIBLE = sorted({100.0 * j / k for k in range(1, 6) for j in range(k + 1)})
_SNAP_CACHE: dict[tuple[float, float], list[tuple[float, float]]] = {}


def snap_table(lower: float, drange: float) -> list[tuple[float, float]]:
    """Per code 0..127: (snapped value, tolerance).  The code interval
    [lower + drange*c/127, lower + drange*(c+1)/127) usually holds exactly one
    admissible value (tolerance 0); otherwise the interval lower end is used
    and its width is added to the tolerance."""
    key = (lower, drange)
    tab = _SNAP_CACHE.get(key)
    if tab is None:
        tab = []
        step = drange / 127.0
        for c in range(128):
            lo = lower + step * c
            hits = [v for v in ADMISSIBLE if lo - 1e-9 <= v < lo + step - 1e-9]
            tab.append((hits[0], 0.0) if len(hits) == 1 else (lo, step))
        _SNAP_CACHE[key] = tab
    return tab


def validate_block(r: Row, data: bytes) -> tuple[int, float]:
    """Check one block; return (number of 128 bytes, truncation deficit in code steps summed)."""
    if len(data) != r.count:
        raise SystemExit(f"FATAL: {r.name} has {len(data)} bytes, expected {r.count}")
    nod = data.count(NO_DATA)
    if max(data) > NO_DATA:
        raise SystemExit(f"FATAL: {r.name} has a code above 128")
    if nod != r.count - r.valid:
        raise SystemExit(f"FATAL: {r.name} has {nod} no-data bytes, expected count-validCount={r.count - r.valid}")
    csum = sum(data) - NO_DATA * nod
    decoded = r.valid * r.lower + r.drange * csum / 127.0
    step = r.drange / 127.0
    slack = 1e-6 * max(1.0, abs(r.sum)) + 0.06  # sumData printed with limited precision
    # 1) truncation window (generic wigEncode property)
    if not (decoded - slack <= r.sum <= decoded + r.valid * step + slack):
        raise SystemExit(f"FATAL: {r.name} sumData {r.sum} outside truncation window "
                         f"[{decoded}, {decoded + r.valid * step}]")
    # 2) tight check: snap each code to its admissible GC fraction
    tab = snap_table(r.lower, r.drange)
    est = 0.0
    tol = slack
    for c in set(data):
        if c == NO_DATA:
            continue
        n = data.count(c)
        v, t = tab[c]
        est += n * v
        tol += n * t + (n * 0.05 if abs(v / 20.0 - round(v / 20.0)) > 1e-9 else 0.0)
    if abs(est - r.sum) > tol:
        raise SystemExit(f"FATAL: {r.name} sumData {r.sum} != snapped GC sum {est:.3f} (tolerance {tol:.3f})")
    deficit = (r.sum - decoded) / step if step > 0 else 0.0
    return nod, deficit


def read_chrom_range(wib_dir: Path, chrom: str) -> bytes:
    path = wib_dir / f"{chrom}.wib.bin"
    data = path.read_bytes()
    if len(data) != PINNED_PLAN[chrom][1]:
        raise SystemExit(f"FATAL: {path} is {len(data)} bytes, expected {PINNED_PLAN[chrom][1]}")
    return data


def validate_all(rows: dict[str, list[Row]], wib_dir: Path) -> dict:
    report = {"chromosomes": {}}
    total_nod = 0
    for chrom in SELECTED:
        data = read_chrom_range(wib_dir, chrom)
        base = PINNED_PLAN[chrom][0]
        nod_c = 0
        dsum = 0.0
        valid_c = 0
        for r in rows[chrom]:
            nod, deficit = validate_block(r, data[r.offset - base:r.offset - base + r.count])
            nod_c += nod
            dsum += deficit
            valid_c += r.valid
        mean_def = dsum / valid_c
        if not (DEFICIT_WINDOW[0] <= mean_def <= DEFICIT_WINDOW[1]):
            raise SystemExit(f"FATAL: {chrom} mean truncation deficit {mean_def:.3f} code steps outside {DEFICIT_WINDOW}")
        report["chromosomes"][chrom] = {"blocks": len(rows[chrom]), "codes": len(data), "no_data": nod_c,
                                        "mean_truncation_deficit_steps": round(mean_def, 4)}
        total_nod += nod_c
        print(f"validated {chrom} blocks={len(rows[chrom])} codes={len(data)} no_data={nod_c} deficit={mean_def:.3f}",
              flush=True)
    if total_nod != PINNED_NO_DATA:
        raise SystemExit(f"FATAL: total no-data bytes {total_nod} != pinned {PINNED_NO_DATA}")
    report["no_data_total"] = total_nod
    report["codes_total"] = sum(v["codes"] for v in report["chromosomes"].values())
    if report["codes_total"] != PINNED_TOTAL:
        raise SystemExit(f"FATAL: total codes {report['codes_total']} != pinned {PINNED_TOTAL}")
    return report


def cmd_plan(a) -> int:
    rows, meta = load_table(Path(a.table))
    plan = check_structure(rows, meta)
    with open(a.out, "w", encoding="ascii") as fh:
        for chrom in SELECTED:
            o, n, k = plan[chrom]
            fh.write(f"{chrom} {o} {n} {k}\n")
    print(f"plan_ok rows={meta['rows']} sequences={meta['sequences']} selected_bytes={sum(v[1] for v in plan.values())}")
    return 0


def cmd_validate(a) -> int:
    rows, meta = load_table(Path(a.table))
    check_structure(rows, meta)
    report = validate_all(rows, Path(a.wib_dir))
    Path(a.out).write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"validate_ok codes={report['codes_total']} no_data={report['no_data_total']}")
    return 0


def cmd_build(a) -> int:
    rows, meta = load_table(Path(a.table))
    check_structure(rows, meta)
    wib_dir = Path(a.wib_dir)
    samples_dir = Path(a.samples_dir)
    data_root = Path(a.data_root)
    for sid in [PRIMARY, *AUX]:
        (samples_dir / sid).mkdir(parents=True, exist_ok=True)
    hist = [0] * 256
    stats = {"chromosomes": {}, "dataset_id": DATASET_ID}
    total_nod = 0
    index_rows = []
    for chrom in SELECTED:
        data = read_chrom_range(wib_dir, chrom)
        base = PINNED_PLAN[chrom][0]
        rs = rows[chrom]
        nod_c = 0
        dsum = 0.0
        valid_c = 0
        for r in rs:
            nod, deficit = validate_block(r, data[r.offset - base:r.offset - base + r.count])
            nod_c += nod
            dsum += deficit
            valid_c += r.valid
        mean_def = dsum / valid_c
        if not (DEFICIT_WINDOW[0] <= mean_def <= DEFICIT_WINDOW[1]):
            raise SystemExit(f"FATAL: {chrom} mean truncation deficit {mean_def:.3f} outside {DEFICIT_WINDOW}")
        total_nod += nod_c
        chist = [data.count(bytes([c])) for c in range(256)]
        if sum(chist) != len(data):
            raise SystemExit("FATAL: histogram mismatch")
        for c in range(256):
            hist[c] += chist[c]
        distinct = sum(1 for c in range(256) if chist[c])
        if distinct < 2:
            raise SystemExit(f"FATAL: {chrom} sample is constant")
        mode_share = max(chist) / len(data)
        out = samples_dir / PRIMARY / f"{chrom}.bin"
        out.write_bytes(data)
        present = [c for c in range(256) if chist[c]]
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": PRIMARY, "role": "primary",
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
            "chrom": chrom, "chrom_start": rs[0].start, "chrom_end": rs[-1].end,
            "blocks": len(rs), "wib_offset": base, "no_data_count": nod_c,
            "min": present[0], "max": present[-1], "distinct_codes": distinct,
            "mode_share": round(mode_share, 6),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
        aux_vals = {
            "block_lower_limit_f64": [r.lower for r in rs],
            "block_data_range_f64": [r.drange for r in rs],
            "block_chrom_start_u32": [r.start for r in rs],
            "block_count_u16": [r.count for r in rs],
        }
        for sid, (kind, width, fmt) in AUX.items():
            vals = aux_vals[sid]
            blob = struct.pack("<" + fmt[1] * len(vals), *vals)
            p = samples_dir / sid / f"{chrom}.bin"
            p.write_bytes(blob)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "role": "auxiliary",
                "sample_path": str(p.relative_to(data_root)),
                "numeric_kind": kind, "bit_width": width, "endianness": "little",
                "element_size_bytes": width // 8, "sample_size_bytes": len(blob), "value_count": len(vals),
                "chrom": chrom, "min": min(vals), "max": max(vals),
                "sha256": hashlib.sha256(blob).hexdigest(),
            })
        stats["chromosomes"][chrom] = {
            "codes": len(data), "blocks": len(rs), "no_data": nod_c, "distinct_codes": distinct,
            "mode_share": round(mode_share, 6), "mean_truncation_deficit_steps": round(mean_def, 4),
            "inter_row_gaps": sum(1 for x, y in zip(rs, rs[1:]) if y.start != x.end),
        }
        print(f"built {chrom} codes={len(data)} blocks={len(rs)} no_data={nod_c} distinct={distinct} "
              f"mode_share={mode_share:.4f}", flush=True)
    total = sum(hist)
    if total != PINNED_TOTAL or total_nod != PINNED_NO_DATA:
        raise SystemExit(f"FATAL: totals {total}/{total_nod} != pinned {PINNED_TOTAL}/{PINNED_NO_DATA}")
    stats["codes_total"] = total
    stats["no_data_total"] = total_nod
    stats["code_histogram"] = {str(c): hist[c] for c in range(256) if hist[c]}
    stats["mode_share"] = round(max(hist) / total, 6)
    stats["fill_warning_ge_0_80"] = max(hist) / total >= 0.80
    with open(a.index, "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    Path(a.stats).write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_ok samples={len(SELECTED)} codes={total} no_data={total_nod} mode_share={stats['mode_share']}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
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
    a = ap.parse_args()
    return {"plan": cmd_plan, "validate": cmd_validate, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
