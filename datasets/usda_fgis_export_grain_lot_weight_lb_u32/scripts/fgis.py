#!/usr/bin/env python3
"""Build and verify the FGIS export-grain lot-weight (Pounds) uint32 samples.

Pure standard library. ``build`` parses every pinned CYyyyy.csv with
``csv.reader``. ``verify`` re-derives every sample with an independent
regex-based field tokenizer (no ``csv`` module), recomputes the same
missing-value and year-drop policy, and compares bytes and statistics.

Policy (shared by build and verify; constants below):
  * Header names are stripped of surrounding spaces (the source writes e.g.
    '"HT" ,'); the 'Pounds' column is located by name in every file.
  * Every data row must have exactly as many fields as the header (fatal).
  * Pounds blank after strip -> missing (row excluded, counted).
  * Pounds all-zero digits -> missing (row excluded, counted): a certificate
    with no recorded weight is not a lot weight.
  * Pounds anything other than ASCII digits -> fatal. Value > 2^32-1 -> fatal.
  * Unit check: 'Metric Ton' is FGIS's own conversion of Pounds; where it is
    present it must satisfy |MT - Pounds/2204.6226| <= 1. A year whose
    retained rows fail this check on more than 1% of checked rows, or where
    fewer than half of retained rows can be checked, is dropped as possibly
    rescaled.
  * A year with more than 5% missing Pounds, or fewer than 1,000 retained
    rows, is dropped. Dropped years are recorded in ingest_stats.json.
  * Retained values are written in native file order as little-endian uint32,
    one sample per calendar-year file.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "usda_fgis_export_grain_lot_weight_lb_u32"
SERIES_ID = "usda_fgis_export_grain_lot_weight_lb_u32"
LB_PER_TONNE = 2204.6226
MAX_MISSING_FRAC = 0.05
MAX_MT_MISMATCH_FRAC = 0.01
MIN_MT_CHECKED_FRAC = 0.5
MIN_RETAINED = 1000
U32_MAX = 0xFFFFFFFF
NAME_RE = re.compile(r"CY(\d{4})\.csv")
REQUIRED_COLUMNS = ["Pounds", "Metric Ton", "Cert Date", "Serial No.", "Type Carrier", "Subl/Carrs", "Thursday"]


def read_pins(path: Path) -> list[tuple[str, int]]:
    pins = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        name, size, _lm = line.split("\t")
        if not NAME_RE.fullmatch(name):
            raise SystemExit(f"unexpected resource name {name}")
        pins.append((name, int(size)))
    return pins


class YearAccumulator:
    """Applies the shared missing-value policy to one year's rows."""

    def __init__(self, name: str, header: list[str]):
        self.name = name
        self.year = int(NAME_RE.fullmatch(name).group(1))
        self.header = [h.strip() for h in header]
        counts = collections.Counter(self.header)
        for col in REQUIRED_COLUMNS:
            if counts[col] != 1:
                raise SystemExit(f"{name}: column {col!r} appears {counts[col]} times in header")
        self.ncols = len(self.header)
        self.ix = {h: i for i, h in enumerate(self.header)}
        self.values: list[int] = []
        self.rows = 0
        self.blank = 0
        self.zero = 0
        self.mt_checked = 0
        self.mt_mismatch = 0
        self.mt_blank = 0
        self.cert_year_mismatch = 0
        self.serials: collections.Counter = collections.Counter()
        self.carrier: collections.Counter = collections.Counter()
        self.multi_carrier_rows = 0

    def add(self, row: list[str]) -> None:
        self.rows += 1
        if len(row) != self.ncols:
            raise SystemExit(f"{self.name}: data row {self.rows} has {len(row)} fields, header has {self.ncols}")
        ix = self.ix
        raw = row[ix["Pounds"]].strip()
        self.serials[row[ix["Serial No."]].strip()] += 1
        if row[ix["Cert Date"]].strip()[:4] != str(self.year):
            self.cert_year_mismatch += 1
        subl = row[ix["Subl/Carrs"]].strip()
        if subl.isdigit() and int(subl) > 1:
            self.multi_carrier_rows += 1
        if raw == "":
            self.blank += 1
            return
        if not (raw.isascii() and raw.isdigit()):
            raise SystemExit(f"{self.name}: data row {self.rows} Pounds {raw!r} is not a pure digit string")
        value = int(raw)
        if value > U32_MAX:
            raise SystemExit(f"{self.name}: data row {self.rows} Pounds {value} exceeds uint32")
        if value == 0:
            self.zero += 1
            return
        mt = row[ix["Metric Ton"]].strip()
        if mt == "":
            self.mt_blank += 1
        else:
            try:
                mtv = float(mt)
            except ValueError:
                mtv = None
            self.mt_checked += 1
            if mtv is None or abs(mtv - value / LB_PER_TONNE) > 1.0:
                self.mt_mismatch += 1
        self.carrier[row[ix["Type Carrier"]].strip()] += 1
        self.values.append(value)

    def decision(self) -> tuple[bool, str]:
        retained = len(self.values)
        missing = self.blank + self.zero
        if self.rows == 0:
            return False, "no data rows"
        if missing > MAX_MISSING_FRAC * self.rows:
            return False, f"missing Pounds {missing}/{self.rows} exceeds {MAX_MISSING_FRAC:.0%}"
        if retained < MIN_RETAINED:
            return False, f"only {retained} retained rows"
        if self.mt_checked < MIN_MT_CHECKED_FRAC * retained:
            return False, f"Metric Ton unit check possible on only {self.mt_checked}/{retained} rows"
        if self.mt_mismatch > MAX_MT_MISMATCH_FRAC * self.mt_checked:
            return False, f"Metric Ton mismatch {self.mt_mismatch}/{self.mt_checked} (possible rescale)"
        return True, "kept"

    def stats(self) -> dict:
        v = self.values
        s = sorted(v)
        n = len(v)
        dup_keys = sum(1 for c in self.serials.values() if c > 1)
        out = {
            "source_file": self.name,
            "year": self.year,
            "data_rows": self.rows,
            "retained": n,
            "blank_pounds": self.blank,
            "zero_pounds": self.zero,
            "metric_ton_checked": self.mt_checked,
            "metric_ton_mismatch": self.mt_mismatch,
            "metric_ton_blank": self.mt_blank,
            "cert_date_year_mismatch": self.cert_year_mismatch,
            "duplicate_serial_keys": dup_keys,
            "rows_with_subl_carrs_gt1": self.multi_carrier_rows,
            "type_carrier_counts": dict(sorted(self.carrier.items())),
        }
        if n:
            out.update({
                "min": s[0],
                "median": s[n // 2],
                "max": s[-1],
                "distinct": len(set(v)),
                "frac_gt_65535": round(sum(1 for x in v if x > 0xFFFF) / n, 6),
                "frac_gt_2p24": round(sum(1 for x in v if x > 1 << 24) / n, 6),
                "frac_multiple_of_100": round(sum(1 for x in v if x % 100 == 0) / n, 6),
                "top_values": collections.Counter(v).most_common(5),
            })
        keep, reason = self.decision()
        out["kept"] = keep
        out["decision"] = reason
        return out


def pack(values: list[int]) -> bytes:
    return struct.pack(f"<{len(values)}I", *values)


def build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    pins = read_pins(Path(args.pins))
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows = []
    per_year = []
    for name, size in pins:
        path = downloads / name
        if path.stat().st_size != size:
            raise SystemExit(f"{name}: size {path.stat().st_size} != pinned {size}")
        # latin-1 maps every byte to one code point, so decoding never fails;
        # the emitted column is ASCII digits only.
        with path.open("r", encoding="latin-1", newline="") as fh:
            reader = csv.reader(fh)
            header = next(reader)
            acc = YearAccumulator(name, header)
            for row in reader:
                if not row:
                    continue
                acc.add(row)
        st = acc.stats()
        per_year.append(st)
        print(
            f"year={acc.year} rows={acc.rows} retained={st['retained']} blank={acc.blank} zero={acc.zero} "
            f"mt_checked={acc.mt_checked} mt_mismatch={acc.mt_mismatch} dup_serial_keys={st['duplicate_serial_keys']} "
            f"min={st.get('min')} median={st.get('median')} max={st.get('max')} distinct={st.get('distinct')} "
            f"gt65535={st.get('frac_gt_65535')} gt2^24={st.get('frac_gt_2p24')} decision={st['decision']}"
        )
        if not st["kept"]:
            continue
        blob = pack(acc.values)
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"CY{acc.year}.u32le.bin"
        (data_root / rel).write_bytes(blob)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel.as_posix(),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(blob),
            "value_count": len(acc.values),
            "source_file": name,
            "calendar_year": acc.year,
            "min": st["min"],
            "max": st["max"],
            "distinct": st["distinct"],
            "sha256": hashlib.sha256(blob).hexdigest(),
        })
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(index_rows),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "dropped_years": [y["year"] for y in per_year if not y["kept"]],
        "per_year": per_year,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(index_rows)} values={total_values} bytes={total_bytes} dropped={summary['dropped_years']}")
    if not index_rows:
        raise SystemExit("no samples emitted")


# ---------------------------------------------------------------- verify --

# Independent tokenizer: a quoted field (doubled quotes escape, optional
# trailing spaces before the delimiter, as in the header's '"HT" ,') or an
# unquoted run, followed by a comma, a line end, or end of text.
FIELD_RE = re.compile(r'(?:"((?:[^"]|"")*)" *|([^",\r\n]*))(,|\r\n|\n|\r|\Z)')
# Lenient fallback for malformed quoted fields with bare inner quotes, e.g.
# CY2020 vessel name '""HOPE""': the field runs (on one line) to the first
# quote that is followed by optional spaces and a delimiter. csv.reader
# (strict=False) also yields exactly one field here, so field counts agree;
# such fields are never the Pounds column (checked by the caller via the
# exact sample-byte comparison).
LENIENT_RE = re.compile(r'"([^\r\n]*?)" *(,|\r\n|\n|\r|\Z)')
LENIENT_COUNT = [0]


def iter_records(text: str):
    pos = 0
    n = len(text)
    record: list[str] = []
    while pos < n:
        m = FIELD_RE.match(text, pos)
        if m is not None and m.end() > pos:
            quoted, bare, delim = m.group(1), m.group(2), m.group(3)
            record.append(quoted.replace('""', '"') if quoted is not None else bare)
        else:
            m = LENIENT_RE.match(text, pos)
            if m is None or m.end() == pos:
                raise SystemExit(f"tokenizer stuck at offset {pos}: {text[pos:pos + 40]!r}")
            LENIENT_COUNT[0] += 1
            delim = m.group(2)
            record.append(m.group(1))
        pos = m.end()
        if delim != ",":
            yield record
            record = []
    if record:
        yield record


def verify(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    pins = read_pins(Path(args.pins))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_file = {r["source_file"]: r for r in index}
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    stats_by_year = {y["year"]: y for y in stats["per_year"]}

    expected_files = []
    for name, size in pins:
        path = downloads / name
        raw = path.read_bytes()
        if len(raw) != size:
            raise SystemExit(f"{name}: size {len(raw)} != pinned {size}")
        LENIENT_COUNT[0] = 0
        records = iter_records(raw.decode("latin-1"))
        header = next(records)
        acc = YearAccumulator(name, header)
        for rec in records:
            if rec == [""]:
                continue
            acc.add(rec)
        keep, reason = acc.decision()
        recorded = stats_by_year.get(acc.year)
        if recorded is None or recorded["kept"] != keep or recorded["retained"] != len(acc.values) \
                or recorded["blank_pounds"] != acc.blank or recorded["zero_pounds"] != acc.zero \
                or recorded["data_rows"] != acc.rows:
            raise SystemExit(f"{name}: ingest_stats disagree with independent re-derivation ({reason})")
        if not keep:
            if name in by_file:
                raise SystemExit(f"{name}: dropped year ({reason}) has an index row")
            print(f"verify_dropped year={acc.year} reason={reason}")
            continue
        expected_files.append(name)
        row = by_file.get(name)
        if row is None:
            raise SystemExit(f"{name}: kept year missing from index")
        blob = pack(acc.values)
        sample = data_root / row["sample_path"]
        got = sample.read_bytes()
        if got != blob:
            raise SystemExit(f"{name}: sample bytes differ from independent re-derivation")
        v = acc.values
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
            "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(blob),
            "value_count": len(v), "calendar_year": acc.year, "min": min(v), "max": max(v),
            "distinct": len(set(v)), "sha256": hashlib.sha256(blob).hexdigest(),
        }
        for key, want in checks.items():
            if row.get(key) != want:
                raise SystemExit(f"{name}: index {key}={row.get(key)!r}, expected {want!r}")
        # Degeneracy: real lot weights span orders of magnitude and use the upper bytes.
        if len(set(v)) < 100:
            raise SystemExit(f"{name}: only {len(set(v))} distinct values")
        if max(v) <= 0xFFFF or sum(1 for x in v if x > 0xFFFF) < 0.5 * len(v):
            raise SystemExit(f"{name}: values do not use the 32-bit range")
        if min(v) == 0:
            raise SystemExit(f"{name}: zero survived the missing-value policy")
        top_frac = collections.Counter(v).most_common(1)[0][1] / len(v)
        if top_frac >= 0.5:
            raise SystemExit(f"{name}: one value fills {top_frac:.1%} of the sample")
        print(f"verify_ok year={acc.year} values={len(v)} min={min(v)} max={max(v)} distinct={len(set(v))} top_frac={top_frac:.3f} lenient_quoted_fields={LENIENT_COUNT[0]}")

    if sorted(by_file) != sorted(expected_files):
        raise SystemExit(f"index files {sorted(by_file)} != expected {sorted(expected_files)}")
    on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*.bin"))
    if on_disk != sorted(Path(r["sample_path"]).name for r in index):
        raise SystemExit("stray or missing sample files on disk")
    counts = sorted(r["value_count"] for r in index)
    total_values = sum(counts)
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if total_values < 10_000 and total_bytes < 100_000:
        raise SystemExit("below aggregate floor")
    if median < 1000:
        raise SystemExit(f"median sample {median} values below 1,000")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest must declare the series exactly once")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        raise SystemExit(
            f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
            f"!= realized {len(index)}/{total_bytes}"
        )
    print(f"verify_summary samples={len(index)} values={total_values} bytes={total_bytes} median_values={median}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "verify"])
    ap.add_argument("--pins", required=True)
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest")
    args = ap.parse_args()
    if args.mode == "build":
        build(args)
    else:
        if not args.manifest:
            ap.error("--manifest is required for verify")
        verify(args)


if __name__ == "__main__":
    sys.exit(main())
