#!/usr/bin/env python3
"""JPL GIM IONEX_final (JPLG) daily VTEC maps -> raw little-endian int16 samples.

Pure standard library. Subcommands:

  check-downloads  validate every downloaded JPLG file (gzip, IONEX header,
                   full TEC MAP structure) and write realized checksums
  build            emit one int16 sample per daily file + samples.jsonl
  selftest         run the parser on synthetic IONEX files (valid + invalid)

The fixed-width parser here follows the IONEX 1.0 format description:
header labels live in columns 61-80, each latitude row starts with a
`LAT/LON1/LON2/DLON/H` record (2X,5F6.1) followed by 73 I5 integers wrapped at
16 per line. Only the TEC MAP blocks are decoded; RMS MAP blocks and the DCB
auxiliary section in the header are structurally skipped and never emitted.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import io
import json
import os
import struct
import sys
import tempfile
from pathlib import Path

DATASET_ID = "jpl_gim_ionex_final_vtec_maps_i16"
SERIES_ID = "jpl_gim_vtec_0p1tecu_i16"
N_MAPS = 13
N_LAT = 71
N_LON = 73
VALUES_PER_FILE = N_MAPS * N_LAT * N_LON  # 67,379
NO_VALUE = 9999
LATS = [round(87.5 - 2.5 * i, 1) for i in range(N_LAT)]

# Exact header expectations (columns 1-60, right-stripped) shared by every
# pinned file. One generation process: GIM V3.0, no mapping function.
HEADER_EXACT = {
    "IONEX VERSION / TYPE": "     1.0            IONOSPHERE MAPS     GPS",
    "INTERVAL": "  7200",
    "# OF MAPS IN FILE": "    13",
    "MAPPING FUNCTION": "  NONE",
    "ELEVATION CUTOFF": "    10.0",
    "BASE RADIUS": "  6371.0",
    "MAP DIMENSION": "     2",
    "HGT1 / HGT2 / DHGT": "   450.0 450.0   0.0",
    "LAT1 / LAT2 / DLAT": "    87.5 -87.5  -2.5",
    "LON1 / LON2 / DLON": "  -180.0 180.0   5.0",
    "EXPONENT": "    -1",
}
PGM_PREFIX = "GIM V3.0            JPL - GNISD"


class IonexError(ValueError):
    pass


def label_of(line: str) -> str:
    return line[60:80].strip()


def file_date(name: str) -> dt.date:
    # JPLGddd0.yyI.gz
    if not (len(name) == 15 and name.startswith("JPLG") and name[7] == "0"
            and name[8] == "." and name.endswith("I.gz")):
        raise IonexError(f"unexpected file name {name!r}")
    doy = int(name[4:7])
    yy = int(name[9:11])
    year = 2000 + yy
    d = dt.date(year, 1, 1) + dt.timedelta(days=doy - 1)
    if d.year != year:
        raise IonexError(f"day-of-year out of range in {name!r}")
    return d


def parse_epoch(field: str) -> tuple[int, ...]:
    toks = field.split()
    if len(toks) != 6:
        raise IonexError(f"bad epoch record {field!r}")
    return tuple(int(t) for t in toks)


def parse_ionex(text: str, name: str) -> dict:
    """Strict fixed-width parse. Returns header info and TEC values (map, lat, lon order)."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [ln.rstrip("\r") for ln in lines]
    # ---- header
    header: dict[str, list[str]] = {}
    i = 0
    in_aux = False
    end_header = False
    while i < len(lines):
        ln = lines[i]
        lab = label_of(ln)
        i += 1
        if lab == "START OF AUX DATA":
            if ln[:60].strip() != "DIFFERENTIAL CODE BIASES":
                raise IonexError(f"{name}: unexpected aux data {ln[:60].strip()!r}")
            in_aux = True
            continue
        if lab == "END OF AUX DATA":
            in_aux = False
            continue
        if in_aux:
            continue
        if lab == "END OF HEADER":
            end_header = True
            break
        header.setdefault(lab, []).append(ln[:60].rstrip())
    if not end_header or in_aux:
        raise IonexError(f"{name}: header not terminated")
    for lab, want in HEADER_EXACT.items():
        got = header.get(lab)
        if got != [want]:
            raise IonexError(f"{name}: header {lab!r} = {got!r}, expected {want!r}")
    pgm = header.get("PGM / RUN BY / DATE")
    if not pgm or len(pgm) != 1 or not pgm[0].startswith(PGM_PREFIX):
        raise IonexError(f"{name}: unexpected program line {pgm!r}")
    day = file_date(name)
    nxt = day + dt.timedelta(days=1)
    first = parse_epoch(header.get("EPOCH OF FIRST MAP", [""])[0])
    last = parse_epoch(header.get("EPOCH OF LAST MAP", [""])[0])
    if first != (day.year, day.month, day.day, 0, 0, 0):
        raise IonexError(f"{name}: EPOCH OF FIRST MAP {first} does not match file day {day}")
    if last != (nxt.year, nxt.month, nxt.day, 0, 0, 0):
        raise IonexError(f"{name}: EPOCH OF LAST MAP {last} is not next-day 00:00")
    # ---- body
    values: list[int] = []
    no_value = 0
    tec_maps = 0
    rms_maps = 0
    saw_eof = False
    base = dt.datetime(day.year, day.month, day.day)
    n = len(lines)
    while i < n:
        ln = lines[i]
        lab = label_of(ln)
        i += 1
        if lab == "START OF TEC MAP":
            k = int(ln[:60])
            if k != tec_maps + 1:
                raise IonexError(f"{name}: TEC map number {k} out of order")
            ep = lines[i]
            i += 1
            if label_of(ep) != "EPOCH OF CURRENT MAP":
                raise IonexError(f"{name}: map {k} missing epoch")
            t = base + dt.timedelta(hours=2 * (k - 1))
            if parse_epoch(ep[:60]) != (t.year, t.month, t.day, t.hour, 0, 0):
                raise IonexError(f"{name}: map {k} epoch {ep[:60].strip()!r} != {t}")
            for lat in LATS:
                hdr = lines[i]
                i += 1
                if label_of(hdr) != "LAT/LON1/LON2/DLON/H":
                    raise IonexError(f"{name}: map {k} expected lat record, got {hdr!r}")
                fields = [float(hdr[2 + 6 * j: 8 + 6 * j]) for j in range(5)]
                if fields != [lat, -180.0, 180.0, 5.0, 450.0]:
                    raise IonexError(f"{name}: map {k} bad lat record {fields}")
                remaining = N_LON
                while remaining:
                    m = min(16, remaining)
                    dl = lines[i]
                    i += 1
                    if dl[5 * m:].strip():
                        raise IonexError(f"{name}: map {k} lat {lat} trailing data {dl!r}")
                    for j in range(m):
                        fld = dl[5 * j: 5 * j + 5]
                        if not fld.strip():
                            raise IonexError(f"{name}: map {k} lat {lat} blank I5 field")
                        v = int(fld)
                        if v == NO_VALUE:
                            no_value += 1
                        values.append(v)
                    remaining -= m
            end = lines[i]
            i += 1
            if label_of(end) != "END OF TEC MAP" or int(end[:60]) != k:
                raise IonexError(f"{name}: map {k} not terminated: {end!r}")
            tec_maps = k
        elif lab == "START OF RMS MAP":
            k = int(ln[:60])
            if k != rms_maps + 1:
                raise IonexError(f"{name}: RMS map number {k} out of order")
            while i < n and label_of(lines[i]) != "END OF RMS MAP":
                if label_of(lines[i]).startswith("START OF"):
                    raise IonexError(f"{name}: RMS map {k} not terminated")
                i += 1
            if i >= n or int(lines[i][:60]) != k:
                raise IonexError(f"{name}: RMS map {k} not terminated")
            i += 1
            rms_maps = k
        elif lab == "END OF FILE":
            saw_eof = True
            if any(x.strip() for x in lines[i:]):
                raise IonexError(f"{name}: data after END OF FILE")
            break
        elif ln.strip() == "":
            continue
        else:
            raise IonexError(f"{name}: unexpected body record {ln!r}")
    if not saw_eof:
        raise IonexError(f"{name}: missing END OF FILE")
    if tec_maps != N_MAPS:
        raise IonexError(f"{name}: {tec_maps} TEC maps, expected {N_MAPS}")
    if rms_maps != N_MAPS:
        raise IonexError(f"{name}: {rms_maps} RMS maps, expected {N_MAPS}")
    if len(values) != VALUES_PER_FILE:
        raise IonexError(f"{name}: {len(values)} TEC values, expected {VALUES_PER_FILE}")
    stations = header.get("# OF STATIONS", ["?"])[0].strip()
    return {
        "date": day.isoformat(),
        "year": day.year,
        "doy": day.timetuple().tm_yday,
        "pgm": pgm[0],
        "stations": stations,
        "values": values,
        "no_value_count": no_value,
    }


def read_gz_text(path: Path) -> str:
    raw = path.read_bytes()
    if raw[:2] != b"\x1f\x8b":
        raise IonexError(f"{path.name}: not a gzip file")
    data = gzip.decompress(raw)
    return data.decode("ascii")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_sources(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="ascii") as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(cols, line.rstrip("\n").split("\t"))))
    return rows


def cmd_check_downloads(args) -> int:
    root = Path(args.repo_root) / args.data_dir
    dl = root / "downloads" / DATASET_ID / "ionex"
    rows = read_sources(Path(args.sources))
    out_rows = []
    lo, hi, nov = 10 ** 9, -10 ** 9, 0
    for r in rows:
        p = dl / r["filename"]
        if p.stat().st_size != int(r["size_bytes"]):
            raise IonexError(f"{p.name}: size {p.stat().st_size} != pinned {r['size_bytes']}")
        digest = sha256_file(p)
        if r.get("sha256") and r["sha256"] != digest:
            raise IonexError(f"{p.name}: sha256 {digest} != pinned {r['sha256']}")
        info = parse_ionex(read_gz_text(p), p.name)
        vals = info["values"]
        good = [v for v in vals if v != NO_VALUE]
        if good:
            lo, hi = min(lo, min(good)), max(hi, max(good))
        nov += info["no_value_count"]
        out_rows.append((r["filename"], r["size_bytes"], digest, info["no_value_count"],
                         min(vals), max(vals), info["stations"]))
    tsv = root / "downloads" / DATASET_ID / "realized_checksums.tsv"
    with open(tsv, "w", encoding="ascii") as fh:
        fh.write("filename\tsize_bytes\tsha256\tno_value_count\tmin\tmax\tstations\n")
        for t in out_rows:
            fh.write("\t".join(str(x) for x in t) + "\n")
    print(f"ionex_validation=ok files={len(out_rows)} tec_min={lo} tec_max={hi} "
          f"no_value_entries={nov} files_with_no_value={sum(1 for t in out_rows if t[3])}")
    print(f"realized_checksums={tsv}")
    return 0


def cmd_build(args) -> int:
    root = Path(args.repo_root) / args.data_dir
    dl = root / "downloads" / DATASET_ID / "ionex"
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i16"):
        old.unlink()
    rows = read_sources(Path(args.sources))
    index_rows = []
    excluded = []
    total = 0
    for r in rows:
        p = dl / r["filename"]
        if not p.is_file():
            raise IonexError(f"missing local file {p}")
        if p.stat().st_size != int(r["size_bytes"]):
            raise IonexError(f"{p.name}: size mismatch")
        digest = sha256_file(p)
        if r.get("sha256") and r["sha256"] != digest:
            raise IonexError(f"{p.name}: sha256 mismatch")
        info = parse_ionex(read_gz_text(p), p.name)
        if info["no_value_count"]:
            excluded.append((r["filename"], info["no_value_count"]))
            continue
        vals = info["values"]
        if min(vals) < -32768 or max(vals) > 32767:
            raise IonexError(f"{p.name}: value outside int16")
        payload = struct.pack(f"<{len(vals)}h", *vals)
        # min/max from the stored int16 values (round-trip)
        stored = struct.unpack(f"<{len(vals)}h", payload)
        name = f"jplg_{info['year']}_{info['doy']:03d}.i16"
        dest = out_dir / name
        dest.write_bytes(payload)
        total += len(payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "shape": [N_MAPS, N_LAT, N_LON],
            "axes": ["map_epoch_2h", "latitude_north_to_south", "longitude_west_to_east"],
            "source_file": r["filename"],
            "source_url": r["url"],
            "source_sha256": digest,
            "date": info["date"],
            "year": info["year"],
            "doy": info["doy"],
            "min": min(stored),
            "max": max(stored),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
    with open(idx_dir / "samples.jsonl", "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(filt_dir / "excluded_no_value_files.tsv", "w", encoding="ascii") as fh:
        fh.write("filename\tno_value_count\n")
        for name, c in excluded:
            fh.write(f"{name}\t{c}\n")
    print(f"build=ok samples={len(index_rows)} excluded_no_value={len(excluded)} "
          f"total_bytes={total} values={total // 2}")
    return 0


# ----------------------------------------------------------------- selftest
def synth_ionex(day: dt.date, vals_fn, *, maps=N_MAPS, mapping="NONE",
                pgm=PGM_PREFIX, dlat=-2.5, lon_per_row=N_LON) -> str:
    nxt = day + dt.timedelta(days=1)

    def rec(content: str, label: str) -> str:
        return f"{content:<60}{label:<20}"

    out = [
        rec("     1.0            IONOSPHERE MAPS     GPS", "IONEX VERSION / TYPE"),
        rec(f"{pgm:<40}01-jan-2020 00:00", "PGM / RUN BY / DATE"),
        rec("synthetic", "COMMENT"),
        rec(f"{day.year:6d}{day.month:6d}{day.day:6d}     0     0     0", "EPOCH OF FIRST MAP"),
        rec(f"{nxt.year:6d}{nxt.month:6d}{nxt.day:6d}     0     0     0", "EPOCH OF LAST MAP"),
        rec("  7200", "INTERVAL"),
        rec(f"{maps:6d}", "# OF MAPS IN FILE"),
        rec(f"  {mapping}", "MAPPING FUNCTION"),
        rec("    10.0", "ELEVATION CUTOFF"),
        rec("   120", "# OF STATIONS"),
        rec("  6371.0", "BASE RADIUS"),
        rec("     2", "MAP DIMENSION"),
        rec("   450.0 450.0   0.0", "HGT1 / HGT2 / DHGT"),
        rec(f"    87.5 -87.5{dlat:6.1f}", "LAT1 / LAT2 / DLAT"),
        rec("  -180.0 180.0   5.0", "LON1 / LON2 / DLON"),
        rec("    -1", "EXPONENT"),
        rec("DIFFERENTIAL CODE BIASES", "START OF AUX DATA"),
        rec("    01    -6.987     0.007", "PRN / BIAS / RMS"),
        rec("DIFFERENTIAL CODE BIASES", "END OF AUX DATA"),
        rec("", "END OF HEADER"),
    ]
    base = dt.datetime(day.year, day.month, day.day)
    for kind in ("TEC", "RMS"):
        for k in range(1, maps + 1):
            t = base + dt.timedelta(hours=2 * (k - 1))
            out.append(rec(f"{k:6d}", f"START OF {kind} MAP"))
            out.append(rec(f"{t.year:6d}{t.month:6d}{t.day:6d}{t.hour:6d}     0     0",
                           "EPOCH OF CURRENT MAP"))
            for a, lat in enumerate(LATS):
                out.append(rec(f"  {lat:6.1f}{-180.0:6.1f}{180.0:6.1f}{5.0:6.1f}{450.0:6.1f}",
                               "LAT/LON1/LON2/DLON/H"))
                row = [vals_fn(k, a, b) if kind == "TEC" else 23 for b in range(lon_per_row)]
                for s in range(0, len(row), 16):
                    out.append("".join(f"{v:5d}" for v in row[s:s + 16]))
            out.append(rec(f"{k:6d}", f"END OF {kind} MAP"))
    out.append(rec("", "END OF FILE"))
    return "\n".join(out) + "\n"


def cmd_selftest(args) -> int:
    day = dt.date(2020, 2, 29)
    name = "JPLG0600.20I.gz"
    fn = lambda k, a, b: (k * 37 + a * 11 + b * 3) % 1200 + 1  # noqa: E731
    info = parse_ionex(synth_ionex(day, fn), name)
    want = [fn(k, a, b) for k in range(1, 14) for a in range(N_LAT) for b in range(N_LON)]
    assert info["values"] == want, "value order mismatch"
    assert info["no_value_count"] == 0 and info["doy"] == 60
    # CRLF tolerant
    assert parse_ionex(synth_ionex(day, fn).replace("\n", "\r\n"), name)["values"] == want
    # gzip round trip through the reader
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / name
        p.write_bytes(gzip.compress(synth_ionex(day, fn).encode("ascii")))
        assert parse_ionex(read_gz_text(p), name)["values"] == want
    # 9999 is counted (build excludes such files)
    nv = parse_ionex(synth_ionex(day, lambda k, a, b: 9999 if (k, a, b) == (5, 3, 7) else 50), name)
    assert nv["no_value_count"] == 1
    bad = {
        "12 maps": dict(maps=12),
        "extslab": dict(mapping="EXTSLAB (HT0=100KM, HT1=300KM, HT2=600KM, HT3=2000KM)"),
        "other pgm": dict(pgm="GIM V2.9            JPL - GNISD"),
        "dlat": dict(dlat=-2.0),
        "short row": dict(lon_per_row=72),
    }
    for label, kw in bad.items():
        try:
            parse_ionex(synth_ionex(day, fn, **kw), name)
        except (IonexError, ValueError, IndexError):
            continue
        raise AssertionError(f"selftest: {label} not rejected")
    for wrong in ("JPLG0610.20I.gz", "JPLH0600.20I.gz"):
        try:
            parse_ionex(synth_ionex(day, fn), wrong)
        except IonexError:
            continue
        raise AssertionError(f"selftest: wrong name {wrong} not rejected")
    print("selftest=ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("check-downloads", "build"):
        s = sub.add_parser(c)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--sources", required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    if a.cmd == "check-downloads":
        return cmd_check_downloads(a)
    if a.cmd == "build":
        return cmd_build(a)
    return cmd_selftest(a)


if __name__ == "__main__":
    sys.exit(main())
