#!/usr/bin/env python3
"""NOAA USCRN hourly02 in-situ soil temperature (10 cm, 100 cm) -> int16 tenths of degC.

Commands:
  check-zip  validate the downloaded snapshot zip (size, central-directory
             SHA-256, entry layout, CRC32 of every entry, 38-field lines)
  build      emit one int16 sample per (depth, qualifying station-year file)
  verify     independently re-derive every sample from the fixed-width columns
             and check bytes, index, manifest counts, floors and degeneracy

Pure standard library. The zip is read with zipfile; no extraction to disk.
"""
import argparse
import array
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import zipfile
from collections import Counter
from decimal import Decimal

DATASET_ID = "noaa_uscrn_hourly02_soil_temperature_i16"
ZIP_NAME = "CRNH0203202307310650.zip"
ZIP_SIZE = 755726569
ZIP_ENTRIES = 3237
ZIP_UNCOMPRESSED = 6410804516
CD_OFFSET = 755448455
CD_SIZE = 278092
CD_SHA256 = "18a5b3de592232f3c626444bca8358b2c206cdfd74af1f4a068b45b368986f03"
# Optional full-file pin (filled in after the first driver download).
ZIP_SHA256 = "a3f410f359825cf1196e40372a0711eae13cf7dc50e475480405a94af7134c7e"

ENTRY_RE = re.compile(r"^(\d{4})/CRNH0203-(\d{4})-([A-Za-z0-9_.\-]+)\.txt$")
MISSING = "-9999.0"
VALID_FRACTION = 0.90  # of the calendar-year hour count (8760 / 8784)
RANGE_TENTHS = (-600, 700)  # physical plausibility; anything else is fatal
NFIELDS = 38
LINE_LEN = 243

# series id -> (0-based whitespace field index, fixed-width 1-based cols, depth label)
SERIES = {
    "uscrn_soil_temp_10cm_i16": (34, (213, 219), "SOIL_TEMP_10"),
    "uscrn_soil_temp_100cm_i16": (37, (237, 243), "SOIL_TEMP_100"),
}

FLOOR_VALUES = 10_000
FLOOR_BYTES = 100_000
FLOOR_MEDIAN = 1_000


def paths(repo_root, data_dir):
    root = data_dir if os.path.isabs(data_dir) else os.path.join(repo_root, data_dir)
    return {
        "root": root,
        "zip": os.path.join(root, "downloads", DATASET_ID, ZIP_NAME),
        "samples": os.path.join(root, "samples", DATASET_ID),
        "index": os.path.join(root, "index", DATASET_ID),
        "filtered": os.path.join(root, "filtered", DATASET_ID),
    }


def log(msg):
    print(msg, flush=True)


def fail(msg):
    print("ERROR: " + msg, file=sys.stderr, flush=True)
    sys.exit(1)


def year_hours(year):
    return 8784 if (year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)) else 8760


def check_zip_container(zpath, full_crc):
    if not os.path.isfile(zpath):
        fail(f"missing snapshot zip {zpath}")
    size = os.path.getsize(zpath)
    if size != ZIP_SIZE:
        fail(f"zip size {size} != pinned {ZIP_SIZE}")
    with open(zpath, "rb") as fh:
        fh.seek(CD_OFFSET)
        cd = fh.read(CD_SIZE)
        eocd = fh.read(22)
    if hashlib.sha256(cd).hexdigest() != CD_SHA256:
        fail("central directory SHA-256 mismatch (different snapshot bytes)")
    if eocd[:4] != b"PK\x05\x06" or struct.unpack("<H", eocd[10:12])[0] != ZIP_ENTRIES:
        fail("end-of-central-directory record mismatch")
    with zipfile.ZipFile(zpath) as zf:
        infos = zf.infolist()
        if len(infos) != ZIP_ENTRIES:
            fail(f"entry count {len(infos)} != {ZIP_ENTRIES}")
        total = sum(i.file_size for i in infos)
        if total != ZIP_UNCOMPRESSED:
            fail(f"uncompressed total {total} != {ZIP_UNCOMPRESSED}")
        for i in infos:
            m = ENTRY_RE.match(i.filename)
            if not m or m.group(1) != m.group(2):
                fail(f"unexpected entry name {i.filename!r}")
        if full_crc:
            bad = zf.testzip()
            if bad is not None:
                fail(f"CRC failure in entry {bad}")
    return infos


def full_sha256(zpath):
    h = hashlib.sha256()
    with open(zpath, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_check_zip(args):
    p = paths(args.repo_root, args.data_dir)
    check_zip_container(p["zip"], full_crc=True)
    sha = full_sha256(p["zip"])
    if ZIP_SHA256 and sha != ZIP_SHA256:
        fail(f"zip SHA-256 {sha} != pinned {ZIP_SHA256}")
    # Semantic check of the text layout on a deterministic subset of entries.
    with zipfile.ZipFile(p["zip"]) as zf:
        names = sorted(i.filename for i in zf.infolist())
        for name in names[:: max(1, len(names) // 40)]:
            lines = zf.read(name).decode("ascii").split("\n")
            if lines[-1] != "":
                fail(f"{name}: missing trailing newline")
            for ln in lines[:-1]:
                if len(ln) != LINE_LEN or len(ln.split()) != NFIELDS:
                    fail(f"{name}: malformed line {ln[:60]!r}")
    log(f"zip ok: size={ZIP_SIZE} entries={ZIP_ENTRIES} cd_sha256={CD_SHA256} crc=all_ok sha256={sha}")


# --------------------------------------------------------------------------- build

def parse_entry_build(name, text):
    """Whitespace-split parse with Decimal; returns dict of series -> list[int]."""
    m = ENTRY_RE.match(name)
    year = int(m.group(1))
    lo = dt.datetime(year, 1, 1, 1, 0)
    hi = dt.datetime(year + 1, 1, 1, 0, 0)
    lines = text.split("\n")
    if lines[-1] != "":
        fail(f"{name}: missing trailing newline")
    lines = lines[:-1]
    out = {sid: [] for sid in SERIES}
    prev = None
    wban = None
    for ln in lines:
        f = ln.split()
        if len(f) != NFIELDS:
            fail(f"{name}: {len(f)} fields in line {ln[:40]!r}")
        if wban is None:
            wban = f[0]
        elif f[0] != wban:
            fail(f"{name}: mixed WBANNO")
        t = dt.datetime.strptime(f[1] + f[2], "%Y%m%d%H%M")
        if t.minute != 0 or not (lo <= t <= hi) or (prev is not None and t <= prev):
            fail(f"{name}: bad or non-increasing UTC time {f[1]} {f[2]}")
        prev = t
        for sid, (idx, _cols, _lab) in SERIES.items():
            s = f[idx]
            if s == MISSING:
                continue
            d = Decimal(s)
            if d.as_tuple().exponent != -1:
                fail(f"{name}: {SERIES[sid][2]} value {s!r} lacks exactly one decimal")
            v = int(d * 10)
            if not (RANGE_TENTHS[0] <= v <= RANGE_TENTHS[1]):
                fail(f"{name}: {SERIES[sid][2]} value {s!r} outside plausible range")
            out[sid].append(v)
    return year, m.group(3), wban, len(lines), out


def cmd_build(args):
    p = paths(args.repo_root, args.data_dir)
    check_zip_container(p["zip"], full_crc=False)
    for d in (p["samples"], p["index"], p["filtered"]):
        shutil.rmtree(d, ignore_errors=True)
        os.makedirs(d)
    for sid in SERIES:
        os.makedirs(os.path.join(p["samples"], sid))
    rows = []
    stats = []
    with zipfile.ZipFile(p["zip"]) as zf:
        for name in sorted(i.filename for i in zf.infolist()):
            text = zf.read(name).decode("ascii")
            year, station, wban, nlines, out = parse_entry_build(name, text)
            need = VALID_FRACTION * year_hours(year)
            st = {"entry": name, "year": year, "station": station, "wbanno": wban,
                  "lines": nlines, "calendar_hours": year_hours(year)}
            for sid, vals in out.items():
                keep = len(vals) >= need
                st[sid] = {"valid_hours": len(vals), "kept": keep}
                if not keep:
                    continue
                a = array.array("h", vals)
                if sys.byteorder != "little":
                    a.byteswap()
                blob = a.tobytes()
                rel = os.path.join("samples", DATASET_ID, sid, f"{year}_{station}.bin")
                with open(os.path.join(p["root"], rel), "wb") as fh:
                    fh.write(blob)
                rows.append({
                    "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
                    "numeric_kind": "int", "bit_width": 16, "endianness": "little",
                    "element_size_bytes": 2, "sample_size_bytes": len(blob),
                    "value_count": len(vals),
                    "source_entry": name, "source_field": SERIES[sid][2],
                    "station": station, "wbanno": wban, "year": year,
                    "calendar_hours": year_hours(year), "missing_hours_dropped": year_hours(year) - len(vals),
                    "min": min(vals), "max": max(vals),
                    "sha256": hashlib.sha256(blob).hexdigest(),
                })
            stats.append(st)
    with open(os.path.join(p["index"], "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(p["filtered"], "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1)
    for sid in SERIES:
        sr = [r for r in rows if r["series_id"] == sid]
        years = Counter(r["year"] for r in sr)
        log(f"series={sid} samples={len(sr)} values={sum(r['value_count'] for r in sr)} "
            f"bytes={sum(r['sample_size_bytes'] for r in sr)} stations={len({r['wbanno'] for r in sr})} "
            f"years={dict(sorted(years.items()))}")
    log(f"build ok: {len(rows)} samples from {len(stats)} zip entries")


# --------------------------------------------------------------------------- verify

VAL_RE = re.compile(r"^-?\d+\.\d$")


def fixed_tenths(field):
    """Independent integer conversion of a 7-char one-decimal field."""
    s = field.strip()
    if s == MISSING:
        return None
    if not VAL_RE.match(s):
        raise ValueError(f"bad numeric field {field!r}")
    neg = s.startswith("-")
    whole, frac = s.lstrip("-").split(".")
    v = int(whole) * 10 + int(frac)
    return -v if neg else v


def load_manifest_series(recipe_dir):
    try:
        import tomllib
    except ImportError:  # pragma: no cover
        return None
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    return {s["id"]: s for s in man.get("series", [])}


def cmd_verify(args):
    p = paths(args.repo_root, args.data_dir)
    check_zip_container(p["zip"], full_crc=False)
    expected = {}  # rel path -> (bytes, meta)
    with zipfile.ZipFile(p["zip"]) as zf:
        for info in sorted(zf.infolist(), key=lambda i: i.filename):
            name = info.filename
            m = ENTRY_RE.match(name)
            year, station = int(m.group(1)), m.group(3)
            raw = zf.read(name)
            lines = raw.split(b"\n")
            assert lines[-1] == b"", name
            vals = {sid: [] for sid in SERIES}
            last = ""
            for ln in lines[:-1]:
                if len(ln) != LINE_LEN:
                    fail(f"{name}: line length {len(ln)}")
                ln = ln.decode("ascii")
                stamp = ln[6:19]  # 'YYYYMMDD HHmm'
                if stamp <= last or stamp[-2:] != "00":
                    fail(f"{name}: non-increasing time {stamp}")
                last = stamp
                for sid, (_idx, (c0, c1), _lab) in SERIES.items():
                    try:
                        v = fixed_tenths(ln[c0 - 1:c1])
                    except ValueError as exc:
                        fail(f"{name}: {exc}")
                    if v is not None:
                        vals[sid].append(v)
            hours = 8784 if year % 4 == 0 else 8760
            for sid, vs in vals.items():
                if 10 * len(vs) >= 9 * hours:
                    rel = os.path.join("samples", DATASET_ID, sid, f"{year}_{station}.bin")
                    expected[rel] = (struct.pack(f"<{len(vs)}h", *vs), sid, len(vs), min(vs), max(vs))
    # Index vs re-derivation.
    idx_path = os.path.join(p["index"], "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path)]
    if {r["sample_path"] for r in rows} != set(expected) or len(rows) != len(expected):
        fail(f"index paths differ from re-derived selection ({len(rows)} vs {len(expected)})")
    on_disk = set()
    for sid in SERIES:
        d = os.path.join(p["samples"], sid)
        on_disk |= {os.path.join("samples", DATASET_ID, sid, f) for f in os.listdir(d)}
    if on_disk != set(expected):
        fail("sample directory contains files outside the re-derived selection")
    hashes = Counter()
    per = {sid: {"n": 0, "values": 0, "bytes": 0, "sizes": []} for sid in SERIES}
    dominated = 0
    for r in rows:
        blob, sid, n, lo, hi = expected[r["sample_path"]]
        with open(os.path.join(p["root"], r["sample_path"]), "rb") as fh:
            got = fh.read()
        if got != blob:
            fail(f"bytes differ for {r['sample_path']}")
        checks = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "int", "bit_width": 16,
                  "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": 2 * n,
                  "value_count": n, "sha256": hashlib.sha256(blob).hexdigest()}
        a = array.array("h")
        a.frombytes(got)
        if sys.byteorder != "little":
            a.byteswap()
        checks["min"], checks["max"] = min(a), max(a)
        if (checks["min"], checks["max"]) != (lo, hi):
            fail(f"stored min/max mismatch {r['sample_path']}")
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"index field {k} mismatch for {r['sample_path']}: {r.get(k)!r} != {v!r}")
        if lo == hi:
            fail(f"constant sample {r['sample_path']}")
        top = Counter(a).most_common(1)[0][1]
        if top > 0.5 * n:
            dominated += 1
        hashes[checks["sha256"]] += 1
        s = per[sid]
        s["n"] += 1
        s["values"] += n
        s["bytes"] += 2 * n
        s["sizes"].append(n)
    if any(c > 1 for c in hashes.values()):
        fail("duplicate sample payloads")
    man = load_manifest_series(args.recipe_dir)
    total_values = total_bytes = 0
    all_sizes = []
    for sid, s in per.items():
        if s["n"] == 0:
            fail(f"series {sid} is empty")
        s["sizes"].sort()
        log(f"series={sid} samples={s['n']} values={s['values']} bytes={s['bytes']} "
            f"median_values={s['sizes'][len(s['sizes']) // 2]}")
        if man is not None:
            ms = man.get(sid)
            if ms is None:
                fail(f"series {sid} missing from manifest")
            if ms.get("sample_count") != s["n"] or ms.get("total_size_bytes") != s["bytes"]:
                fail(f"manifest counts for {sid} ({ms.get('sample_count')}, {ms.get('total_size_bytes')}) "
                     f"!= realized ({s['n']}, {s['bytes']})")
        total_values += s["values"]
        total_bytes += s["bytes"]
        all_sizes += s["sizes"]
    all_sizes.sort()
    median = all_sizes[len(all_sizes) // 2]
    if not ((total_values >= FLOOR_VALUES or total_bytes >= FLOOR_BYTES) and median >= FLOOR_MEDIAN):
        fail("acceptance floor not met")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    log(f"samples dominated (>50%) by one value: {dominated}")
    log(f"verify ok: samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["check-zip", "build", "verify"])
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--recipe-dir", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    args = ap.parse_args()
    {"check-zip": cmd_check_zip, "build": cmd_build, "verify": cmd_verify}[args.command](args)


if __name__ == "__main__":
    main()
