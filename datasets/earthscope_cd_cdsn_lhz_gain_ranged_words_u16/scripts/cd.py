#!/usr/bin/env python3
"""CDSN (FDSN CD, ASL/USGS 1986-2001) STS-1V LHZ station-day extraction of the
native gain-ranged 16-bit sample words (SEED data encoding 16).

Subcommands:
  validate  check downloaded miniSEED station-day files (download.sh)
  build     emit one little-endian uint16 sample per accepted station-day
  verify    re-derive every sample from the downloads and check index/manifest
  pin       write pinned_mseed.tsv (station, day, bytes, sha256) from downloads

Word layout (SEED manual, data encoding 16 "CDSN 16-bit gain ranged"):
  bits 15-14  gain code g in 0..3, multiplier (1, 4, 16, 128)[g]
  bits 13-0   mantissa m, offset binary around 8191
  physical count = (m - 8191) * multiplier
The word is emitted verbatim (big-endian on disk -> little-endian uint16).
Decoded counts are only used here for policy statistics.

Policy (shared by all subcommands through classify()):
* every plan station-day must lie strictly inside an LHZ epoch of the station
  inventory whose SensorDescription is exactly 'Streckeisen STS-1V
  Seismometer' (0.04 Hz, M, 1 sps, blank location);
* stream identity must be CD.<plan station>..LHZ and every record must
  overlap the requested UTC day; anything else is fatal (wrong payload).
  Records starting before 00:00 or at/after the next 00:00 (dataselect
  returns whole overlapping records) are dropped;
* format: every record must be blockette-1000 encoding 16, word order 1
  (big-endian), 4096-byte record length, 1 sps. A single mismatching record
  skips the whole station-day ("format_..."); Steim or int16 records are
  never mixed in;
* records sorted by start time, exact duplicates dropped, each record must
  start within 1 sample of the previous record's nominal end (a gap,
  overlap or conflicting duplicate skips the day; no splicing, no fill);
* complete day: exactly 86,400 words (the archive packs each day into
  midnight-aligned records of 1,984 words, 43 x 1,984 + 1,088);
* fill: runs of >= 60 identical consecutive words may cover at most 1% of
  the day (natural days never repeated a word for more than 10 s on the
  pilot);
* clipping: at most 5% of the words may be the gain-3 mantissa rails
  0xFFFF / 0xC000 (word 65535 is kept and counted, as the DW recipe counts
  clipping);
* constant / degenerate: the most frequent word may cover at most 50% of the
  day and the day must take at least 64 distinct words;
* stuck bits: the day is split into 144 consecutive, non-overlapping windows
  of STUCK_WINDOW = 600 words; if any of mantissa bits 0..3 takes only one
  value within any window the digitizer had a stuck low bit (a different tick
  lattice) and the day is skipped ("stuck_bit_<k>"). A whole-day test is not
  enough: WMQ 1988-08-27 has bit 0 = 0 in 86,399 of 86,400 words (the single
  odd word is 0x20b7 at index 21075), and WMQ 1988-06-26 has every word even;
* step noise: the median absolute first difference of the decoded counts must
  be <= 128 (pilot days: 2..6).
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import itertools
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mseed  # noqa: E402

DATASET_ID = "earthscope_cd_cdsn_lhz_gain_ranged_words_u16"
SERIES_ID = "cdsn_lhz_sts1v_gain_ranged_words_u16"
NET, LOC, CHA = "CD", "", "LHZ"
SENSOR = "Streckeisen STS-1V Seismometer"
SCALE_FREQ = 0.04
SCALE_UNITS = "M"
RATE = 1.0
RECLEN = 4096
NOMINAL = 86400
CLIP_WORDS = (0xFFFF, 0xC000)
MAX_CLIP_FRACTION = 0.05
MAX_MODE_FRACTION = 0.50
MIN_DISTINCT = 64
FLAT_RUN = 60
MAX_FLAT_FRACTION = 0.01
MAX_MEDIAN_STEP = 128
STUCK_BITS = (0, 1, 2, 3)
STUCK_WINDOW = 600  # words (10 min at 1 sps); 86,400 / 600 = 144 windows per day
MIN_ACCEPTED_TOTAL = 400
MIN_STATIONS = 8
STATIONS = ("BJI", "ENH", "HIA", "KMI", "LSA", "MDJ", "QIZ", "SSE", "WMQ")


def read_plan(path: Path):
    lines = path.read_text().splitlines()
    if lines[0] != "station\tday":
        raise SystemExit("plan.tsv header mismatch")
    rows = []
    for line in lines[1:]:
        sta, day = line.split("\t")
        if sta not in STATIONS:
            raise SystemExit(f"bad plan station {sta!r}")
        rows.append((sta, dt.date.fromisoformat(day)))
    if len(set(rows)) != len(rows):
        raise SystemExit("duplicate plan rows")
    return rows


def read_pins(recipe: Path):
    """(station, day) -> (bytes, sha256) from pinned_mseed.tsv, or None if absent."""
    p = recipe / "pinned_mseed.tsv"
    if not p.exists():
        return None
    lines = p.read_text().splitlines()
    if lines[0] != "station\tday\tbytes\tsha256":
        raise SystemExit("pinned_mseed.tsv header mismatch")
    out = {}
    for line in lines[1:]:
        sta, day, n, sha = line.split("\t")
        out[(sta, dt.date.fromisoformat(day))] = (int(n), sha)
    return out


def inventory_epochs(path: Path):
    """station -> list of (first_full_day, last_full_day) STS-1V LHZ epochs."""
    text = path.read_text()
    if not text.startswith("#Network | Station | Location | Channel"):
        raise SystemExit("station inventory is not FDSN text")
    out = {}
    for line in text.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        f = [x.strip() for x in line.split("|")]
        if f[0] != NET or f[2] != LOC or f[3] != CHA or f[10] != SENSOR:
            continue
        if float(f[12]) != SCALE_FREQ or f[13] != SCALE_UNITS or float(f[14]) != RATE:
            continue
        s = dt.date.fromisoformat(f[15][:10]) + dt.timedelta(days=1)
        e = dt.date.fromisoformat(f[16][:10]) - dt.timedelta(days=1)
        out.setdefault(f[1], []).append((s, e))
    return out


def mseed_path(dl: Path, sta: str, day: dt.date) -> Path:
    return dl / "mseed" / f"CD.{sta}..LHZ.{day.isoformat()}.mseed"


def sample_name(sta: str, day: dt.date) -> str:
    return f"CD.{sta}..LHZ.{day.strftime('%Y%m%d')}.u16"


def day_ns(day: dt.date) -> int:
    return int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp()) * 1_000_000_000


def counts_of(words):
    return [mseed.cdsn_counts(w) for w in words]


def flat_run_samples(values):
    """Samples inside runs of >= FLAT_RUN identical consecutive values."""
    return sum(n for n in (sum(1 for _ in g) for _, g in itertools.groupby(values)) if n >= FLAT_RUN)


def median_abs_step(values):
    steps = sorted(abs(b - a) for a, b in zip(values, values[1:]))
    return steps[len(steps) // 2] if steps else 0


def stuck_bit(words):
    """First mantissa bit k in STUCK_BITS that takes a single value within some
    STUCK_WINDOW-word window (non-overlapping, from index 0), else None."""
    mask = 0
    for k in STUCK_BITS:
        mask |= 1 << k
    for i in range(0, len(words), STUCK_WINDOW):
        win = words[i:i + STUCK_WINDOW]
        o, a = 0, 0xFFFF
        for w in win:
            o |= w
            a &= w
        varying = (o ^ a) & mask
        if varying != mask:
            for k in STUCK_BITS:
                if not (varying >> k) & 1:
                    return k
    return None


def policy(words):
    """Return None if the full-day word list passes the content policy, else a skip status."""
    n = len(words)
    if n < NOMINAL:
        return f"short_{n}"
    if n > NOMINAL:
        return f"long_{n}"
    flat = flat_run_samples(words)
    if flat > MAX_FLAT_FRACTION * n:
        return f"flat_fill_{flat / n:.3f}"
    clip = sum(1 for w in words if w in CLIP_WORDS)
    if clip > MAX_CLIP_FRACTION * n:
        return f"mostly_clipped_{clip / n:.3f}"
    cnt = collections.Counter(words)
    if cnt.most_common(1)[0][1] > MAX_MODE_FRACTION * n:
        return f"mostly_constant_{cnt.most_common(1)[0][1] / n:.3f}"
    if len(cnt) < MIN_DISTINCT:
        return f"degenerate_{len(cnt)}"
    bad = stuck_bit(words)
    if bad is not None:
        return f"stuck_bit_{bad}"
    med = median_abs_step(counts_of(words))
    if med > MAX_MEDIAN_STEP:
        return f"noisy_steps_{med}"
    return None


def classify(path: Path, sta: str, day: dt.date):
    """Decode one station-day file -> (words|None, status, info).

    Raises SystemExit on structurally invalid or wrong-stream payloads.
    """
    buf = path.read_bytes()
    if not buf:
        return None, "no_data", {"records": 0}
    try:
        heads = list(mseed.iter_records(buf, decode=False))
    except mseed.MseedError as exc:
        raise SystemExit(f"{path.name}: invalid miniSEED: {exc}")
    start = day_ns(day)
    end = start + 86400 * 1_000_000_000
    fmt_bad = None
    for r in heads:
        if (r.network, r.station, r.location, r.channel) != (NET, sta, LOC, CHA):
            raise SystemExit(f"{path.name}: unexpected stream {r.network}.{r.station}.{r.location}.{r.channel}")
        r_end = r.start_ns + int(r.nsamples * 1e9 / (r.sample_rate or RATE))
        if r_end < start - 10 ** 9 or r.start_ns > end + 10 ** 9:
            raise SystemExit(f"{path.name}: record does not overlap the requested day")
        if (r.encoding, r.word_order, r.record_length, r.sample_rate) != (mseed.ENC_CDSN, 1, RECLEN, RATE):
            fmt_bad = fmt_bad or f"format_enc{r.encoding}_wo{r.word_order}_len{r.record_length}_rate{r.sample_rate}"
    if fmt_bad:
        return None, fmt_bad, {"records": len(heads)}
    try:
        recs = list(mseed.iter_records(buf))
    except mseed.MseedError as exc:
        raise SystemExit(f"{path.name}: invalid miniSEED payload: {exc}")
    words, status, info = mseed.assemble_chain(recs, start, RATE, tol_samples=1.0)
    if words is None:
        return None, status, info
    bad = policy(words)
    if bad:
        return None, bad, info
    return words, "accepted", info


def sample_stats(words):
    raw = struct.pack(f"<{len(words)}H", *words)
    cnt = collections.Counter(words)
    mode, mode_n = cnt.most_common(1)[0]
    n = len(words)
    counts = counts_of(words)
    mean = sum(counts) / n
    sd = math.sqrt(sum((v - mean) ** 2 for v in counts) / n)
    steps = [abs(b - a) for a, b in zip(counts, counts[1:])]
    gains = [0, 0, 0, 0]
    for w, c in cnt.items():
        gains[w >> 14] += c
    return raw, {
        "min_word": min(words),
        "max_word": max(words),
        "distinct_words": len(cnt),
        "mode_word": mode,
        "mode_fraction": round(mode_n / n, 6),
        "gain_code_counts": gains,
        "clip_count": sum(cnt.get(w, 0) for w in CLIP_WORDS),
        "word_65535_count": cnt.get(0xFFFF, 0),
        "decoded_count_min": min(counts),
        "decoded_count_max": max(counts),
        "decoded_count_std": round(sd, 3),
        "flat_run_samples": flat_run_samples(words),
        "max_abs_step_counts": max(steps) if steps else 0,
        "median_abs_step_counts": median_abs_step(counts),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def derive(recipe: Path, dl: Path):
    plan = read_plan(recipe / "plan.tsv")
    pins = read_pins(recipe)
    eps = inventory_epochs(dl / "cd_channels.txt")
    results = []
    counts = {}
    for sta, day in plan:
        if not any(s <= day <= e for s, e in eps.get(sta, [])):
            raise SystemExit(f"{sta} {day}: not inside a Streckeisen STS-1V LHZ epoch of the inventory")
        p = mseed_path(dl, sta, day)
        if not p.exists():
            raise SystemExit(f"missing download {p}")
        if pins is not None:
            data = p.read_bytes()
            got = (len(data), hashlib.sha256(data).hexdigest())
            if pins.get((sta, day)) != got:
                raise SystemExit(f"{p.name}: size/sha256 {got} differ from pinned_mseed.tsv {pins.get((sta, day))}")
        words, status, info = classify(p, sta, day)
        key = re.sub(r"_[-0-9.]+.*$", "", status)
        if key.startswith("format_"):
            key = "format_mismatch"
        counts[key] = counts.get(key, 0) + 1
        results.append((sta, day, words, status, info))
    return results, counts


def cmd_validate(a):
    dl = Path(a.downloads)
    lic = (dl / "usgs_data_licensing.html").read_text(errors="replace")
    if "anyone may use, copy, distribute, adapt, display and perform that work" not in lic \
            or "wholly produced by USGS employees" not in lic:
        raise SystemExit("USGS data-licensing page lacks the expected public-domain / CC0 statements")
    net = (dl / "fdsn_cd.html").read_text(errors="replace")
    if "China Digital Seismograph Network" not in net or "10.7914/SN/CD" not in net \
            or "Albuquerque Seismological Laboratory/USGS" not in net:
        raise SystemExit("FDSN CD network page lacks the expected CDSN / DOI / operator text")
    stxml = (dl / "cd_stations.xml").read_text(errors="replace")
    if not re.search(r'<Network code="CD"', stxml) or re.search(r'restrictedStatus="(closed|partial)"', stxml):
        raise SystemExit("station service does not list network CD as unrestricted")
    for sta in STATIONS:
        tags = re.findall(rf'<Station code="{sta}"[^>]*>', stxml)
        if not tags or not all(".UNRESTRICTED" in t for t in tags):
            raise SystemExit(f"station {sta} is not listed as .UNRESTRICTED by the station service")
    results, counts = derive(Path(a.recipe), dl)
    accepted = [r for r in results if r[2] is not None]
    with open(a.outcome, "w") as fh:
        fh.write("station\tday\tstatus\trecords\tvalues\n")
        for sta, day, words, status, info in results:
            fh.write(f"{sta}\t{day}\t{status}\t{info.get('records', 0)}\t{len(words) if words else 0}\n")
    stations = {r[0] for r in accepted}
    print(f"plan_station_days={len(results)} accepted={len(accepted)} stations={len(stations)} "
          f"status_counts={json.dumps(counts, sort_keys=True)}")
    if len(accepted) < MIN_ACCEPTED_TOTAL or len(stations) < MIN_STATIONS:
        raise SystemExit(f"only {len(accepted)} accepted station-days / {len(stations)} stations; payload looks wrong")


def cmd_pin(a):
    dl = Path(a.downloads)
    plan = read_plan(Path(a.recipe) / "plan.tsv")
    with open(a.out, "w") as fh:
        fh.write("station\tday\tbytes\tsha256\n")
        for sta, day in plan:
            data = mseed_path(dl, sta, day).read_bytes()
            fh.write(f"{sta}\t{day}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\n")
    print(f"pinned {len(plan)} station-day downloads to {a.out}")


def cmd_build(a):
    root = Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for d in (out_dir, index.parent, stats_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.u16"):
        old.unlink()
    results, counts = derive(Path(a.recipe), dl)
    rows, skipped, total = [], [], 0
    for sta, day, words, status, info in results:
        if words is None:
            skipped.append({"station": sta, "day": day.isoformat(), "status": status})
            continue
        raw, st = sample_stats(words)
        name = sample_name(sta, day)
        (out_dir / name).write_bytes(raw)
        total += len(raw)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": len(words),
            "network": NET, "station": sta, "location": LOC, "channel": CHA,
            "utc_day": day.isoformat(), "sample_rate_hz": RATE,
            "source_records": info["records"], "max_abs_chain_dev_samples": info["max_abs_chain_dev"],
            **st,
        })
    with open(index, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    agg = hashlib.sha256("".join(r["sha256"] for r in rows).encode()).hexdigest()
    per_station = collections.Counter(r["station"] for r in rows)
    gain_total = [sum(r["gain_code_counts"][g] for r in rows) for g in range(4)]
    stats = {
        "dataset_id": DATASET_ID, "plan_station_days": len(results), "samples": len(rows),
        "total_bytes": total, "total_values": sum(r["value_count"] for r in rows),
        "status_counts": counts, "per_station": dict(sorted(per_station.items())),
        "years": sorted({r["utc_day"][:4] for r in rows}),
        "gain_code_totals": gain_total,
        "days_all_gain0": sum(1 for r in rows if r["gain_code_counts"][0] == r["value_count"]),
        "days_with_clipping": sum(1 for r in rows if r["clip_count"]),
        "clip_total": sum(r["clip_count"] for r in rows),
        "word_65535_total": sum(r["word_65535_count"] for r in rows),
        "aggregate_sha256": agg, "skipped": skipped,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"samples={len(rows)} total_bytes={total} total_values={stats['total_values']} "
          f"per_station={stats['per_station']} years={stats['years']} gain_code_totals={gain_total} "
          f"days_all_gain0={stats['days_all_gain0']} days_with_clipping={stats['days_with_clipping']} "
          f"status_counts={json.dumps(counts, sort_keys=True)} aggregate_sha256={agg}")


def raw_day_words(path: Path, day: dt.date):
    """Independent minimal decode (does not use mseed.py): walk fixed 4096-byte
    big-endian encoding-16 records, keep those starting inside the UTC day,
    sort by start, drop exact duplicates, and concatenate the >H words."""
    buf = path.read_bytes()
    if len(buf) % RECLEN:
        raise SystemExit(f"{path.name}: not whole 4096-byte records")
    d0 = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
    recs = []
    for off in range(0, len(buf), RECLEN):
        year, doy, hh, mm, ss, _u, tenk, nsamp, factor, mult = struct.unpack_from(">HHBBBBHHhh", buf, off + 20)
        data_off, blk_off = struct.unpack_from(">HH", buf, off + 44)
        btype, _nx, enc, word, rexp = struct.unpack_from(">HHBBB", buf, off + blk_off)
        if btype != 1000 or enc != 16 or word != 1 or rexp != 12 or (factor, mult) != (1, 1):
            raise SystemExit(f"{path.name}: unexpected record layout at {off}")
        t = dt.datetime(year, 1, 1, tzinfo=dt.timezone.utc) + dt.timedelta(
            days=doy - 1, hours=hh, minutes=mm, seconds=ss, microseconds=tenk * 100)
        rel = (t - d0).total_seconds()
        if not (-0.5 <= rel < 86400 - 0.5):
            continue
        recs.append((rel, struct.unpack_from(f">{nsamp}H", buf, off + data_off)))
    recs.sort(key=lambda x: (x[0], len(x[1])))
    out, last = [], None
    for rel, vals in recs:
        if last is not None and last == (rel, vals):
            continue
        out.extend(vals)
        last = (rel, vals)
    return out


def cmd_verify(a):
    root = Path(a.data_root)
    recipe = Path(a.recipe)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    dl = root / "downloads" / DATASET_ID
    index = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index.read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample_path in index")
    results, _ = derive(recipe, dl)
    expected = {f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(sta, day)}": (sta, day, words)
                for sta, day, words, status, info in results if words is not None}
    if set(expected) != set(by_path):
        raise SystemExit(f"index/sample set mismatch: expected {len(expected)} got {len(by_path)}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != set(expected):
        raise SystemExit("stray or missing sample files on disk")
    total = 0
    for path, (sta, day, words) in expected.items():
        r = by_path[path]
        data = (root / path).read_bytes()
        n = len(data) // 2
        if len(data) % 2 or n != r["value_count"] or len(data) != r["sample_size_bytes"] or n != NOMINAL:
            raise SystemExit(f"{path}: size mismatch")
        stored = list(struct.unpack(f"<{n}H", data))
        if stored != words:
            raise SystemExit(f"{path}: bytes differ from re-decoded source")
        if stored != raw_day_words(mseed_path(dl, sta, day), day):
            raise SystemExit(f"{path}: bytes differ from the independent raw record decode")
        bad = policy(stored)
        if bad:
            raise SystemExit(f"{path}: stored sample fails policy ({bad})")
        if len(set(stored)) < MIN_DISTINCT:
            raise SystemExit(f"{path}: constant or degenerate")
        # independent re-check of the windowed stuck-bit rule (bit counts per window)
        if NOMINAL % STUCK_WINDOW:
            raise SystemExit("STUCK_WINDOW does not divide the day")
        for w0 in range(NOMINAL // STUCK_WINDOW):
            seg = stored[w0 * STUCK_WINDOW:(w0 + 1) * STUCK_WINDOW]
            for k in STUCK_BITS:
                ones = sum((v >> k) & 1 for v in seg)
                if ones in (0, len(seg)):
                    raise SystemExit(f"{path}: mantissa bit {k} constant in window {w0} (independent check)")
        _, st = sample_stats(stored)
        for k, v in st.items():
            if r[k] != v:
                raise SystemExit(f"{path}: index field {k}={r[k]} != {v}")
        for k, v in (("numeric_kind", "uint"), ("bit_width", 16), ("endianness", "little"),
                     ("element_size_bytes", 2), ("dataset_id", DATASET_ID), ("series_id", SERIES_ID),
                     ("station", sta), ("utc_day", day.isoformat())):
            if r[k] != v:
                raise SystemExit(f"{path}: index {k}={r[k]!r}")
        total += len(data)
    if series["sample_count"] != len(expected) or series["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                         f"!= realized {len(expected)}/{total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    stations = {r["station"] for r in rows}
    if len(expected) < MIN_ACCEPTED_TOTAL or len(stations) < MIN_STATIONS:
        raise SystemExit(f"realized scope too narrow: samples={len(expected)} stations={sorted(stations)}")
    print(f"verify_ok samples={len(expected)} total_bytes={total} stations={len(stations)} "
          f"years={sorted({r['utc_day'][:4] for r in rows})}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--recipe", required=True); v.add_argument("--downloads", required=True); v.add_argument("--outcome", required=True)
    q = sub.add_parser("pin")
    q.add_argument("--recipe", required=True); q.add_argument("--downloads", required=True); q.add_argument("--out", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--recipe", required=True); b.add_argument("--data-root", required=True)
    a = p.parse_args()
    {"validate": cmd_validate, "pin": cmd_pin, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
