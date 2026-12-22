#!/usr/bin/env python3
"""EarthScope MUSTANG noise-pdf (v1, format=text) for USArray TA BHZ station-years.

Subcommands (pure standard library, no network I/O):
  selftest                      parser self-test on synthetic responses
  select   --listing L --out S  derive full-calendar-year station-years from the
                                fdsnws-station TA BHZ channel listing
  check-listing --listing L --selection S
                                compare the live listing with the pinned selection
  inspect  --file F --year Y    validate one downloaded response (exit 1 if invalid)
  build    --selection S --downloads D --data-root R
  verify   --selection S --downloads D --data-root R
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import math
import os
import re
import struct
import sys
from collections import Counter
from datetime import datetime, timedelta

DATASET_ID = "earthscope_mustang_ta_bhz_noise_pdf_hits_u16"
SERIES_HITS = "noise_pdf_hits_u16"
SERIES_POWER = "noise_pdf_power_db_i16"
SERIES_FREQ = "noise_pdf_freq_hz_f32"
COLUMN_HEADER = "#freq(hz), power(db), hits"
# MUSTANG PSDs are 1-hour windows with 50% overlap restarted each day: at most
# 47 PSDs per UTC day (observed exactly 47 x days in full probe years).
PSD_PER_DAY = 47
COVERAGE_FRACTION = 0.90
MIN_DISTINCT_HITS = 200
MAX_MODE_SHARE = 0.50

# The 96 1/8-octave frequency-bin centres (Hz) of noise-pdf v1 for 40 sps BHZ
# channels, exactly as printed by the service (pinned from TA.121A 2012, and
# identical in every probe 2007-2019).
CANONICAL_FREQS = (
    "0.0052556 0.00573128 0.00625 0.00681567 0.00743254 0.00810525 0.00883883 "
    "0.00963882 0.0105112 0.0114626 0.0125 0.0136313 0.0148651 0.0162105 0.0176777 "
    "0.0192776 0.0210224 0.0229251 0.025 0.0272627 0.0297302 0.032421 0.0353553 "
    "0.0385553 0.0420448 0.0458502 0.05 0.0545254 0.0594604 0.064842 0.0707107 "
    "0.0771105 0.0840896 0.0917004 0.1 0.109051 0.118921 0.129684 0.141421 0.154221 "
    "0.168179 0.183401 0.2 0.218102 0.237841 0.259368 0.282843 0.308442 0.336359 "
    "0.366802 0.4 0.436203 0.475683 0.518736 0.565685 0.616884 0.672717 0.733603 0.8 "
    "0.872406 0.951366 1.03747 1.13137 1.23377 1.34543 1.46721 1.6 1.74481 1.90273 "
    "2.07494 2.26274 2.46754 2.69087 2.93441 3.2 3.48962 3.80546 4.14989 4.52548 "
    "4.93507 5.38174 5.86883 6.4 6.97925 7.61093 8.29977 9.05097 9.87015 10.7635 "
    "11.7377 12.8 13.9585 15.2219 16.5995 18.1019 19.7403"
).split()
assert len(CANONICAL_FREQS) == 96

FREQ_RE = re.compile(r"^[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$")
INT_RE = re.compile(r"^-?[0-9]+$")
UINT_RE = re.compile(r"^[0-9]+$")
STAMP_RE = re.compile(r"^# (start|end)=([0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2})$")


class ParseError(ValueError):
    pass


def parse_response(text: str) -> dict:
    """Strictly parse one noise-pdf text response.

    Returns {start, end, freqs (str, in order), rows: [(freq_str, power, hits)]}.
    """
    if not text.startswith("#"):
        raise ParseError("response does not start with '#' (HTML or error body?)")
    lines = text.split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    start = end = None
    header_seen = False
    rows: list[tuple[str, int, int]] = []
    for n, line in enumerate(lines, 1):
        if line.endswith("\r"):
            line = line[:-1]
        if line.startswith("#"):
            if rows:
                raise ParseError(f"line {n}: comment after data")
            m = STAMP_RE.match(line)
            if m:
                if m.group(1) == "start":
                    if start is not None:
                        raise ParseError("duplicate start")
                    start = m.group(2)
                else:
                    if end is not None:
                        raise ParseError("duplicate end")
                    end = m.group(2)
            elif line == COLUMN_HEADER:
                header_seen = True
            elif line.strip() != "#":
                raise ParseError(f"line {n}: unexpected header line {line[:60]!r}")
            continue
        if not header_seen or start is None or end is None:
            raise ParseError(f"line {n}: data before complete header")
        parts = line.split(",")
        if len(parts) != 3:
            raise ParseError(f"line {n}: expected 3 fields, got {len(parts)}")
        f, p, h = (x.strip() for x in parts)
        if not FREQ_RE.match(f) or not INT_RE.match(p) or not UINT_RE.match(h):
            raise ParseError(f"line {n}: malformed values {line[:60]!r}")
        hits = int(h)
        if hits < 1:
            raise ParseError(f"line {n}: hits {hits} < 1")
        rows.append((f, int(p), hits))
    if not header_seen or start is None or end is None:
        raise ParseError("incomplete header")
    if not rows:
        raise ParseError("no data rows")
    freqs: list[str] = []
    prev_power = None
    for f, p, _ in rows:
        if not freqs or freqs[-1] != f:
            if freqs and not float(f) > float(freqs[-1]):
                raise ParseError(f"frequency {f} not ascending / not contiguous")
            freqs.append(f)
            prev_power = None
        if prev_power is not None and not p > prev_power:
            raise ParseError(f"power {p} not strictly ascending within {f}")
        prev_power = p
    return {"start": start, "end": end, "freqs": freqs, "rows": rows}


def psd_counts(rows) -> dict:
    counts: dict[str, int] = {}
    for f, _, h in rows:
        counts[f] = counts.get(f, 0) + h
    return counts


def year_days(year: int) -> int:
    return 366 if calendar.isleap(year) else 365


def coverage_threshold(year: int) -> int:
    return math.ceil(COVERAGE_FRACTION * PSD_PER_DAY * year_days(year))


def decide(parsed: dict, year: int) -> tuple[str | None, dict]:
    """Return (rejection_reason or None, stats)."""
    rows = parsed["rows"]
    counts = psd_counts(rows)
    vals = set(counts.values())
    stats = {
        "start": parsed["start"],
        "end": parsed["end"],
        "n_rows": len(rows),
        "n_freq": len(parsed["freqs"]),
        "psd_count_min": min(counts.values()),
        "psd_count_max": max(counts.values()),
        "threshold": coverage_threshold(year),
    }
    if parsed["start"] != f"{year}-01-01T00:00:00" or parsed["end"] != f"{year}-12-31T23:59:59":
        return "partial_year_span", stats
    if parsed["freqs"] != CANONICAL_FREQS:
        return "frequency_bins_not_canonical_96", stats
    if len(vals) != 1:
        return "psd_count_not_uniform_across_frequencies", stats
    psd = vals.pop()
    if psd < coverage_threshold(year):
        return "below_coverage_threshold", stats
    if psd > PSD_PER_DAY * year_days(year):
        return "psd_count_above_47_per_day", stats
    hits = [h for _, _, h in rows]
    if max(hits) > 65535:
        return "hits_exceed_uint16", stats
    c = Counter(hits)
    if len(c) < MIN_DISTINCT_HITS:
        return "degenerate_few_distinct_hits", stats
    if c.most_common(1)[0][1] / len(hits) >= MAX_MODE_SHARE:
        return "degenerate_mode_share", stats
    powers = [p for _, p, _ in rows]
    if min(powers) < -32768 or max(powers) > 32767:
        return "power_exceeds_int16", stats
    return None, stats


def f32(x: str) -> float:
    return struct.unpack("<f", struct.pack("<f", float(x)))[0]


# ----------------------------------------------------------------- selection

def parse_listing(path: str) -> dict:
    """station -> list of (start, end, sensor, rate) for empty-location BHZ epochs."""
    with open(path, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    if not lines or not lines[0].startswith("#Network | Station | Location | Channel"):
        raise SystemExit("bad fdsnws-station listing header")
    out: dict[str, list] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        r = line.split("|")
        if len(r) != 17:
            raise SystemExit(f"bad listing row: {line[:80]}")
        if r[0] != "TA" or r[3] != "BHZ":
            raise SystemExit(f"foreign listing row: {line[:80]}")
        if r[2] != "":
            continue
        s = datetime.fromisoformat(r[15][:19])
        e = datetime.fromisoformat(r[16][:19]) if r[16].strip() else datetime(2100, 1, 1)
        out.setdefault(r[1], []).append((s, e, r[10].strip(), r[14].strip()))
    return out


def select_station_years(listing: dict) -> list[dict]:
    rows = []
    for sta in sorted(listing):
        eps = sorted(listing[sta])
        merged: list[list] = []
        for s, e, _, _ in eps:
            if merged and s <= merged[-1][1] + timedelta(days=1):
                merged[-1][1] = max(merged[-1][1], e)
            else:
                merged.append([s, e])
        for y in range(2004, 2026):
            a, b = datetime(y, 1, 1), datetime(y + 1, 1, 1)
            if not any(s <= a and e >= b for s, e in merged):
                continue
            over = [x for x in eps if x[0] < b and x[1] > a]
            if any(x[3] != "40.0" for x in over):
                continue
            sensors = sorted({x[2] for x in over})
            rows.append({"station": sta, "year": y, "n_epochs": len(over), "sensors": ";".join(sensors)})
    return rows


def read_selection(path: str) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header[:2] != ["station", "year"]:
            raise SystemExit("bad selection header")
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            r = dict(zip(header, line.rstrip("\n").split("\t")))
            r["year"] = int(r["year"])
            out.append(r)
    keys = [(r["station"], r["year"]) for r in out]
    if len(keys) != len(set(keys)):
        raise SystemExit("duplicate station-year in selection")
    return out


def response_name(sta: str, year: int) -> str:
    return f"TA.{sta}.--.BHZ.M.{year}.txt"


# ----------------------------------------------------------------- commands

def cmd_select(args) -> int:
    rows = select_station_years(parse_listing(args.listing))
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("station\tyear\tn_epochs\tsensors\n")
        for r in rows:
            fh.write(f"{r['station']}\t{r['year']}\t{r['n_epochs']}\t{r['sensors']}\n")
    print(f"selected {len(rows)} station-years from {len({r['station'] for r in rows})} stations -> {args.out}")
    return 0


def cmd_check_listing(args) -> int:
    live = {(r["station"], r["year"]) for r in select_station_years(parse_listing(args.listing))}
    pinned = {(r["station"], r["year"]) for r in read_selection(args.selection)}
    gone, new = sorted(pinned - live), sorted(live - pinned)
    print(f"listing check: pinned={len(pinned)} live={len(live)} pinned_not_in_live={len(gone)} live_not_pinned={len(new)}")
    for k in gone[:20]:
        print(f"  WARNING pinned station-year no longer derivable from listing: {k}")
    # the pinned selection stays authoritative; only a wholesale change is fatal
    if len(gone) > 0.05 * len(pinned):
        print("FATAL: more than 5% of pinned station-years disappeared from the listing", file=sys.stderr)
        return 1
    return 0


def cmd_inspect(args) -> int:
    with open(args.file, "rb") as fh:
        raw = fh.read()
    try:
        text = raw.decode("ascii")
        if "<html" in text[:2000].lower() or text.lstrip().startswith("Error"):
            raise ParseError("HTML or error body")
        parsed = parse_response(text)
    except (UnicodeDecodeError, ParseError) as exc:
        print(f"invalid {args.file}: {exc}", file=sys.stderr)
        return 1
    y = args.year
    if not (f"{y}-01-01T00:00:00" <= parsed["start"] <= parsed["end"] < f"{y + 1}-01-01T00:00:00"):
        print(f"invalid {args.file}: span {parsed['start']}..{parsed['end']} outside {y}", file=sys.stderr)
        return 1
    return 0


def load_sha_list(path: str) -> dict:
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    digest, size, name = line.rstrip("\n").split("\t")
                    out[name] = (digest, int(size))
    return out


def iter_station_years(args):
    sha = load_sha_list(os.path.join(args.downloads, "responses.tsv"))
    for r in read_selection(args.selection):
        name = response_name(r["station"], r["year"])
        path = os.path.join(args.downloads, "responses", name)
        if not os.path.exists(path):
            raise SystemExit(f"missing download {path}; run download.sh")
        with open(path, "rb") as fh:
            raw = fh.read()
        rec = sha.get(name)
        if rec is None:
            raise SystemExit(f"{name} not in responses.tsv; re-run download.sh")
        if rec != (hashlib.sha256(raw).hexdigest(), len(raw)):
            raise SystemExit(f"{name}: sha256/size differ from responses.tsv")
        yield r, name, raw


def cmd_build(args) -> int:
    root = args.data_root
    sample_root = os.path.join(root, "samples", DATASET_ID)
    index_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (SERIES_HITS, SERIES_POWER, SERIES_FREQ):
        p = os.path.join(sample_root, d)
        os.makedirs(p, exist_ok=True)
        for old in os.listdir(p):
            if old.endswith(".bin"):
                os.remove(os.path.join(p, old))
    os.makedirs(index_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)
    index_rows, rejected, reasons = [], [], Counter()
    kept = 0
    for r, name, raw in iter_station_years(args):
        sta, y = r["station"], r["year"]
        if not raw:
            reasons["no_data"] += 1
            rejected.append({"station": sta, "year": y, "reason": "no_data"})
            continue
        try:
            parsed = parse_response(raw.decode("ascii"))
        except (UnicodeDecodeError, ParseError) as exc:
            raise SystemExit(f"{name}: unparseable response passed download validation: {exc}")
        reason, stats = decide(parsed, y)
        if reason:
            reasons[reason] += 1
            rejected.append({"station": sta, "year": y, "reason": reason, **stats})
            continue
        rows = parsed["rows"]
        n = len(rows)
        base = f"TA.{sta}.{y}.bin"
        payloads = {
            SERIES_HITS: ("uint", 16, struct.pack(f"<{n}H", *(h for _, _, h in rows))),
            SERIES_POWER: ("int", 16, struct.pack(f"<{n}h", *(p for _, p, _ in rows))),
            SERIES_FREQ: ("float", 32, struct.pack(f"<{n}f", *(float(f) for f, _, _ in rows))),
        }
        digest = hashlib.sha256(raw).hexdigest()
        for sid, (kind, width, blob) in payloads.items():
            rel = os.path.join("samples", DATASET_ID, sid, base)
            with open(os.path.join(root, rel), "wb") as fh:
                fh.write(blob)
            if sid == SERIES_HITS:
                vals = [h for _, _, h in rows]
            elif sid == SERIES_POWER:
                vals = [p for _, p, _ in rows]
            else:
                vals = [f32(f) for f, _, _ in rows]
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                "numeric_kind": kind, "bit_width": width, "endianness": "little",
                "element_size_bytes": width // 8, "sample_size_bytes": len(blob), "value_count": n,
                "station": sta, "year": y, "psd_count": stats["psd_count_min"],
                "n_freq": stats["n_freq"], "min": min(vals), "max": max(vals),
                "response_file": name, "response_sha256": digest, "response_bytes": len(raw),
                "sensors": r.get("sensors", ""),
            })
        kept += 1
    if kept == 0:
        raise SystemExit("no station-year kept")
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    hits_rows = [x for x in index_rows if x["series_id"] == SERIES_HITS]
    summary = {
        "selected": kept + len(rejected), "kept": kept, "rejected": len(rejected),
        "rejection_reasons": dict(sorted(reasons.items())),
        "kept_by_year": dict(sorted(Counter(x["year"] for x in hits_rows).items())),
        "hits_values": sum(x["value_count"] for x in hits_rows),
        "hits_bytes": sum(x["sample_size_bytes"] for x in hits_rows),
        "rejected_station_years": rejected,
    }
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "rejected_station_years"}, sort_keys=True))
    for sid in (SERIES_HITS, SERIES_POWER, SERIES_FREQ):
        mine = [x for x in index_rows if x["series_id"] == sid]
        print(f"series {sid}: samples={len(mine)} bytes={sum(x['sample_size_bytes'] for x in mine)}")
    return 0


# ------------------------------------------------------------------- verify
# Independent re-derivation: a second, regex-free tokenizer re-reads each
# response, re-applies the policy, and compares every stored byte.

def reparse_independent(raw: bytes) -> tuple[str, str, list]:
    text = raw.decode("ascii")
    start = end = None
    rows = []
    for line in text.splitlines():
        if line.startswith("# start="):
            start = line[len("# start="):]
        elif line.startswith("# end="):
            end = line[len("# end="):]
        elif line.startswith("#"):
            continue
        elif line:
            a, b, c = line.split(",")
            rows.append((a.strip(), int(b), int(c)))
    return start, end, rows


def cmd_verify(args) -> int:
    root = args.data_root
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    by_key = {(x["series_id"], x["station"], x["year"]): x for x in index}
    if len(by_key) != len(index):
        raise SystemExit("duplicate index rows")
    expected_keep = set()
    n_checked = 0
    for r, name, raw in iter_station_years(args):
        sta, y = r["station"], r["year"]
        if not raw:
            continue
        start, end, rows = reparse_independent(raw)
        freqs = []
        for f, _, _ in rows:
            if not freqs or freqs[-1] != f:
                freqs.append(f)
        tot = {}
        for f, _, h in rows:
            tot[f] = tot.get(f, 0) + h
        days = 366 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 365
        psd = set(tot.values())
        hits = [h for _, _, h in rows]
        c = Counter(hits)
        ok = (start == f"{y}-01-01T00:00:00" and end == f"{y}-12-31T23:59:59"
              and freqs == CANONICAL_FREQS and len(psd) == 1
              and 0.9 * 47 * days <= min(psd) <= 47 * days
              and min(hits) >= 1 and max(hits) <= 65535
              and len(c) >= MIN_DISTINCT_HITS and c.most_common(1)[0][1] < MAX_MODE_SHARE * len(hits))
        if not ok:
            if (SERIES_HITS, sta, y) in by_key:
                raise SystemExit(f"{sta} {y}: kept by build but fails the policy")
            continue
        expected_keep.add((sta, y))
        n = len(rows)
        want = {
            SERIES_HITS: b"".join(h.to_bytes(2, "little") for h in hits),
            SERIES_POWER: b"".join(p.to_bytes(2, "little", signed=True) for _, p, _ in rows),
            SERIES_FREQ: b"".join(struct.pack("<f", float(f)) for f, _, _ in rows),
        }
        for sid, blob in want.items():
            row = by_key.get((sid, sta, y))
            if row is None:
                raise SystemExit(f"{sta} {y}: passes the policy but {sid} not in index")
            with open(os.path.join(root, row["sample_path"]), "rb") as fh:
                got = fh.read()
            if got != blob:
                raise SystemExit(f"{row['sample_path']}: bytes differ from re-derived values")
            if row["value_count"] != n or row["sample_size_bytes"] != len(got):
                raise SystemExit(f"{row['sample_path']}: index counts wrong")
            if row["endianness"] != "little" or row["element_size_bytes"] * n != len(got):
                raise SystemExit(f"{row['sample_path']}: index layout wrong")
        # degeneracy of auxiliaries
        if len({p for _, p, _ in rows}) < 50:
            raise SystemExit(f"{sta} {y}: power axis degenerate")
        n_checked += 1
    kept = {(x["station"], x["year"]) for x in index if x["series_id"] == SERIES_HITS}
    if kept != expected_keep:
        raise SystemExit(f"kept set mismatch: build-only={sorted(kept - expected_keep)[:5]} verify-only={sorted(expected_keep - kept)[:5]}")
    for sid in (SERIES_POWER, SERIES_FREQ):
        if {(x["station"], x["year"]) for x in index if x["series_id"] == sid} != kept:
            raise SystemExit(f"{sid}: sample set differs from hits")
    # whole-series degeneracy: hits must not be near-identical across samples
    digests = Counter()
    for x in index:
        if x["series_id"] == SERIES_HITS:
            with open(os.path.join(root, x["sample_path"]), "rb") as fh:
                digests[hashlib.sha256(fh.read()).hexdigest()] += 1
    dup = sum(v - 1 for v in digests.values() if v > 1)
    if dup:
        raise SystemExit(f"{dup} duplicate hits samples (identical bytes)")
    hit_sizes = sorted(x["value_count"] for x in index if x["series_id"] == SERIES_HITS)
    print(f"verify ok: station_years={n_checked} hits_values={sum(hit_sizes)} median_values={hit_sizes[len(hit_sizes)//2]} min={hit_sizes[0]} max={hit_sizes[-1]}")
    return 0


# ----------------------------------------------------------------- selftest

def synth(year: int, psd: int, freqs=CANONICAL_FREQS, start=None, end=None) -> str:
    out = ["#", f"# start={start or f'{year}-01-01T00:00:00'}", f"# end={end or f'{year}-12-31T23:59:59'}", "#", COLUMN_HEADER]
    for i, f in enumerate(freqs):
        remaining = psd
        p = -190 + (i % 7)
        k = 0
        while remaining:
            h = min(remaining, 1 + ((k * 37 + i * 11) % 400))
            out.append(f"{f}, {p}, {h}")
            remaining -= h
            p += 1 + (k % 2)
            k += 1
    return "\n".join(out) + "\n"


def cmd_selftest(_args) -> int:
    y = 2013
    good = synth(y, 47 * 365 - 5)
    p = parse_response(good)
    assert p["freqs"] == CANONICAL_FREQS and p["start"] == "2013-01-01T00:00:00"
    reason, stats = decide(p, y)
    assert reason is None, (reason, stats)
    s, e, rows = reparse_independent(good.encode())
    assert rows == p["rows"] and s == p["start"] and e == p["end"]
    assert decide(parse_response(synth(y, 1000)), y)[0] == "below_coverage_threshold"
    assert decide(parse_response(synth(y, 47 * 365 + 1)), y)[0] == "psd_count_above_47_per_day"
    assert decide(parse_response(synth(y, 17000, end="2013-06-30T00:00:00")), y)[0] == "partial_year_span"
    assert decide(parse_response(synth(y, 17000, freqs=CANONICAL_FREQS[:-1])), y)[0] == "frequency_bins_not_canonical_96"
    assert coverage_threshold(2013) == 15440 and coverage_threshold(2012) == 15482
    bad_cases = {
        "html": "<html><body>Error</body></html>",
        "error": "Error 404: Not Found\n\nno data\n",
        "fields": good.replace("0.0052556, -190, 1\n", "0.0052556, -190\n", 1),
        "order": good.replace("#freq(hz), power(db), hits\n", "#freq(hz), power(db), hits\n19.7403, -5, 3\n", 1),
        "zero": good.replace("0.0052556, -190, 1\n", "0.0052556, -190, 0\n", 1),
        "empty": "#\n# start=2013-01-01T00:00:00\n# end=2013-12-31T23:59:59\n#\n" + COLUMN_HEADER + "\n",
    }
    for label, txt in bad_cases.items():
        try:
            parse_response(txt)
        except ParseError:
            continue
        raise AssertionError(f"selftest: {label} not rejected")
    # power order within a frequency
    lines = good.split("\n")
    swapped = lines[:5] + [lines[6], lines[5]] + lines[7:]
    try:
        parse_response("\n".join(swapped))
        raise AssertionError("selftest: power order not rejected")
    except ParseError:
        pass
    # listing-derived selection: merged contiguous epochs, location filter
    import tempfile
    hdr = "#Network | Station | Location | Channel | Latitude | Longitude | Elevation | Depth | Azimuth | Dip | SensorDescription | Scale | ScaleFreq | ScaleUnits | SampleRate | StartTime | EndTime"
    rows_txt = [
        "TA|AAAA||BHZ|1|2|3|0|0|-90|S1|1|0.2|M/S|40.0|2010-03-01T00:00:00.0000|2012-05-01T10:00:00.0000",
        "TA|AAAA||BHZ|1|2|3|0|0|-90|S2|1|0.2|M/S|40.0|2012-05-01T10:00:00.0000|2014-01-01T00:00:00.0000",
        "TA|BBBB|01|BHZ|1|2|3|0|0|-90|S1|1|0.2|M/S|40.0|2010-01-01T00:00:00.0000|2014-01-01T00:00:00.0000",
    ]
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write(hdr + "\n" + "\n".join(rows_txt) + "\n")
        tmp = fh.name
    try:
        sel = select_station_years(parse_listing(tmp))
    finally:
        os.unlink(tmp)
    assert [(r["station"], r["year"], r["n_epochs"]) for r in sel] == [("AAAA", 2011, 1), ("AAAA", 2012, 2), ("AAAA", 2013, 1)], sel
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    a = sub.add_parser("select"); a.add_argument("--listing", required=True); a.add_argument("--out", required=True)
    a = sub.add_parser("check-listing"); a.add_argument("--listing", required=True); a.add_argument("--selection", required=True)
    a = sub.add_parser("inspect"); a.add_argument("--file", required=True); a.add_argument("--year", type=int, required=True)
    for c in ("build", "verify"):
        a = sub.add_parser(c)
        a.add_argument("--selection", required=True)
        a.add_argument("--downloads", required=True)
        a.add_argument("--data-root", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "select": cmd_select, "check-listing": cmd_check_listing,
            "inspect": cmd_inspect, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
