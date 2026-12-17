#!/usr/bin/env python3
"""Build uint16 Wh half-hourly consumption samples, one per Std-tariff LCL household.

Input: the locally downloaded, CRC-validated 'Partitioned LCL Data.zip'
(168 CSV members 'LCLid,stdorToU,DateTime,KWH/hh (per half hour) ').

Policy (verify.sh re-implements it independently):
  * members are read in numeric suffix order (_0 .. _167), rows in file order;
    the archive is sorted by LCLid, so one household is one contiguous run of
    rows that may continue into the next member. An LCLid that reappears after
    its run has ended is fatal.
  * the value field is stripped of surrounding blanks; 'Null' rows are skipped
    and counted; any other text must be ASCII digits with an optional '.' and
    1-7 fraction digits, and must be an exact multiple of 0.001 kWh (fraction
    digits 4-7 all zero), or (7 fraction digits) exactly the '%.7f' rendering
    of float32(k / 1000) for an integer k (about 1M source rows >= 1 kWh are
    written this way, e.g. '1.0089999' = float32(1.009)). Such values become
    integer Wh = kWh * 1000 exactly (string arithmetic, resp. k). Anything else is skipped and counted as
    rejected (fatal above 0.1 % of rows). A value above 65535 Wh is fatal.
  * DateTime must be a well-formed 'YYYY-MM-DD HH:MM:SS.0000000' (fatal
    otherwise). On-grid stamps have MM in {00, 30} and SS = 00. The source has
    exactly one off-grid stamp per household (e.g. '2012-12-19 12:37:27'), always
    with value 'Null' (a per-meter marker row); such rows are skipped and counted
    as off_grid_null_rows. An off-grid stamp carrying a non-Null value is fatal.
    Kept rows of a household are stable-sorted by
    DateTime (fixed-width ISO text sorts chronologically); when several kept
    rows share a DateTime, the first one in source order (member order, then
    line order) is kept and the others are dropped and counted.
  * only households whose rows are all stdorToU == 'Std' are emitted. ToU
    (dynamic time-of-use trial) households and mixed-label households are
    excluded and counted. Emitted households must hold at least 2 distinct
    values and no single value may fill >= 80 % of the readings (mostly vacant
    or stuck meters); such households are excluded and counted.
  * one sample per household: samples/<id>/<series>/<LCLid>.bin, uint16 LE.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import re
import shutil
import struct
import sys
import zipfile
from pathlib import Path

DATASET_ID = "london_lcl_smart_meter_halfhourly_wh_u16"
SERIES = "lcl_std_household_halfhourly_wh_u16"
HEADER = b"LCLid,stdorToU,DateTime,KWH/hh (per half hour) "
LCLID_RE = re.compile(rb"MAC\d{6}")
DT_RE = re.compile(rb"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01]) ([01]\d|2[0-3]):[0-5]\d:[0-5]\d\.0000000")
GRID_RE = re.compile(rb".{14}[03]0:00\.0000000")
VALUE_RE = re.compile(rb"(\d+)(?:\.(\d{1,7}))?")
NULL = -1
REJECT_SYNTAX = -2
REJECT_LATTICE = -3
MAX_REJECT_FRACTION = 0.001
FILL_LIMIT = 0.80


def parse_value(raw: bytes) -> int:
    text = raw.strip()
    if text == b"Null":
        return NULL
    match = VALUE_RE.fullmatch(text)
    if not match:
        return REJECT_SYNTAX
    digits = match.group(2) or b""
    frac = digits.ljust(7, b"0")
    if frac[3:] == b"0000":
        wh = int(match.group(1)) * 1000 + int(frac[:3])
    else:
        # The source renders some readings (all >= 1 kWh) as float32 printed
        # with 7 fixed decimals, e.g. 1.009 kWh -> '1.0089999'. Accept such a
        # text only if it is exactly '%.7f' % float32(k / 1000) for the nearest
        # lattice point k; the float32 spacing (< 4e-6 below 65.536) is far
        # below 0.001, so k is unique. Anything else is off-lattice.
        if len(digits) != 7:
            return REJECT_LATTICE
        k = (int(match.group(1)) * 10_000_000 + int(digits) + 5_000) // 10_000
        rendered = "%.7f" % struct.unpack("<f", struct.pack("<f", k / 1000))[0]
        if rendered.encode("ascii") != text:
            return REJECT_LATTICE
        wh = k
    if wh > 0xFFFF:
        raise SystemExit(f"FATAL: value {raw!r} = {wh} Wh exceeds uint16")
    return wh


class Builder:
    def __init__(self, out_dir: Path, data_root: Path) -> None:
        self.out_dir = out_dir
        self.data_root = data_root
        self.index: list[dict] = []
        self.done: set[bytes] = set()
        self.stats = collections.Counter()
        self.raw_counts = collections.Counter()
        self.reject_examples: dict[str, int] = {}
        self.households = collections.Counter()
        self.cache: dict[bytes, int] = {}
        self.valid_dt: set[bytes] = set()
        self.reset(None)

    def reset(self, lclid: bytes | None) -> None:
        self.cur = lclid
        self.tariffs: set[bytes] = set()
        self.dts: list[bytes] = []
        self.vals: list[int] = []
        self.members: list[int] = []
        self.rows = 0
        self.nulls = 0
        self.rejects = 0

    def value(self, raw: bytes) -> int:
        wh = self.cache.get(raw)
        if wh is None:
            wh = parse_value(raw)
            self.cache[raw] = wh
            if wh < 0 and wh != NULL and len(self.reject_examples) < 20:
                self.reject_examples[raw.strip().decode("latin-1")] = wh
        return wh

    def finalize(self) -> None:
        lclid = self.cur
        if lclid is None:
            return
        self.done.add(lclid)
        label = b"/".join(sorted(self.tariffs)).decode("ascii")
        self.households[f"tariff={label}"] += 1
        if self.tariffs != {b"Std"}:
            self.households["excluded_not_std"] += 1
            return
        self.stats["std_rows"] += self.rows
        self.stats["std_null_rows"] += self.nulls
        self.stats["std_rejected_rows"] += self.rejects
        dts, vals = self.dts, self.vals
        order = sorted(range(len(dts)), key=dts.__getitem__)
        out = array.array("H")
        last = None
        dups = 0
        dup_diff = 0
        unsorted = sum(1 for i in range(1, len(dts)) if dts[i] < dts[i - 1])
        for i in order:
            stamp = dts[i]
            if stamp == last:
                dups += 1
                if vals[i] != out[-1]:
                    dup_diff += 1
                continue
            out.append(vals[i])
            last = stamp
        self.stats["std_duplicate_rows"] += dups
        self.stats["std_duplicate_rows_with_different_value"] += dup_diff
        self.stats["std_out_of_order_rows"] += unsorted
        if not out:
            self.households["excluded_empty"] += 1
            return
        counts = collections.Counter(out)
        top_value, top_count = counts.most_common(1)[0]
        if len(counts) < 2:
            self.households["excluded_constant"] += 1
            return
        if top_count / len(out) >= FILL_LIMIT:
            self.households["excluded_fill_ge_80pct"] += 1
            self.stats["excluded_fill_values"] += len(out)
            return
        if sys.byteorder != "little":
            out.byteswap()
        payload = out.tobytes()
        name = lclid.decode("ascii")
        path = self.out_dir / f"{name}.bin"
        path.write_bytes(payload)
        self.households["emitted"] += 1
        self.index.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES,
                "sample_path": str(path.relative_to(self.data_root)),
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": len(out),
                "min": min(out),
                "max": max(out),
                "mode_value": top_value,
                "mode_share": round(top_count / len(out), 6),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "lclid": name,
                "stdorToU": "Std",
                "first_datetime": dts[order[0]].decode("ascii"),
                "last_datetime": last.decode("ascii"),
                "source_members": self.members,
                "source_rows": self.rows,
                "null_rows": self.nulls,
                "rejected_rows": self.rejects,
                "duplicate_rows": dups,
            }
        )

    def feed_member(self, index: int, text: bytes) -> None:
        if not text.endswith(b"\r\n"):
            raise SystemExit(f"FATAL: member {index} does not end with CRLF")
        lines = text.split(b"\r\n")
        lines.pop()
        if lines[0] != HEADER:
            raise SystemExit(f"FATAL: member {index} header {lines[0]!r}")
        stats = self.stats
        valid_dt = self.valid_dt
        cache = self.cache
        raw_counts = self.raw_counts
        for number, line in enumerate(lines[1:], 2):
            parts = line.split(b",")
            if len(parts) != 4:
                raise SystemExit(f"FATAL: member {index} line {number}: {line[:80]!r}")
            lclid, tariff, stamp, raw = parts
            if lclid != self.cur:
                self.finalize()
                if lclid in self.done or not LCLID_RE.fullmatch(lclid):
                    raise SystemExit(f"FATAL: member {index} line {number}: LCLid {lclid!r} reappears or is malformed")
                self.reset(lclid)
            if not self.members or self.members[-1] != index:
                self.members.append(index)
            self.tariffs.add(tariff)
            self.rows += 1
            stats["rows"] += 1
            if stamp not in valid_dt:
                if not DT_RE.fullmatch(stamp):
                    raise SystemExit(f"FATAL: member {index} line {number}: DateTime {stamp!r}")
                if GRID_RE.fullmatch(stamp):
                    valid_dt.add(stamp)
                else:
                    if raw.strip() != b"Null":
                        raise SystemExit(f"FATAL: member {index} line {number}: off-grid DateTime {stamp!r} with value {raw!r}")
                    self.nulls += 1
                    stats["off_grid_null_rows"] += 1
                    continue
            raw_counts[raw] += 1
            wh = cache.get(raw)
            if wh is None:
                wh = self.value(raw)
            if wh >= 0:
                self.dts.append(stamp)
                self.vals.append(wh)
            elif wh == NULL:
                self.nulls += 1
                stats["null_rows"] += 1
            else:
                self.rejects += 1
                stats["rejected_syntax_rows" if wh == REJECT_SYNTAX else "rejected_lattice_rows"] += 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--pinned", type=Path, required=True)
    parser.add_argument("--max-reject-fraction", type=float, default=MAX_REJECT_FRACTION)
    args = parser.parse_args()
    root = args.data_root
    pinned = list(csv.DictReader(args.pinned.open(encoding="utf-8", newline=""), delimiter="\t"))
    out_dir = root / "samples" / DATASET_ID / SERIES
    index_dir = root / "index" / DATASET_ID
    filtered_dir = root / "filtered" / DATASET_ID
    shutil.rmtree(root / "samples" / DATASET_ID, ignore_errors=True)
    out_dir.mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    (index_dir / "samples.jsonl").unlink(missing_ok=True)

    builder = Builder(out_dir, root)
    with zipfile.ZipFile(args.zip) as archive:
        infos = {info.filename: info for info in archive.infolist()}
        if set(infos) != {row["member"] for row in pinned}:
            raise SystemExit("FATAL: archive member set differs from members.tsv")
        for row in sorted(pinned, key=lambda r: int(r["member_index"])):
            info = infos[row["member"]]
            if f"{info.CRC:08x}" != row["crc32"] or info.file_size != int(row["uncompressed_size"]):
                raise SystemExit(f"FATAL: {row['member']}: CRC/size differs from members.tsv")
            text = archive.read(info)  # zipfile checks CRC32 on read
            builder.feed_member(int(row["member_index"]), text)
            del text
            print(f"member {row['member_index']} done rows_total={builder.stats['rows']} emitted={builder.households['emitted']}",
                  flush=True)
    builder.finalize()

    stats = builder.stats
    for raw, count in builder.raw_counts.items():
        if builder.cache[raw] >= 0:
            frac = raw.strip().partition(b'.')[2]
            stats[f"value_rows_with_{len(frac)}_decimals"] += count
            if frac.ljust(7, b"0")[3:] != b"0000":
                stats["float32_rendered_value_rows"] += count
    rejected = stats["rejected_syntax_rows"] + stats["rejected_lattice_rows"]
    if rejected > args.max_reject_fraction * stats["rows"]:
        raise SystemExit(f"FATAL: {rejected} rejected value rows out of {stats['rows']}")
    builder.index.sort(key=lambda r: r["lclid"])
    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for entry in builder.index:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
    counts = [r["value_count"] for r in builder.index]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES,
        "rows": dict(sorted(stats.items())),
        "households": dict(sorted(builder.households.items())),
        "reject_examples": builder.reject_examples,
        "emitted_samples": len(counts),
        "emitted_values": sum(counts),
        "emitted_bytes": 2 * sum(counts),
        "min_sample_values": min(counts) if counts else 0,
        "max_sample_values": max(counts) if counts else 0,
        "median_sample_values": sorted(counts)[len(counts) // 2] if counts else 0,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
