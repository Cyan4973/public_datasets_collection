#!/usr/bin/env python3
"""NRCS SNOTEL hourly snow-pillow SWE (WTEQ) -> per station-water-year int16 samples.

Values are published in inches on a 0.1-inch lattice and stored as signed
int16 tenths of an inch (code = value * 10, exact; never clamped).

Subcommands:
  check  FILE STATION_ID STATE   classify one downloaded reportGenerator CSV
                                 (prints "data <rows>" or "nodata"; exit 2 if invalid)
  build                          emit samples, index and stats from local files only
  verify                         independently re-derive everything and compare
  selftest                       run the parsers on synthetic inputs

Pure standard library. Inclusion rules are fixed up front (see constants
below) and implemented twice: once in build (float arithmetic), once
independently in verify (csv module + decimal.Decimal + ordinal arithmetic).
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime as dt
import decimal
import hashlib
import io
import json
import re
import statistics
import struct
import sys
import tempfile
import tomllib
from pathlib import Path

DATASET_ID = "nrcs_snotel_hourly_snow_pillow_swe_i16"
PRIMARY = "snotel_wteq_hourly_i16"
AUX = "snotel_wteq_hour_offset_u16"
HEADER = "Date,Snow Water Equivalent (in)"
WATER_YEARS = (2022, 2023, 2024)
RANGE_START = "2021-10-01 00:00"
RANGE_END = "2024-09-30 23:00"
# Fixed inclusion rules, applied per station-water-year in this order:
MIN_VALID_HOURS = 1000            # fewer valid hours -> too_few_hours
# every value must be an exact tenth of an inch -> otherwise non_tenth (whole station-year excluded)
CODE_MIN, CODE_MAX = -32768, 32767  # int16 range of the tenths code -> otherwise out_of_range (never clamped)
MAX_MODE_SHARE = 0.80             # most frequent code above this share -> mode_dominated
# fewer than 2 distinct codes -> constant (covers all-zero station-years)
MIN_STATION_YEARS = 50            # recipe-level sanity floor
EXPECTED_STATIONS = 934

ROW_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2}) (\d{2}):(\d{2}),(-?\d+(?:\.\d+)?)?$")


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------- check
def classify(path: Path, sid: str, state: str) -> tuple[str, int]:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("not utf-8")
    lines = text.splitlines()
    if not lines:
        raise ValueError("empty body")
    if not lines[0].startswith("#"):
        raise ValueError("does not start with a reportGenerator comment block")
    comments = [ln for ln in lines if ln.startswith("#")]
    body = [ln for ln in lines if ln and not ln.startswith("#")]
    ctext = "\n".join(comments)
    if "Natural Resources Conservation Service" not in ctext:
        raise ValueError("comment block lacks the NRCS reportGenerator banner")
    if not body:
        # Comment-only reply: the hourly report for this triplet does not exist
        # ("Stations do not exist ...") or it has no rows at all.
        if f"Stations do not exist  {sid}:{state}:SNTL" in ctext or "Reporting Frequency: Hourly" in ctext:
            return "nodata", 0
        raise ValueError("comment-only reply without a recognised no-data marker")
    if "Reporting Frequency: Hourly" not in ctext:
        raise ValueError("comment block lacks 'Reporting Frequency: Hourly'")
    if body[0] != HEADER:
        raise ValueError(f"unexpected header {body[0]!r}")
    if len(body) == 1:
        return "nodata", 0  # header only: no hourly WTEQ in the range
    if f"({sid})" not in ctext or "SNOTEL Site" not in ctext:
        raise ValueError("comment block does not name this SNOTEL site")
    if f"Date Range: {RANGE_START} to {RANGE_END}" not in ctext:
        raise ValueError("comment block does not confirm the requested date range")
    if not re.search(r"Snow Water Equivalent\s+Value\s+.*\s+Inches\s+.*\s+WTEQ\s", ctext):
        raise ValueError("comment block does not describe element WTEQ in inches")
    rows = body[1:]
    for ln in rows:
        m = ROW_RE.match(ln)
        if not m:
            raise ValueError(f"malformed data row {ln[:60]!r}")
        stamp = ln[:16]
        if not (RANGE_START <= stamp <= RANGE_END):
            raise ValueError(f"row outside requested range {stamp}")
    return "data", len(rows)


def cmd_check(args: argparse.Namespace) -> int:
    try:
        kind, n = classify(Path(args.file), args.station_id, args.state)
    except (ValueError, OSError) as exc:
        print(f"invalid {exc}")
        return 2
    print(kind if kind == "nodata" else f"{kind} {n}")
    return 0


# --------------------------------------------------------------- paths/io
def paths(repo_root: str, data_dir: str) -> dict[str, Path]:
    root = Path(repo_root) / data_dir
    return {
        "root": root,
        "dl": root / "downloads" / DATASET_ID,
        "hourly": root / "downloads" / DATASET_ID / "hourly",
        "samples": root / "samples" / DATASET_ID,
        "index": root / "index" / DATASET_ID,
        "filtered": root / "filtered" / DATASET_ID,
    }


def read_plan(dl: Path) -> list[dict]:
    plan = dl / "download_plan.tsv"
    if not plan.is_file():
        raise SystemExit(f"missing {plan}; run download.sh first")
    with plan.open(newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows:
        raise SystemExit("empty download plan")
    return rows


def sample_name(state: str, sid: str, wy: int) -> str:
    return f"{state}_{int(sid):04d}_wy{wy}.bin"


def pack_i16(values: list[int]) -> bytes:
    return struct.pack(f"<{len(values)}h", *values)


# --------------------------------------------------------------------- build
def build_parse(path: Path) -> tuple[dict[int, list[tuple[int, str]]], str | None]:
    """Return {water_year: [(hour_offset, value_text), ...]} and a station-level error."""
    by_wy: dict[int, list[tuple[int, str]]] = collections.defaultdict(list)
    prev = None
    seen_header = False
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if not line or line.startswith("#"):
                continue
            if not seen_header:
                if line != HEADER:
                    raise SystemExit(f"{path}: bad header {line!r}")
                seen_header = True
                continue
            m = ROW_RE.match(line)
            if not m:
                raise SystemExit(f"{path}: malformed row {line!r}")
            y, mo, d, h, mi, val = m.groups()
            stamp = dt.datetime(int(y), int(mo), int(d), int(h), int(mi))
            if prev is not None and stamp <= prev:
                return {}, "non_monotonic_timestamps"
            prev = stamp
            wy = stamp.year + 1 if stamp.month >= 10 else stamp.year
            if wy not in WATER_YEARS:
                raise SystemExit(f"{path}: row outside WY2022-2024 {line!r}")
            if val is None or val == "":
                continue  # missing hour: dropped, never filled
            delta = stamp - dt.datetime(wy - 1, 10, 1)
            secs = delta.days * 86400 + delta.seconds
            if secs % 3600:
                by_wy[wy].append((-1, val))  # off the hourly lattice
            else:
                by_wy[wy].append((secs // 3600, val))
    return by_wy, None


def build_decide(entries: list[tuple[int, str]]) -> tuple[str, list[int], list[int]]:
    if len(entries) < MIN_VALID_HOURS:
        return "too_few_hours", [], []
    codes: list[int] = []
    offsets: list[int] = []
    for off, txt in entries:
        if off < 0:
            return "off_hour_lattice", [], []
        f = float(txt) * 10.0
        c = round(f)
        if abs(f - c) > 1e-6:
            return "non_tenth", [], []
        if c < CODE_MIN or c > CODE_MAX:
            return "out_of_range", [], []
        codes.append(c)
        offsets.append(off)
    counts = collections.Counter(codes)
    if len(counts) < 2:
        return "constant", [], []
    if max(counts.values()) / len(codes) > MAX_MODE_SHARE:
        return "mode_dominated", [], []
    return "included", codes, offsets


def cmd_build(args: argparse.Namespace) -> int:
    p = paths(args.repo_root, args.data_dir)
    plan = read_plan(p["dl"])
    for key in ("samples", "index", "filtered"):
        p[key].mkdir(parents=True, exist_ok=True)
    for sub in (PRIMARY, AUX):
        d = p["samples"] / sub
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_rows: list[dict] = []
    stats_rows: list[list] = []
    reasons: collections.Counter = collections.Counter()
    stations_with_data = 0
    negatives_kept = 0
    for row in sorted(plan, key=lambda r: (r["state"], int(r["station_id"]))):
        sid, state, status = row["station_id"], row["state"], row["status"]
        if status != "data":
            reasons["station_no_hourly_wteq"] += 1
            stats_rows.append([sid, state, "", 0, "station_no_hourly_wteq", "", "", "", "", ""])
            continue
        stations_with_data += 1
        src = p["hourly"] / row["file"]
        by_wy, err = build_parse(src)
        for wy in WATER_YEARS:
            entries = by_wy.get(wy, [])
            if err:
                reason, codes, offsets = err, [], []
            else:
                reason, codes, offsets = build_decide(entries)
            reasons[reason] += 1
            if reason != "included":
                stats_rows.append([sid, state, wy, len(entries), reason, "", "", "", "", ""])
                continue
            name = sample_name(state, sid, wy)
            prim = pack_i16(codes)
            aux = struct.pack(f"<{len(offsets)}H", *offsets)
            (p["samples"] / PRIMARY / name).write_bytes(prim)
            (p["samples"] / AUX / name).write_bytes(aux)
            counts = collections.Counter(codes)
            mode_v, mode_n = counts.most_common(1)[0]
            zero_share = counts.get(0, 0) / len(codes)
            neg = sum(1 for c in codes if c < 0)
            negatives_kept += neg
            stats_rows.append([sid, state, wy, len(codes), reason, min(codes), max(codes),
                               f"{mode_n / len(codes):.6f}", f"{zero_share:.6f}", neg])
            common = {"dataset_id": DATASET_ID, "station_id": sid, "state": state, "water_year": wy,
                      "endianness": "little", "value_count": len(codes)}
            index_rows.append({**common, "series_id": PRIMARY, "role": "primary",
                               "sample_path": f"samples/{DATASET_ID}/{PRIMARY}/{name}",
                               "numeric_kind": "int", "bit_width": 16, "element_size_bytes": 2,
                               "sample_size_bytes": len(prim), "min": min(codes), "max": max(codes),
                               "unit": "0.1 inch", "mode_value": mode_v,
                               "mode_share": round(mode_n / len(codes), 6),
                               "zero_share": round(zero_share, 6), "negative_count": neg,
                               "sha256": hashlib.sha256(prim).hexdigest()})
            index_rows.append({**common, "series_id": AUX, "role": "auxiliary",
                               "sample_path": f"samples/{DATASET_ID}/{AUX}/{name}",
                               "numeric_kind": "uint", "bit_width": 16, "element_size_bytes": 2,
                               "sample_size_bytes": len(aux), "min": min(offsets), "max": max(offsets),
                               "sha256": hashlib.sha256(aux).hexdigest()})
    with (p["index"] / "samples.jsonl").open("w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with (p["filtered"] / "station_year_stats.tsv").open("w") as fh:
        fh.write("station_id\tstate\twater_year\tvalid_hours\tdecision\tmin_code\tmax_code\tmode_share\tzero_share\tnegative_count\n")
        for r in stats_rows:
            fh.write("\t".join(str(x) for x in r) + "\n")
    prim_rows = [r for r in index_rows if r["series_id"] == PRIMARY]
    aux_rows = [r for r in index_rows if r["series_id"] == AUX]
    summary = {
        "stations_in_plan": len(plan),
        "stations_with_hourly_wteq": stations_with_data,
        "decisions": dict(sorted(reasons.items())),
        "primary_samples": len(prim_rows),
        "primary_values": sum(r["value_count"] for r in prim_rows),
        "primary_bytes": sum(r["sample_size_bytes"] for r in prim_rows),
        "aux_bytes": sum(r["sample_size_bytes"] for r in aux_rows),
        "median_values": statistics.median(r["value_count"] for r in prim_rows) if prim_rows else 0,
        "global_min_code": min((r["min"] for r in prim_rows), default=None),
        "global_max_code": max((r["max"] for r in prim_rows), default=None),
        "negative_values_kept": negatives_kept,
        "states": dict(sorted(collections.Counter(r["state"] for r in prim_rows).items())),
        "water_years": dict(sorted(collections.Counter(str(r["water_year"]) for r in prim_rows).items())),
    }
    (p["filtered"] / "build_summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    log(json.dumps(summary, sort_keys=True))
    if len(prim_rows) < MIN_STATION_YEARS:
        raise SystemExit(f"only {len(prim_rows)} station-years included")
    return 0


# -------------------------------------------------------------------- verify
def verify_expected(src: Path) -> dict[int, tuple[str, bytes, bytes]]:
    """Independent re-derivation using csv + decimal.Decimal + ordinal arithmetic."""
    text = src.read_text(encoding="utf-8")
    body = [ln for ln in text.splitlines() if ln and ln[0] != "#"]
    assert body and body[0] == HEADER, f"{src}: header"
    epoch = {wy: dt.date(wy - 1, 10, 1).toordinal() for wy in WATER_YEARS}
    per: dict[int, list[tuple[int, str]]] = {wy: [] for wy in WATER_YEARS}
    last = -1
    monotonic = True
    for rec in csv.reader(io.StringIO("\n".join(body[1:]))):
        assert len(rec) == 2, f"{src}: field count {rec}"
        stamp, val = rec
        d = dt.date.fromisoformat(stamp[:10])
        hh, mm = int(stamp[11:13]), int(stamp[14:16])
        absolute_minutes = (d.toordinal() * 24 + hh) * 60 + mm
        if absolute_minutes <= last:
            monotonic = False
        last = absolute_minutes
        wy = d.year + (1 if d.month > 9 else 0)
        assert wy in per, f"{src}: water year {wy}"
        if val.strip() == "":
            continue
        per[wy].append((absolute_minutes - epoch[wy] * 24 * 60, val))
    out: dict[int, tuple[str, bytes, bytes]] = {}
    for wy, entries in per.items():
        if not monotonic:
            out[wy] = ("non_monotonic_timestamps", b"", b"")
            continue
        if len(entries) < MIN_VALID_HOURS:
            out[wy] = ("too_few_hours", b"", b"")
            continue
        if any(m % 60 for m, _ in entries):
            out[wy] = ("off_hour_lattice", b"", b"")
            continue
        tenths = [decimal.Decimal(v) * 10 for _, v in entries]
        if any(t != t.to_integral_value() for t in tenths):
            out[wy] = ("non_tenth", b"", b"")
            continue
        ints = [int(t) for t in tenths]
        if min(ints) < -(1 << 15) or max(ints) > (1 << 15) - 1:
            out[wy] = ("out_of_range", b"", b"")
            continue
        hist: dict[int, int] = {}
        for v in ints:
            hist[v] = hist.get(v, 0) + 1
        if len(hist) < 2:
            out[wy] = ("constant", b"", b"")
            continue
        if max(hist.values()) > MAX_MODE_SHARE * len(ints):
            out[wy] = ("mode_dominated", b"", b"")
            continue
        prim = b"".join(v.to_bytes(2, "little", signed=True) for v in ints)
        aux = b"".join((m // 60).to_bytes(2, "little") for m, _ in entries)
        out[wy] = ("included", prim, aux)
    return out


def decode_i16(b: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(b)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def cmd_verify(args: argparse.Namespace) -> int:
    p = paths(args.repo_root, args.data_dir)
    plan = read_plan(p["dl"])
    pinned = set()
    with open(args.stations, newline="") as fh:
        for r in csv.DictReader(fh):
            pinned.add((r["Station Id"], r["State Code"]))
    assert len(pinned) == EXPECTED_STATIONS, f"pinned list has {len(pinned)} stations"
    plan_keys = {(r["station_id"], r["state"]) for r in plan}
    assert plan_keys == pinned, "download plan does not cover exactly the pinned SNTL station list"

    expected: dict[tuple[str, str], bytes] = {}
    decisions: collections.Counter = collections.Counter()
    for r in plan:
        src = p["hourly"] / r["file"]
        assert hashlib.sha256(src.read_bytes()).hexdigest() == r["sha256"], f"{src}: sha256 changed"
        assert src.stat().st_size == int(r["bytes"]), f"{src}: size changed"
        if r["status"] == "nodata":
            assert classify(src, r["station_id"], r["state"])[0] == "nodata", f"{src}: not nodata"
            decisions["station_no_hourly_wteq"] += 1
            continue
        assert r["status"] == "data", r
        for wy, (decision, prim, aux) in verify_expected(src).items():
            decisions[decision] += 1
            if decision == "included":
                expected[(PRIMARY, sample_name(r["state"], r["station_id"], wy))] = prim
                expected[(AUX, sample_name(r["state"], r["station_id"], wy))] = aux

    index = [json.loads(ln) for ln in (p["index"] / "samples.jsonl").read_text().splitlines() if ln]
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    seen = set()
    for row in index:
        for k in required:
            assert k in row, f"index row missing {k}"
        assert row["dataset_id"] == DATASET_ID and row["endianness"] == "little"
        key = (row["series_id"], Path(row["sample_path"]).name)
        assert key in expected, f"unexpected sample {row['sample_path']}"
        assert key not in seen, f"duplicate index row {key}"
        seen.add(key)
        data = (p["root"] / row["sample_path"]).read_bytes()
        assert data == expected[key], f"{row['sample_path']}: bytes differ from re-derivation"
        assert len(data) == row["sample_size_bytes"] == row["value_count"] * row["element_size_bytes"]
        assert row["bit_width"] == 16 and row["element_size_bytes"] == 2
        if row["series_id"] == PRIMARY:
            assert row["numeric_kind"] == "int" and row["role"] == "primary"
            vals = decode_i16(data)
            assert row["min"] == min(vals) and row["max"] == max(vals), f"{row['sample_path']}: min/max"
        else:
            assert row["numeric_kind"] == "uint" and row["role"] == "auxiliary"
    assert seen == set(expected), f"{len(set(expected) - seen)} expected samples missing from index"
    for sub in (PRIMARY, AUX):
        on_disk = {f.name for f in (p["samples"] / sub).glob("*")}
        want = {name for s, name in expected if s == sub}
        assert on_disk == want, f"{sub}: stray or missing files on disk"

    prim = {name: b for (s, name), b in expected.items() if s == PRIMARY}
    n = len(prim)
    assert n >= MIN_STATION_YEARS, f"only {n} station-years"
    counts_v = sorted(len(b) // 2 for b in prim.values())
    total_bytes = sum(len(b) for b in prim.values())
    assert total_bytes >= 10_000 and statistics.median(counts_v) >= 1000, "below repository floor"
    mode_shares, zero_shares, zero_delta = [], [], []
    neg_total = 0
    gmin, gmax = 1 << 16, -(1 << 16)
    for name, b in prim.items():
        vals = decode_i16(b)
        c = collections.Counter(vals)
        assert len(c) >= 2, f"{name}: constant"
        mode_shares.append(max(c.values()) / len(vals))
        zero_shares.append(c.get(0, 0) / len(vals))
        assert mode_shares[-1] <= MAX_MODE_SHARE, f"{name}: mode share {mode_shares[-1]:.3f}"
        zero_delta.append(sum(1 for i in range(1, len(vals)) if vals[i] == vals[i - 1]) / (len(vals) - 1))
        neg_total += sum(1 for v in vals if v < 0)
        gmin, gmax = min(gmin, min(vals)), max(gmax, max(vals))
    digests = collections.Counter(hashlib.sha256(b).hexdigest() for b in prim.values())
    assert max(digests.values()) == 1, "duplicate primary samples"

    manifest = tomllib.loads(Path(args.manifest).read_text())
    realized = {
        PRIMARY: (n, total_bytes),
        AUX: (n, sum(len(b) for (s, _), b in expected.items() if s == AUX)),
    }
    for series in manifest["series"]:
        want = realized[series["id"]]
        got = (series["sample_count"], series["total_size_bytes"])
        assert got == want, f"manifest {series['id']} claims {got}, realized {want}"

    def q(xs: list[float], f: float) -> float:
        xs = sorted(xs)
        return xs[min(len(xs) - 1, int(f * len(xs)))]

    report = {
        "decisions": dict(sorted(decisions.items())),
        "primary_samples": n,
        "primary_values": total_bytes // 2,
        "primary_bytes": total_bytes,
        "median_values": statistics.median(counts_v),
        "min_values": counts_v[0],
        "max_values": counts_v[-1],
        "mode_share_p50": round(q(mode_shares, 0.5), 4),
        "mode_share_p90": round(q(mode_shares, 0.9), 4),
        "mode_share_max": round(max(mode_shares), 4),
        "zero_share_p50": round(q(zero_shares, 0.5), 4),
        "zero_share_max": round(max(zero_shares), 4),
        "zero_delta_share_p50": round(q(zero_delta, 0.5), 4),
        "negative_values": neg_total,
        "global_min_code": gmin,
        "global_max_code": gmax,
    }
    log("verify_report " + json.dumps(report, sort_keys=True))
    with (p["filtered"] / "verify_mode_share.tsv").open("w") as fh:
        fh.write("sample\tvalue_count\tmode_share\tzero_share\tzero_delta_share\n")
        for (name, b), ms, zs, zd in zip(prim.items(), mode_shares, zero_shares, zero_delta):
            fh.write(f"{name}\t{len(b) // 2}\t{ms:.6f}\t{zs:.6f}\t{zd:.6f}\n")
    log("verify OK")
    return 0


# ------------------------------------------------------------------ selftest
def cmd_selftest(_: argparse.Namespace) -> int:
    def fake(rows: list[str], sid: str = "9") -> str:
        head = ["#----", "# Natural Resources Conservation Service ",
                "# Element Name           Value Type  Function Type  Function Duration  Base Data  Measurement Units  Sensor Depth  Element Code  Description",
                "# Snow Water Equivalent  Value       None           Instantaneous      N/A        Inches             N/A           WTEQ          Depth of water",
                f"# Test Site ({sid}) ", "# California  SNOTEL Site - 8000 ft",
                "# Reporting Frequency: Hourly; Date Range: %s to %s" % (RANGE_START, RANGE_END), "#"]
        return "\n".join(head + [HEADER] + rows) + "\n"

    def tenths(c: int) -> str:
        s = "-" if c < 0 else ""
        return f"{s}{abs(c) // 10}.{abs(c) % 10}"

    start = dt.datetime(2021, 10, 1)
    rows = []
    h = 0
    while True:
        t = start + dt.timedelta(hours=h)
        if t > dt.datetime(2024, 9, 30, 23):
            break
        wy = t.year + 1 if t.month >= 10 else t.year
        if h % 7 == 3:
            h += 1
            continue  # missing hour (omitted row)
        if wy == 2022:
            v = tenths(((h * 3) % 1200) - 3)  # includes negatives -0.3..-0.1 and values > 100 in
        elif wy == 2023:
            v = "12.35" if h % 1000 == 1 else tenths((h // 40) % 900)  # one non-tenth value
        else:
            v = "0.0" if h % 10 else "0.5"  # 90% zeros -> mode_dominated
        if h % 11 == 5:
            v = ""  # blank value row
        rows.append(f"{t:%Y-%m-%d %H:%M},{v}")
        h += 1
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / "x.csv"
        f.write_text(fake(rows))
        assert classify(f, "9", "CA")[0] == "data"
        by_wy, err = build_parse(f)
        assert err is None
        b = {wy: build_decide(by_wy[wy]) for wy in WATER_YEARS}
        v = verify_expected(f)
        assert [b[w][0] for w in WATER_YEARS] == ["included", "non_tenth", "mode_dominated"], [b[w][0] for w in WATER_YEARS]
        assert [v[w][0] for w in WATER_YEARS] == ["included", "non_tenth", "mode_dominated"], [v[w][0] for w in WATER_YEARS]
        assert pack_i16(b[2022][1]) == v[2022][1]
        assert struct.pack(f"<{len(b[2022][2])}H", *b[2022][2]) == v[2022][2]
        assert min(b[2022][1]) == -3 and max(b[2022][1]) > 1000, (min(b[2022][1]), max(b[2022][1]))
        offs = b[2022][2]
        assert offs[0] == 0 and offs == sorted(offs) and max(offs) <= 8759
        exp_first = [((hh * 3) % 1200) - 3 for hh in range(0, 60) if hh % 7 != 3 and hh % 11 != 5]
        assert b[2022][1][: len(exp_first)] == exp_first
        assert list(decode_i16(v[2022][1]))[: len(exp_first)] == exp_first
        # float rounding cases that must map to exact codes
        for txt, code in (("0.1", 1), ("0.3", 3), ("85.0", 850), ("-0.2", -2), ("153.7", 1537), ("2", 20)):
            assert build_decide([(i, txt if i % 2 == 0 else "1.0") for i in range(MIN_VALID_HOURS)])[1][0] == code, txt
        # out-of-range code (> int16) is excluded, never clamped
        big = [(i, "0.0" if i % 2 else "3276.8") for i in range(MIN_VALID_HOURS)]
        assert build_decide(big)[0] == "out_of_range"
        # constant (all-zero) station-year
        assert build_decide([(i, "0.0") for i in range(MIN_VALID_HOURS)])[0] == "constant"
        # no-data and invalid payloads
        banner = "#--- WARNING\n# Natural Resources Conservation Service \n"
        f.write_text(banner + "# Reporting Frequency: Hourly\n#\n")
        assert classify(f, "9", "CA") == ("nodata", 0)
        f.write_text(banner + "#--- ERROR\n# Stations do not exist  9:CA:SNTL\n#\n")
        assert classify(f, "9", "CA") == ("nodata", 0)
        for bad in (banner + "# something else\n", "", "<html>blocked</html>\n",
                    fake(["2021-10-01 00:00,abc"]), fake(["2020-10-01 00:00,1.0"]),
                    fake(["2021-10-01 00:00,1.0"]).replace(HEADER, "Date,Snow Depth (in)"),
                    fake(["2021-10-01 00:00,1.0"]).replace("WTEQ", "SNWD")):
            f.write_text(bad)
            try:
                classify(f, "9", "CA")
                raise AssertionError(f"invalid payload accepted: {bad[:80]!r}")
            except ValueError:
                pass
        f.write_text(fake([]))
        assert classify(f, "9", "CA") == ("nodata", 0)
        # non-monotonic
        f.write_text(fake(["2021-10-01 01:00,1.0", "2021-10-01 00:00,2.0"]))
        assert build_parse(f)[1] == "non_monotonic_timestamps"
        assert verify_expected(f)[2022][0] == "non_monotonic_timestamps"
    log("selftest OK")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("file")
    c.add_argument("station_id")
    c.add_argument("state")
    for name in ("build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--stations")
        s.add_argument("--manifest")
    sub.add_parser("selftest")
    args = ap.parse_args()
    return {"check": cmd_check, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
