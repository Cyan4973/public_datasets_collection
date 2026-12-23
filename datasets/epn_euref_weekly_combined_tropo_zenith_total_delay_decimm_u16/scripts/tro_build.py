#!/usr/bin/env python3
"""Build EPN weekly combined troposphere TROTOT samples (uint16 deci-mm).

Subcommands:
  selftest         parse synthetic TRO 2.00 files (good and malformed)
  check-downloads  semantic validation of every pinned downloaded file
  build            emit one little-endian uint16 sample per GPS week + index

Pure standard library. Input: EUR0OPSFIN_<YYYYDDD>0000_07D_01H_TRO.TRO.gz
(SINEX_TRO 2.00, weekly combination of EPN Analysis Centre troposphere
solutions by ASI/CGS). Only the TROTOT column (first TROPO PARAMETER, unit
1.0e+3 = mm) of the +TROP/SOLUTION block is emitted, in native file row
order. The decimal string 'NNNN.N' is converted to the integer NNNNN
(deci-millimetres) without passing through float.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
from array import array

DATASET_ID = "epn_euref_weekly_combined_tropo_zenith_total_delay_decimm_u16"
SERIES_ID = "trotot_zenith_total_delay_decimm_u16"
VMIN, VMAX = 10000, 30000

NAME_RE = re.compile(r"^EUR0OPSFIN_(\d{4})(\d{3})0000_07D_01H_TRO\.TRO\.gz$")
STATION_RE = re.compile(r"^[A-Z0-9]{4}[0-9]{2}[A-Z]{3}$")
EPOCH_RE = re.compile(r"^(\d{4}):(\d{3}):(\d{5})$")
TROTOT_RE = re.compile(r"^(\d{3,5})\.(\d)$")
GPS0 = dt.date(1980, 1, 6)


class TroError(Exception):
    pass


def week_start(week):
    return GPS0 + dt.timedelta(days=7 * week)


def yd_to_date(y, d):
    return dt.date(y, 1, 1) + dt.timedelta(days=d - 1)


def parse_tro(text, gps_week, label="<tro>"):
    """Return (values list[int], segments list[(station, offset, count, first, last)])."""
    lines = text.split("\n")
    if not lines or not lines[0].lstrip().startswith("%=TRO 2.00 "):
        raise TroError(f"{label}: first line is not a SINEX_TRO 2.00 header: {lines[0][:60]!r}")
    hdr = lines[0].split()
    if len(hdr) < 7 or hdr[4] != "EUR":
        raise TroError(f"{label}: header agency/fields unexpected: {lines[0][:80]!r}")
    m = re.match(r"^(\d{4}):(\d{3}):\d+$", hdr[5])
    if not m:
        raise TroError(f"{label}: bad header start epoch {hdr[5]!r}")
    wk0 = week_start(gps_week)
    if yd_to_date(int(m.group(1)), int(m.group(2))) != wk0:
        raise TroError(f"{label}: header start {hdr[5]} is not the Sunday of GPS week {gps_week}")

    # +TROP/DESCRIPTION checks
    names = units = interval = None
    in_desc = False
    n_desc = 0
    for ln in lines:
        s = ln.strip()
        if s.startswith("+TROP/DESCRIPTION"):
            in_desc = True
            n_desc += 1
            continue
        if s.startswith("-TROP/DESCRIPTION"):
            in_desc = False
            continue
        if in_desc and not s.startswith("*"):
            if s.startswith("TROPO PARAMETERS NAMES"):
                names = s[len("TROPO PARAMETERS NAMES"):].split()
            elif s.startswith("TROPO PARAMETERS UNITS"):
                units = s[len("TROPO PARAMETERS UNITS"):].split()
            elif s.startswith("TROPO SAMPLING INTERVAL"):
                interval = s[len("TROPO SAMPLING INTERVAL"):].split()
    if n_desc != 1:
        raise TroError(f"{label}: expected exactly one +TROP/DESCRIPTION block, got {n_desc}")
    if not names or names[0] != "TROTOT":
        raise TroError(f"{label}: TROPO PARAMETERS NAMES does not start with TROTOT: {names}")
    if not units or len(units) != len(names) or units[0] != "1.0e+3":
        raise TroError(f"{label}: TROPO PARAMETERS UNITS for TROTOT is not 1.0e+3: {units}")
    if interval != ["3600"]:
        raise TroError(f"{label}: TROPO SAMPLING INTERVAL is not 3600: {interval}")
    nfields = 2 + len(names)

    starts = [i for i, ln in enumerate(lines) if ln.strip().startswith("+TROP/SOLUTION")]
    ends = [i for i, ln in enumerate(lines) if ln.strip().startswith("-TROP/SOLUTION")]
    if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
        raise TroError(f"{label}: expected one +TROP/SOLUTION..-TROP/SOLUTION block ({starts}, {ends})")

    values = []
    segments = []
    seen_stations = set()
    cur = None
    last_t = None
    for ln in lines[starts[0] + 1:ends[0]]:
        s = ln.strip()
        if not s or s.startswith("*"):
            if not s:
                raise TroError(f"{label}: blank line inside TROP/SOLUTION")
            continue
        f = s.split()
        if len(f) != nfields:
            raise TroError(f"{label}: row has {len(f)} fields, expected {nfields}: {s[:80]!r}")
        sta, ep, tro = f[0], f[1], f[2]
        if not STATION_RE.match(sta):
            raise TroError(f"{label}: bad station id {sta!r}")
        me = EPOCH_RE.match(ep)
        if not me:
            raise TroError(f"{label}: bad epoch {ep!r}")
        y, d, sec = int(me.group(1)), int(me.group(2)), int(me.group(3))
        day = (yd_to_date(y, d) - wk0).days
        if not (0 <= day < 7) or sec >= 86400 or sec % 3600 != 1800:
            raise TroError(f"{label}: epoch {ep} outside week {gps_week} or off the half-hour lattice")
        t = day * 86400 + sec
        mt = TROTOT_RE.match(tro)
        if not mt:
            raise TroError(f"{label}: TROTOT {tro!r} is not an unsigned decimal with exactly one decimal digit")
        v = int(mt.group(1)) * 10 + int(mt.group(2))
        if not (VMIN <= v <= VMAX):
            raise TroError(f"{label}: TROTOT {tro} ({v} deci-mm) outside {VMIN}..{VMAX} at {sta} {ep}")
        if sta != cur:
            if sta in seen_stations:
                raise TroError(f"{label}: station {sta} block is not contiguous (station-major order broken)")
            seen_stations.add(sta)
            segments.append([sta, len(values), 0, ep, ep])
            cur = sta
            last_t = None
        if last_t is not None and t <= last_t:
            raise TroError(f"{label}: epochs not strictly increasing for {sta} at {ep}")
        last_t = t
        values.append(v)
        segments[-1][2] += 1
        segments[-1][4] = ep
    if not values:
        raise TroError(f"{label}: empty TROP/SOLUTION block")
    return values, segments


def read_gz_text(path):
    with gzip.open(path, "rb") as fh:
        raw = fh.read()
    return raw.decode("ascii")


def to_le_u16_bytes(values):
    a = array("H", values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def read_sources(path):
    rows = []
    with open(path, encoding="ascii") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for ln in fh:
            ln = ln.rstrip("\n")
            if not ln:
                continue
            rows.append(dict(zip(header, ln.split("\t"))))
    for r in rows:
        m = NAME_RE.match(r["filename"])
        if not m:
            raise TroError(f"sources.tsv: unexpected filename {r['filename']}")
        w = int(r["gps_week"])
        if yd_to_date(int(m.group(1)), int(m.group(2))) != week_start(w):
            raise TroError(f"sources.tsv: {r['filename']} does not start GPS week {w}")
    return rows


def data_root(args):
    d = args.data_dir
    return d if os.path.isabs(d) else os.path.join(args.repo_root, d)


# --------------------------------------------------------------------------
def synth(week, stations, n_hours=168, names=("TROTOT", "STDDEV", "IWV", "STDDEV", "WMTEMP", "#T", "#D"),
          units=("1.0e+3", "1.0e-1", "1.0e+2", "1.0e-1", "1.0e+2", "1", "1"), indent=" ", bad=None):
    wk0 = week_start(week)
    y0, d0 = wk0.year, wk0.timetuple().tm_yday
    out = [f"{indent}%=TRO 2.00 ASI 2024:087:41099 EUR {y0:04d}:{d0:03d}:01800 {y0:04d}:{d0+6:03d}:84600 P MIX"]
    out += [f"{indent}+FILE/REFERENCE", f"{indent}-FILE/REFERENCE", f"{indent}+TROP/DESCRIPTION",
            "*__KEYWORD__ __VALUE__", f"{indent}TROPO SAMPLING INTERVAL       3600",
            f"{indent}TROPO PARAMETERS NAMES        " + " ".join(names),
            f"{indent}TROPO PARAMETERS UNITS        " + " ".join(units),
            f"{indent}-TROP/DESCRIPTION", f"{indent}+TROP/SOLUTION", "*STATION__ _EPOCH_ TROTOT ..."]
    expect = []
    for si, sta in enumerate(stations):
        for h in range(n_hours):
            day, hh = divmod(h, 24)
            date = wk0 + dt.timedelta(days=day)
            v = 20000 + 37 * si + (h * 7) % 113
            expect.append(v)
            extras = " ".join(["5.0"] * (len(names) - 1))
            out.append(f"{indent}{sta} {date.year:04d}:{date.timetuple().tm_yday:03d}:{hh*3600+1800:05d}  "
                       f"{v//10}.{v%10}  {extras}")
    out += ["*", f"{indent}-TROP/SOLUTION", f"{indent}+CENTERS/INFO_SOLUTION", f"{indent}-CENTERS/INFO_SOLUTION"]
    text = "\n".join(out) + "\n"
    if bad:
        text = bad(text)
    return text, expect


def selftest():
    # good: 2024-era 7-param layout and 2019-era 4-param layout, year boundary week 2034
    for week, names, units, indent in [
        (2300, ("TROTOT", "STDDEV", "IWV", "STDDEV", "WMTEMP", "#T", "#D"),
         ("1.0e+3", "1.0e-1", "1.0e+2", "1.0e-1", "1.0e+2", "1", "1"), " "),
        (2034, ("TROTOT", "STDDEV", "#ACTAK", "#ACDEL"), ("1.0e+3", "1.0e+3", "1", "1"), "  "),
    ]:
        text, expect = synth(week, ["ACOR00ESP", "ZZON00HUN", "BRUX00BEL"], names=names, units=units, indent=indent)
        vals, segs = parse_tro(text, week, "synthetic")
        assert vals == expect, "value mismatch"
        assert [s[0] for s in segs] == ["ACOR00ESP", "ZZON00HUN", "BRUX00BEL"]
        assert all(s[2] == 168 for s in segs)
        b = to_le_u16_bytes(vals)
        assert b[:2] == bytes([expect[0] & 0xFF, expect[0] >> 8])
    # exact decimal conversion of a known token
    assert TROTOT_RE.match("2446.0") and int("2446") * 10 + 0 == 24460
    bads = {
        "two decimals": lambda t: t.replace("2000.0", "2000.00", 1),
        "no decimal": lambda t: t.replace("2000.0", "20000", 1),
        "negative": lambda t: t.replace(" 2000.0", " -2000.0", 1),
        "out of range": lambda t: t.replace("2000.0", "3500.0", 1),
        "unit changed": lambda t: t.replace("NAMES        TROTOT", "NAMES        TROWET", 1),
        "trotot unit": lambda t: t.replace("UNITS        1.0e+3", "UNITS        1.0e+0", 1),
        "off lattice": lambda t: t.replace("ACOR00ESP 2024:035:05400", "ACOR00ESP 2024:035:05401", 1),
        "wrong week": lambda t: t.replace("2024:035:05400", "2024:042:05400", 1),
        "noncontiguous": lambda t: t.replace("ZZON00HUN 2024:041:84600", "ACOR00ESP 2024:041:84600", 1),
        "duplicate epoch": lambda t: t.replace("2024:035:05400", "2024:035:01800", 1),
        "missing block": lambda t: t.replace("-TROP/SOLUTION", "-TROP/SOLUTIOX", 1).replace("-TROP/SOLUTIOX", "", 1),
        "bad station": lambda t: t.replace("BRUX00BEL", "brux00bel"),
        "field count": lambda t: t.replace("  5.0 5.0 5.0 5.0 5.0 5.0\n", "  5.0 5.0\n", 1),
    }
    for what, fn in bads.items():
        text, _ = synth(2300, ["ACOR00ESP", "ZZON00HUN", "BRUX00BEL"], bad=fn)
        assert text != synth(2300, ["ACOR00ESP", "ZZON00HUN", "BRUX00BEL"])[0], f"selftest case is a no-op: {what}"
        try:
            parse_tro(text, 2300, what)
        except TroError:
            continue
        raise AssertionError(f"selftest: malformed case not rejected: {what}")
    print("selftest ok")


# --------------------------------------------------------------------------
def check_downloads(args):
    root = data_root(args)
    rows = read_sources(args.sources)
    dl = os.path.join(root, "downloads", DATASET_ID, "tro")
    n = 0
    for r in rows:
        p = os.path.join(dl, r["filename"])
        vals, segs = parse_tro(read_gz_text(p), int(r["gps_week"]), r["filename"])
        n += 1
    print(f"check-downloads ok files={n}")


def build(args):
    root = data_root(args)
    rows = read_sources(args.sources)
    dl = os.path.join(root, "downloads", DATASET_ID, "tro")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (sdir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    for fn in os.listdir(sdir):
        if fn.endswith(".bin"):
            os.remove(os.path.join(sdir, fn))
    index_rows = []
    seg_lines = ["gps_week\tstation\toffset\tcount\tfirst_epoch\tlast_epoch"]
    total_vals = total_bytes = 0
    for r in sorted(rows, key=lambda r: int(r["gps_week"])):
        w = int(r["gps_week"])
        src = os.path.join(dl, r["filename"])
        if os.path.getsize(src) != int(r["size_bytes"]):
            raise TroError(f"{r['filename']}: size differs from sources.tsv pin")
        vals, segs = parse_tro(read_gz_text(src), w, r["filename"])
        data = to_le_u16_bytes(vals)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/gpsweek_{w:04d}.bin"
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(data)
        for s in segs:
            seg_lines.append(f"{w:04d}\t{s[0]}\t{s[1]}\t{s[2]}\t{s[3]}\t{s[4]}")
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data), "value_count": len(vals),
            "gps_week": w, "source_file": r["filename"], "station_count": len(segs),
            "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(data).hexdigest(),
        })
        total_vals += len(vals)
        total_bytes += len(data)
        print(f"week {w:04d} stations={len(segs)} values={len(vals)} min={min(vals)} max={max(vals)}")
    with open(os.path.join(fdir, "station_segments.tsv"), "w", encoding="ascii") as fh:
        fh.write("\n".join(seg_lines) + "\n")
    tmp = os.path.join(idir, "samples.jsonl.part")
    with open(tmp, "w", encoding="ascii") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=False) + "\n")
    os.replace(tmp, os.path.join(idir, "samples.jsonl"))
    print(f"build ok samples={len(index_rows)} values={total_vals} bytes={total_bytes}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "check-downloads", "build"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources")
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "check-downloads":
            check_downloads(args)
        else:
            build(args)
    except TroError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
