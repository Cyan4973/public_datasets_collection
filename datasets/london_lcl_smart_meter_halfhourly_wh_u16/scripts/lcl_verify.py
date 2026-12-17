#!/usr/bin/env python3
"""Independent verification of the LCL Std-household half-hourly Wh samples.

Does not import the build code and uses different decoding paths:
  * members are located by the pinned local-header offsets and inflated with
    raw zlib (not zipfile), with CRC32 and size checks;
  * rows are parsed with the csv module on decoded ASCII text;
  * values are checked with decimal.Decimal (exactly integral after * 1000)
    behind a character-class syntax check equivalent to the build policy
    (digits, optional '.', 1-7 fraction digits; 'Null' skipped); 7-decimal
    off-lattice texts are accepted only if they equal the exact Decimal
    expansion of float32(k/1000) quantized to 7 places;
  * off-grid DateTimes (one 'Null' marker row per household) are skipped and
    counted; an off-grid row with a non-Null value is fatal;
  * households are regrouped (contiguous LCLid runs in member order; a
    reappearing LCLid is fatal), deduplicated by sorting (DateTime, source
    sequence) and keeping the first row per DateTime;
  * the Std-only / >= 2 distinct values / mode share < 80 % selection is
    re-derived; every sample is re-encoded and byte-compared; index fields,
    ingest statistics, manifest counts/sizes and floors are checked.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import io
import json
import re
import statistics
import struct
import sys
import tomllib
import zlib
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

DATASET_ID = "london_lcl_smart_meter_halfhourly_wh_u16"
SERIES = "lcl_std_household_halfhourly_wh_u16"
HEADER = ["LCLid", "stdorToU", "DateTime", "KWH/hh (per half hour) "]
INDEX_KEYS = (
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
    "element_size_bytes", "sample_size_bytes", "value_count",
)
DT_RE = re.compile(r"\d{4}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01]) ([01]\d|2[0-3]):(?P<mi>[0-5]\d):(?P<se>[0-5]\d)\.0000000\Z")
DIGITS = set("0123456789")
FILL_LIMIT = 0.80
F32_TEXTS: set[str] = set()


def die(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def to_wh(text: str):
    """Return int Wh, 'null', 'syntax' or 'lattice'."""
    s = text.strip()
    if s == "Null":
        return "null"
    whole, dot, frac = s.partition(".")
    if not whole or not set(whole) <= DIGITS:
        return "syntax"
    if dot and (not frac or len(frac) > 7 or not set(frac) <= DIGITS):
        return "syntax"
    scaled = Decimal(s) * 1000
    if scaled != scaled.to_integral_value():
        # float32 rendering check via exact Decimal expansion of the float32
        if len(frac) != 7:
            return "lattice"
        k = int(scaled.to_integral_value(rounding=ROUND_HALF_EVEN))
        f32 = struct.unpack("<f", struct.pack("<f", float(Decimal(k) / Decimal(1000))))[0]
        if str(Decimal(f32).quantize(Decimal("0.0000001"), rounding=ROUND_HALF_EVEN)) != s:
            return "lattice"
        F32_TEXTS.add(text)
        scaled = Decimal(k)
    wh = int(scaled)
    if wh > 65535:
        die(f"value {text!r} exceeds uint16")
    return wh


def inflate(fh, row: dict) -> str:
    fh.seek(int(row["local_header_offset"]))
    head = fh.read(30)
    if head[:4] != b"PK\x03\x04":
        die(f"{row['member']}: no local header")
    method = struct.unpack_from("<H", head, 8)[0]
    nlen, elen = struct.unpack_from("<HH", head, 26)
    if fh.read(nlen).decode("ascii") != row["member"] or method != 8:
        die(f"{row['member']}: local header mismatch")
    fh.read(elen)
    data = zlib.decompress(fh.read(int(row["compressed_size"])), -15)
    if len(data) != int(row["uncompressed_size"]) or f"{zlib.crc32(data):08x}" != row["crc32"]:
        die(f"{row['member']}: CRC32/size mismatch")
    return data.decode("ascii")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--zip", type=Path, required=True)
    parser.add_argument("--pinned", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--max-reject-fraction", type=float, default=0.001)
    args = parser.parse_args()
    root = args.data_root

    pinned = sorted(csv.DictReader(args.pinned.open(encoding="utf-8", newline=""), delimiter="\t"),
                    key=lambda r: int(r["member_index"]))
    if [int(r["member_index"]) for r in pinned] != list(range(len(pinned))):
        die("pinned member table is not 0..N-1")

    index_rows = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    by_id: dict[str, dict] = {}
    for entry in index_rows:
        missing = [k for k in INDEX_KEYS if k not in entry]
        if missing or entry["dataset_id"] != DATASET_ID or entry["series_id"] != SERIES:
            die(f"bad index row {entry.get('sample_path')}: missing={missing}")
        if entry["lclid"] in by_id:
            die(f"duplicate index row {entry['lclid']}")
        by_id[entry["lclid"]] = entry
    on_disk = {p.name for p in (root / "samples" / DATASET_ID / SERIES).iterdir()}
    if on_disk != {Path(e["sample_path"]).name for e in index_rows}:
        die("stray or missing sample files")

    cache: dict[str, object] = {}
    rows_total = 0
    tallies = collections.Counter()
    households = collections.Counter()
    seen: set[str] = set()
    emitted: set[str] = set()
    counts: list[int] = []
    total_bytes = 0

    state = {"id": None}

    def finish() -> None:
        lclid = state["id"]
        if lclid is None:
            return
        tariffs = state["tariffs"]
        households[f"tariff={'/'.join(sorted(tariffs))}"] += 1
        if tariffs != {"Std"}:
            households["excluded_not_std"] += 1
            return
        tallies["std_rows"] += state["rows"]
        tallies["std_null_rows"] += state["nulls"]
        tallies["std_rejected_rows"] += state["rejects"]
        kept = sorted(state["kept"])  # (DateTime, seq, wh)
        values: list[int] = []
        stamps: list[str] = []
        dups = 0
        for stamp, _seq, wh in kept:
            if stamps and stamps[-1] == stamp:
                dups += 1
                continue
            stamps.append(stamp)
            values.append(wh)
        tallies["std_duplicate_rows"] += dups
        if not values:
            households["excluded_empty"] += 1
            return
        freq = collections.Counter(values)
        top_value, top_count = freq.most_common(1)[0]
        if len(freq) < 2:
            households["excluded_constant"] += 1
            return
        if top_count / len(values) >= FILL_LIMIT:
            households["excluded_fill_ge_80pct"] += 1
            return
        households["emitted"] += 1
        entry = by_id.get(lclid)
        if entry is None:
            die(f"{lclid}: re-derived as emitted but absent from the index")
        payload = struct.pack(f"<{len(values)}H", *values)
        sample = (root / entry["sample_path"]).read_bytes()
        if sample != payload:
            die(f"{entry['sample_path']}: bytes differ from re-derived values")
        checks = {
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(payload), "value_count": len(values), "min": min(values), "max": max(values),
            "mode_value": top_value, "mode_share": round(top_count / len(values), 6),
            "sha256": hashlib.sha256(payload).hexdigest(), "stdorToU": "Std",
            "first_datetime": stamps[0], "last_datetime": stamps[-1], "source_members": state["members"],
            "source_rows": state["rows"], "null_rows": state["nulls"], "rejected_rows": state["rejects"],
            "duplicate_rows": dups,
            "sample_path": f"samples/{DATASET_ID}/{SERIES}/{lclid}.bin",
        }
        for key, value in checks.items():
            if entry.get(key) != value:
                die(f"{lclid}: index {key}={entry.get(key)!r}, re-derived {value!r}")
        emitted.add(lclid)
        counts.append(len(values))
        nonlocal_total[0] += len(payload)

    nonlocal_total = [0]
    with args.zip.open("rb") as fh:
        for row in pinned:
            member = int(row["member_index"])
            reader = csv.reader(io.StringIO(inflate(fh, row), newline=""))
            if next(reader) != HEADER:
                die(f"member {member}: header mismatch")
            for rec in reader:
                if len(rec) != 4:
                    die(f"member {member}: malformed record {rec[:4]}")
                lclid, tariff, stamp, text = rec
                if lclid != state["id"]:
                    finish()
                    if lclid in seen or not re.fullmatch(r"MAC\d{6}", lclid):
                        die(f"member {member}: LCLid {lclid!r} reappears or is malformed")
                    seen.add(lclid)
                    state.update(id=lclid, tariffs=set(), kept=[], members=[], rows=0, nulls=0, rejects=0)
                if not state["members"] or state["members"][-1] != member:
                    state["members"].append(member)
                state["tariffs"].add(tariff)
                state["rows"] += 1
                rows_total += 1
                dt_match = DT_RE.match(stamp)
                if not dt_match:
                    die(f"member {member}: DateTime {stamp!r}")
                if dt_match["mi"] not in ("00", "30") or dt_match["se"] != "00":
                    # off-grid per-meter marker row: must be Null; skipped as a null
                    if text.strip() != "Null":
                        die(f"member {member}: off-grid DateTime {stamp!r} carries value {text!r}")
                    state["nulls"] += 1
                    tallies["off_grid_null_rows"] += 1
                    continue
                wh = cache.get(text)
                if wh is None:
                    wh = cache[text] = to_wh(text)
                if type(wh) is int:
                    state["kept"].append((stamp, state["rows"], wh))
                    if text in F32_TEXTS:
                        tallies["float32_rendered_value_rows"] += 1
                elif wh == "null":
                    state["nulls"] += 1
                    tallies["null_rows"] += 1
                else:
                    state["rejects"] += 1
                    tallies[f"rejected_{wh}_rows"] += 1
            print(f"member {member} ok rows_total={rows_total} emitted={len(emitted)}", flush=True)
    finish()
    total_bytes = nonlocal_total[0]

    if emitted != set(by_id):
        die(f"index has households not re-derived: {sorted(set(by_id) - emitted)[:5]}")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    build_rows = stats["rows"]
    for key, value in [("rows", rows_total), ("null_rows", tallies["null_rows"]),
                       ("off_grid_null_rows", tallies["off_grid_null_rows"]),
                       ("float32_rendered_value_rows", tallies["float32_rendered_value_rows"]),
                       ("rejected_syntax_rows", tallies["rejected_syntax_rows"]),
                       ("rejected_lattice_rows", tallies["rejected_lattice_rows"]),
                       ("std_rows", tallies["std_rows"]), ("std_null_rows", tallies["std_null_rows"]),
                       ("std_rejected_rows", tallies["std_rejected_rows"]),
                       ("std_duplicate_rows", tallies["std_duplicate_rows"])]:
        if build_rows.get(key, 0) != value:
            die(f"ingest_stats rows.{key}={build_rows.get(key, 0)} but re-derived {value}")
    if stats["households"] != dict(sorted(households.items())):
        die(f"ingest_stats households {stats['households']} != re-derived {dict(households)}")
    rejected = tallies["rejected_syntax_rows"] + tallies["rejected_lattice_rows"]
    if rejected > args.max_reject_fraction * rows_total:
        die(f"{rejected} rejected rows exceed 0.1 %")

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    spec = {s["id"]: s for s in manifest.get("series", [])}.get(SERIES)
    if spec is None:
        die(f"manifest lacks series {SERIES}")
    if spec.get("sample_count") != len(counts) or spec.get("total_size_bytes") != total_bytes:
        die(f"manifest sample_count={spec.get('sample_count')} total_size_bytes={spec.get('total_size_bytes')}"
            f" but realized {len(counts)} / {total_bytes}")
    median = statistics.median(counts)
    if sum(counts) < 10_000 or median < 1_000:
        die(f"below acceptance floor: values={sum(counts)} median={median}")
    if total_bytes > 1_000_000_000:
        die("primary output exceeds 1,000,000,000 bytes")
    print(f"verify=ok samples={len(counts)} values={sum(counts)} bytes={total_bytes} median={median} "
          f"min={min(counts)} max={max(counts)} households={dict(sorted(households.items()))} "
          f"rows={rows_total} null={tallies['null_rows']} rejected={rejected} std_dups={tallies['std_duplicate_rows']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
