#!/usr/bin/env python3
"""Build and verify ncei_igra2_radiosonde_temperature_profile_i16.

build : decode every pinned IGRA2 station zip (stations.tsv order), keep the
        soundings whose header YEAR <= CUTOFF_YEAR, and within each kept
        sounding every level whose TEMP is not -9999 (missing) or -8888
        (removed by IGRA QA), in reported order.  Emit one little-endian int16
        sample per station (tenths of a degree Celsius) plus a uint16
        auxiliary holding the number of kept temperatures per kept sounding.
verify: re-derive every sample with an independent byte-level decoder,
        compare byte-for-byte, check the index, the pins (pins.tsv), the
        manifest totals and non-degeneracy.

Pure standard library.  Run with python3 -I.
"""
import argparse
import array
import hashlib
import io
import json
import os
import re
import sys
import tomllib
import zipfile

DATASET_ID = "ncei_igra2_radiosonde_temperature_profile_i16"
PRIMARY = "igra2_temperature_tenths_degc_i16"
AUX = "igra2_sounding_temperature_count_u16"
CUTOFF_YEAR = 2025
MISSING = (-9999, -8888)
FLAGS = (" ", "A", "B")
# Plausibility envelope (tenths degC).  Values outside it are counted and
# reported; verify fails when their fraction exceeds PLAUSIBLE_MAX_FRACTION.
PLAUSIBLE_LO, PLAUSIBLE_HI = -1000, 650
PLAUSIBLE_MAX_FRACTION = 1e-5
# Degeneracy floors per station.
MIN_VALUES = 100_000
MIN_DISTINCT = 500
MIN_RANGE = 600
MAX_ZERO_DELTA_FRACTION = 0.5

LE = sys.byteorder == "little"


def log(msg):
    print(msg, flush=True)


def read_stations(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def zip_path(data_root, sid):
    return os.path.join(data_root, "downloads", DATASET_ID, f"{sid}-data.txt.zip")


# ---------------------------------------------------------------- build decoder
def decode_station_text(path, sid):
    """Text/str-slice decoder used by build.  Returns (temps, counts, stats)."""
    temps = array.array("h")
    counts = array.array("H")
    st = {
        "soundings_total": 0, "soundings_kept": 0, "soundings_kept_no_temp": 0,
        "soundings_after_cutoff": 0, "levels_kept_soundings": 0,
        "temp_missing_9999": 0, "temp_removed_8888": 0,
        "tflag_blank": 0, "tflag_A": 0, "tflag_B": 0,
        "first_date": None, "last_date": None, "date_order_violations": 0,
        "implausible_values": 0,
    }
    prev_key = None
    with zipfile.ZipFile(path) as zf:
        name = f"{sid}-data.txt"
        if zf.namelist() != [name]:
            raise SystemExit(f"{sid}: unexpected members {zf.namelist()}")
        with zf.open(name) as raw:
            fh = io.TextIOWrapper(raw, encoding="ascii", newline="\n")
            lineno = 0
            while True:
                hdr = fh.readline()
                if not hdr:
                    break
                lineno += 1
                hdr = hdr.rstrip("\n")
                if not hdr.startswith("#") or hdr[1:12] != sid:
                    raise SystemExit(f"{sid}: line {lineno}: expected header, got {hdr[:80]!r}")
                year = int(hdr[13:17])
                month = int(hdr[18:20])
                day = int(hdr[21:23])
                numlev = int(hdr[32:36])
                st["soundings_total"] += 1
                key = (year, month, day)
                if prev_key is not None and key < prev_key:
                    st["date_order_violations"] += 1
                prev_key = key
                keep = year <= CUTOFF_YEAR
                if not keep:
                    st["soundings_after_cutoff"] += 1
                n_kept = 0
                for _ in range(numlev):
                    line = fh.readline()
                    lineno += 1
                    if not line or line.startswith("#"):
                        raise SystemExit(f"{sid}: line {lineno}: truncated sounding (NUMLEV={numlev})")
                    if not keep:
                        continue
                    if len(line.rstrip("\n")) < 51:
                        raise SystemExit(f"{sid}: line {lineno}: short level record {line!r}")
                    t = int(line[22:27])
                    flag = line[27]
                    if flag not in FLAGS:
                        raise SystemExit(f"{sid}: line {lineno}: unknown TFLAG {flag!r}")
                    if t == -9999:
                        st["temp_missing_9999"] += 1
                        continue
                    if t == -8888:
                        st["temp_removed_8888"] += 1
                        continue
                    if not (-32768 <= t <= 32767):
                        raise SystemExit(f"{sid}: line {lineno}: TEMP {t} outside int16")
                    if not (PLAUSIBLE_LO <= t <= PLAUSIBLE_HI):
                        st["implausible_values"] += 1
                    st["tflag_" + ("blank" if flag == " " else flag)] += 1
                    temps.append(t)
                    n_kept += 1
                if keep:
                    st["soundings_kept"] += 1
                    st["levels_kept_soundings"] += numlev
                    date = f"{year:04d}-{month:02d}-{day:02d}"
                    if n_kept:
                        if n_kept > 65535:
                            raise SystemExit(f"{sid}: sounding with {n_kept} levels exceeds uint16")
                        counts.append(n_kept)
                        if st["first_date"] is None:
                            st["first_date"] = date
                        st["last_date"] = date
                    else:
                        st["soundings_kept_no_temp"] += 1
    return temps, counts, st


# --------------------------------------------------------------- verify decoder
def decode_station_bytes(path, sid):
    """Independent byte-level decoder used by verify (chunked bytes, offsets
    from the format document, no TextIOWrapper)."""
    out = bytearray()
    counts = []
    sidb = sid.encode()
    remaining = 0      # level lines still expected in current sounding
    keep = False
    n_kept = 0
    with zipfile.ZipFile(path) as zf, zf.open(f"{sid}-data.txt") as raw:
        tail = b""
        while True:
            chunk = raw.read(1 << 24)
            if not chunk:
                break
            buf = tail + chunk
            lines = buf.split(b"\n")
            tail = lines.pop()
            for ln in lines:
                if remaining == 0:
                    if keep and n_kept:
                        counts.append(n_kept)
                    if ln[:1] != b"#" or ln[1:12] != sidb:
                        raise SystemExit(f"verify {sid}: expected header, got {ln[:60]!r}")
                    keep = int(ln[13:17]) <= CUTOFF_YEAR
                    remaining = int(ln[32:36])
                    n_kept = 0
                    continue
                remaining -= 1
                if not keep:
                    continue
                v = int(ln[22:27])
                if v in MISSING:
                    continue
                out += v.to_bytes(2, "little", signed=True)
                n_kept += 1
        if tail.strip():
            raise SystemExit(f"verify {sid}: trailing partial line {tail[:60]!r}")
    if remaining:
        raise SystemExit(f"verify {sid}: truncated final sounding")
    if keep and n_kept:
        counts.append(n_kept)
    return bytes(out), counts


# ----------------------------------------------------------------------- utils
def to_le_bytes(arr):
    a = array.array(arr.typecode, arr)
    if not LE:
        a.byteswap()
    return a.tobytes()


def from_le_bytes(typecode, data):
    a = array.array(typecode)
    a.frombytes(data)
    if not LE:
        a.byteswap()
    return a


def series_stats(vals):
    n = len(vals)
    distinct = len(set(vals))
    zero_d = sum(1 for i in range(1, n) if vals[i] == vals[i - 1])
    return {
        "min": min(vals), "max": max(vals), "distinct": distinct,
        "zero_delta_fraction": zero_d / max(1, n - 1),
    }


def write_atomic(path, data):
    tmp = path + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


# ----------------------------------------------------------------------- build
def build(args):
    root = args.data_root
    stations = read_stations(args.stations)
    sdir = os.path.join(root, "samples", DATASET_ID)
    pdir = os.path.join(sdir, PRIMARY)
    adir = os.path.join(sdir, AUX)
    idir = os.path.join(root, "index", DATASET_ID)
    fdir = os.path.join(root, "filtered", DATASET_ID)
    for d in (pdir, adir, idir, fdir):
        os.makedirs(d, exist_ok=True)
    # drop stale outputs from earlier station lists
    wanted = {f"{s['station_id']}.bin" for s in stations}
    for d in (pdir, adir):
        for fn in os.listdir(d):
            if fn not in wanted:
                os.remove(os.path.join(d, fn))
    rows, stats_rows, pins = [], [], []
    for s in stations:
        sid = s["station_id"]
        path = zip_path(root, sid)
        if not os.path.isfile(path):
            raise SystemExit(f"missing download {path}; run download.sh")
        temps, counts, st = decode_station_text(path, sid)
        if len(temps) < MIN_VALUES:
            raise SystemExit(f"{sid}: only {len(temps)} temperatures (< {MIN_VALUES})")
        if sum(counts) != len(temps):
            raise SystemExit(f"{sid}: internal count mismatch")
        pbytes = to_le_bytes(temps)
        abytes = to_le_bytes(counts)
        write_atomic(os.path.join(pdir, f"{sid}.bin"), pbytes)
        write_atomic(os.path.join(adir, f"{sid}.bin"), abytes)
        ss = series_stats(temps)
        sha = hashlib.sha256(pbytes).hexdigest()
        common = {
            "dataset_id": DATASET_ID, "endianness": "little", "station_id": sid,
            "station_name": s["name"], "latitude": float(s["latitude"]),
            "longitude": float(s["longitude"]), "climate_zone": s["climate_zone"],
            "cutoff_year": CUTOFF_YEAR, "first_sounding_date": st["first_date"],
            "last_sounding_date": st["last_date"],
            "source_url": f"https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/access/data-por/{sid}-data.txt.zip",
        }
        rows.append({**common, "series_id": PRIMARY,
                     "sample_path": f"samples/{DATASET_ID}/{PRIMARY}/{sid}.bin",
                     "numeric_kind": "int", "bit_width": 16, "element_size_bytes": 2,
                     "sample_size_bytes": len(pbytes), "value_count": len(temps),
                     "min": ss["min"], "max": ss["max"], "distinct_values": ss["distinct"],
                     "sounding_count": len(counts), "sha256": sha, "role": "primary"})
        rows.append({**common, "series_id": AUX,
                     "sample_path": f"samples/{DATASET_ID}/{AUX}/{sid}.bin",
                     "numeric_kind": "uint", "bit_width": 16, "element_size_bytes": 2,
                     "sample_size_bytes": len(abytes), "value_count": len(counts),
                     "min": min(counts), "max": max(counts),
                     "sha256": hashlib.sha256(abytes).hexdigest(), "role": "auxiliary"})
        st.update(station_id=sid, values=len(temps), soundings_with_temp=len(counts), **ss)
        stats_rows.append(st)
        pins.append((sid, len(counts), len(temps), sha))
        log(f"{sid} soundings_kept={st['soundings_kept']} with_temp={len(counts)} "
            f"values={len(temps)} min={ss['min']} max={ss['max']} distinct={ss['distinct']} "
            f"zero_delta={ss['zero_delta_fraction']:.3f} after_cutoff={st['soundings_after_cutoff']} "
            f"missing={st['temp_missing_9999']} removed={st['temp_removed_8888']} "
            f"implausible={st['implausible_values']} order_viol={st['date_order_violations']} "
            f"dates={st['first_date']}..{st['last_date']}")
    with open(os.path.join(idir, "samples.jsonl.tmp"), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idir, "samples.jsonl.tmp"), os.path.join(idir, "samples.jsonl"))
    with open(os.path.join(fdir, "station_stats.jsonl"), "w", encoding="utf-8") as fh:
        for r in stats_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(fdir, "pins.candidate.tsv"), "w", encoding="utf-8") as fh:
        fh.write("station_id\tsoundings_with_temp\tvalue_count\tsha256_i16\n")
        for p in pins:
            fh.write("\t".join(map(str, p)) + "\n")
    prim = [r for r in rows if r["role"] == "primary"]
    aux = [r for r in rows if r["role"] == "auxiliary"]
    log(f"primary samples={len(prim)} values={sum(r['value_count'] for r in prim)} "
        f"bytes={sum(r['sample_size_bytes'] for r in prim)}")
    log(f"auxiliary samples={len(aux)} bytes={sum(r['sample_size_bytes'] for r in aux)}")


# ---------------------------------------------------------------------- verify
def verify(args):
    root = args.data_root
    stations = read_stations(args.stations)
    with open(args.manifest, "rb") as fh:
        manifest = tomllib.load(fh)
    if manifest.get("dataset_id") != DATASET_ID:
        raise SystemExit("manifest dataset_id mismatch")
    if not os.path.isfile(args.pins):
        raise SystemExit(f"pins file {args.pins} missing (copy filtered/{DATASET_ID}/pins.candidate.tsv after review)")
    pins = {r["station_id"]: r for r in read_stations(args.pins)}
    if sorted(pins) != sorted(s["station_id"] for s in stations):
        raise SystemExit("pins.tsv station set differs from stations.tsv")
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path, encoding="utf-8") as fh:
        rows = [json.loads(l) for l in fh if l.strip()]
    by_key = {(r["series_id"], r["station_id"]): r for r in rows}
    if len(by_key) != len(rows) or len(rows) != 2 * len(stations):
        raise SystemExit(f"index has {len(rows)} rows, expected {2 * len(stations)}")
    required = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                "endianness", "element_size_bytes", "sample_size_bytes", "value_count")
    totals = {PRIMARY: [0, 0], AUX: [0, 0]}
    global_min, global_max = 10**9, -10**9
    implausible_total = 0
    for s in stations:
        sid = s["station_id"]
        ref_bytes, ref_counts = decode_station_bytes(zip_path(root, sid), sid)
        for series in (PRIMARY, AUX):
            r = by_key.get((series, sid))
            if r is None:
                raise SystemExit(f"index missing {series}/{sid}")
            for k in required:
                if k not in r:
                    raise SystemExit(f"index row {series}/{sid} lacks {k}")
            if r["dataset_id"] != DATASET_ID or r["endianness"] != "little" or r["bit_width"] != 16 \
                    or r["element_size_bytes"] != 2:
                raise SystemExit(f"index row {series}/{sid} has wrong type fields")
            want_kind = "int" if series == PRIMARY else "uint"
            if r["numeric_kind"] != want_kind:
                raise SystemExit(f"index row {series}/{sid} numeric_kind {r['numeric_kind']}")
            if r["sample_path"] != f"samples/{DATASET_ID}/{series}/{sid}.bin":
                raise SystemExit(f"index row {series}/{sid} sample_path {r['sample_path']}")
            with open(os.path.join(root, r["sample_path"]), "rb") as fh:
                data = fh.read()
            if len(data) != r["sample_size_bytes"] or len(data) != 2 * r["value_count"]:
                raise SystemExit(f"{series}/{sid}: size mismatch")
            if series == PRIMARY:
                if data != ref_bytes:
                    raise SystemExit(f"{sid}: primary sample differs from independent re-derivation")
                vals = from_le_bytes("h", data)
                ss = series_stats(vals)
                if (ss["min"], ss["max"], ss["distinct"]) != (r["min"], r["max"], r["distinct_values"]):
                    raise SystemExit(f"{sid}: index min/max/distinct mismatch")
                if hashlib.sha256(data).hexdigest() != r["sha256"]:
                    raise SystemExit(f"{sid}: index sha256 mismatch")
                p = pins[sid]
                if int(p["value_count"]) != len(vals) or int(p["soundings_with_temp"]) != len(ref_counts) \
                        or p["sha256_i16"] != r["sha256"]:
                    raise SystemExit(
                        f"{sid}: pin mismatch (pinned values={p['value_count']} soundings={p['soundings_with_temp']} "
                        f"sha={p['sha256_i16'][:12]}; got values={len(vals)} soundings={len(ref_counts)} "
                        f"sha={r['sha256'][:12]}). Upstream revised pre-{CUTOFF_YEAR + 1} data or the decode changed.")
                if len(vals) < MIN_VALUES or ss["distinct"] < MIN_DISTINCT \
                        or ss["max"] - ss["min"] < MIN_RANGE \
                        or ss["zero_delta_fraction"] > MAX_ZERO_DELTA_FRACTION:
                    raise SystemExit(f"{sid}: degenerate series {ss} n={len(vals)}")
                imp = sum(1 for v in vals if v < PLAUSIBLE_LO or v > PLAUSIBLE_HI)
                implausible_total += imp
                global_min = min(global_min, ss["min"])
                global_max = max(global_max, ss["max"])
                log(f"ok {sid} values={len(vals)} soundings={len(ref_counts)} "
                    f"range={ss['min']}..{ss['max']} distinct={ss['distinct']} "
                    f"zero_delta={ss['zero_delta_fraction']:.3f} implausible={imp}")
            else:
                counts = from_le_bytes("H", data)
                if list(counts) != ref_counts:
                    raise SystemExit(f"{sid}: auxiliary sounding counts differ from re-derivation")
                if 0 in counts:
                    raise SystemExit(f"{sid}: zero count in auxiliary")
                if sum(counts) != by_key[(PRIMARY, sid)]["value_count"]:
                    raise SystemExit(f"{sid}: auxiliary counts do not sum to primary length")
            totals[series][0] += 1
            totals[series][1] += len(data)
    prim_values = totals[PRIMARY][1] // 2
    if implausible_total > PLAUSIBLE_MAX_FRACTION * prim_values:
        raise SystemExit(f"too many values outside [{PLAUSIBLE_LO},{PLAUSIBLE_HI}]: {implausible_total}")
    # manifest totals
    for ser in manifest.get("series", []):
        if ser["id"] not in totals:
            raise SystemExit(f"manifest series {ser['id']} unknown")
        n, b = totals[ser["id"]]
        if ser.get("sample_count") != n or ser.get("total_size_bytes") != b:
            raise SystemExit(f"manifest {ser['id']}: sample_count/total_size_bytes "
                             f"{ser.get('sample_count')}/{ser.get('total_size_bytes')} != realized {n}/{b}")
    # median floor
    pv = sorted(by_key[(PRIMARY, s['station_id'])]["value_count"] for s in stations)
    median = pv[len(pv) // 2] if len(pv) % 2 else (pv[len(pv) // 2 - 1] + pv[len(pv) // 2]) / 2
    if median < 1000 or prim_values < 10000:
        raise SystemExit("acceptance floor not met")
    # no stray files
    for series in (PRIMARY, AUX):
        d = os.path.join(root, "samples", DATASET_ID, series)
        extra = set(os.listdir(d)) - {f"{s['station_id']}.bin" for s in stations}
        if extra:
            raise SystemExit(f"stray files in {d}: {sorted(extra)[:5]}")
    log(f"verify ok: primary samples={totals[PRIMARY][0]} values={prim_values} bytes={totals[PRIMARY][1]} "
        f"median_values={median} range={global_min}..{global_max} implausible={implausible_total}; "
        f"auxiliary bytes={totals[AUX][1]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=("build", "verify"))
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--stations", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--pins", required=True)
    args = ap.parse_args()
    build(args) if args.mode == "build" else verify(args)


if __name__ == "__main__":
    main()
