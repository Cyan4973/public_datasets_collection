#!/usr/bin/env python3
"""MAVEN LPW L0b HSBM-HF day files -> raw little-endian int16 E12 ADC codes.

Subcommands
-----------
check-license  PATH            NASA Science Data license page carries the CC0 sentence
check-datacite PATH            DataCite record of the hsbmhf collection: title, PDS id, cc0-1.0
check-label    PATH ROW...     per-file PDS4 label declares the pinned file name, size, MD5, bursts
md5            PATH HEX        file MD5 equals HEX
validate       --file --day --bursts   structural check + day policy (exit 2 = valid file, day dropped)
build          --downloads --recipe-dir --data-root

Decode (build path; verify_samples.py re-derives independently):
CDF v3 (network encoding) -> zVariable 'data' (CDF_FLOAT = IEEE754 MSB single,
dims [4097], record-varying; in-file LABELS = 4096 x 'E12 DN' + 'Orbit mode',
matching LPW SIS Table 19/20) -> all VVR/CVVR records in VXR order ->
per burst: elements 0..4095 are E12 DN samples, element 4096 is the orbit-mode
word (not a sample; stripped, its histogram recorded in the index) -> each
sample must be finite, integral and in [-8192, 8191] (14-bit signed ADC) ->
written exactly as '<h'. Bursts are concatenated in native record order, one
UTC-day file per output sample.

Day policy (identical in verify_samples.py): a day yields no sample if any
E12 value is non-finite, non-integral or outside [-8192, 8191]
('non_integral_or_out_of_range'), if any orbit-mode word is not an integer in
[0, 255] ('bad_orbit_mode'), or if any time_unix is non-finite or outside the
file's UTC day +-300 s ('time_outside_utc_day'). Values are never rounded,
clipped or substituted. Structural deviations (layout, labels, record counts,
product name, L0 source day) are fatal.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import html
import json
import math
import re
import struct
import sys
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import cdf3  # noqa: E402

DATASET_ID = "pds_ppi_maven_lpw_l0b_hsbm_hf_waveform_adc_i16"
SERIES_ID = "hsbm_hf_e12_adc_code_i16"
REC_ELEMS = 4097
N_SAMPLES = 4096
ADC_MIN, ADC_MAX = -8192, 8191
MODE_MAX = 255
DAY_MARGIN_S = 300
PRODUCT_NAME = "MAVEN LPW RAW HSBM L0b hf"
LICENSE_SENTENCE = ("Unless the data file is marked with a restrictive notice or license, data that is "
                    "provided from a NASA-led mission including observations, engineering, calibration, "
                    "and auxiliary data are licensed as Creative Commons Zero")
DATACITE_TITLE = "MAVEN LPW Raw High Frequency High Speed Burst Mode (HSBM) Data Collection"
PDS_COLLECTION = "urn:nasa:pds:maven.lpw.raw:data.hsbmhf"


class DayRejected(Exception):
    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}")
        self.reason = reason


# --------------------------------------------------------------------------
# evidence checks
def check_license(path: str) -> None:
    text = html.unescape(re.sub(r"<[^>]+>", " ", Path(path).read_text(errors="replace")))
    text = re.sub(r"\s+", " ", text)
    if LICENSE_SENTENCE not in text:
        raise SystemExit(f"{path}: NASA CC0 sentence not found")
    print("license page ok: NASA-led mission data are CC0")


def check_datacite(path: str) -> None:
    attrs = json.loads(Path(path).read_text())["data"]["attributes"]
    titles = [t.get("title") for t in attrs.get("titles", [])]
    if DATACITE_TITLE not in titles:
        raise SystemExit(f"{path}: title {titles!r}")
    rights = [r.get("rightsIdentifier", "").lower() for r in attrs.get("rightsList", [])]
    if "cc0-1.0" not in rights:
        raise SystemExit(f"{path}: rightsList {attrs.get('rightsList')!r} lacks cc0-1.0")
    ids = [i.get("alternateIdentifier", "") for i in attrs.get("alternateIdentifiers") or []]
    ids += [i.get("identifier", "") for i in attrs.get("identifiers") or []]
    if not any(i.startswith(PDS_COLLECTION) for i in ids):
        raise SystemExit(f"{path}: no {PDS_COLLECTION} identifier in {ids!r}")
    print(f"datacite ok: {DATACITE_TITLE!r}, cc0-1.0, {PDS_COLLECTION}")


def check_label(path: str, rel_path: str, size: int, md5: str, bursts: int) -> None:
    text = Path(path).read_text(encoding="utf-8")
    name = rel_path.rsplit("/", 1)[-1]
    want = {
        "file_name": f"<file_name>{name}</file_name>" in text,
        "file_size": f'<file_size unit="byte">{size}</file_size>' in text,
        "md5": f"<md5_checksum>{md5}</md5_checksum>" in text,
        "lid": f"<logical_identifier>{PDS_COLLECTION}:" in text,
        "array": re.search(r"<name>HSBM Packet Data \(y\)</name>\s*<local_identifier>data</local_identifier>", text)
        is not None,
        "dtype": "<data_type>IEEE754MSBSingle</data_type>" in text,
        "shape": re.search(rf"<axis_name>time</axis_name>\s*<elements>{bursts}</elements>.*?"
                           r"<axis_name>parameter</axis_name>\s*<elements>4097</elements>", text, re.S)
        is not None,
    }
    bad = [k for k, ok in want.items() if not ok]
    if bad:
        raise SystemExit(f"{path}: label does not declare the pinned {', '.join(bad)}")


def md5_ok(path: str, expected: str) -> bool:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest() == expected


# --------------------------------------------------------------------------
# decode
def utc_day_bounds(day: str) -> tuple[float, float]:
    t0 = calendar.timegm((int(day[:4]), int(day[4:6]), int(day[6:]), 0, 0, 0))
    return t0 - DAY_MARGIN_S, t0 + 86400 + DAY_MARGIN_S


def _layout(cdf: cdf3.CDF, day: str, bursts: int) -> None:
    g = cdf.global_attributes
    if g.get("Product_name") != [PRODUCT_NAME]:
        raise cdf3.CDFError(f"Product_name {g.get('Product_name')!r}")
    v = cdf.variables.get("data")
    if v is None:
        raise cdf3.CDFError("no zVariable 'data'")
    if (v.data_type, v.num_elems, v.dims, v.dim_varys, v.record_varies) != (44, 1, [REC_ELEMS], [-1], True):
        raise cdf3.CDFError(f"'data' layout {(v.data_type, v.num_elems, v.dims, v.dim_varys, v.record_varies)}")
    if v.max_rec + 1 != bursts:
        raise cdf3.CDFError(f"'data' has {v.max_rec + 1} records, label pinned {bursts}")
    labels = str(v.attributes.get("LABELS", "")).split("::")
    if labels != ["E12 DN"] * N_SAMPLES + ["Orbit mode"]:
        raise cdf3.CDFError("'data' LABELS are not 4096 x 'E12 DN' + 'Orbit mode'")
    l0 = str(v.attributes.get("L0_DATAFILE", ""))
    if not l0.startswith(f"mvn_pfp_all_l0_{day}_"):
        raise cdf3.CDFError(f"L0_DATAFILE {l0!r} is not from day {day}")
    t = cdf.variables.get("time_unix")
    if t is None or t.data_type != 45 or t.dims or t.max_rec != v.max_rec:
        raise cdf3.CDFError("time_unix layout")
    if cdf.byte_order != ">":
        raise cdf3.CDFError("expected the network (big-endian) data encoding")


def decode_day(raw: bytes, day: str, bursts: int) -> tuple[bytes, dict]:
    """Return (little-endian int16 payload, stats) or raise DayRejected / CDFError."""
    cdf = cdf3.CDF(raw)
    _layout(cdf, day, bursts)
    lo, hi = utc_day_bounds(day)
    tvals, _ = cdf.read_values("time_unix")
    for t in tvals:
        if not (math.isfinite(t) and lo <= t <= hi):
            raise DayRejected("time_outside_utc_day", repr(t))
    blob, rstats = cdf.read_records("data")
    if len(blob) != bursts * REC_ELEMS * 4:
        raise cdf3.CDFError("'data' byte count mismatch")
    fl = array("f")
    fl.frombytes(blob)
    if sys.byteorder == "little":
        fl.byteswap()
    out = array("h")
    modes: dict[int, int] = {}
    for b in range(bursts):
        base = b * REC_ELEMS
        s = fl[base: base + N_SAMPLES]
        try:
            h = array("h", [int(x) for x in s])
        except (ValueError, OverflowError) as exc:
            raise DayRejected("non_integral_or_out_of_range", f"burst {b}: {exc}") from None
        if array("f", h) != s or min(h) < ADC_MIN or max(h) > ADC_MAX:
            raise DayRejected("non_integral_or_out_of_range", f"burst {b}")
        m = fl[base + N_SAMPLES]
        if not (math.isfinite(m) and m == int(m) and 0 <= m <= MODE_MAX):
            raise DayRejected("bad_orbit_mode", f"burst {b}: {m!r}")
        modes[int(m)] = modes.get(int(m), 0) + 1
        out.extend(h)
    if sys.byteorder != "little":
        out.byteswap()
    lo_v, hi_v = min(out), max(out)
    stats = {
        "n_bursts": bursts,
        "min": lo_v,
        "max": hi_v,
        "n_at_adc_min": out.count(ADC_MIN),
        "n_at_adc_max": out.count(ADC_MAX),
        "orbit_mode_counts": {str(k): modes[k] for k in sorted(modes)},
        "vvr_blocks": rstats["vvr_blocks"],
        "cvvr_blocks": rstats["cvvr_blocks"],
    }
    return out.tobytes(), stats


# --------------------------------------------------------------------------
def read_sources(recipe_dir: Path) -> list[dict]:
    lines = (recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    if head != ["day", "revision", "rel_path", "cdf_size_bytes", "cdf_md5", "n_bursts"]:
        raise SystemExit(f"sources.tsv header {head!r}")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln]
    for r in rows:
        r["cdf_size_bytes"] = int(r["cdf_size_bytes"])
        r["n_bursts"] = int(r["n_bursts"])
    return rows


def build(downloads: Path, recipe_dir: Path, data_root: Path) -> None:
    rows = read_sources(recipe_dir)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    filt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.i16"):
        old.unlink()
    index, dropped = [], []
    total = 0
    for n, r in enumerate(rows, 1):
        name = r["rel_path"].rsplit("/", 1)[-1]
        path = downloads / "cdf" / name
        raw = path.read_bytes()
        if len(raw) != r["cdf_size_bytes"]:
            raise SystemExit(f"{name}: size {len(raw)} != pinned {r['cdf_size_bytes']}")
        try:
            payload, st = decode_day(raw, r["day"], r["n_bursts"])
        except DayRejected as exc:
            dropped.append({"day": r["day"], "reason": exc.reason, "detail": str(exc)})
            print(f"[{n}/{len(rows)}] {r['day']}: dropped ({exc})")
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{r['day']}.i16"
        (data_root / rel).write_bytes(payload)
        total += len(payload)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(payload),
            "value_count": len(payload) // 2,
            "day": r["day"],
            "source_file": name,
            "source_md5": r["cdf_md5"],
            "samples_per_burst": N_SAMPLES,
            **st,
        })
        print(f"[{n}/{len(rows)}] {r['day']}: {st['n_bursts']} bursts, {len(payload) // 2} values, "
              f"range {st['min']}..{st['max']}")
    with open(idx_dir / "samples.jsonl", "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    (filt_dir / "ingest_stats.json").write_text(json.dumps({
        "pinned_days": len(rows), "emitted_days": len(index), "dropped_days": dropped,
        "total_size_bytes": total, "total_values": total // 2,
    }, indent=2) + "\n")
    print(f"build: {len(index)} samples, {total} bytes, {len(dropped)} dropped days")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check-license").add_argument("path")
    sub.add_parser("check-datacite").add_argument("path")
    p = sub.add_parser("check-label")
    p.add_argument("path")
    p.add_argument("rel_path")
    p.add_argument("size", type=int)
    p.add_argument("md5")
    p.add_argument("bursts", type=int)
    p = sub.add_parser("md5")
    p.add_argument("path")
    p.add_argument("hex")
    p = sub.add_parser("validate")
    p.add_argument("--file", required=True)
    p.add_argument("--day", required=True)
    p.add_argument("--bursts", required=True, type=int)
    p = sub.add_parser("build")
    p.add_argument("--downloads", required=True, type=Path)
    p.add_argument("--recipe-dir", required=True, type=Path)
    p.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    if a.cmd == "check-license":
        check_license(a.path)
    elif a.cmd == "check-datacite":
        check_datacite(a.path)
    elif a.cmd == "check-label":
        check_label(a.path, a.rel_path, a.size, a.md5, a.bursts)
    elif a.cmd == "md5":
        sys.exit(0 if md5_ok(a.path, a.hex) else 1)
    elif a.cmd == "validate":
        try:
            _payload, st = decode_day(Path(a.file).read_bytes(), a.day, a.bursts)
        except DayRejected as exc:
            print(f"{a.day}: valid file, day dropped by policy: {exc}")
            sys.exit(2)
        except (cdf3.CDFError, struct.error) as exc:
            print(f"{a.day}: structural check failed: {exc}", file=sys.stderr)
            sys.exit(1)
        print(json.dumps({"day": a.day, **st}))
    else:
        build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    main()
