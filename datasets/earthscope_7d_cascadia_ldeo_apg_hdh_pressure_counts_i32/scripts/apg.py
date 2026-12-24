#!/usr/bin/env python3
"""Cascadia Initiative (FDSN 7D) LDEO APG HDH station-days -> little-endian int32.

Pure standard library. Commands:

  selftest                         synthetic Steim2 / miniSEED / day-assembly tests
  check-station --listing --selection
                                   pinned stations must each have exactly one
                                   standard APG HDH epoch matching selection.tsv
  inspect --selection --mseed --station --day
                                   exit 0: complete clean day; exit 3: valid
                                   miniSEED of the right stream but not a complete
                                   clean day (gap, overlap, degenerate); exit 1:
                                   invalid payload (not miniSEED, foreign stream,
                                   wrong encoding/rate, Steim2 integrity failure)
  build  --selection --downloads --data-root
  verify --selection --downloads --data-root

A "complete clean day" is exactly 86400 s * 125 sps = 10,800,000 samples of
7D.<sta>..HDH chained record to record (each record starting within 0.2 ms of
the previous record's end), starting at the first sample stamped at or after
midnight, with no gap, no conflicting overlap, and passing the degeneracy screen.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import json
import os
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mseed  # noqa: E402

DATASET_ID = "earthscope_7d_cascadia_ldeo_apg_hdh_pressure_counts_i32"
SERIES_ID = "cascadia_7d_ldeo_apg_hdh_125sps_counts_i32"
NET, LOC, CHA = "7D", "", "HDH"
RATE = 125.0
PERIOD_NS = 8_000_000
NDAY = 10_800_000
SENSOR = "Parosci APG Pressure/LDEO_APG_logger"
SCALE = "99.7254"
SCALE_UNITS = "PA"
URL_TMPL = ("https://service.earthscope.org/fdsnws/dataselect/1/query?net=7D&sta={sta}&cha=HDH"
            "&start={day}T00:00:00&end={next}T00:00:00&nodata=404")

# Degeneracy screen applied to every complete day (build and verify):
MIN_DISTINCT = 20_000        # distinct counts in the day
MAX_MODE_SHARE = 0.01        # most frequent count <= 1% of samples
MAX_IDENTICAL_RUN = 1250     # identical consecutive counts <= 10 s
MIN_DAY_RANGE = 300_000      # max-min >= 300,000 counts (~3 kPa, ~0.3 m water): the
                             # gauge must see the ocean tide (Cascadia range ~1.5-3.5 m)
INT32_RAIL = (-(2**31), 2**31 - 1)


class DayError(Exception):
    """Valid stream data that does not form a complete clean day."""


# --------------------------------------------------------------------------- io

def read_selection(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            rec = dict(zip(header, line.rstrip("\n").split("\t")))
            rec["candidate_days"] = rec["candidate_days"].split(",")
            rows.append(rec)
    return rows


def read_chosen(path):
    """chosen.tsv written by download.sh: station, day, bytes, sha256."""
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if not line.strip() or line.startswith("station\t"):
                continue
            sta, day, nbytes, sha = line.rstrip("\n").split("\t")
            out.append((sta, day, int(nbytes), sha))
    return out


def mseed_name(sta, day):
    return f"7D.{sta}..HDH.{day}.mseed"


def sample_name(sta, day):
    return f"7D.{sta}..HDH.{day}.i32le.bin"


def day_start_ns(day):
    d = dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc)
    return int(d.timestamp()) * 1_000_000_000


def next_day(day):
    return (dt.date.fromisoformat(day) + dt.timedelta(days=1)).isoformat()


# ----------------------------------------------------------------------- decode

def load_records(buf, sta):
    """Decode every record; any structural or stream mismatch is fatal (MseedError)."""
    if len(buf) < 48 or not all(c in b"0123456789 \x00" for c in buf[:6]) or buf[6:7] not in (b"D", b"R", b"Q", b"M"):
        raise mseed.MseedError("payload does not start with a miniSEED fixed header")
    recs = list(mseed.iter_records(buf))
    for r in recs:
        if (r.network, r.station, r.location, r.channel) != (NET, sta, LOC, CHA):
            raise mseed.MseedError(f"foreign stream {r.network}.{r.station}.{r.location}.{r.channel}")
        if r.nsamples == 0:
            continue
        if r.encoding != 11:
            raise mseed.MseedError(f"encoding {r.encoding}, expected 11 (Steim2)")
        if r.word_order != 1:
            raise mseed.MseedError(f"word order {r.word_order}, expected 1 (big-endian)")
        if abs(r.sample_rate - RATE) > 1e-9:
            raise mseed.MseedError(f"sample rate {r.sample_rate}, expected 125")
    return recs


def screen(values):
    """Raise DayError if the day is degenerate; return stats otherwise."""
    lo, hi = min(values), max(values)
    if lo == hi:
        raise DayError("constant")
    if lo <= INT32_RAIL[0] or hi >= INT32_RAIL[1]:
        raise DayError("int32 rail value")
    if hi - lo < MIN_DAY_RANGE:
        raise DayError(f"day range {hi - lo} < {MIN_DAY_RANGE} counts (no tidal signal)")
    counts = collections.Counter(values)
    if len(counts) < MIN_DISTINCT:
        raise DayError(f"only {len(counts)} distinct counts")
    mode_v, mode_n = counts.most_common(1)[0]
    if mode_n > MAX_MODE_SHARE * len(values):
        raise DayError(f"count {mode_v} holds {mode_n / len(values):.2%}")
    run = best = 1
    prev = values[0]
    for v in values[1:]:
        if v == prev:
            run += 1
            if run > best:
                best = run
        else:
            run = 1
            prev = v
    if best > MAX_IDENTICAL_RUN:
        raise DayError(f"identical run of {best} samples")
    return {"min": lo, "max": hi, "distinct": len(counts), "mode_share": mode_n / len(values),
            "longest_identical_run": best}


def decode_day(path, sta, day):
    """Return (values, info, stats). Raises MseedError (invalid) or DayError (incomplete/degenerate)."""
    buf = Path(path).read_bytes()
    if not buf:
        raise DayError("no data (empty no-data marker)")
    recs = load_records(buf, sta)
    values, status, info = mseed.chain_day(recs, day_start_ns(day), RATE)
    if status != "complete":
        raise DayError(status)
    assert len(values) == NDAY
    return values, info, screen(values)


# --------------------------------------------------------------------- station

def check_station(listing, selection):
    rows = read_selection(selection)
    epochs = collections.defaultdict(list)
    with open(listing, encoding="utf-8") as fh:
        head = fh.readline()
        if not head.startswith("#Network"):
            sys.exit("station listing is not an fdsnws text channel listing")
        for line in fh:
            f = [x.strip() for x in line.rstrip("\n").split("|")]
            if len(f) < 17 or f[0] != NET or f[3] != CHA:
                continue
            epochs[f[1]].append(f)
    std = sum(1 for v in epochs.values() for f in v if f[10] == SENSOR and f[11] == SCALE and f[14] == "125.0")
    print(f"listing: {sum(len(v) for v in epochs.values())} 7D HDH epochs, {std} standard APG epochs")
    if std < 80:
        sys.exit(f"listing holds only {std} standard APG epochs (expected 88)")
    for r in rows:
        sta = r["station"]
        mine = [f for f in epochs.get(sta, []) if f[15] <= r["candidate_days"][-1] + "T23:59:59" and f[16] >= r["candidate_days"][0]]
        if len(mine) != 1:
            sys.exit(f"{sta}: {len(mine)} HDH epochs overlap the candidate days, expected 1")
        f = mine[0]
        problems = []
        if f[2] != LOC:
            problems.append(f"location {f[2]!r}")
        if f[10] != SENSOR:
            problems.append(f"sensor {f[10]!r}")
        if f[11] != SCALE or f[13].upper() != SCALE_UNITS:
            problems.append(f"scale {f[11]} {f[13]}")
        if f[14] != "125.0":
            problems.append(f"rate {f[14]}")
        if (f[15], f[16]) != (r["epoch_start"], r["epoch_end"]):
            problems.append(f"epoch {f[15]}..{f[16]} != pinned {r['epoch_start']}..{r['epoch_end']}")
        if int(round(-float(f[6]))) != int(r["water_depth_m"]):
            problems.append(f"elevation {f[6]} != pinned depth {r['water_depth_m']}")
        for day in r["candidate_days"]:
            if not (f[15] < day + "T00:00:00" and next_day(day) + "T00:00:00" < f[16]):
                problems.append(f"day {day} not strictly inside the epoch")
        if problems:
            sys.exit(f"{sta}: " + "; ".join(problems))
    print(f"check-station ok: {len(rows)} pinned stations each match one standard APG epoch")


# ------------------------------------------------------------------ build/verify

def paths(data_root):
    root = Path(data_root)
    return (root / "samples" / DATASET_ID / SERIES_ID, root / "index" / DATASET_ID / "samples.jsonl",
            root / "filtered" / DATASET_ID / "ingest_stats.json")


def selection_map(selection):
    return {r["station"]: r for r in read_selection(selection)}


def chosen_days(selection, downloads):
    sel = selection_map(selection)
    chosen = read_chosen(Path(downloads) / "chosen.tsv")
    seen = set()
    for sta, day, nbytes, sha in chosen:
        if sta not in sel:
            sys.exit(f"chosen.tsv names unpinned station {sta}")
        if day not in sel[sta]["candidate_days"]:
            sys.exit(f"chosen.tsv day {sta} {day} is not a pinned candidate day")
        if sta in seen:
            sys.exit(f"chosen.tsv names {sta} twice")
        seen.add(sta)
    if not chosen:
        sys.exit("chosen.tsv is empty")
    return sel, chosen


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_build(a):
    sel, chosen = chosen_days(a.selection, a.downloads)
    sdir, index, stats_path = paths(a.data_root)
    sdir.mkdir(parents=True, exist_ok=True)
    index.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    rows, stats = [], []
    assert sys.byteorder == "little"
    for sta, day, nbytes, sha in chosen:
        src = Path(a.downloads) / "mseed" / mseed_name(sta, day)
        if src.stat().st_size != nbytes or file_sha256(src) != sha:
            sys.exit(f"{src.name}: size/sha256 differs from chosen.tsv")
        try:
            values, info, st = decode_day(src, sta, day)
            phase = info["first_sample_offset_ns"]
        except (mseed.MseedError, DayError) as exc:
            sys.exit(f"{src.name}: {exc}")
        arr = array.array("i", values)
        out = sdir / sample_name(sta, day)
        out.write_bytes(arr.tobytes())
        r = sel[sta]
        stored = array.array("i")
        stored.frombytes(out.read_bytes())
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(Path(a.data_root))),
            "numeric_kind": "int",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": out.stat().st_size,
            "value_count": len(stored),
            "min": min(stored),
            "max": max(stored),
            "station": sta,
            "day": day,
            "water_depth_m": int(r["water_depth_m"]),
            "deployment": r["deployment"],
            "first_sample_offset_ns": phase,
            "clock_step_ns": info["clock_step_ns"],
            "sample_rate_hz": RATE,
            "source_url": URL_TMPL.format(sta=sta, day=day, next=next_day(day)),
            "source_sha256": sha,
        }
        rows.append(row)
        stats.append({"station": sta, "day": day, **st, **info})
        print(f"built {out.name} values={len(stored)} min={row['min']} max={row['max']} distinct={st['distinct']}")
    with open(index, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats_path.write_text(json.dumps({"station_days": stats, "pinned_stations": len(sel),
                                      "built": len(rows)}, indent=1), encoding="utf-8")
    print(f"build ok: {len(rows)} samples, {sum(r['sample_size_bytes'] for r in rows)} bytes")


def independent_day(path, sta, day):
    """Verify-side re-derivation: a separate sequential concatenation.

    Records sorted by start time; exact duplicates dropped; walking sample by
    sample, the day starts at the first sample stamped at or after midnight
    (0.5 ms rounding allowance, and before midnight + one period) and holds the
    next NDAY consecutive samples; while collecting, every record must begin
    within 0.5 ms of where the previous one ended.
    """
    recs = [r for r in load_records(Path(path).read_bytes(), sta) if r.nsamples]
    recs.sort(key=lambda r: (r.start_ns, r.nsamples))
    uniq = []
    for r in recs:
        if uniq and uniq[-1].start_ns == r.start_ns and uniq[-1].samples == r.samples:
            continue
        uniq.append(r)
    t0 = day_start_ns(day)
    vals = []
    first_t = None
    expect = None
    for r in uniq:
        if len(vals) >= NDAY:
            break
        if vals and abs(r.start_ns - expect) > 500_000:
            raise DayError(f"discontinuity of {(r.start_ns - expect) / 1e6:.3f} ms after {len(vals)} samples")
        for k, v in enumerate(r.samples):
            if first_t is None:
                t = r.start_ns + k * PERIOD_NS
                if t < t0 - 500_000:
                    continue
                first_t = t
            vals.append(v)
        expect = r.start_ns + r.nsamples * PERIOD_NS
    if first_t is None or first_t - t0 >= PERIOD_NS - 500_000 or len(vals) < NDAY:
        raise DayError(f"{len(vals)} samples in the day")
    return vals[:NDAY]


def cmd_verify(a):
    sel, chosen = chosen_days(a.selection, a.downloads)
    sdir, index, _ = paths(a.data_root)
    rows = [json.loads(x) for x in open(index, encoding="utf-8") if x.strip()]
    if len(rows) != len(chosen):
        sys.exit(f"index has {len(rows)} rows, chosen.tsv {len(chosen)}")
    files = sorted(p.name for p in sdir.iterdir())
    if files != sorted(sample_name(s, d) for s, d, _, _ in chosen):
        sys.exit("sample directory content differs from chosen.tsv")
    by_key = {(r["station"], r["day"]): r for r in rows}
    total = 0
    deps = collections.Counter()
    for sta, day, nbytes, sha in chosen:
        src = Path(a.downloads) / "mseed" / mseed_name(sta, day)
        if file_sha256(src) != sha:
            sys.exit(f"{src.name}: sha256 differs from chosen.tsv")
        try:
            vals = independent_day(src, sta, day)
        except (mseed.MseedError, DayError) as exc:
            sys.exit(f"{src.name}: {exc}")
        expected = struct.pack(f"<{NDAY}i", *vals)
        out = sdir / sample_name(sta, day)
        got = out.read_bytes()
        if got != expected:
            sys.exit(f"{out.name}: bytes differ from the independent re-decode")
        try:
            st = screen(vals)
        except DayError as exc:
            sys.exit(f"{out.name}: degenerate: {exc}")
        row = by_key.get((sta, day))
        if row is None:
            sys.exit(f"index lacks {sta} {day}")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * NDAY,
                "value_count": NDAY, "min": st["min"], "max": st["max"],
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(sta, day)}",
                "water_depth_m": int(sel[sta]["water_depth_m"]), "deployment": sel[sta]["deployment"],
                "source_sha256": sha}
        for k, v in want.items():
            if row.get(k) != v:
                sys.exit(f"{out.name}: index {k}={row.get(k)!r}, expected {v!r}")
        if not (Path(a.data_root) / row["sample_path"]).is_file():
            sys.exit(f"{out.name}: sample_path does not resolve under DATA_DIR")
        total += len(got)
        deps[sel[sta]["deployment"]] += 1
        print(f"verified {out.name} min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"mode_share={st['mode_share']:.5f} run={st['longest_identical_run']}")
    # no two samples may be byte-identical
    digests = collections.Counter(hashlib.sha256((sdir / sample_name(s, d)).read_bytes()).hexdigest() for s, d, _, _ in chosen)
    if max(digests.values()) > 1:
        sys.exit("duplicate sample files")
    print(f"verify ok: {len(rows)} samples, {total} bytes, deployments {dict(sorted(deps.items()))}")


def cmd_inspect(a):
    sel = selection_map(a.selection)
    if a.station not in sel or a.day not in sel[a.station]["candidate_days"]:
        print(f"{a.station} {a.day} is not a pinned candidate", file=sys.stderr)
        return 1
    try:
        _, info, st = decode_day(a.mseed, a.station, a.day)
    except mseed.MseedTruncated as exc:
        print(f"TRUNCATED {a.station} {a.day}: {exc}", file=sys.stderr)
        return 4
    except mseed.MseedError as exc:
        print(f"INVALID {a.station} {a.day}: {exc}", file=sys.stderr)
        return 1
    except DayError as exc:
        print(f"INCOMPLETE {a.station} {a.day}: {exc}")
        return 3
    print(f"COMPLETE {a.station} {a.day} values={NDAY} min={st['min']} max={st['max']} "
          f"distinct={st['distinct']} offset_ns={info['first_sample_offset_ns']} clock_step_ns={info['clock_step_ns']}")
    return 0


# --------------------------------------------------------------------- selftest

def _s(v, bits):
    return v & ((1 << bits) - 1)


def steim2_frames(samples, plan, x_prev=0):
    """Encode ``samples`` with an explicit list of (code, dnib) word types.

    Word types: (1,None) 4x8, (2,1) 1x30, (2,2) 2x15, (2,3) 3x10,
    (3,0) 5x6, (3,1) 6x5, (3,2) 7x4. Returns big-endian frame bytes.
    """
    diffs = [samples[0] - x_prev] + [samples[i] - samples[i - 1] for i in range(1, len(samples))]
    spec = {(1, None): (4, 8), (2, 1): (1, 30), (2, 2): (2, 15), (2, 3): (3, 10),
            (3, 0): (5, 6), (3, 1): (6, 5), (3, 2): (7, 4)}
    words = []  # (code, word)
    pos = 0
    for code, dnib in plan:
        n, bits = spec[(code, dnib)]
        chunk = diffs[pos:pos + n]
        assert len(chunk) == n, "plan longer than data"
        for d in chunk:
            assert -(1 << (bits - 1)) <= d < (1 << (bits - 1)), (d, bits)
        w = 0
        for d in chunk:
            w = (w << bits) | _s(d, bits)
        if dnib is not None:
            w |= dnib << 30
        words.append((code, w))
        pos += n
    assert pos == len(diffs), "plan does not cover the data"
    frames = []
    slots = [(0, samples[0]), (0, samples[-1])] + words  # X0, Xn in frame 0 words 1-2
    i = 0
    while i < len(slots):
        nib = 0
        ws = []
        for w in range(1, 16):
            if i < len(slots):
                code, word = slots[i]
                i += 1
            else:
                code, word = 0, 0
            nib |= code << (30 - 2 * w)
            ws.append(_s(word, 32))
        frames.append(struct.pack(">16I", nib, *ws))
    return b"".join(frames)


def make_record(sta, start, samples, plan, reclen=512, little_header=False, encoding=11, rate=125, seq=1,
                x_prev=None):
    """Build one miniSEED 2.4 record (fixed header + blockette 1000)."""
    e = "<" if little_header else ">"
    sec_total = start.hour * 3600 + start.minute * 60 + start.second
    tenk = start.microsecond // 100
    hdr = b"%06dM " % seq
    hdr += sta.ljust(5).encode() + LOC.ljust(2).encode() + CHA.encode() + NET.encode()
    hdr += struct.pack(e + "HHBBBBH", start.year, start.timetuple().tm_yday, start.hour, start.minute,
                       start.second, 0, tenk)
    hdr += struct.pack(e + "Hhh", len(samples), rate, 1)
    hdr += struct.pack(e + "BBBBiHH", 0, 0, 0, 1, 0, 64, 48)
    assert len(hdr) == 48 and sec_total >= 0
    b1000 = struct.pack(e + "HH", 1000, 0) + struct.pack("BBBB", encoding, 1, reclen.bit_length() - 1, 0)
    body = steim2_frames(samples, plan, x_prev=samples[0] if x_prev is None else x_prev)
    rec = hdr + b1000 + b"\x00" * 8 + body
    assert len(rec) <= reclen, "frames do not fit the record"
    return rec + b"\x00" * (reclen - len(rec))


def cmd_selftest(_a):
    # 1. every Steim2 word type, including all dnib subcases, round-trips
    plan = [(1, None), (2, 1), (2, 2), (2, 3), (3, 0), (3, 1), (3, 2), (1, None), (2, 1)]
    diffs = [5, -128, 127, -3,               # 4x8 (first diff vs previous record = 5)
             (1 << 29) - 1,                  # 1x30
             -(1 << 14), (1 << 14) - 1,      # 2x15
             -512, 511, 7,                   # 3x10
             -32, 31, 0, 1, -1,              # 5x6
             -16, 15, 2, -2, 3, -3,          # 6x5
             -8, 7, 1, -1, 0, 4, -4,         # 7x4
             100, -100, 50, -50,             # 4x8
             -(1 << 29)]                     # 1x30
    # the encoder recomputes diffs from samples; derive samples with x_prev = -5
    samples = []
    acc = -5
    for d in diffs:
        acc += d
        samples.append(acc)
    frames = steim2_frames(samples, plan, x_prev=-5)
    got = mseed.decode_steim(frames, len(samples), 11, True)
    assert got == samples, "Steim2 round-trip mismatch"
    # 2. Xn integrity check catches corruption
    bad = bytearray(frames)
    struct.pack_into(">I", bad, 8, _s(samples[-1] + 1, 32))
    try:
        mseed.decode_steim(bytes(bad), len(samples), 11, True)
        raise AssertionError("Xn corruption not detected")
    except mseed.MseedError:
        pass
    # 3. multi-frame payload (> 13 words in frame 0)
    long_samples = [1_000_000 + (i * 37 % 11) - 5 for i in range(200)]
    lplan = [(3, 2)] * (200 // 7) + [(1, None)]
    assert sum({(3, 2): 7, (1, None): 4}[p] for p in lplan) == 200
    lf = steim2_frames(long_samples, lplan, x_prev=long_samples[0])
    assert len(lf) >= 128
    assert mseed.decode_steim(lf, 200, 11, True) == long_samples
    # 4. records: big-endian and little-endian fixed headers, blockette 1000
    t = dt.datetime(2012, 1, 20, 0, 0, 0, 3600, tzinfo=dt.timezone.utc)
    s1 = long_samples[:100]
    s2 = long_samples[100:]
    # 100 = 14*7 + 2 -> 14 7x4 words and one 2x15 word
    p1 = [(3, 2)] * 14 + [(2, 2)]
    r1 = make_record("TST1", t, s1, p1)
    t2 = t + dt.timedelta(microseconds=100 * 8000)
    r2 = make_record("TST1", t2, s2, p1, little_header=True)
    recs = list(mseed.iter_records(r1 + r2))
    assert [r.nsamples for r in recs] == [100, 100] and recs[0].samples + recs[1].samples == long_samples
    assert recs[0].word_order == 1 and recs[0].sample_rate == 125.0 and recs[0].encoding == 11
    # 5. gap detection by the verify-side concatenation, using a patched NDAY
    global NDAY
    saved = NDAY
    try:
        NDAY = 200
        tmp = Path(os.environ.get("TMPDIR", "/tmp")) / f"apg_selftest_{os.getpid()}.mseed"
        tmp.write_bytes(r1 + r2)
        # start at 00:00:00.0036 so all 200 samples fall in [day, day+1) and first_t-t0 < period
        got = independent_day(tmp, "TST1", "2012-01-20")
        assert got == long_samples
        # gap: second record shifted by one sample period
        r2g = make_record("TST1", t2 + dt.timedelta(microseconds=8000), s2, p1)
        tmp.write_bytes(r1 + r2g)
        try:
            independent_day(tmp, "TST1", "2012-01-20")
            raise AssertionError("gap not detected")
        except DayError:
            pass
        # exact duplicate record is tolerated, foreign stream is rejected
        tmp.write_bytes(r1 + r1 + r2)
        assert independent_day(tmp, "TST1", "2012-01-20") == long_samples
        tmp.write_bytes(r1 + make_record("TST2", t2, s2, p1))
        try:
            independent_day(tmp, "TST1", "2012-01-20")
            raise AssertionError("foreign stream not detected")
        except mseed.MseedError:
            pass
        # wrong rate rejected
        tmp.write_bytes(make_record("TST1", t, s1, p1, rate=100))
        try:
            load_records(tmp.read_bytes(), "TST1")
            raise AssertionError("wrong rate not detected")
        except mseed.MseedError:
            pass
        # text body (HTTP error page) rejected
        try:
            load_records(b"Error 404: No data matched request\n" * 4, "TST1")
            raise AssertionError("text payload not detected")
        except mseed.MseedError:
            pass
        tmp.unlink()
    finally:
        NDAY = saved
    # 6. chain_day on a full-length synthetic day built from fake Record
    #    objects (no Steim2): ~2000-sample records whose start stamps step back
    #    one 0.1 ms tick every 400 records (clock re-stamping as on FN01A
    #    2011-10-25), a previous-day tail record, a next-day head that pushes
    #    the run past NDAY; plus gap, conflicting overlap, leading gap and short
    #    cases; and the verify-side independent_day on the same records
    day0 = day_start_ns("2012-01-20")
    big = list(range(-3, NDAY + 5000))

    def fake_day(start_off_ns, tick_every=400, drop=None, lead=True):
        recs, t, i, n = [], day0 + start_off_ns, 0, 0
        if lead:
            recs.append(mseed.Record(NET, "TST1", LOC, CHA, "M", t - 2000 * PERIOD_NS, RATE, 2000, 11, 4096,
                                     [7] * 2000))
        while i < len(big):
            m = min(2000 + (n % 7) * 31, len(big) - i)
            if n != drop:
                recs.append(mseed.Record(NET, "TST1", LOC, CHA, "M", t, RATE, m, 11, 4096, big[i:i + m]))
            t += m * PERIOD_NS
            i += m
            n += 1
            if n % tick_every == 0:
                t -= 100_000
        return recs

    recs = fake_day(1_700_000)
    recs.reverse()
    vals, status, info = mseed.chain_day(recs, day0, RATE)
    assert status == "complete" and vals == big[:NDAY], status
    assert info["first_sample_offset_ns"] == 1_700_000 and info["clock_step_ns"] < 0
    # the lattice drift exceeds 0.4 ms over the day (the old assembler's limit)
    assert -info["clock_step_ns"] > 400_000
    # start just before midnight (within the 0.5 ms rounding allowance)
    vals, status, info = mseed.chain_day(fake_day(-300_000, lead=False), day0, RATE)
    assert status == "complete" and info["first_sample_offset_ns"] == -300_000
    # first sample 1 ms before midnight is skipped; the next one starts the day
    vals, status, info = mseed.chain_day(fake_day(-1_000_000), day0, RATE)
    assert status == "complete" and vals == big[1:NDAY + 1] and info["first_sample_offset_ns"] == 7_000_000
    assert mseed.chain_day(fake_day(1_700_000, drop=2000), day0, RATE)[1].startswith("gap_")
    assert mseed.chain_day(fake_day(1_700_000, lead=False), day0 + 2 * 86400 * 10**9, RATE)[1] == "no_data_in_day"
    assert mseed.chain_day(fake_day(8_000_000, lead=False), day0, RATE)[1].startswith("leading_gap_")
    short = [r for r in fake_day(1_700_000) if r.start_ns < day0 + 86000 * 10**9]
    assert mseed.chain_day(short, day0, RATE)[1].startswith("short_")
    ra = fake_day(1_700_000)
    rc = mseed.Record(NET, "TST1", LOC, CHA, "M", ra[5].start_ns + 3 * PERIOD_NS, RATE, 2, 11, 4096, [0, 0])
    assert mseed.chain_day(ra + [rc], day0, RATE)[1].startswith("overlap_")
    # a gap in the next-day head (after NDAY samples) does not matter
    tail_drop = len(fake_day(1_700_000)) - 2
    assert mseed.chain_day(fake_day(1_700_000, drop=tail_drop), day0, RATE)[1] == "complete"
    # truncated buffer is reported as MseedTruncated, not a format error
    try:
        list(mseed.iter_records((r1 + r2)[:700]))
        raise AssertionError("truncation not detected")
    except mseed.MseedTruncated:
        pass
    # 7. degeneracy screen
    try:
        screen([5] * 1000)
        raise AssertionError("constant not detected")
    except DayError:
        pass
    good = [(i * 7919) % 400_000 for i in range(30_000)]
    st = screen(good)
    assert st["distinct"] >= MIN_DISTINCT
    try:
        screen(good[:20_000] + [1] * 2000 + good[20_000:])
        raise AssertionError("stuck run not detected")
    except DayError:
        pass
    print("selftest ok: Steim2 word types (4x8, 1x30, 2x15, 3x10, 5x6, 6x5, 7x4), Xn check, "
          "multi-frame, LE/BE headers, record parse, gap/duplicate/foreign/rate/text checks, "
          "full-day chained assembly with clock re-stamps/gap/overlap/leading gap/short/truncation, degeneracy screen")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-station")
    p.add_argument("--listing", required=True)
    p.add_argument("--selection", required=True)
    p = sub.add_parser("inspect")
    p.add_argument("--selection", required=True)
    p.add_argument("--mseed", required=True)
    p.add_argument("--station", required=True)
    p.add_argument("--day", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--selection", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        cmd_selftest(a)
    elif a.cmd == "check-station":
        check_station(a.listing, a.selection)
    elif a.cmd == "inspect":
        sys.exit(cmd_inspect(a))
    elif a.cmd == "build":
        cmd_build(a)
    elif a.cmd == "verify":
        cmd_verify(a)


if __name__ == "__main__":
    main()
