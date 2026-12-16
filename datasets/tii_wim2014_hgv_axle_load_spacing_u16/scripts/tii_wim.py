#!/usr/bin/env python3
"""TII WIM 2014/2015 (GVW > 3,500 kg) per-vehicle records -> station-day uint16 samples.

Subcommands:
  check-download  validate the downloaded archive, site list and CKAN metadata
  build           emit per-station-day axle-load and axle-spacing samples
  verify          independently re-derive every sample and check the outputs

Pure standard library. Every row of the archive is parsed; malformed rows are
counted by reason and the run fails if they exceed MAX_REJECT_FRACTION.
"""
from __future__ import annotations

import argparse
import collections
import datetime
import hashlib
import io
import json
import re
import sys
import tomllib
import zipfile
import zlib
from array import array
from pathlib import Path

DATASET_ID = "tii_wim2014_hgv_axle_load_spacing_u16"
ARCHIVE_NAME = "wim-2014-gvw-over-3500.zip"
SITES_NAME = "wim-traffic-counters.dat"
PACKAGE_NAME = "package_show.json"
ARCHIVE_BYTES = 89256952
ARCHIVE_MD5 = "b00bd6d7a19beaa6e91b964d497a1680"
ARCHIVE_SHA256 = "d4f418a4148ba4fa0a850cb22b54cd64f1da4ea6569a31cd63ba133e4de8b50c"
SITES_BYTES = 1248
SITES_MD5 = "3d9dc200eb03532e5ce67efb50ac5756"
# (name, compressed size, uncompressed size, CRC32) from the archive central directory.
MEMBERS = [
    ("pvr-wim-2014-gvw-over-3500/0000_part_00", 22283456, 153332743, 0x8BCDE992),
    ("pvr-wim-2014-gvw-over-3500/0001_part_00", 22307784, 153511464, 0xE61D0CC4),
    ("pvr-wim-2014-gvw-over-3500/0002_part_00", 22332561, 153667398, 0x5945F08B),
    ("pvr-wim-2014-gvw-over-3500/0003_part_00", 22332203, 153714348, 0x1AB4EDF9),
]
DIRECTORY_ENTRY = "pvr-wim-2014-gvw-over-3500/"
# Rows of N07 Kilteel carry site number 20723 while the site list spells it
# 200723 (NRA_000000200723); this is the only unmatched site number.
SITE_ALIASES = {"20723": "200723"}

N_FIELDS = 50
AXLE_FIELD_START = 8
AXLE_PAIRS = 20  # 40 alternating load/spacing fields: up to 20 axles per vehicle
MIN_AXLES = 2
MAX_AXLES = AXLE_PAIRS
U16_MAX = 65535
# MATLAB serial date numbers for 2014-01-01 and 2016-01-01 (study window guard).
DATENUM_MIN = 735600
DATENUM_MAX = 736330
MATLAB_TO_ORDINAL = 366
MIN_SAMPLE_VALUES = 1000  # applied to the spacing series, which is always the shorter one
MAX_TOP_VALUE_SHARE = 0.5
MIN_DISTINCT_VALUES = 20
MAX_REJECT_FRACTION = 0.01
# Spacing-calibration fault rule: per (site, lane, UTC day), the median first
# spacing (steer to drive axle, field 10) of 5-axle vehicles must lie within
# 3800 mm +/- 10% when at least CALIB_MIN_VEHICLES such vehicles exist;
# otherwise the whole station-day (site, day) is dropped from both series.
CALIB_AXLES = 5
CALIB_MIN_VEHICLES = 20
CALIB_LOW_MM = 3420
CALIB_HIGH_MM = 4180

LOAD_SERIES = "tii_wim_hgv_axle_load_kg_u16"
SPACING_SERIES = "tii_wim_hgv_axle_spacing_mm_u16"
SERIES = (LOAD_SERIES, SPACING_SERIES)

DATENUM_RE = re.compile(r"^7\d{5}(\.\d+)?$")
INT_RE = re.compile(r"^\d+$")


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        while block := handle.read(8 << 20):
            digest.update(block)
    return digest.hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(8 << 20):
            digest.update(block)
    return digest.hexdigest()


def load_sites(path: Path) -> dict[str, str]:
    lines = path.read_text(encoding="utf-8", errors="strict").splitlines()
    if not lines or not lines[0].startswith("X\tY\tfid"):
        raise SystemExit("site list header changed")
    sites: dict[str, str] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line.split("\t")
        if len(fields) != 13:
            raise SystemExit(f"site list row has {len(fields)} fields")
        sites[fields[7].strip()] = fields[6].strip().strip('"')
    if len(sites) < 3:
        raise SystemExit(f"site list too short: {sites}")
    return sites


def check_archive_structure(archive: Path) -> None:
    with zipfile.ZipFile(archive) as zf:
        infos = zf.infolist()
        names = [info.filename for info in infos]
        expected = [DIRECTORY_ENTRY] + [m[0] for m in MEMBERS]
        if names != expected:
            raise SystemExit(f"archive members changed: {names}")
        for (name, csize, usize, crc), info in zip(MEMBERS, infos[1:]):
            if (info.compress_size, info.file_size, info.CRC, info.compress_type) != (csize, usize, crc, zipfile.ZIP_DEFLATED):
                raise SystemExit(f"member metadata changed for {name}")


def cmd_check_download(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    package = json.loads((downloads / PACKAGE_NAME).read_text(encoding="utf-8"))
    if package.get("success") is not True:
        raise SystemExit("CKAN package_show did not succeed")
    result = package["result"]
    if result.get("name") != "wim-data-2014":
        raise SystemExit(f"unexpected package name {result.get('name')!r}")
    if result.get("license_id") != "CC-BY-4.0":
        raise SystemExit(f"package license changed: {result.get('license_id')!r}")
    org = (result.get("organization") or {}).get("name")
    if org != "transport-infrastructure-ireland":
        raise SystemExit(f"unexpected publisher {org!r}")
    urls = [str(r.get("url", "")) for r in result.get("resources", [])]
    if not any(u.endswith("/Datasets/WimSensors/" + ARCHIVE_NAME) for u in urls):
        raise SystemExit(f"archive resource no longer listed: {urls}")
    print(f"ckan_validation=ok package=wim-data-2014 license=CC-BY-4.0 publisher={org}")

    sites_path = downloads / SITES_NAME
    if sites_path.stat().st_size != SITES_BYTES or md5_file(sites_path) != SITES_MD5:
        raise SystemExit("site list size/md5 mismatch")
    sites = load_sites(sites_path)
    print(f"sites_validation=ok sites={sorted(sites)}")

    archive = downloads / ARCHIVE_NAME
    size = archive.stat().st_size
    if size != ARCHIVE_BYTES:
        raise SystemExit(f"archive size {size} != {ARCHIVE_BYTES}")
    md5 = md5_file(archive)
    if md5 != ARCHIVE_MD5:
        raise SystemExit(f"archive md5 {md5} != {ARCHIVE_MD5}")
    sha = sha256_file(archive)
    if sha != ARCHIVE_SHA256:
        raise SystemExit(f"archive sha256 {sha} != {ARCHIVE_SHA256}")
    check_archive_structure(archive)
    with zipfile.ZipFile(archive) as zf:
        for name, _csize, usize, crc in MEMBERS:
            computed = 0
            total = 0
            first = b""
            with zf.open(name) as handle:
                while block := handle.read(8 << 20):
                    if not first:
                        first = block[: block.index(b"\n")]
                    computed = zlib.crc32(block, computed)
                    total += len(block)
            if total != usize or computed != crc:
                raise SystemExit(f"member {name} inflate mismatch")
            fields = first.decode("ascii").split("\t")
            if len(fields) != N_FIELDS or not DATENUM_RE.match(fields[0]):
                raise SystemExit(f"member {name} first row is not a 50-field WIM record: {first[:120]!r}")
            print(f"member_validation=ok name={name} bytes={total} crc32={computed:08x} first_site={fields[-1]}")
    print(f"archive_validation=ok bytes={size} md5={md5} sha256={sha256_file(archive)}")


# --------------------------------------------------------------------------- build


class Group:
    __slots__ = ("times", "seq", "loads", "spacings", "axles", "calib")

    def __init__(self) -> None:
        self.times = array("d")
        self.seq = array("q")
        self.loads = array("H")
        self.spacings = array("H")
        self.axles = array("B")
        self.calib: dict[int, list[int]] = {}  # lane -> first spacings of 5-axle vehicles


def parse_row(line: str) -> tuple[str, int, float, int, list[int], list[int]] | str:
    """Return (site, day, datenum, lane, loads, spacings) or a rejection reason."""
    fields = line.split("\t")
    if len(fields) != N_FIELDS:
        return "field_count"
    if not DATENUM_RE.match(fields[0]):
        return "datenum_syntax"
    for value in fields[1:]:
        if not INT_RE.match(value):
            return "integer_syntax"
    datenum = float(fields[0])
    day = int(datenum)
    if not DATENUM_MIN <= day < DATENUM_MAX:
        return "datenum_range"
    n = int(fields[3])
    if not MIN_AXLES <= n <= MAX_AXLES:
        return "axle_count"
    axle = [int(v) for v in fields[AXLE_FIELD_START : AXLE_FIELD_START + 2 * AXLE_PAIRS]]
    loads = axle[0 : 2 * n : 2]
    spacings = axle[1 : 2 * n - 1 : 2]
    if axle[2 * n - 1] != 0 or any(axle[2 * n :]):
        return "unused_axle_fields_nonzero"
    if min(loads) <= 0 or min(spacings) <= 0:
        return "zero_load_or_spacing"
    if max(loads) > U16_MAX or max(spacings) > U16_MAX:
        return "u16_overflow"
    if sum(loads) != int(fields[1]):
        return "load_sum_ne_gvw"
    return fields[49], day, datenum, int(fields[4]), loads, spacings


def iter_member_lines(zf: zipfile.ZipFile, name: str):
    with zf.open(name) as raw:
        text = io.TextIOWrapper(raw, encoding="ascii", newline="\n")
        for line in text:
            line = line.rstrip("\n").rstrip("\r")
            if line:
                yield line


def utc_date(day: int) -> datetime.date:
    return datetime.date.fromordinal(day - MATLAB_TO_ORDINAL)


def value_stats(values: array) -> dict:
    counts = collections.Counter(values)
    top_value, top_count = counts.most_common(1)[0]
    return {
        "min": min(values),
        "max": max(values),
        "distinct": len(counts),
        "top_value": top_value,
        "top_share": top_count / len(values),
    }


def cmd_build(args: argparse.Namespace) -> None:
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    samples_dir = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    archive = downloads / ARCHIVE_NAME
    sites = load_sites(downloads / SITES_NAME)
    check_archive_structure(archive)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    excluded_sites = set(manifest.get("processing", {}).get("excluded_sites", []))

    groups: dict[tuple[str, int], Group] = {}
    rejects: collections.Counter = collections.Counter()
    rows_total = 0
    seq = 0
    per_site_lanes: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    with zipfile.ZipFile(archive) as zf:
        for name, *_ in MEMBERS:
            member_rows = 0
            for line in iter_member_lines(zf, name):
                rows_total += 1
                member_rows += 1
                seq += 1
                parsed = parse_row(line)
                if isinstance(parsed, str):
                    rejects[parsed] += 1
                    continue
                site, day, datenum, lane, loads, spacings = parsed
                group = groups.get((site, day))
                if group is None:
                    group = groups[(site, day)] = Group()
                group.times.append(datenum)
                group.seq.append(seq)
                group.loads.extend(loads)
                group.spacings.extend(spacings)
                group.axles.append(len(loads))
                if len(loads) == CALIB_AXLES:
                    group.calib.setdefault(lane, []).append(spacings[0])
            print(f"member={name} rows={member_rows}", flush=True)
    rejected = sum(rejects.values())
    print(f"rows_total={rows_total} rejected={rejected} reasons={dict(rejects)}")
    if rows_total == 0 or rejected > MAX_REJECT_FRACTION * rows_total:
        raise SystemExit(f"too many malformed rows: {rejected}/{rows_total}")
    unknown_sites = sorted({site for site, _ in groups if SITE_ALIASES.get(site, site) not in sites})
    if unknown_sites:
        raise SystemExit(f"rows reference sites missing from the site list: {unknown_sites}")

    for sid in SERIES:
        out = samples_dir / sid
        out.mkdir(parents=True, exist_ok=True)
        for stale in out.glob("*.bin"):
            stale.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    index_rows: dict[str, list[dict]] = {sid: [] for sid in SERIES}
    dropped: collections.Counter = collections.Counter()
    site_stats: dict[str, dict] = {}
    site_load_hist: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    site_spacing_hist: dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    site_days: dict[str, dict] = collections.defaultdict(lambda: {"station_days_total": 0, "station_days_kept": 0, "vehicles_kept": 0})

    calib_flagged: set[tuple[str, int]] = set()
    calib_log: list[dict] = []
    for (site, day) in sorted(groups):
        for lane, firsts in sorted(groups[(site, day)].calib.items()):
            if len(firsts) < CALIB_MIN_VEHICLES:
                continue
            med = median(firsts)
            if not CALIB_LOW_MM <= med <= CALIB_HIGH_MM:
                calib_flagged.add((site, day))
                entry = {"site": site, "lane": lane, "utc_date": utc_date(day).isoformat(), "median_mm": med, "n": len(firsts)}
                calib_log.append(entry)
                print("spacing_calibration_fault " + json.dumps(entry, sort_keys=True))

    for (site, day) in sorted(groups):
        group = groups[(site, day)]
        site_days[site]["station_days_total"] += 1
        n_vehicles = len(group.times)
        load_offsets = [0]
        for a in group.axles:
            load_offsets.append(load_offsets[-1] + a)
        order = sorted(range(n_vehicles), key=lambda i: (group.times[i], group.seq[i]))
        loads = array("H")
        spacings = array("H")
        for i in order:
            lo, hi = load_offsets[i], load_offsets[i + 1]
            loads.extend(group.loads[lo:hi])
            so = lo - i  # each vehicle contributes (axles - 1) spacings
            spacings.extend(group.spacings[so : so + (hi - lo) - 1])
        groups[(site, day)] = None  # release memory
        if site in excluded_sites:
            dropped["excluded_site"] += 1
            continue
        if len(spacings) < MIN_SAMPLE_VALUES:
            dropped["under_min_values"] += 1
            continue
        if (site, day) in calib_flagged:
            dropped["spacing_calibration_fault"] += 1
            continue
        lstats = value_stats(loads)
        sstats = value_stats(spacings)
        if (
            lstats["top_share"] > MAX_TOP_VALUE_SHARE
            or sstats["top_share"] > MAX_TOP_VALUE_SHARE
            or lstats["distinct"] < MIN_DISTINCT_VALUES
            or sstats["distinct"] < MIN_DISTINCT_VALUES
        ):
            dropped["degenerate"] += 1
            continue
        date = utc_date(day)
        stem = f"site{site}_{date.strftime('%Y%m%d')}"
        site_days[site]["station_days_kept"] += 1
        site_days[site]["vehicles_kept"] += n_vehicles
        site_load_hist[site].update(loads)
        site_spacing_hist[site].update(spacings)
        for sid, values, stats in ((LOAD_SERIES, loads, lstats), (SPACING_SERIES, spacings, sstats)):
            if sys.byteorder != "little":
                values = array("H", values)
                values.byteswap()
            payload = values.tobytes()
            path = samples_dir / sid / f"{stem}.bin"
            path.write_bytes(payload)
            index_rows[sid].append(
                {
                    "dataset_id": DATASET_ID,
                    "series_id": sid,
                    "sample_path": str(path.relative_to(data_root)),
                    "numeric_kind": "uint",
                    "bit_width": 16,
                    "endianness": "little",
                    "element_size_bytes": 2,
                    "sample_size_bytes": len(payload),
                    "value_count": len(values),
                    "site_id": site,
                    "utc_date": date.isoformat(),
                    "vehicle_count": n_vehicles,
                    "min": stats["min"],
                    "max": stats["max"],
                    "distinct_values": stats["distinct"],
                    "sha256": hashlib.sha256(payload).hexdigest(),
                }
            )

    with index_path.open("w", encoding="utf-8") as handle:
        for sid in SERIES:
            for row in index_rows[sid]:
                handle.write(json.dumps(row, sort_keys=True) + "\n")

    for site in sorted(site_days):
        lh, sh = site_load_hist[site], site_spacing_hist[site]
        entry = dict(site_days[site], name=sites.get(SITE_ALIASES.get(site, site), ""), site_list_id=SITE_ALIASES.get(site, site))
        if lh:
            nl, ns = sum(lh.values()), sum(sh.values())
            entry.update(
                {
                    "load_values": nl,
                    "load_mean_kg": round(sum(k * c for k, c in lh.items()) / nl, 1),
                    "load_quantiles_kg": quantiles(lh, (0.05, 0.5, 0.95)),
                    "load_share_mult_100": round(sum(c for k, c in lh.items() if k % 100 == 0) / nl, 4),
                    "load_share_mult_10": round(sum(c for k, c in lh.items() if k % 10 == 0) / nl, 4),
                    "load_top": lh.most_common(5),
                    "spacing_values": ns,
                    "spacing_quantiles_mm": quantiles(sh, (0.05, 0.5, 0.95)),
                    "spacing_share_mult_50": round(sum(c for k, c in sh.items() if k % 50 == 0) / ns, 4),
                    "spacing_top": sh.most_common(5),
                }
            )
        site_stats[site] = entry
    summary = {
        "rows_total": rows_total,
        "rows_rejected": rejected,
        "reject_reasons": dict(rejects),
        "station_days_total": len(groups),
        "station_days_dropped": dict(dropped),
        "spacing_calibration_flags": calib_log,
        "excluded_sites": sorted(excluded_sites),
        "series": {
            sid: {
                "samples": len(index_rows[sid]),
                "values": sum(r["value_count"] for r in index_rows[sid]),
                "bytes": sum(r["sample_size_bytes"] for r in index_rows[sid]),
                "median_values": median([r["value_count"] for r in index_rows[sid]]),
            }
            for sid in SERIES
        },
        "sites": site_stats,
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: summary[k] for k in summary if k != "sites"}, sort_keys=True))
    for site, entry in site_stats.items():
        print(f"site={site} " + json.dumps({k: v for k, v in entry.items() if k not in ("load_top", "spacing_top")}, sort_keys=True))


def quantiles(hist: collections.Counter, qs) -> list[int]:
    total = sum(hist.values())
    out = []
    keys = sorted(hist)
    for q in qs:
        target = q * total
        run = 0
        for k in keys:
            run += hist[k]
            if run >= target:
                out.append(k)
                break
    return out


def median(values: list[int]) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    mid = len(values) // 2
    return float(values[mid]) if len(values) % 2 else (values[mid - 1] + values[mid]) / 2


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check-download")
    p.add_argument("--downloads", required=True)
    p.set_defaults(func=cmd_check_download)
    p = sub.add_parser("build")
    for flag in ("--downloads", "--data-root", "--samples-dir", "--index", "--stats", "--manifest"):
        p.add_argument(flag, required=True)
    p.set_defaults(func=cmd_build)
    parsed = parser.parse_args()
    parsed.func(parsed)
