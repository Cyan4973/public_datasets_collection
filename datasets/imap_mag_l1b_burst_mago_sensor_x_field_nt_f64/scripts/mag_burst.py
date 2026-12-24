#!/usr/bin/env python3
"""IMAP MAG L1B burst-mago -> per-file float64 sensor-X field samples (nT).

Subcommands (pure standard library):

* ``check-license FILE``   NASA Science Data license page must carry the CC0
  sentence for NASA-led mission data.
* ``check-spase FILE``     SPASE IMAP MAG record must name IMAP and CC0-1.0.
* ``md5 FILE HEX``         exit 0 iff MD5(FILE) == HEX (S3 single-part ETag).
* ``validate --file F --day D --version V``  structural + day-policy check;
  exit 0 = sample will be emitted, 2 = valid file whose day the policy drops,
  1 = invalid file.
* ``build``                decode every pinned day, write samples, the index
  and filtered/<id>/ingest_stats.json.

Decode (see README / manifest): zVariable ``vectors`` (CDF_DOUBLE, [4] per
record = x, y, z in nT and the sensor range code, GZIP CVVRs) and ``epoch``
(CDF_TIME_TT2000, raw VVR). The emitted series is column 0 (sensor X) of every
record, in stored (epoch) order, bit-for-bit as stored, written little-endian.
A file yields a sample only if every record is range 2, every X value is
finite, non-fill and within 1e-6 of an integer multiple of the range-2 scale
0.00471199662 nT, epochs strictly increase at the 64 vectors/s burst cadence,
lie within the file's UTC day +- 1 h, and number at least 90% of 24 h x 64/s.
Whole files are dropped; records are never dropped individually.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import re
import struct
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "imap_mag_l1b_burst_mago_sensor_x_field_nt_f64"
SERIES_ID = "sensor_x_field_nt_f64"
RANGE_CODE = 2.0
SCALE_NT = 0.00471199662        # nT per ADC count, MAGo range 2 (observed lattice step)
LATTICE_TOL = 1e-6              # |x/SCALE - round(x/SCALE)| bound, in counts
FILL_ABS = 1e17                 # vectors FILLVAL is 9.223372036854776e18
CADENCE_NS = 15_625_000         # 1/64 s
STEP_LO_NS, STEP_HI_NS = 15_500_000, 15_750_000
MIN_STEP_SHARE = 0.99           # share of consecutive steps inside [STEP_LO, STEP_HI]
MIN_RECORDS = 4_976_640         # 90% of 86400 s x 64 vectors/s
WINDOW_NS = 3600 * 10**9        # epochs within [midnight - 1 h, midnight + 25 h]
MIN_DISTINCT = 200
CALIBRATION_PARENT = "imap_mag_l1b-calibration_20240229_v001.cdf"
EXPECTED_GLOBALS = {
    "Logical_source": "imap_mag_l1b_burst-mago",
    "Data_type": "L1B_burst-mago>Level 1B MAGo burst rate",
    "Mission_group": "IMAP",
    "Project": "STP>Solar Terrestrial Probes",
    "Descriptor": "MAG>Magnetometer",
    "is_mago": "True",
}
RULES_OF_USE = ("All IMAP data products are publicly released and citable for use in publications. "
                "Please consult the IMAP team publications and personnel for further details on "
                "production, processing, and usage of these data.")
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")
# Unix seconds of 2000-01-01T11:58:55.816 UTC (= TT2000 zero); TAI-UTC = 37 s
# since 2017-01-01 (32 s at J2000), so TT2000 = (unix - J2000_UNIX) + 5 s.
J2000_UNIX_NS = 946727935816000000
LEAP_EXTRA_NS = 5 * 10**9
VPS_RE = re.compile(r"^(-?\d+):(\d+)$")


class DayRejected(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


def tt2000_midnight(day: str) -> int:
    d = dt.date(int(day[:4]), int(day[4:6]), int(day[6:]))
    if d < dt.date(2017, 1, 1):
        raise cdf3.CDFError("leap-second table covers 2017+ only")
    unix_ns = int(dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc).timestamp()) * 10**9
    return unix_ns - J2000_UNIX_NS + LEAP_EXTRA_NS


def structural_check(cdf: cdf3.CDF, day: str, version: str) -> None:
    if cdf.container.get("whole_file_compression"):
        raise cdf3.CDFError("unexpected whole-file compression")
    if cdf.byte_order != "<" or not cdf.row_major:
        raise cdf3.CDFError(f"expected little-endian row-major CDF (encoding {cdf.encoding})")
    g = cdf.global_attributes
    for key, want in EXPECTED_GLOBALS.items():
        if g.get(key) != [want]:
            raise cdf3.CDFError(f"global {key}={g.get(key)!r}, expected {want!r}")
    lfid = f"imap_mag_l1b_burst-mago_{day}_{version}"
    if g.get("Logical_file_id") != [lfid]:
        raise cdf3.CDFError(f"Logical_file_id {g.get('Logical_file_id')!r} != {lfid}")
    if g.get("Start_date") != [day] or g.get("Data_version") != [version[1:]]:
        raise cdf3.CDFError("Start_date / Data_version do not match the pinned file")
    if g.get("Rules_of_use") != [RULES_OF_USE]:
        raise cdf3.CDFError(f"Rules_of_use changed: {g.get('Rules_of_use')!r}")
    if CALIBRATION_PARENT not in (g.get("Parents") or []):
        raise cdf3.CDFError(f"Parents {g.get('Parents')!r} do not include {CALIBRATION_PARENT}")
    vps = g.get("vectors_per_second") or []
    if not vps:
        raise cdf3.CDFError("vectors_per_second missing")
    for entry in vps:
        for part in str(entry).replace(",", " ").split():
            m = VPS_RE.match(part)
            if not m or int(m.group(2)) != 64:
                raise cdf3.CDFError(f"vectors_per_second {vps!r} is not a single 64 vectors/s cadence")
    v = cdf.variables
    for name in ("epoch", "vectors"):
        if name not in v:
            raise cdf3.CDFError(f"variable {name} missing")
    e, x = v["epoch"], v["vectors"]
    if e.data_type != 33 or e.dims:
        raise cdf3.CDFError("epoch is not a scalar CDF_TIME_TT2000")
    if x.data_type != 45 or x.dims != [4] or not x.compressed or not x.record_varies:
        raise cdf3.CDFError(f"vectors layout changed: type {x.data_type} dims {x.dims}")
    if x.attributes.get("DEPEND_0") != "epoch" or x.attributes.get("DEPEND_1") != "direction":
        raise cdf3.CDFError("vectors DEPEND_0/DEPEND_1 changed")
    if e.max_rec != x.max_rec or e.max_rec < 0:
        raise cdf3.CDFError("record counts of epoch/vectors differ")


def _doubles(raw: bytes) -> array:
    a = array("d")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def _int64s(raw: bytes) -> array:
    a = array("q")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def lattice_stats(xs) -> dict:
    """Integrality and representation facts of float64 values on the range-2 lattice."""
    worst = 0.0
    kmin = kmax = None
    f32_exact = 0
    zero = 0
    pack_f = struct.Struct("<f")
    for v in xs:
        q = v / SCALE_NT
        k = round(q)
        dev = abs(q - k)
        if dev > worst:
            worst = dev
        if kmin is None or k < kmin:
            kmin = k
        if kmax is None or k > kmax:
            kmax = k
        if v == 0.0:
            zero += 1
        if pack_f.unpack(pack_f.pack(v))[0] == v:
            f32_exact += 1
    return {"max_lattice_dev_counts": worst, "k_min": kmin, "k_max": kmax,
            "f32_exact_count": f32_exact, "zero_count": zero}


def decode_day(raw: bytes, day: str, version: str) -> tuple[bytes, dict]:
    """Return (little-endian float64 payload, stats) or raise DayRejected / CDFError."""
    cdf = cdf3.CDF(raw)
    structural_check(cdf, day, version)
    ep_raw, _ = cdf.read_records("epoch")
    epochs = _int64s(ep_raw)
    del ep_raw
    nrec = len(epochs)
    mid = tt2000_midnight(day)
    steps_ok = 0
    max_step = 0
    prev = epochs[0]
    for e in epochs[1:] if nrec > 1 else ():
        d = e - prev
        if d <= 0:
            raise DayRejected("nonmonotonic_epoch")
        if STEP_LO_NS <= d <= STEP_HI_NS:
            steps_ok += 1
        if d > max_step:
            max_step = d
        prev = e
    if epochs[0] < mid - WINDOW_NS or epochs[-1] > mid + 86400 * 10**9 + WINDOW_NS:
        raise DayRejected("outside_day_window", f"{(epochs[0]-mid)/1e9:.0f}..{(epochs[-1]-mid)/1e9:.0f} s")
    if nrec < MIN_RECORDS:
        raise DayRejected("partial_day_records", f"{nrec} records")
    if steps_ok < MIN_STEP_SHARE * (nrec - 1):
        raise DayRejected("cadence_not_64", f"{steps_ok} of {nrec - 1} steps at 1/64 s")
    vec_raw, vstats = cdf.read_records("vectors")
    if len(vec_raw) != nrec * 32:
        raise cdf3.CDFError("vectors byte count mismatch")
    vec = _doubles(vec_raw)
    del vec_raw
    rng = vec[3::4]
    n_range2 = rng.count(RANGE_CODE)
    if n_range2 != nrec:
        others = sorted({r for r in rng if r != RANGE_CODE})[:5]
        raise DayRejected("range_switch", f"{nrec - n_range2} records with range codes {others}")
    del rng
    xs = vec[0::4]
    del vec
    for v in xs:
        if not math.isfinite(v) or abs(v) >= FILL_ABS:
            raise DayRejected("fill_values", f"value {v!r}")
    lat = lattice_stats(xs)
    if lat["max_lattice_dev_counts"] > LATTICE_TOL:
        raise DayRejected("non_lattice", f"max deviation {lat['max_lattice_dev_counts']:.3g} counts")
    distinct = len(set(xs))
    if distinct < MIN_DISTINCT:
        raise DayRejected("degenerate", f"{distinct} distinct values")
    g = cdf.global_attributes
    st = {
        "records": nrec,
        "min": min(xs),
        "max": max(xs),
        "distinct": distinct,
        "cvvr_blocks": vstats["cvvr_blocks"],
        "first_epoch_tt2000": epochs[0],
        "last_epoch_tt2000": epochs[-1],
        "first_epoch_offset_s": round((epochs[0] - mid) / 1e9, 3),
        "last_epoch_offset_s": round((epochs[-1] - mid) / 1e9, 3),
        "max_epoch_step_ns": max_step,
        "steps_at_cadence": steps_ok,
        "ground_software_version": (g.get("ground_software_version") or [""])[0],
        "vectors_per_second": g.get("vectors_per_second"),
    }
    st.update(lat)
    payload = xs.tobytes() if sys.byteorder == "little" else _swap(xs)
    return payload, st


def _swap(xs: array) -> bytes:
    c = array("d", xs)
    c.byteswap()
    return c.tobytes()


def md5_ok(path: str, want: str) -> bool:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == want


def read_sources(recipe_dir: Path) -> list[dict]:
    rows = []
    with open(recipe_dir / "sources.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f64"):
        old.unlink()
    index, drops, total_bytes = [], [], 0
    for r in rows:
        day, version, path = r["day"], r["version"], r["file_path"]
        f = downloads / "days" / os.path.basename(path)
        raw = f.read_bytes()
        if len(raw) != int(r["size_bytes"]):
            raise SystemExit(f"{day}: local size {len(raw)} != pinned {r['size_bytes']}")
        try:
            payload, st = decode_day(raw, day, version)
        except DayRejected as exc:
            drops.append({"day": day, "version": version, "reason": exc.reason, "detail": str(exc)})
            print(f"{day}: DROPPED whole file ({exc})")
            continue
        del raw
        sample = out_dir / f"{day}.f64"
        sample.write_bytes(payload)
        rel = sample.relative_to(data_root).as_posix()
        n = len(payload) // 8
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "day": day,
            "source_file": path,
            "source_version": version,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "f32_exact_share": st["f32_exact_count"] / n,
            "k_integer_share": 1.0,
        }
        row.update(st)
        index.append(row)
        total_bytes += len(payload)
        print(f"{day}: {n} values, distinct {st['distinct']}, k {st['k_min']}..{st['k_max']}, "
              f"f32-exact {st['f32_exact_count']} ({st['f32_exact_count'] / n:.5%}), "
              f"max lattice dev {st['max_lattice_dev_counts']:.2e} counts, "
              f"span {st['first_epoch_offset_s']}..{st['last_epoch_offset_s']} s, max step {st['max_epoch_step_ns']} ns")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index)
    stats = {
        "pinned_days": len(rows),
        "samples": len(index),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "f32_exact_values": sum(r["f32_exact_count"] for r in index),
        "f32_exact_share": (sum(r["f32_exact_count"] for r in index) / total_values) if total_values else None,
        "k_integer_share": 1.0 if index else None,
        "dropped_days": drops,
    }
    (flt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "dropped_days"}), f"dropped={len(drops)}")
    if not index:
        raise SystemExit("no samples emitted")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-license"); p.add_argument("file")
    p = sub.add_parser("check-spase"); p.add_argument("file")
    p = sub.add_parser("md5"); p.add_argument("file"); p.add_argument("hex")
    p = sub.add_parser("validate"); p.add_argument("--file", required=True); p.add_argument("--day", required=True)
    p.add_argument("--version", required=True)
    p = sub.add_parser("build"); p.add_argument("--downloads", required=True, type=Path)
    p.add_argument("--recipe-dir", required=True, type=Path); p.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "check-license":
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", Path(a.file).read_text(errors="replace")))
        if LICENSE_SENTENCE not in text:
            raise SystemExit("license page no longer carries the CC0 sentence for NASA-led missions")
        print("license ok: NASA-led mission data are CC0")
    elif a.cmd == "check-spase":
        text = Path(a.file).read_text(errors="replace")
        if "IMAP" not in text or "spdx.org/licenses/CC0-1.0" not in text:
            raise SystemExit("SPASE IMAP record no longer lists CC0-1.0")
        print("spase ok: IMAP record lists CC0-1.0")
    elif a.cmd == "md5":
        sys.exit(0 if md5_ok(a.file, a.hex) else 1)
    elif a.cmd == "validate":
        try:
            _payload, st = decode_day(Path(a.file).read_bytes(), a.day, a.version)
        except DayRejected as exc:
            print(f"{a.day}: day policy drop: {exc}")
            sys.exit(2)
        except (cdf3.CDFError, struct.error, KeyError, ValueError) as exc:
            print(f"{a.day}: INVALID: {exc}", file=sys.stderr)
            sys.exit(1)
        print(f"{a.day}: ok {st['records']} vectors, distinct x {st['distinct']}, "
              f"f32-exact {st['f32_exact_count']}")
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
