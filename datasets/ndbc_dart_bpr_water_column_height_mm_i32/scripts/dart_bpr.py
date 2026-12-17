#!/usr/bin/env python3
"""NDBC DART historical BPR water-column height -> int32 millimetre samples.

Pure standard library. Subcommands:

  validate  check every downloaded .txt.gz (pinned size, gzip, header)
  build     emit one little-endian int32 sample per station-year file
  verify    independently re-parse the sources and check every sample/index row
  selftest  run the parsers on synthetic input

Source layout (one file per station-year, whitespace separated):

  #YY  MM DD hh mm ss T   HEIGHT
  #yr  mo dy hr mn  s -        m
  2015 01 01 00 00 00 1 5823.585

T = 1 is the 15-minute standard-mode record; T = 2 (1-minute) and T = 3
(15-second) are event-mode records at other cadences and are excluded.
HEIGHT is metres with exactly three decimals; 9999.000 (and, in a few 2004-2007
files, 99999.000) is the missing sentinel. Event-mode rows can be negative and a
few T=1 glitch values have five integer digits (~16 km); the grammar accepts
them and the plausibility window drops them.
"""
from __future__ import annotations

import argparse
import array
import gzip
import hashlib
import json
import os
import re
import sys
from pathlib import Path

DATASET_ID = "ndbc_dart_bpr_water_column_height_mm_i32"
SERIES_ID = "dart_bpr_water_column_height_mm_i32"
HEADER_1 = ["#YY", "MM", "DD", "hh", "mm", "ss", "T", "HEIGHT"]
HEADER_2 = ["#yr", "mo", "dy", "hr", "mn", "s", "-", "m"]
# Legacy layout (25 files, 2003-2006 deployments): a single header line without
# '#' and without the units line, e.g. "YYYY MM DD hh mm ss T   HEIGHT".
HEADER_LEGACY = ["YYYY", "MM", "DD", "hh", "mm", "ss", "T", "HEIGHT"]


def header_lines(lines: list[str]) -> int:
    """Return the number of header lines (2 modern, 1 legacy) or 0 if unknown."""
    if len(lines) >= 2 and lines[0].split() == HEADER_1 and lines[1].split() == HEADER_2:
        return 2
    if len(lines) >= 1 and lines[0].split() == HEADER_LEGACY:
        return 1
    return 0
SENTINELS = ("9999.000", "99999.000")
# Plausibility window for a deep-ocean BPR water-column height (metres).
# Values outside it are not observed in the probed files; they are dropped
# and counted (policy shared with verify).
PLAUSIBLE_MIN_MM = 100_000
PLAUSIBLE_MAX_MM = 8_000_000
MIN_VALUES = 1000
# Interleaved-deployment rule: a "persistent level switch" is a step of more
# than 5 m between consecutive retained values, preceded by a value within 1 m
# of the old level and followed by two values within 1 m of the new level (so
# single-sample spikes, their returns and drifting glitch runs do not count). A
# clean station-year has 0-2 (redeployment steps); files where an old and a new
# buoy at different depths are interleaved in alternating blocks have 20-79.
# Files with >= 10 switches are skipped as skipped_interleaved_deployments.
SWITCH_STEP_MM = 5000
SWITCH_HOLD_MM = 1000
MAX_LEVEL_SWITCHES = 9
HEIGHT_RE = re.compile(r"^(-?)([0-9]{1,5})\.([0-9]{3})$")


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open("r", encoding="ascii") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        if header != ["file_name", "station_id", "year", "size_bytes", "etag"]:
            raise SystemExit(f"unexpected sources.tsv header {header}")
        for line in handle:
            if not line.strip():
                continue
            name, station, year, size, etag = line.rstrip("\n").split("\t")
            if name != f"{station}t{year}.txt.gz":
                raise SystemExit(f"inconsistent sources row {line!r}")
            rows.append({"file_name": name, "station_id": station, "year": int(year),
                         "size_bytes": int(size), "etag": etag})
    if not rows:
        raise SystemExit("sources.tsv is empty")
    return rows


# ----------------------------------------------------------------------------
# build-side parser
# ----------------------------------------------------------------------------

def parse_build(text: str, file_year: int) -> dict:
    """Parse one decompressed station-year file (build path).

    file_year is the year of the <station>t<year> file; otherwise-valid T=1
    rows stamped with another year (misfiled blocks) are dropped.
    """
    lines = text.splitlines()
    nhead = header_lines(lines)
    if not nhead:
        raise ValueError(f"bad header {lines[:2]!r}")
    stats = {"rows_total": 0, "rows_t1": 0, "rows_t2": 0, "rows_t3": 0,
             "rows_other_t": 0, "t1_sentinel": 0, "t1_implausible": 0,
             "t1_off_year_dropped": 0, "t1_duplicate_ts": 0,
             "t1_duplicate_dropped": 0, "t1_backward_kept": 0, "t1_kept": 0}
    values = array.array("i")
    seen = set()       # every T=1 timestamp (diagnostic)
    kept_ts = set()    # timestamps of retained values (first valid value wins)
    prev_kept = None
    for lineno, line in enumerate(lines[nhead:], start=nhead + 1):
        if not line.strip():
            continue
        if line.startswith("#"):
            raise ValueError(f"line {lineno}: unexpected comment line")
        fields = line.split()
        if len(fields) != 8:
            raise ValueError(f"line {lineno}: expected 8 fields, got {len(fields)}")
        stats["rows_total"] += 1
        tcode = fields[6]
        if tcode == "2":
            stats["rows_t2"] += 1
            continue
        if tcode == "3":
            stats["rows_t3"] += 1
            continue
        if tcode != "1":
            stats["rows_other_t"] += 1
            continue
        stats["rows_t1"] += 1
        ts = tuple(int(x) for x in fields[:6])
        if ts in seen:
            stats["t1_duplicate_ts"] += 1
        seen.add(ts)
        height = fields[7]
        match = HEIGHT_RE.match(height)
        if not match:
            raise ValueError(f"line {lineno}: HEIGHT {height!r} is not a 3-decimal metre value")
        if height in SENTINELS:
            stats["t1_sentinel"] += 1
            continue
        mm = int(match.group(2)) * 1000 + int(match.group(3))
        if match.group(1) == "-":
            mm = -mm
        if mm < PLAUSIBLE_MIN_MM or mm > PLAUSIBLE_MAX_MM:
            stats["t1_implausible"] += 1
            continue
        # Off-year policy: an otherwise-valid row stamped with a year other
        # than the file's year is a misfiled block (e.g. Dec 2007 rows spliced
        # into 46407t2009, verbatim copies of 46407t2007) and is dropped.
        row_year = ts[0] if len(fields[0]) == 4 else 2000 + ts[0] if ts[0] < 70 else 1900 + ts[0]
        if row_year != file_year:
            stats["t1_off_year_dropped"] += 1
            continue
        # Duplicate-timestamp policy: a valid row whose timestamp already has a
        # retained value is dropped (verbatim re-sent month blocks, and the
        # second buoy's rows interleaved at the same timestamps during a
        # redeployment overlap). File order is otherwise preserved.
        if ts in kept_ts:
            stats["t1_duplicate_dropped"] += 1
            continue
        if prev_kept is not None and ts < prev_kept:
            stats["t1_backward_kept"] += 1
        kept_ts.add(ts)
        prev_kept = ts
        values.append(mm)
    stats["t1_kept"] = len(values)
    return {"values": values, "stats": stats}


def level_switches(values) -> int:
    n = 0
    for i in range(1, len(values) - 3):
        if (abs(values[i] - values[i - 1]) < SWITCH_HOLD_MM
                and abs(values[i + 1] - values[i]) > SWITCH_STEP_MM
                and abs(values[i + 2] - values[i + 1]) < SWITCH_HOLD_MM
                and abs(values[i + 3] - values[i + 1]) < SWITCH_HOLD_MM):
            n += 1
    return n


def to_le_bytes(values: array.array) -> bytes:
    out = array.array("i", values)
    if out.itemsize != 4:
        raise SystemExit("array('i') is not 32-bit on this platform")
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


# ----------------------------------------------------------------------------
# verify-side parser (written independently of parse_build)
# ----------------------------------------------------------------------------

ROW_RE = re.compile(
    r"^(\d{4}) (\d{2}) (\d{2}) (\d{2}) (\d{2}) (\d{2}) (\S+) +(\S+)$"
)


def parse_verify(raw: bytes, year: int) -> tuple[bytes, dict]:
    text = raw.decode("ascii")
    out = bytearray()
    counts = {"t1": 0, "sentinel": 0, "implausible": 0, "off_year": 0, "duplicate": 0,
              "kept": 0, "event": 0, "backward": 0}
    retained = {}
    order = []        # retained stamps in emission order
    year_token = f"{year:04d}"
    header_seen = 0
    legacy = False
    first = True
    for line in text.split("\n"):
        line = line.rstrip("\r").strip()
        if not line:
            continue
        if first:
            first = False
            if line.startswith("YYYY "):
                if " ".join(line.split()) != "YYYY MM DD hh mm ss T HEIGHT":
                    raise ValueError(f"bad legacy header {line!r}")
                legacy = True
                continue
        if line.startswith("#"):
            header_seen += 1
            continue
        m = ROW_RE.match(" ".join(line.split()))
        if not m:
            raise ValueError(f"unparseable row {line!r}")
        if m.group(7) != "1":
            counts["event"] += 1
            continue
        counts["t1"] += 1
        h = m.group(8)
        neg = h.startswith("-")
        whole, dot, frac = (h[1:] if neg else h).partition(".")
        if (dot != "." or len(frac) != 3 or not 1 <= len(whole) <= 5
                or not whole.isdigit() or not frac.isdigit()):
            raise ValueError(f"bad HEIGHT {h!r}")
        if h == "9999.000" or h == "99999.000":
            counts["sentinel"] += 1
            continue
        mm = int(whole + frac) * (-1 if neg else 1)
        if not (PLAUSIBLE_MIN_MM <= mm <= PLAUSIBLE_MAX_MM):
            counts["implausible"] += 1
            continue
        if m.group(1) != year_token:
            counts["off_year"] += 1
            continue
        stamp = "".join(m.group(i) for i in range(1, 7))
        if stamp in retained:
            counts["duplicate"] += 1
            continue
        if order and stamp < order[-1]:
            counts["backward"] += 1
        retained[stamp] = mm
        order.append(stamp)
        out += mm.to_bytes(4, "little", signed=True)
        counts["kept"] += 1
    if (legacy and header_seen != 0) or (not legacy and header_seen != 2):
        raise ValueError(f"unexpected header lines (legacy={legacy}, '#' lines={header_seen})")
    counts["increasing"] = all(a < b for a, b in zip(order, order[1:]))
    return bytes(out), counts


# ----------------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------------

def paths(repo_root: Path, data_dir: str) -> dict:
    base = repo_root / data_dir
    return {
        "base": base,
        "downloads": base / "downloads" / DATASET_ID,
        "samples": base / "samples" / DATASET_ID / SERIES_ID,
        "index": base / "index" / DATASET_ID / "samples.jsonl",
        "filtered": base / "filtered" / DATASET_ID,
    }


def cmd_validate(args) -> None:
    p = paths(Path(args.repo_root), args.data_dir)
    sources = read_sources(Path(args.sources))
    bad = 0
    for src in sources:
        f = p["downloads"] / src["file_name"]
        if not f.is_file():
            print(f"FATAL missing {f}", file=sys.stderr)
            bad += 1
            continue
        size = f.stat().st_size
        if size != src["size_bytes"]:
            print(f"FATAL size {src['file_name']} expected={src['size_bytes']} actual={size}", file=sys.stderr)
            bad += 1
            continue
        try:
            text = gzip.decompress(f.read_bytes()).decode("ascii")
        except Exception as exc:  # noqa: BLE001
            print(f"FATAL decode {src['file_name']}: {exc}", file=sys.stderr)
            bad += 1
            continue
        lines = text.splitlines()
        nhead = header_lines(lines)
        if not nhead or len(lines) <= nhead:
            print(f"FATAL header {src['file_name']}: {lines[:2]!r}", file=sys.stderr)
            bad += 1
            continue
        first = lines[nhead].split()
        if len(first) != 8 or not HEIGHT_RE.match(first[7]):
            print(f"FATAL first data row {src['file_name']}: {lines[nhead]!r}", file=sys.stderr)
            bad += 1
    if bad:
        raise SystemExit(f"payload validation failed for {bad} files")
    print(f"payload_validation=ok files={len(sources)} bytes={sum(s['size_bytes'] for s in sources)}")


def cmd_build(args) -> None:
    p = paths(Path(args.repo_root), args.data_dir)
    sources = read_sources(Path(args.sources))
    if p["samples"].exists():
        for old in p["samples"].glob("*.bin"):
            old.unlink()
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    stat_keys = ["rows_total", "rows_t1", "rows_t2", "rows_t3", "rows_other_t", "t1_sentinel",
                 "t1_implausible", "t1_off_year_dropped", "t1_duplicate_ts",
                 "t1_duplicate_dropped", "t1_backward_kept", "t1_kept"]
    totals = {k: 0 for k in stat_keys}
    emitted = 0
    total_bytes = 0
    skipped = []
    index_tmp = p["index"].with_suffix(".jsonl.tmp")
    stats_tmp = p["filtered"] / "file_stats.tsv.tmp"
    with index_tmp.open("w", encoding="utf-8") as index, stats_tmp.open("w", encoding="utf-8") as st:
        st.write("\t".join(["file_name", "station_id", "year", "status"] + stat_keys
                            + ["level_switches"]) + "\n")
        for src in sources:
            f = p["downloads"] / src["file_name"]
            if f.stat().st_size != src["size_bytes"]:
                raise SystemExit(f"size mismatch for {f}")
            text = gzip.decompress(f.read_bytes()).decode("ascii")
            try:
                parsed = parse_build(text, src["year"])
            except ValueError as exc:
                raise SystemExit(f"{src['file_name']}: {exc}") from exc
            stats = parsed["stats"]
            for k in stat_keys:
                totals[k] += stats[k]
            values = parsed["values"]
            stem = src["file_name"][: -len(".txt.gz")]
            if len(values) < MIN_VALUES:
                status = "skipped_below_min_values"
                skipped.append(src["file_name"])
            elif min(values) == max(values):
                status = "skipped_constant"
                skipped.append(src["file_name"])
            elif level_switches(values) > MAX_LEVEL_SWITCHES:
                status = "skipped_interleaved_deployments"
                skipped.append(src["file_name"])
            else:
                status = "emitted"
                payload = to_le_bytes(values)
                rel = Path("samples") / DATASET_ID / SERIES_ID / f"{stem}.bin"
                (p["base"] / rel).write_bytes(payload)
                row = {
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel.as_posix(),
                    "numeric_kind": "int",
                    "bit_width": 32,
                    "endianness": "little",
                    "element_size_bytes": 4,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "source_file": src["file_name"],
                    "station_id": src["station_id"],
                    "year": src["year"],
                    "unit": "mm",
                    "min": min(values),
                    "max": max(values),
                    "t1_rows": stats["rows_t1"],
                    "t1_sentinel_dropped": stats["t1_sentinel"],
                    "t1_implausible_dropped": stats["t1_implausible"],
                    "t1_off_year_dropped": stats["t1_off_year_dropped"],
                    "event_rows_excluded": stats["rows_t2"] + stats["rows_t3"] + stats["rows_other_t"],
                    "t1_duplicate_ts": stats["t1_duplicate_ts"],
                    "t1_duplicate_dropped": stats["t1_duplicate_dropped"],
                    "t1_backward_kept": stats["t1_backward_kept"],
                    "level_switches": level_switches(values),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
                index.write(json.dumps(row, sort_keys=True) + "\n")
                emitted += 1
                total_bytes += len(payload)
            st.write("\t".join([src["file_name"], src["station_id"], str(src["year"]), status]
                               + [str(stats[k]) for k in stat_keys]
                               + [str(level_switches(values))]) + "\n")
    os.replace(index_tmp, p["index"])
    os.replace(stats_tmp, p["filtered"] / "file_stats.tsv")
    summary = {"source_files": len(sources), "samples_emitted": emitted,
               "samples_skipped": len(skipped), "total_size_bytes": total_bytes,
               "total_values": total_bytes // 4, **{f"total_{k}": v for k, v in totals.items()}}
    (p["filtered"] / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    for k, v in summary.items():
        print(f"{k}={v}")
    if emitted == 0:
        raise SystemExit("no samples emitted")


def manifest_counts(manifest: Path) -> tuple[int, int]:
    text = manifest.read_text(encoding="utf-8")
    sc = re.search(r"^sample_count\s*=\s*(\d+)", text, re.M)
    tb = re.search(r"^total_size_bytes\s*=\s*(\d+)", text, re.M)
    if not sc or not tb:
        raise SystemExit("manifest lacks sample_count/total_size_bytes")
    return int(sc.group(1)), int(tb.group(1))


def cmd_verify(args) -> None:
    p = paths(Path(args.repo_root), args.data_dir)
    sources = read_sources(Path(args.sources))
    rows = {}
    with p["index"].open("r", encoding="utf-8") as handle:
        for line in handle:
            row = json.loads(line)
            if row["source_file"] in rows:
                raise SystemExit(f"duplicate index row for {row['source_file']}")
            rows[row["source_file"]] = row
    expected_files = set()
    total_bytes = 0
    total_values = 0
    total_off_year = 0
    global_min, global_max = None, None
    for src in sources:
        raw = gzip.decompress((p["downloads"] / src["file_name"]).read_bytes())
        payload, counts = parse_verify(raw, src["year"])
        n = counts["kept"]
        vals = array.array("i")
        vals.frombytes(payload)
        if sys.byteorder != "little":
            vals.byteswap()
        # independent re-count of persistent level switches (same rule)
        switches = sum(
            1 for z, a, b, c, d in zip(vals, vals[1:], vals[2:], vals[3:], vals[4:])
            if abs(a - z) < 1000 and abs(b - a) > 5000 and abs(c - b) < 1000
            and abs(d - b) < 1000)
        should_emit = n >= MIN_VALUES and min(vals) != max(vals) and switches < 10
        row = rows.get(src["file_name"])
        if not should_emit:
            if row is not None:
                raise SystemExit(f"{src['file_name']} has {n} values but was emitted")
            continue
        if row is None:
            raise SystemExit(f"{src['file_name']} qualifies ({n} values) but has no index row")
        expected_files.add(src["file_name"])
        sample = p["base"] / row["sample_path"]
        data = sample.read_bytes()
        if data != payload:
            raise SystemExit(f"sample bytes differ from re-derived values for {src['file_name']}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": n,
            "min": min(vals), "max": max(vals),
            "t1_sentinel_dropped": counts["sentinel"],
            "t1_implausible_dropped": counts["implausible"],
            "t1_off_year_dropped": counts["off_year"],
            "t1_duplicate_dropped": counts["duplicate"],
            "t1_backward_kept": counts["backward"],
            "level_switches": switches,
            "t1_rows": counts["t1"], "event_rows_excluded": counts["event"],
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        for key, want in checks.items():
            if row.get(key) != want:
                raise SystemExit(f"{src['file_name']}: index {key}={row.get(key)!r} expected {want!r}")
        if not counts["increasing"]:
            raise SystemExit(f"{src['file_name']}: retained timestamps are not strictly increasing")
        distinct = len(set(vals))
        if distinct < 10:
            raise SystemExit(f"{src['file_name']}: degenerate sample ({distinct} distinct values)")
        total_bytes += len(payload)
        total_values += n
        total_off_year += counts["off_year"]
        global_min = min(vals) if global_min is None else min(global_min, min(vals))
        global_max = max(vals) if global_max is None else max(global_max, max(vals))
    if set(rows) != expected_files:
        raise SystemExit(f"index rows for unexpected files: {sorted(set(rows) - expected_files)[:5]}")
    on_disk = sorted(x.name for x in p["samples"].glob("*.bin"))
    if len(on_disk) != len(expected_files):
        raise SystemExit(f"sample dir holds {len(on_disk)} files, expected {len(expected_files)}")
    m_count, m_bytes = manifest_counts(Path(args.manifest))
    if (m_count, m_bytes) != (len(expected_files), total_bytes):
        raise SystemExit(f"manifest sample_count/total_size_bytes {m_count}/{m_bytes} != realized "
                         f"{len(expected_files)}/{total_bytes}")
    if total_values < 10_000:
        raise SystemExit("below value floor")
    print(f"verify_ok samples={len(expected_files)} values={total_values} bytes={total_bytes} "
          f"min_mm={global_min} max_mm={global_max} off_year_dropped={total_off_year} "
          f"timestamps_strictly_increasing=all")


SYNTH = (
    "#YY  MM DD hh mm ss T   HEIGHT\n"
    "#yr  mo dy hr mn  s -        m\n"
    "2015 01 01 00 00 00 1 5823.585\n"
    "2015 01 01 00 15 00 1 5823.586\n"
    "2015 01 01 00 16 00 2 5823.590\n"
    "2015 01 01 00 16 15 3 5823.591\n"
    "2015 01 01 00 30 00 1 9999.000\n"
    "2015 01 01 00 45 00 1   11.147\n"
    "2015 01 01 01 00 00 1 0005.000\n"
    "2015 01 01 01 00 00 1 4000.007\n"
    "2015 01 01 00 50 00 1 1500.000\n"
    "2015 01 01 01 15 00 1 99999.000\n"
    "2015 01 01 01 30 00 1 15848.743\n"
    "2015 01 01 01 31 00 2   -4.847\n"
    "2015 01 01 01 45 00 1  -19.902\n"
    "2015 01 01 00 15 00 1 5823.600\n"
    "2015 01 01 00 30 00 1 5823.601\n"
    "2014 12 31 23 30 00 1 9999.000\n"
    "2014 12 31 23 45 00 1 5823.000\n"
)


def cmd_selftest(_args) -> None:
    parsed = parse_build(SYNTH, 2015)
    want = [5823585, 5823586, 4000007, 1500000, 5823601]
    assert list(parsed["values"]) == want, parsed["values"]
    s = parsed["stats"]
    assert (s["rows_t1"], s["rows_t2"], s["rows_t3"], s["t1_sentinel"], s["t1_implausible"],
            s["t1_off_year_dropped"], s["t1_duplicate_ts"], s["t1_duplicate_dropped"],
            s["t1_backward_kept"]) == (14, 2, 1, 3, 4, 1, 3, 1, 2), s
    payload, counts = parse_verify(SYNTH.encode("ascii"), 2015)
    assert payload == to_le_bytes(parsed["values"]), "build/verify disagree"
    assert payload[:4] == (5823585).to_bytes(4, "little"), payload[:4]
    assert counts == {"t1": 14, "sentinel": 3, "implausible": 4, "off_year": 1, "duplicate": 1,
                      "kept": 5, "event": 3, "backward": 2, "increasing": False}, counts
    # in-year-only input: retained stamps strictly increasing, no off-year rows
    clean = "\n".join(SYNTH.splitlines()[:4]) + "\n"
    cp, cc = parse_verify(clean.encode("ascii"), 2015)
    assert cc["increasing"] and cc["kept"] == 2 and cc["backward"] == 0, cc
    assert list(parse_build(clean, 2015)["values"]) == [5823585, 5823586]
    # the same rows read as another file year are all off-year
    assert parse_verify(clean.encode("ascii"), 2016)[1]["off_year"] == 2
    assert parse_build(clean, 2016)["stats"]["t1_off_year_dropped"] == 2
    legacy = "YYYY MM DD hh mm ss T   HEIGHT\r\n" + "".join(
        l + "\r\n" for l in SYNTH.splitlines()[2:])
    lp = parse_build(legacy, 2015)
    assert list(lp["values"]) == want, lp["values"]
    lpay, lcounts = parse_verify(legacy.encode("ascii"), 2015)
    assert lpay == payload and lcounts == counts, lcounts
    for badhead in ["YYYY MM DD hh mm ss T HEIGHT X\n", "#YY  MM DD hh mm ss T   HEIGHT\n"]:
        text = badhead + SYNTH.split("\n", 2)[2]
        for fn in (lambda: parse_build(text, 2015), lambda: parse_verify(text.encode(), 2015)):
            try:
                fn()
            except ValueError:
                pass
            else:
                raise AssertionError(f"accepted bad header {badhead!r}")
    for bad in ["2015 01 01 00 00 00 1 5823.58\n", "2015 01 01 00 00 00 1 --823.585\n",
                "2015 01 01 00 00 00 1 123456.000\n", "2015 01 01 00 00 00 1 5823,585\n",
                "2015 01 01 00 00 00 1 5823.5851\n"]:
        text = SYNTH.split("2015")[0] + bad
        for fn in (lambda: parse_build(text, 2015), lambda: parse_verify(text.encode(), 2015)):
            try:
                fn()
            except ValueError:
                pass
            else:
                raise AssertionError(f"accepted malformed row {bad!r}")
    base = [4000000 + (i % 7) for i in range(60)]
    assert level_switches(base) == 0
    spikes = list(base)
    for i in (10, 30, 50):
        spikes[i] = 1000000
    assert level_switches(spikes) == 0, level_switches(spikes)
    step = base[:30] + [x + 900000 for x in base[30:]]
    assert level_switches(step) == 1
    inter = [4000000 + (900000 if (i // 4) % 2 else 0) for i in range(60)]
    assert level_switches(inter) == 14, level_switches(inter)
    print("selftest_ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["validate", "build", "verify", "selftest"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources", default="")
    ap.add_argument("--manifest", default="")
    args = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify,
     "selftest": cmd_selftest}[args.command](args)


if __name__ == "__main__":
    main()
