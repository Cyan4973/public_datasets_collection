#!/usr/bin/env python3
"""IGETS superconducting gravimeter LGZ station-day extraction (FDSN net SG).

Subcommands:
  validate  check the downloaded inventory, license metadata and miniSEED
            station-day files (called by download.sh)
  build     emit one little-endian int32 sample per clean complete UTC day
  verify    re-derive every sample from the downloads and check index/manifest
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mseed  # noqa: E402

DATASET_ID = "earthscope_sg_igets_superconducting_gravimeter_lgz_counts_i32"
SERIES_ID = "sg_lgz_gravity_feedback_counts_i32"
NET, CHA = "SG", "LGZ"
STATIONS = ("MEMB", "RCHS")
# GFZ IGETS Level-1 station dataset DOIs carrying the producers' CC BY 4.0
STATION_DOI = {"MEMB": "10.5880/igets.mb.l1.001", "RCHS": "10.5880/igets.rc.l1.001"}
STATION_TITLE = {"MEMB": "Superconducting Gravimeter Data from Membach - Level 1",
                 "RCHS": "Superconducting Gravimeter Data from Rochefort - Level 1"}
NDAY = 86400
# clean-day screen (see README "Day screen")
STEP_WINDOW = 300          # seconds per median window
STEP_STRIDE = 60           # seconds between window boundaries tested
MAX_OFFSET_STEP = 200_000  # counts (~37 microGal) between adjacent 300-s medians
MAX_FLAT_RUN = 9           # longest allowed run of identical consecutive values
MAX_LINEAR_RUN = 29        # longest allowed run of identical consecutive differences
MIN_DISTINCT = 1000
MIN_COMPLETE_TOTAL = 150
# body-tide consistency screen (see README "Day screen")
TIDE_MAX_CORR = -0.95
TIDE_RATIO_RANGE = (0.85, 1.15)
TIDE_WINDOW = 120          # seconds per mean
TIDE_DELTA = 1.16          # gravimetric factor
R_EARTH = 6.371e6
GM_MOON = 4.9048695e12
GM_SUN = 1.32712440018e20
AU = 1.495978707e11
EPS_DEG = 23.439


def read_plan(path: Path):
    lines = path.read_text().splitlines()
    if lines[0] != "station\tday":
        raise SystemExit("plan.tsv header mismatch")
    rows = []
    for line in lines[1:]:
        sta, day = line.split("\t")
        if sta not in STATIONS:
            raise SystemExit(f"plan.tsv: unexpected station {sta}")
        rows.append((sta, dt.date.fromisoformat(day)))
    if len(set(rows)) != len(rows):
        raise SystemExit("duplicate plan rows")
    return rows


def mseed_path(dl: Path, sta: str, day: dt.date) -> Path:
    return dl / "mseed" / f"{NET}.{sta}..{CHA}.{day.isoformat()}.mseed"


def day_ns(day: dt.date) -> int:
    return int(dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc).timestamp()) * 1_000_000_000


def parse_time(s: str):
    if not s:
        return None
    return dt.datetime.fromisoformat(s.split(".")[0]).replace(tzinfo=dt.timezone.utc)


def lgz_epochs(inventory: Path):
    """{station: [(start, end|None, scale, sensor, lat, lon)]} for 1-sps SG LGZ epochs."""
    text = inventory.read_text()
    if not text.startswith("#Network | Station | Location | Channel"):
        raise SystemExit("LGZ channel inventory is not FDSN station text")
    out = {}
    for line in text.splitlines():
        if line.startswith("#") or not line.strip():
            continue
        f = [x.strip() for x in line.split("|")]
        if f[0] != NET or f[3] != CHA:
            raise SystemExit(f"inventory: unexpected channel line {line!r}")
        if f[1] not in STATIONS:
            continue
        if float(f[14]) != 1.0 or "Superconducting gravimeter" not in f[10] or f[2] != "":
            raise SystemExit(f"inventory: {f[1]} LGZ epoch is not a 1-sps superconducting gravimeter: {line!r}")
        scale = float(f[11])
        if not (-6.5e11 < scale < -4.5e11) or f[13].lower() != "m/s**2":
            raise SystemExit(f"inventory: {f[1]} LGZ scale {f[11]} {f[13]} outside the expected regime")
        out.setdefault(f[1], []).append((parse_time(f[15]), parse_time(f[16]), scale, f[10],
                                          float(f[4]), float(f[5])))
    for sta in STATIONS:
        if sta not in out:
            raise SystemExit(f"inventory lacks {NET}.{sta}.{CHA}")
    return out


def epoch_for(epochs, sta: str, day: dt.date):
    t0 = dt.datetime(day.year, day.month, day.day, tzinfo=dt.timezone.utc)
    t1 = t0 + dt.timedelta(days=1)
    for start, end, scale, sensor, lat, lon in epochs[sta]:
        if start <= t0 and (end is None or end >= t1 - dt.timedelta(seconds=1)):
            return scale, sensor, lat, lon
    raise SystemExit(f"{sta} {day}: no single LGZ inventory epoch covers the whole day")


def check_rights(dl: Path):
    for sta, doi in STATION_DOI.items():
        p = dl / f"datacite_{doi.replace('/', '_')}.json"
        attrs = json.loads(p.read_text())["data"]["attributes"]
        if attrs["doi"].lower() != doi:
            raise SystemExit(f"{p.name}: DOI {attrs['doi']} != {doi}")
        title = attrs["titles"][0]["title"]
        if title != STATION_TITLE[sta]:
            raise SystemExit(f"{p.name}: unexpected title {title!r}")
        ids = {r.get("rightsIdentifier", "").lower() for r in attrs.get("rightsList", [])}
        if "cc-by-4.0" not in ids:
            raise SystemExit(f"{p.name}: rightsList lacks cc-by-4.0 ({attrs.get('rightsList')})")
    net = json.loads((dl / "datacite_10.7914_SN_SG.json").read_text())["data"]["attributes"]
    if net["doi"].upper() != "10.7914/SN/SG":
        raise SystemExit("network DOI record mismatch")
    xml = (dl / "sg_stations.xml").read_text()
    if "10.7914/SN/SG" not in xml:
        raise SystemExit("station XML lacks network DOI 10.7914/SN/SG")
    for sta in STATIONS:
        m = re.search(r'<Station code="%s"[^>]*>' % sta, xml)
        if not m or ".UNRESTRICTED" not in m.group(0) or 'restrictedStatus="closed"' in m.group(0):
            raise SystemExit(f"station XML does not mark {sta} as unrestricted")


def screen(values):
    """Return (status, stats) for a complete day; status 'complete' if clean."""
    flat = lin = best_flat = best_lin = 1
    prev_d = None
    max_step = 0
    for i in range(1, len(values)):
        d = values[i] - values[i - 1]
        ad = d if d >= 0 else -d
        if ad > max_step:
            max_step = ad
        flat = flat + 1 if d == 0 else 1
        lin = lin + 1 if d == prev_d else 2
        prev_d = d
        if flat > best_flat:
            best_flat = flat
        if lin > best_lin:
            best_lin = lin
    w = STEP_WINDOW
    off = 0
    for i in range(w, len(values) - w + 1, STEP_STRIDE):
        a = sorted(values[i - w:i])[w // 2]
        b = sorted(values[i:i + w])[w // 2]
        if abs(b - a) > off:
            off = abs(b - a)
    distinct = len(set(values))
    stats = {"max_abs_step": max_step, "max_offset_step_300s": off, "longest_flat_run": best_flat,
             "longest_linear_run": best_lin, "distinct_values": distinct}
    if min(values) < -2**31 or max(values) >= 2**31:
        raise SystemExit("value outside int32")
    if best_flat > MAX_FLAT_RUN:
        return f"flat_run_{best_flat}", stats
    if best_lin > MAX_LINEAR_RUN:
        return f"linear_run_{best_lin}", stats
    if off > MAX_OFFSET_STEP:
        return f"offset_step_{off}", stats
    if distinct < MIN_DISTINCT:
        return "degenerate", stats
    return "complete", stats


def _sind(x):
    return math.sin(math.radians(x))


def _cosd(x):
    return math.cos(math.radians(x))


def _equatorial(lam, beta):
    """Ecliptic (deg) -> (RA, dec) in degrees with obliquity EPS_DEG."""
    ra = math.degrees(math.atan2(_sind(lam) * _cosd(EPS_DEG) - math.tan(math.radians(beta)) * _sind(EPS_DEG),
                                 _cosd(lam)))
    dec = math.degrees(math.asin(_sind(beta) * _cosd(EPS_DEG) + _cosd(beta) * _sind(EPS_DEG) * _sind(lam)))
    return ra, dec


def tidal_gravity(unix_s: float, lat: float, lon: float) -> float:
    """Theoretical body-tide gravity change (m/s^2, downward-positive gravity) from
    low-precision Moon (Astronomical Almanac) and Sun ephemerides, degree-2, delta=1.16."""
    jd = unix_s / 86400.0 + 2440587.5
    n = jd - 2451545.0
    T = n / 36525.0
    lam_m = (218.32 + 481267.881 * T + 6.29 * _sind(135.0 + 477198.87 * T) - 1.27 * _sind(259.3 - 413335.36 * T)
             + 0.66 * _sind(235.7 + 890534.22 * T) + 0.21 * _sind(269.9 + 954397.74 * T)
             - 0.19 * _sind(357.5 + 35999.05 * T) - 0.11 * _sind(186.5 + 966404.03 * T))
    beta_m = (5.13 * _sind(93.3 + 483202.02 * T) + 0.28 * _sind(228.2 + 960400.89 * T)
              - 0.28 * _sind(318.3 + 6003.15 * T) - 0.17 * _sind(217.6 - 407332.21 * T))
    par = (0.9508 + 0.0518 * _cosd(135.0 + 477198.87 * T) + 0.0095 * _cosd(259.3 - 413335.36 * T)
           + 0.0078 * _cosd(235.7 + 890534.22 * T) + 0.0028 * _cosd(269.9 + 954397.74 * T))
    d_m = R_EARTH / _sind(par)
    g = 357.528 + 0.9856003 * n
    L = 280.460 + 0.9856474 * n
    lam_s = L + 1.915 * _sind(g) + 0.020 * _sind(2 * g)
    d_s = (1.00014 - 0.01671 * _cosd(g) - 0.00014 * _cosd(2 * g)) * AU
    gmst = 280.46061837 + 360.98564736629 * n
    total = 0.0
    for gm, lam, beta, d in ((GM_MOON, lam_m, beta_m, d_m), (GM_SUN, lam_s, 0.0, d_s)):
        ra, dec = _equatorial(lam, beta)
        h = gmst + lon - ra
        cpsi = _sind(lat) * _sind(dec) + _cosd(lat) * _cosd(dec) * _cosd(h)
        total += gm * R_EARTH / d ** 3 * (3 * cpsi * cpsi - 1)
    return -TIDE_DELTA * total


def _detrend(xs, ts):
    n = len(xs)
    mt = sum(ts) / n
    mx = sum(xs) / n
    stt = sum((t - mt) ** 2 for t in ts)
    b = sum((t - mt) * (x - mx) for t, x in zip(ts, xs)) / stt
    return [x - mx - b * (t - mt) for t, x in zip(ts, xs)]


def tide_fit(values, day: dt.date, lat: float, lon: float):
    """(corr, slope counts per m/s^2) of 2-min means vs theoretical body tide, both linearly detrended."""
    if len(values) != NDAY:
        raise SystemExit("tide_fit needs a complete day")
    t0 = day_ns(day) // 1_000_000_000
    nwin = NDAY // TIDE_WINDOW
    ks = list(range(nwin))
    means = [sum(values[TIDE_WINDOW * k:TIDE_WINDOW * (k + 1)]) / TIDE_WINDOW for k in ks]
    theo = [tidal_gravity(t0 + TIDE_WINDOW * k + TIDE_WINDOW / 2, lat, lon) for k in ks]
    y = _detrend(means, ks)
    x = _detrend(theo, ks)
    sxy = sum(a * b for a, b in zip(x, y))
    sxx = sum(a * a for a in x)
    syy = sum(b * b for b in y)
    corr = sxy / math.sqrt(sxx * syy) if sxx > 0 and syy > 0 else 0.0
    return corr, sxy / sxx


def tide_check(values, day, scale, lat, lon):
    """-> (ok, tide_fit_corr, tide_fit_scale_ratio) rounded to 4 decimals."""
    corr, slope = tide_fit(values, day, lat, lon)
    corr, ratio = round(corr, 4), round(slope / scale, 4)
    ok = corr <= TIDE_MAX_CORR and TIDE_RATIO_RANGE[0] <= ratio <= TIDE_RATIO_RANGE[1]
    return ok, corr, ratio


def classify(path: Path, sta: str, day: dt.date):
    """Decode one station-day file -> (values|None, status, nrec, phase_ns, stats).

    Raises SystemExit on structurally invalid payloads (wrong stream identity,
    non-Steim2 encoding, Steim integration-constant mismatch, truncation).
    """
    buf = path.read_bytes()
    recs = []
    if buf:
        try:
            recs = list(mseed.iter_records(buf))
        except mseed.MseedError as exc:
            raise SystemExit(f"{path.name}: invalid miniSEED: {exc}")
        for r in recs:
            if (r.network, r.station, r.location, r.channel) != (NET, sta, "", CHA):
                raise SystemExit(f"{path.name}: unexpected stream {r.network}.{r.station}.{r.location}.{r.channel}")
            if r.encoding != 11:
                raise SystemExit(f"{path.name}: encoding {r.encoding}, expected Steim2 (11)")
    values, status, phase = mseed.assemble_day(recs, day_ns(day), 1.0)
    stats = None
    if values is not None:
        status, stats = screen(values)
        if status != "complete":
            values = None
    return values, status, len(recs), phase, stats


def derive(recipe: Path, dl: Path):
    plan = read_plan(recipe / "plan.tsv")
    epochs = lgz_epochs(dl / "sg_lgz_channels.txt")
    results, counts = [], {}
    for sta, day in plan:
        p = mseed_path(dl, sta, day)
        if not p.exists():
            raise SystemExit(f"missing download {p}")
        values, status, nrec, phase, stats = classify(p, sta, day)
        scale = sensor = None
        tide = None
        if values is not None:
            scale, sensor, lat, lon = epoch_for(epochs, sta, day)
            ok, corr, ratio = tide_check(values, day, scale, lat, lon)
            tide = {"tide_fit_corr": corr, "tide_fit_scale_ratio": ratio}
            if not ok:
                status = "tide_scale_mismatch"
                values = None
        key = re.sub(r"_[-0-9.]+.*$", "", status)
        counts[key] = counts.get(key, 0) + 1
        results.append(dict(sta=sta, day=day, values=values, status=status, nrec=nrec,
                            phase=phase, stats=stats, scale=scale, sensor=sensor, tide=tide))
    return results, counts


def sample_name(sta, day):
    return f"{NET}.{sta}..{CHA}.{day.strftime('%Y%m%d')}.i32"


def sample_fields(values):
    raw = struct.pack(f"<{len(values)}i", *values)
    return raw, {"min": min(values), "max": max(values), "sha256": hashlib.sha256(raw).hexdigest()}


def cmd_validate(a):
    dl = Path(a.downloads)
    recipe = Path(a.recipe)
    check_rights(dl)
    results, counts = derive(recipe, dl)
    with open(a.outcome, "w") as fh:
        fh.write("station\tday\tstatus\trecords\tbytes\n")
        for r in results:
            fh.write(f"{r['sta']}\t{r['day']}\t{r['status']}\t{r['nrec']}\t{mseed_path(dl, r['sta'], r['day']).stat().st_size}\n")
    complete = sum(1 for r in results if r["values"] is not None)
    per = {s: sum(1 for r in results if r["values"] is not None and r["sta"] == s) for s in STATIONS}
    print(f"plan_station_days={len(results)} complete={complete} per_station={per} status_counts={json.dumps(counts, sort_keys=True)}")
    if complete < MIN_COMPLETE_TOTAL or min(per.values()) < 30:
        raise SystemExit(f"only {complete} clean complete days ({per}); payload looks wrong")


def cmd_build(a):
    root = Path(a.data_root)
    dl = root / "downloads" / DATASET_ID
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index = root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    for d in (out_dir, index.parent, stats_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i32"):
        old.unlink()
    results, counts = derive(Path(a.recipe), dl)
    rows, skipped, total = [], [], 0
    for r in results:
        if r["values"] is None:
            skipped.append({"station": r["sta"], "day": r["day"].isoformat(), "status": r["status"],
                            "screen": r["stats"], **(r["tide"] or {})})
            continue
        raw, f = sample_fields(r["values"])
        name = sample_name(r["sta"], r["day"])
        (out_dir / name).write_bytes(raw)
        total += len(raw)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(raw), "value_count": len(r["values"]),
            "network": NET, "station": r["sta"], "location": "", "channel": CHA,
            "utc_day": r["day"].isoformat(), "sample_rate_hz": 1.0,
            "first_sample_offset_s": r["phase"] / 1e9,
            "scale_counts_per_m_s2": r["scale"], "sensor": r["sensor"],
            "station_doi": STATION_DOI[r["sta"]], "source_records": r["nrec"],
            **f, **r["stats"], **r["tide"],
        })
    with open(index, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    agg = hashlib.sha256("".join(row["sha256"] for row in rows).encode()).hexdigest()
    stats = {
        "dataset_id": DATASET_ID, "plan_station_days": len(results), "samples": len(rows),
        "total_bytes": total, "status_counts": counts,
        "per_station": {s: sum(1 for row in rows if row["station"] == s) for s in STATIONS},
        "years": sorted({row["utc_day"][:4] for row in rows}),
        "aggregate_sha256": agg, "skipped": skipped,
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"samples={len(rows)} total_bytes={total} per_station={stats['per_station']} "
          f"years={stats['years'][0]}..{stats['years'][-1]} status_counts={json.dumps(counts, sort_keys=True)} "
          f"aggregate_sha256={agg}")


def cmd_verify(a):
    root = Path(a.data_root)
    recipe = Path(a.recipe)
    dl = root / "downloads" / DATASET_ID
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    primaries = [s for s in manifest["series"] if s.get("role") == "primary"]
    if [s["id"] for s in primaries] != [SERIES_ID]:
        raise SystemExit("manifest must declare exactly one primary series")
    series = primaries[0]
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    index = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index.read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample_path in index")
    check_rights(dl)
    results, _ = derive(recipe, dl)
    epochs = lgz_epochs(dl / "sg_lgz_channels.txt")
    expected = {f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(r['sta'], r['day'])}": r
                for r in results if r["values"] is not None}
    if set(expected) != set(by_path):
        raise SystemExit(f"index/sample set mismatch: expected {len(expected)} got {len(by_path)}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != set(expected):
        raise SystemExit("stray or missing sample files on disk")
    total = 0
    for path, src in expected.items():
        row = by_path[path]
        data = (root / path).read_bytes()
        if len(data) != NDAY * 4 or row["value_count"] != NDAY or row["sample_size_bytes"] != len(data):
            raise SystemExit(f"{path}: size mismatch")
        stored = list(struct.unpack(f"<{NDAY}i", data))
        if stored != src["values"]:
            raise SystemExit(f"{path}: bytes differ from re-decoded source")
        status, st = screen(stored)
        if status != "complete":
            raise SystemExit(f"{path}: stored day fails the clean-day screen ({status})")
        _, _, lat, lon = epoch_for(epochs, src["sta"], src["day"])
        ok, corr, ratio = tide_check(stored, src["day"], row["scale_counts_per_m_s2"], lat, lon)
        if not ok:
            raise SystemExit(f"{path}: stored day fails the body-tide screen (corr={corr}, ratio={ratio})")
        st = {**st, "tide_fit_corr": corr, "tide_fit_scale_ratio": ratio}
        if st["tide_fit_corr"] != src["tide"]["tide_fit_corr"] or st["tide_fit_scale_ratio"] != src["tide"]["tide_fit_scale_ratio"]:
            raise SystemExit(f"{path}: tide fit differs between stored and re-decoded day")
        _, f = sample_fields(stored)
        for k, v in {**f, **st, "scale_counts_per_m_s2": src["scale"], "station": src["sta"],
                     "utc_day": src["day"].isoformat(), "first_sample_offset_s": src["phase"] / 1e9}.items():
            if row.get(k) != v:
                raise SystemExit(f"{path}: index field {k}={row.get(k)!r} != {v!r}")
        for k, v in (("numeric_kind", "int"), ("bit_width", 32), ("endianness", "little"),
                     ("element_size_bytes", 4), ("dataset_id", DATASET_ID), ("series_id", SERIES_ID)):
            if row[k] != v:
                raise SystemExit(f"{path}: index {k}={row[k]!r}")
        total += len(data)
    if series["sample_count"] != len(expected) or series["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
                         f"!= realized {len(expected)}/{total}")
    if total > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    per = {s: sum(1 for r in rows if r["station"] == s) for s in STATIONS}
    if min(per.values()) < 30:
        raise SystemExit(f"station coverage too thin: {per}")
    # different days must not be byte-identical
    if len({r["sha256"] for r in rows}) != len(rows):
        raise SystemExit("duplicate sample content")
    print(f"verify_ok samples={len(expected)} total_bytes={total} per_station={per}")


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--recipe", required=True)
    v.add_argument("--downloads", required=True)
    v.add_argument("--outcome", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--recipe", required=True)
        b.add_argument("--data-root", required=True)
    a = p.parse_args()
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
