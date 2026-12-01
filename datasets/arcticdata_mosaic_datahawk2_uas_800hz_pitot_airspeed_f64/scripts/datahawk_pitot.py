#!/usr/bin/env python3
"""MOSAiC DataHawk2 A1 800 Hz pitot airspeed: download checks, build and verify.

Subcommands
  check-eml      validate the pinned EML (license, title, package id)
  check-listing  validate the Solr listing against flights.tsv
  check-flight   validate one downloaded header prefix + Airspeed_Pitot span
  build          emit little-endian float64 samples and samples.jsonl
  verify         independently re-derive and check the build output

Pure standard library. Network I/O is done by download.sh with curl.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "arcticdata_mosaic_datahawk2_uas_800hz_pitot_airspeed_f64"
SERIES_ID = "datahawk2_a1_airspeed_pitot_800hz_f64"
VAR = "Airspeed_Pitot"
DIM = "time_800hz"
HEADER_PREFIX_BYTES = 16384
EXPECTED_A1_FILES = 87
EXPECTED_ATTRS = {
    "Units": "m/s",
    "Missing Value": "NaN",
    "Description": "Aircraft indicated airspeed from Pitot sensor at 800 Hz",
}
# Physical plausibility bounds for indicated airspeed of a small fixed-wing UAS
# (ground segments included). Values outside are treated as a corrupt payload.
PLAUSIBLE_MIN = -50.0
PLAUSIBLE_MAX = 150.0
MAX_NAN_FRACTION = 0.5
MIN_DISTINCT = 1000
CC0_SENTENCE = (
    "This work is dedicated to the public domain under the Creative Commons "
    "Universal 1.0 Public Domain Dedication"
)


def load_flights(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    out = []
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(head, line.split("\t")))
        for key in ("file_size", "pitot_begin", "pitot_nbytes", "value_count"):
            row[key] = int(row[key])
        out.append(row)
    names = [r["file_name"] for r in out]
    if names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit("flights.tsv must be sorted and unique")
    return out


def stem(file_name: str) -> str:
    return file_name[:-3] if file_name.endswith(".nc") else file_name


def header_path(dl: Path, row: dict) -> Path:
    return dl / "headers" / f"{stem(row['file_name'])}.header16k.bin"


def span_path(dl: Path, row: dict) -> Path:
    return dl / "pitot_be" / f"{stem(row['file_name'])}.Airspeed_Pitot.be_f64.bin"


def check_header(raw: bytes, row: dict) -> dict:
    if len(raw) != HEADER_PREFIX_BYTES:
        raise ValueError(f"header prefix has {len(raw)} bytes, expected {HEADER_PREFIX_BYTES}")
    h = cdf3.parse_header(raw)
    if h["format"] != "CDF-1":
        raise ValueError(f"expected NetCDF classic CDF-1, got {h['format']}")
    if h["numrecs"] != 0 or any(d["unlimited"] for d in h["dims"]):
        raise ValueError("unexpected record (unlimited) dimension")
    v = h["variables"].get(VAR)
    if v is None:
        raise ValueError(f"{VAR} missing")
    if v["dim_names"] != [DIM] or v["type_name"] != "double" or v["is_record"]:
        raise ValueError(f"{VAR} layout changed: {v['dim_names']} {v['type_name']} record={v['is_record']}")
    for key, want in EXPECTED_ATTRS.items():
        if v["attributes"].get(key) != want:
            raise ValueError(f"{VAR} attribute {key!r}={v['attributes'].get(key)!r}, expected {want!r}")
    begin, nbytes, count = cdf3.fixed_variable_span(h, VAR)
    if (begin, nbytes, count) != (row["pitot_begin"], row["pitot_nbytes"], row["value_count"]):
        raise ValueError(
            f"span mismatch header=({begin},{nbytes},{count}) pinned=("
            f"{row['pitot_begin']},{row['pitot_nbytes']},{row['value_count']})"
        )
    if nbytes != v["vsize"]:
        raise ValueError("vsize does not equal 8 * len(time_800hz)")
    last = h["variables"][h["variable_order"][-1]]
    if last["begin"] + last["vsize"] != row["file_size"]:
        raise ValueError("header layout does not account for the pinned object size")
    base = h["variables"].get("base_time", {}).get("attributes", {}).get("String", "")
    return {"base_time_string": base, "variables": len(h["variables"]), "header_size": h["header_size"]}


def span_stats(values) -> dict:
    nan = 0
    finite = 0
    lo = math.inf
    hi = -math.inf
    distinct = set()
    f32_exact = 0
    for x in values:
        if x != x:
            nan += 1
            continue
        if not math.isfinite(x):
            raise ValueError("infinite value in Airspeed_Pitot")
        finite += 1
        if x < lo:
            lo = x
        if x > hi:
            hi = x
        if len(distinct) < 200_000:
            distinct.add(x)
        if finite <= 20_000 and struct.unpack("<f", struct.pack("<f", x))[0] == x:
            f32_exact += 1
    return {
        "nan_count": nan,
        "finite_count": finite,
        "min": None if finite == 0 else lo,
        "max": None if finite == 0 else hi,
        "distinct_capped": len(distinct),
        "f32_exact_in_first_20000": f32_exact,
    }


# Source-side gap ramps: the A1 time synchronisation fills logger dropouts and
# resets with exactly linear segments. A ramp is a maximal run of indices i
# (1 <= i <= n-2) with |a[i+1] - 2a[i] + a[i-1]| <= RAMP_REL_TOL * max(1, |a[i]|),
# longer than RAMP_MIN_RUN; NaN breaks a run. Its value span is indices
# [start-1, start+run] (run+2 values). Values are kept, only quantified.
RAMP_REL_TOL = 1e-9
RAMP_MIN_RUN = 100
RAMP_JUMP_MPS = 1.0
MAX_RAMP_FRACTION_SAMPLE = 0.20
MAX_RAMP_FRACTION_CORPUS = 0.05


def linear_ramp_spans(a) -> list[tuple[int, int]]:
    """Return inclusive value spans (lo, hi) of linear ramps in sequence a."""
    n = len(a)
    spans = []
    run_start = -1
    for i in range(1, n - 1):
        p, c, q = a[i - 1], a[i], a[i + 1]
        ok = (p == p and c == c and q == q
              and abs(q - 2.0 * c + p) <= RAMP_REL_TOL * max(1.0, abs(c)))
        if ok:
            if run_start < 0:
                run_start = i
        elif run_start >= 0:
            run = i - run_start
            if run > RAMP_MIN_RUN:
                spans.append((run_start - 1, run_start + run))
            run_start = -1
    if run_start >= 0:
        run = (n - 1) - run_start
        if run > RAMP_MIN_RUN:
            spans.append((run_start - 1, run_start + run))
    return spans


def ramp_stats(a, spans: list[tuple[int, int]]) -> dict:
    n = len(a)
    inside = bytearray(n)
    disc = 0
    longest = 0
    total = 0
    for lo, hi in spans:
        length = hi - lo + 1
        total += length
        longest = max(longest, length)
        inside[lo:hi + 1] = b"\x01" * length
        if hi + 1 < n:
            nxt = a[hi + 1]
            if nxt == nxt and abs(nxt - a[hi]) > RAMP_JUMP_MPS:
                disc += 1
    out_max = -math.inf
    for k in range(n):
        x = a[k]
        if not inside[k] and x == x and x > out_max:
            out_max = x
    return {
        "linear_ramp_count": len(spans),
        "linear_ramp_values": total,
        "linear_ramp_fraction": total / n,
        "linear_ramp_max_len": longest,
        "linear_ramp_discontinuous_ends": disc,
        "max_outside_linear_ramps": None if out_max == -math.inf else out_max,
    }


def check_values(stats: dict, count: int, label: str) -> None:
    if stats["finite_count"] == 0:
        raise ValueError(f"{label}: all values NaN")
    if stats["nan_count"] / count > MAX_NAN_FRACTION:
        raise ValueError(f"{label}: NaN fraction {stats['nan_count'] / count:.3f} exceeds {MAX_NAN_FRACTION}")
    if stats["min"] < PLAUSIBLE_MIN or stats["max"] > PLAUSIBLE_MAX:
        raise ValueError(f"{label}: implausible airspeed range {stats['min']}..{stats['max']}")
    if stats["distinct_capped"] < MIN_DISTINCT:
        raise ValueError(f"{label}: only {stats['distinct_capped']} distinct values (degenerate)")
    if stats["min"] == stats["max"]:
        raise ValueError(f"{label}: constant series")


# ---------------------------------------------------------------------------

def cmd_check_eml(args) -> int:
    text = Path(args.eml).read_text(encoding="utf-8")
    norm = re.sub(r"\s+", " ", text)
    if CC0_SENTENCE not in norm:
        raise SystemExit("EML intellectualRights lacks the CC0 dedication")
    # The object is served under identifier doi:10.18739/A2DR2P96F (pinned by
    # SHA-256 in download.sh); its internal EML packageId attribute carries a
    # stale DOI, doi:10.18739/A22Z12Q8X, which is checked as a content marker.
    if 'packageId="doi:10.18739/A22Z12Q8X"' not in text:
        raise SystemExit("EML packageId attribute differs from the pinned EML content")
    if "DataHawk2 Uncrewed Aircraft System data" not in norm or "A1 level" not in norm:
        raise SystemExit("EML title does not identify the DataHawk2 A1 package")
    print("eml_ok license=CC0-1.0 package=doi:10.18739/A2DR2P96F")
    return 0


def cmd_check_listing(args) -> int:
    flights = load_flights(Path(args.flights))
    docs = json.loads(Path(args.listing).read_text())["response"]["docs"]
    a1 = {d["fileName"]: d for d in docs if d.get("fileName", "").endswith("_A1.nc")}
    if len(a1) != EXPECTED_A1_FILES:
        raise SystemExit(f"listing has {len(a1)} A1 files, expected {EXPECTED_A1_FILES}")
    for row in flights:
        d = a1.get(row["file_name"])
        if d is None:
            raise SystemExit(f"{row['file_name']} missing from listing")
        if d["id"] != row["object_id"] or int(d["size"]) != row["file_size"] or d.get("checksum") != row["file_md5"]:
            raise SystemExit(f"{row['file_name']}: listing id/size/md5 differ from pinned values")
    print(f"listing_ok a1_files={len(a1)} pinned_flights={len(flights)}")
    return 0


def cmd_check_flight(args) -> int:
    flights = {r["file_name"]: r for r in load_flights(Path(args.flights))}
    row = flights[args.file_name]
    dl = Path(args.downloads)
    if args.header_only:
        info = check_header(header_path(dl, row).read_bytes(), row)
        print(f"header_ok {row['file_name']} base_time='{info['base_time_string']}' "
              f"begin={row['pitot_begin']} nbytes={row['pitot_nbytes']}")
        return 0
    raw = span_path(dl, row).read_bytes()
    if len(raw) != row["pitot_nbytes"]:
        raise SystemExit(f"{row['file_name']}: span has {len(raw)} bytes, expected {row['pitot_nbytes']}")
    vals = array.array("d")
    vals.frombytes(raw)
    if sys.byteorder == "little":
        vals.byteswap()
    stats = span_stats(vals)
    try:
        check_values(stats, row["value_count"], row["file_name"])
    except ValueError as exc:
        raise SystemExit(str(exc))
    print(f"span_ok {row['file_name']} n={row['value_count']} nan={stats['nan_count']} "
          f"min={stats['min']:.4f} max={stats['max']:.4f} sha256={hashlib.sha256(raw).hexdigest()}")
    return 0


def cmd_build(args) -> int:
    flights = load_flights(Path(args.flights))
    dl = Path(args.downloads)
    data_root = Path(args.data_root)
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    totals = {"samples": 0, "values": 0, "bytes": 0, "nan": 0,
              "linear_ramps": 0, "linear_ramp_values": 0, "linear_ramp_discontinuous_ends": 0,
              "samples_with_linear_ramps": 0, "samples_max_inside_linear_ramp": 0,
              "max_sample_linear_ramp_fraction": 0.0, "max_sample_linear_ramp_fraction_file": "",
              "longest_linear_ramp_values": 0}
    for row in flights:
        info = check_header(header_path(dl, row).read_bytes(), row)
        raw = span_path(dl, row).read_bytes()
        if len(raw) != row["pitot_nbytes"]:
            raise SystemExit(f"{row['file_name']}: span size mismatch")
        vals = array.array("d")
        vals.frombytes(raw)
        if sys.byteorder == "little":
            vals.byteswap()  # big-endian source -> native little-endian, bit-exact (NaN payloads kept)
        stats = span_stats(vals)
        check_values(stats, row["value_count"], row["file_name"])
        ramps = ramp_stats(vals, linear_ramp_spans(vals))
        if ramps["linear_ramp_fraction"] > MAX_RAMP_FRACTION_SAMPLE:
            raise SystemExit(f"{row['file_name']}: linear ramp fraction "
                             f"{ramps['linear_ramp_fraction']:.4f} exceeds {MAX_RAMP_FRACTION_SAMPLE}")
        out_bytes = vals.tobytes() if sys.byteorder == "little" else _swap(vals)
        out = out_dir / f"{stem(row['file_name'])}.f64le.bin"
        out.write_bytes(out_bytes)
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(out_bytes),
            "value_count": row["value_count"],
            "source_file": row["file_name"],
            "source_object_id": row["object_id"],
            "source_variable": VAR,
            "source_byte_offset": row["pitot_begin"],
            "flight_base_time": info["base_time_string"],
            "nan_count": stats["nan_count"],
            "min": stats["min"],
            "max": stats["max"],
            "sha256": hashlib.sha256(out_bytes).hexdigest(),
            **ramps,
        })
        totals["samples"] += 1
        totals["values"] += row["value_count"]
        totals["bytes"] += len(out_bytes)
        totals["nan"] += stats["nan_count"]
        totals["linear_ramps"] += ramps["linear_ramp_count"]
        totals["linear_ramp_values"] += ramps["linear_ramp_values"]
        totals["linear_ramp_discontinuous_ends"] += ramps["linear_ramp_discontinuous_ends"]
        totals["samples_with_linear_ramps"] += ramps["linear_ramp_count"] > 0
        totals["samples_max_inside_linear_ramp"] += ramps["max_outside_linear_ramps"] != stats["max"]
        if ramps["linear_ramp_fraction"] > totals["max_sample_linear_ramp_fraction"]:
            totals["max_sample_linear_ramp_fraction"] = ramps["linear_ramp_fraction"]
            totals["max_sample_linear_ramp_fraction_file"] = row["file_name"]
        totals["longest_linear_ramp_values"] = max(totals["longest_linear_ramp_values"],
                                                   ramps["linear_ramp_max_len"])
        print(f"built {out.name} n={row['value_count']} nan={stats['nan_count']} "
              f"min={stats['min']:.4f} max={stats['max']:.4f} ramps={ramps['linear_ramp_count']} "
              f"ramp_frac={ramps['linear_ramp_fraction']:.4f} "
              f"max_out={ramps['max_outside_linear_ramps']:.4f}")
    totals["linear_ramp_fraction"] = totals["linear_ramp_values"] / totals["values"]
    if totals["linear_ramp_fraction"] > MAX_RAMP_FRACTION_CORPUS:
        raise SystemExit(f"corpus linear ramp fraction {totals['linear_ramp_fraction']:.4f} "
                         f"exceeds {MAX_RAMP_FRACTION_CORPUS}")
    with index.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(totals, indent=2) + "\n")
    print(f"build_totals {json.dumps(totals)}")
    return 0


def _swap(vals: array.array) -> bytes:
    c = array.array("d", vals)
    c.byteswap()
    return c.tobytes()


def _manifest_series(manifest_path: Path) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        return {}
    m = tomllib.loads(manifest_path.read_text())
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    raise SystemExit(f"manifest has no series {SERIES_ID}")


def cmd_verify(args) -> int:
    flights = load_flights(Path(args.flights))
    dl = Path(args.downloads)
    data_root = Path(args.data_root)
    index_rows = [json.loads(l) for l in Path(args.index).read_text().splitlines() if l.strip()]
    if len(index_rows) != len(flights):
        raise SystemExit(f"index has {len(index_rows)} rows, expected {len(flights)}")
    out_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*"))
    expected_names = sorted(f"{stem(r['file_name'])}.f64le.bin" for r in flights)
    if on_disk != expected_names:
        raise SystemExit("sample directory contents differ from the pinned flight list")
    total_bytes = 0
    total_values = 0
    total_nan = 0
    f32_exact = 0
    f32_checked = 0
    total_ramps = total_ramp_values = total_disc = flights_max_in_ramp = 0
    worst_frac, worst_file, worst_len = 0.0, "", 0
    for row, ix in zip(flights, index_rows):
        label = row["file_name"]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 64), ("float_format", "ieee754"), ("endianness", "little"),
                          ("element_size_bytes", 8), ("value_count", row["value_count"]),
                          ("sample_size_bytes", 8 * row["value_count"]), ("source_file", label)):
            if ix.get(key) != want:
                raise SystemExit(f"{label}: index {key}={ix.get(key)!r}, expected {want!r}")
        sample = data_root / ix["sample_path"]
        got = sample.read_bytes()
        if len(got) != 8 * row["value_count"]:
            raise SystemExit(f"{label}: sample size mismatch")
        if hashlib.sha256(got).hexdigest() != ix["sha256"]:
            raise SystemExit(f"{label}: sample sha256 differs from index")
        # Independent re-derivation: unpack big-endian source per element with struct,
        # repack little-endian, and compare bytes (NaN bit patterns preserved).
        check_header(header_path(dl, row).read_bytes(), row)
        src = span_path(dl, row).read_bytes()
        n = row["value_count"]
        chunk = 65536
        nan = 0
        lo = math.inf
        hi = -math.inf
        distinct = set()
        # Streaming ramp detector (independent of build's linear_ramp_spans):
        # at value index j the second difference centred on i = j-1 is tested.
        r_spans = []
        r_start = None
        pp = p = math.nan
        j = 0
        for start in range(0, n, chunk):
            m = min(chunk, n - start)
            be = struct.unpack(f">{m}d", src[8 * start:8 * (start + m)])
            if struct.pack(f"<{m}d", *be) != got[8 * start:8 * (start + m)]:
                raise SystemExit(f"{label}: sample bytes differ from re-derived source at value {start}")
            for x in be:
                if j >= 2:
                    lin = (not (math.isnan(pp) or math.isnan(p) or math.isnan(x))
                           and abs(x - 2.0 * p + pp) <= RAMP_REL_TOL * max(1.0, abs(p)))
                    if lin and r_start is None:
                        r_start = j - 1
                    elif not lin and r_start is not None:
                        if (j - 1) - r_start > RAMP_MIN_RUN:
                            r_spans.append((r_start - 1, j - 1))
                        r_start = None
                pp, p = p, x
                j += 1
                if x != x:
                    nan += 1
                    continue
                if not math.isfinite(x):
                    raise SystemExit(f"{label}: infinite value")
                lo = min(lo, x)
                hi = max(hi, x)
                if len(distinct) < 200_000:
                    distinct.add(x)
                if f32_checked < 400_000 and start % (chunk * 4) == 0:
                    f32_checked += 1
                    f32_exact += struct.unpack("<f", struct.pack("<f", x))[0] == x
        if nan != ix["nan_count"]:
            raise SystemExit(f"{label}: NaN count {nan} differs from index {ix['nan_count']}")
        if nan / n > MAX_NAN_FRACTION or lo == math.inf:
            raise SystemExit(f"{label}: NaN-dominated sample")
        if lo == hi or len(distinct) < MIN_DISTINCT:
            raise SystemExit(f"{label}: constant or degenerate sample")
        if lo < PLAUSIBLE_MIN or hi > PLAUSIBLE_MAX:
            raise SystemExit(f"{label}: implausible range {lo}..{hi}")
        if ix["min"] != lo or ix["max"] != hi:
            raise SystemExit(f"{label}: index min/max differ from recomputed")
        if r_start is not None and (n - 1) - r_start > RAMP_MIN_RUN:
            r_spans.append((r_start - 1, n - 1))
        # Second pass over the source for ramp membership, end jumps, max outside ramps.
        r_values = sum(b - a + 1 for a, b in r_spans)
        r_longest = max((b - a + 1 for a, b in r_spans), default=0)
        r_disc = 0
        for a_, b_ in r_spans:
            if b_ + 1 < n:
                last, nxt = struct.unpack_from(">2d", src, 8 * b_)
                if not math.isnan(nxt) and abs(nxt - last) > RAMP_JUMP_MPS:
                    r_disc += 1
        out_hi = -math.inf
        si = 0
        for k, (x,) in enumerate(struct.iter_unpack(">d", src)):
            while si < len(r_spans) and r_spans[si][1] < k:
                si += 1
            if si < len(r_spans) and r_spans[si][0] <= k:
                continue
            if not math.isnan(x) and x > out_hi:
                out_hi = x
        want = {
            "linear_ramp_count": len(r_spans),
            "linear_ramp_values": r_values,
            "linear_ramp_fraction": r_values / n,
            "linear_ramp_max_len": r_longest,
            "linear_ramp_discontinuous_ends": r_disc,
            "max_outside_linear_ramps": None if out_hi == -math.inf else out_hi,
        }
        for key, val in want.items():
            if ix.get(key) != val:
                raise SystemExit(f"{label}: index {key}={ix.get(key)!r}, recomputed {val!r}")
        if want["linear_ramp_fraction"] > MAX_RAMP_FRACTION_SAMPLE:
            raise SystemExit(f"{label}: linear ramp fraction {want['linear_ramp_fraction']:.4f} "
                             f"exceeds {MAX_RAMP_FRACTION_SAMPLE}")
        total_ramps += len(r_spans)
        total_ramp_values += r_values
        total_disc += r_disc
        flights_max_in_ramp += out_hi != hi
        if want["linear_ramp_fraction"] > worst_frac:
            worst_frac, worst_file, worst_len = want["linear_ramp_fraction"], label, r_longest
        total_bytes += len(got)
        total_values += n
        total_nan += nan
        print(f"verified {sample.name} n={n} nan={nan} distinct_capped={len(distinct)}")
    if f32_checked and f32_exact / f32_checked > 0.01:
        raise SystemExit(f"width honesty: {f32_exact}/{f32_checked} checked values are float32-exact")
    series = _manifest_series(Path(args.manifest))
    if series:
        if series.get("sample_count") != len(flights) or series.get("total_size_bytes") != total_bytes:
            raise SystemExit(
                f"manifest sample_count/total_size_bytes ({series.get('sample_count')}, "
                f"{series.get('total_size_bytes')}) != realized ({len(flights)}, {total_bytes})"
            )
    corpus_frac = total_ramp_values / total_values
    if corpus_frac > MAX_RAMP_FRACTION_CORPUS:
        raise SystemExit(f"corpus linear ramp fraction {corpus_frac:.4f} exceeds {MAX_RAMP_FRACTION_CORPUS}")
    print(f"verify_totals samples={len(flights)} values={total_values} bytes={total_bytes} "
          f"nan={total_nan} f32_exact={f32_exact}/{f32_checked} "
          f"linear_ramps={total_ramps} linear_ramp_values={total_ramp_values} "
          f"linear_ramp_fraction={corpus_frac:.5f} discontinuous_ends={total_disc} "
          f"flights_max_in_ramp={flights_max_in_ramp} "
          f"worst_flight={worst_file} worst_fraction={worst_frac:.4f} worst_longest={worst_len}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-eml")
    p.add_argument("--eml", required=True)
    p = sub.add_parser("check-listing")
    p.add_argument("--flights", required=True)
    p.add_argument("--listing", required=True)
    p = sub.add_parser("check-flight")
    p.add_argument("--flights", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--file-name", required=True)
    p.add_argument("--header-only", action="store_true")
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--flights", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--data-root", required=True)
        if name == "build":
            p.add_argument("--stats", required=True)
        else:
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {
        "check-eml": cmd_check_eml,
        "check-listing": cmd_check_listing,
        "check-flight": cmd_check_flight,
        "build": cmd_build,
        "verify": cmd_verify,
    }[args.cmd](args)


if __name__ == "__main__":
    raise SystemExit(main())
