#!/usr/bin/env python3
"""NOAA AOML CoastWatch / OSU 8-day global dynamic pelagic seascapes (CLASS, int8).

Subcommands:
  select           pick every 36th composite from a local ERDDAP time-axis CSV
  check-axis       confirm a freshly fetched time axis still holds the pinned stamps
  plan             list composites whose netCDF file is missing or invalid
  check-file       validate one downloaded netCDF file (used by download.sh)
  check-downloads  validate every file and record downloads/<id>/sha256.tsv
  build            emit one raw int8 3600x7200 CLASS grid per composite
  verify           independently re-derive and re-check every sample
  selftest         synthetic netCDF-3 parse and rejection tests

Each composite is an ERDDAP griddap netCDF-3 classic response holding only
CLASS[time=1][latitude=3600][longitude=7200] (NC_BYTE) plus the three axis
variables.  The CLASS bytes are copied unchanged (fill 0 kept, latitude
ascending as stored).  Pure standard library.
"""
from __future__ import annotations

import argparse
import calendar
import collections
import hashlib
import json
import os
import struct
import sys
import time
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import nc3  # noqa: E402

DATASET_ID = "noaa_aoml_coastwatch_seascapes_8day_class_i8"
SERIES_ID = "seascape_class_i8"
ERDDAP = "https://cwcgom.aoml.noaa.gov/erddap/griddap/noaa_aoml_seascapes_8day_360"
NT, NY, NX = 1, 3600, 7200
VALUE_COUNT = NY * NX
STRIDE = 36
MIN_AXIS_LEN = 1088
MAX_FILL_FRACTION = 0.80
MAX_SINGLE_VALUE_FRACTION = 0.80
MIN_DISTINCT_CLASSES = 20
FLAG_VALUES = ",".join(str(i) for i in range(1, 34))
TITLE = "8_Day Global Seascapes (Lon:0_360)"
REPROCESSING_INFO = "Reprocessed with MODIS Aqua R2022.0"
REPROCESSING_DATE = "2024-09-29"
LICENSE = (
    "The data may be used and redistributed for free but is not intended\n"
    "for legal use, since it may contain inaccuracies. Neither the data\n"
    "Contributor, ERD, NOAA, nor the United States Government, nor any\n"
    "of their employees or contractors, makes any warranty, express or\n"
    "implied, including warranties of merchantability and fitness for a\n"
    "particular purpose, or assumes any legal liability for the accuracy,\n"
    "completeness, or usefulness, of this information."
)
LIST_HEADER = ["time_index", "time_iso", "epoch_seconds", "expected_payload_sha256"]
ALLOWED = bytes(range(0, 34))


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


class SourceError(Exception):
    pass


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def iso_to_epoch(iso: str) -> int:
    return calendar.timegm(time.strptime(iso, "%Y-%m-%dT%H:%M:%SZ"))


def request_url(iso: str) -> str:
    return (f"{ERDDAP}.nc?CLASS[({iso})][(-89.975):1:(89.975)][(0.025):1:(359.975)]")


def nc_name(row: dict) -> str:
    return f"t{int(row['time_index']):04d}_{row['time_iso'][:10].replace('-', '')}.nc"


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/t{int(row['time_index']):04d}_{row['time_iso'][:10]}.bin"


def read_axis(path: Path) -> list[str]:
    lines = path.read_text().splitlines()
    if len(lines) < 3 or lines[0].strip() != "time" or lines[1].strip() != "UTC":
        raise SourceError(f"{path}: not an ERDDAP time-axis CSV")
    stamps = [ln.strip() for ln in lines[2:] if ln.strip()]
    for s in stamps:
        iso_to_epoch(s)
    if any(b <= a for a, b in zip(map(iso_to_epoch, stamps), map(iso_to_epoch, stamps[1:]))):
        raise SourceError(f"{path}: time axis not strictly increasing")
    return stamps


def load_list(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    if not lines or lines[0].split("\t") != LIST_HEADER:
        fail(f"{path}: bad header")
    rows = []
    for ln in lines[1:]:
        parts = ln.split("\t")
        if len(parts) != len(LIST_HEADER):
            fail(f"{path}: bad row {ln!r}")
        row = dict(zip(LIST_HEADER, parts))
        if row["expected_payload_sha256"] == "-":
            row["expected_payload_sha256"] = ""
        if iso_to_epoch(row["time_iso"]) != int(row["epoch_seconds"]):
            fail(f"{path}: epoch mismatch {ln!r}")
        if int(row["time_index"]) % STRIDE:
            fail(f"{path}: index {row['time_index']} is not a multiple of {STRIDE}")
        rows.append(row)
    if [int(r["time_index"]) for r in rows] != list(range(0, MIN_AXIS_LEN, STRIDE)):
        fail(f"{path}: indices are not 0,{STRIDE},..,<{MIN_AXIS_LEN}")
    return rows


# ---------------------------------------------------------------- validation

def att(atts: dict, name: str, tname: str):
    if name not in atts:
        raise SourceError(f"missing attribute {name}")
    t, v = atts[name]
    if t != tname:
        raise SourceError(f"attribute {name} has type {t}, expected {tname}")
    return v


def check_axis_values(data: bytes, var: dict, n: int, first: float, step: float, name: str) -> None:
    vals = struct.unpack(f">{n}f", data[var["begin"]:var["begin"] + 4 * n])
    for i, v in enumerate(vals):
        if abs(v - (first + step * i)) > 1e-3:
            raise SourceError(f"{name}[{i}] = {v}, expected {first + step * i:.3f}")


def parse_class_file(data: bytes, epoch: int) -> bytes:
    """Header-driven decode: return CLASS bytes after full structural checks."""
    try:
        h = nc3.parse_header(data)
    except nc3.NcError as exc:
        raise SourceError(str(exc)) from exc
    if h["dims"] != [("time", NT), ("latitude", NY), ("longitude", NX)]:
        raise SourceError(f"unexpected dims {h['dims']}")
    if h["numrecs"] != 0:
        raise SourceError(f"unexpected numrecs {h['numrecs']}")
    if h["var_order"] != ["time", "latitude", "longitude", "CLASS"]:
        raise SourceError(f"unexpected variables {h['var_order']}")
    g = h["gatts"]
    if att(g, "title", "char") != TITLE:
        raise SourceError("title mismatch")
    if att(g, "reprocessing_info", "char") != REPROCESSING_INFO:
        raise SourceError("reprocessing_info mismatch")
    if att(g, "reprocessing_date", "char") != REPROCESSING_DATE:
        raise SourceError("reprocessing_date mismatch")
    if att(g, "license", "char") != LICENSE:
        raise SourceError("license attribute mismatch")
    v = h["vars"]
    expect = {"time": ("double", [0], 8), "latitude": ("float", [1], 4 * NY),
              "longitude": ("float", [2], 4 * NX), "CLASS": ("byte", [0, 1, 2], VALUE_COUNT)}
    pos = h["header_end"]
    for name in h["var_order"]:
        tname, dims, vsize = expect[name]
        var = v[name]
        if var["type"] != tname or var["dims"] != dims or var["vsize"] != vsize:
            raise SourceError(f"{name}: type/dims/vsize {var['type']} {var['dims']} {var['vsize']}")
        if var["begin"] != pos:
            raise SourceError(f"{name}: begin {var['begin']} != expected {pos}")
        pos += vsize
    if pos != len(data):
        raise SourceError(f"file size {len(data)} != header-derived end {pos}")
    c = v["CLASS"]["atts"]
    if att(c, "_FillValue", "byte") != [0]:
        raise SourceError("CLASS _FillValue is not byte 0")
    if att(c, "flag_values", "char") != FLAG_VALUES:
        raise SourceError("CLASS flag_values mismatch")
    if len(att(c, "flag_meanings", "char").split()) != 33:
        raise SourceError("CLASS flag_meanings does not hold 33 names")
    t = struct.unpack(">d", data[v["time"]["begin"]:v["time"]["begin"] + 8])[0]
    if t != float(epoch):
        raise SourceError(f"time value {t} != requested {epoch}")
    check_axis_values(data, v["latitude"], NY, -89.975, 0.05, "latitude")
    check_axis_values(data, v["longitude"], NX, 0.025, 0.05, "longitude")
    b = v["CLASS"]["begin"]
    return data[b:b + VALUE_COUNT]


def profile_counter(payload: bytes) -> dict:
    counts = collections.Counter(payload)
    return {k: counts.get(k, 0) for k in range(256)}


def profile_count_method(payload: bytes) -> dict:
    return {k: payload.count(bytes([k])) for k in range(256)}


def check_profile(counts: dict) -> dict:
    total = sum(counts.values())
    if total != VALUE_COUNT:
        raise SourceError(f"value count {total} != {VALUE_COUNT}")
    bad = {k: n for k, n in counts.items() if n and k > 33}
    if bad:
        raise SourceError(f"values outside 0..33: {sorted(bad)[:8]}")
    fill = counts[0] / total
    if fill >= MAX_FILL_FRACTION:
        raise SourceError(f"fill fraction {fill:.4f} >= {MAX_FILL_FRACTION}")
    classes = [k for k in range(1, 34) if counts[k]]
    if len(classes) < MIN_DISTINCT_CLASSES:
        raise SourceError(f"only {len(classes)} distinct seascape classes")
    top = max(counts.values()) / total
    if top >= MAX_SINGLE_VALUE_FRACTION:
        raise SourceError(f"single value covers {top:.4f} of cells")
    if counts[0] == 0:
        raise SourceError("no fill cells (land must be fill)")
    return {"fill_fraction": round(fill, 6), "distinct_classes": len(classes),
            "min": min(classes) if counts[0] == 0 else 0, "max": max(classes),
            "classes_present": classes}


def validate_file(path: Path, row: dict) -> tuple[bytes, dict]:
    data = path.read_bytes()
    payload = parse_class_file(data, int(row["epoch_seconds"]))
    if payload.translate(None, ALLOWED):
        raise SourceError("payload has bytes outside 0..33")
    prof = check_profile(profile_counter(payload))
    exp = row["expected_payload_sha256"]
    if exp and sha256_hex(payload) != exp:
        raise SourceError(f"payload sha256 {sha256_hex(payload)} != pinned {exp}")
    return payload, prof


# ---------------------------------------------------------------- commands

def cmd_select(args) -> None:
    stamps = read_axis(Path(args.axis))
    if len(stamps) < MIN_AXIS_LEN:
        fail(f"axis has {len(stamps)} < {MIN_AXIS_LEN} stamps")
    out = ["\t".join(LIST_HEADER)]
    pinned = dict(p.split("=", 1) for p in (args.pin or []))
    for i in range(0, MIN_AXIS_LEN, STRIDE):
        s = stamps[i]
        out.append("\t".join([str(i), s, str(iso_to_epoch(s)), pinned.get(str(i), "-")]))
    Path(args.out).write_text("\n".join(out) + "\n")
    print(f"selected {len(out) - 1} composites -> {args.out}")


def cmd_check_axis(args) -> None:
    try:
        stamps = read_axis(Path(args.axis))
    except SourceError as exc:
        fail(str(exc))
    rows = load_list(Path(args.list))
    if len(stamps) < MIN_AXIS_LEN:
        fail(f"axis shrank to {len(stamps)} stamps")
    for r in rows:
        if stamps[int(r["time_index"])] != r["time_iso"]:
            fail(f"axis index {r['time_index']} is now {stamps[int(r['time_index'])]}, pinned {r['time_iso']}")
    print(f"time axis ok: {len(stamps)} stamps ({stamps[0]} .. {stamps[-1]}); {len(rows)} pinned stamps present at their indices")


def cmd_plan(args) -> None:
    rows = load_list(Path(args.list))
    ncdir = Path(args.downloads) / "nc"
    lines = []
    for r in rows:
        p = ncdir / nc_name(r)
        ok = False
        if p.exists():
            try:
                validate_file(p, r)
                ok = True
            except SourceError as exc:
                print(f"invalid {p.name}: {exc}; deleting", file=sys.stderr)
                p.unlink()
        if not ok:
            lines.append(f"{nc_name(r)}\t{request_url(r['time_iso'])}")
    Path(args.out).write_text("".join(ln + "\n" for ln in lines))
    print(f"plan: {len(lines)} of {len(rows)} composites to fetch")


def cmd_check_file(args) -> None:
    rows = {nc_name(r): r for r in load_list(Path(args.list))}
    name = args.name
    if name not in rows:
        fail(f"{name} not in list")
    try:
        payload, prof = validate_file(Path(args.path), rows[name])
    except SourceError as exc:
        fail(f"{args.path}: {exc}")
    print(f"ok {name} fill={prof['fill_fraction']:.4f} classes={prof['distinct_classes']} sha256={sha256_hex(payload)}")


def cmd_check_downloads(args) -> None:
    rows = load_list(Path(args.list))
    dl = Path(args.downloads)
    out = ["file\tfile_bytes\tfile_sha256\tpayload_sha256\tfill_fraction"]
    for r in rows:
        p = dl / "nc" / nc_name(r)
        if not p.exists():
            fail(f"missing {p}")
        try:
            payload, prof = validate_file(p, r)
        except SourceError as exc:
            fail(f"{p}: {exc}")
        out.append("\t".join([p.name, str(p.stat().st_size), sha256_hex(p.read_bytes()),
                              sha256_hex(payload), f"{prof['fill_fraction']:.6f}"]))
        print(f"ok {p.name} fill={prof['fill_fraction']:.4f} classes={prof['distinct_classes']}")
    tmp = dl / "sha256.tsv.tmp"
    tmp.write_text("\n".join(out) + "\n")
    os.replace(tmp, dl / "sha256.tsv")
    print(f"recorded {len(rows)} sha256 rows")


def load_sha(dl: Path) -> dict:
    path = dl / "sha256.tsv"
    if not path.exists():
        fail(f"missing {path}; run download.sh")
    lines = path.read_text().splitlines()
    out = {}
    for ln in lines[1:]:
        f, size, fsha, psha, _ = ln.split("\t")
        out[f] = (int(size), fsha, psha)
    return out


def manifest_series(manifest: Path) -> dict:
    m = tomllib.loads(manifest.read_text())
    for s in m["series"]:
        if s["id"] == SERIES_ID:
            return s
    fail(f"series {SERIES_ID} not in manifest")


def cmd_build(args) -> None:
    rows = load_list(Path(args.list))
    dl = Path(args.downloads)
    root = Path(args.data_root)
    shas = load_sha(dl)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    keep = {Path(sample_rel(r)).name for r in rows}
    for stale in out_dir.glob("*.bin"):
        if stale.name not in keep:
            stale.unlink()
    index_rows = []
    for r in rows:
        p = dl / "nc" / nc_name(r)
        raw = p.read_bytes()
        size, fsha, psha = shas[p.name]
        if len(raw) != size or sha256_hex(raw) != fsha:
            fail(f"{p}: changed since download (size/sha256)")
        try:
            payload, prof = validate_file(p, r)
        except SourceError as exc:
            fail(f"{p}: {exc}")
        if sha256_hex(payload) != psha:
            fail(f"{p}: payload sha256 differs from download record")
        rel = sample_rel(r)
        tmp = root / (rel + ".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, root / rel)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(payload), "value_count": len(payload),
            "shape": [NY, NX], "axes": ["latitude_ascending", "longitude_0_360"],
            "time_index": int(r["time_index"]), "time_iso": r["time_iso"],
            "fill_value": 0, "fill_fraction": prof["fill_fraction"],
            "distinct_classes": prof["distinct_classes"], "min": prof["min"], "max": prof["max"],
            "payload_sha256": psha, "source_url": request_url(r["time_iso"]),
        })
        print(f"wrote {rel} fill={prof['fill_fraction']:.4f} classes={prof['distinct_classes']}")
    idx = root / "index" / DATASET_ID
    idx.mkdir(parents=True, exist_ok=True)
    tmp = idx / "samples.jsonl.tmp"
    tmp.write_text("".join(json.dumps(x, sort_keys=True) + "\n" for x in index_rows))
    os.replace(tmp, idx / "samples.jsonl")
    total = sum(x["sample_size_bytes"] for x in index_rows)
    s = manifest_series(Path(args.manifest))
    print(f"built {len(index_rows)} samples, {total} bytes (manifest: {s['sample_count']}, {s['total_size_bytes']})")
    if s["sample_count"] != len(index_rows) or s["total_size_bytes"] != total:
        fail("manifest sample_count/total_size_bytes do not match the build")


def cmd_verify(args) -> None:
    rows = load_list(Path(args.list))
    dl = Path(args.downloads)
    root = Path(args.data_root)
    shas = load_sha(dl)
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(ln) for ln in idx_path.read_text().splitlines() if ln.strip()]
    if len(index) != len(rows):
        fail(f"index has {len(index)} rows, list has {len(rows)}")
    seen = set()
    union = set()
    total = 0
    for r, x in zip(rows, index):
        rel = sample_rel(r)
        if x["sample_path"] != rel or x["dataset_id"] != DATASET_ID or x["series_id"] != SERIES_ID:
            fail(f"index row mismatch for {rel}")
        for k, v in {"numeric_kind": "int", "bit_width": 8, "endianness": "little",
                     "element_size_bytes": 1, "sample_size_bytes": VALUE_COUNT,
                     "value_count": VALUE_COUNT, "time_iso": r["time_iso"]}.items():
            if x.get(k) != v:
                fail(f"{rel}: index {k}={x.get(k)!r}, expected {v!r}")
        sample = (root / rel).read_bytes()
        if len(sample) != VALUE_COUNT:
            fail(f"{rel}: size {len(sample)}")
        # Independent slice: CLASS is the last variable, so its bytes are the
        # file's trailing VALUE_COUNT bytes; must equal the header-derived slice.
        p = dl / "nc" / nc_name(r)
        raw = p.read_bytes()
        size, fsha, psha = shas[p.name]
        if len(raw) != size or sha256_hex(raw) != fsha:
            fail(f"{p}: changed since download")
        tail = raw[-VALUE_COUNT:]
        try:
            head = parse_class_file(raw, int(r["epoch_seconds"]))
        except SourceError as exc:
            fail(f"{p}: {exc}")
        if tail != head or sample != tail:
            fail(f"{rel}: sample differs from source CLASS bytes")
        if sha256_hex(sample) != psha or x["payload_sha256"] != psha:
            fail(f"{rel}: sha256 mismatch")
        if r["expected_payload_sha256"] and psha != r["expected_payload_sha256"]:
            fail(f"{rel}: sha256 differs from pinned value")
        try:
            prof = check_profile(profile_count_method(sample))
        except SourceError as exc:
            fail(f"{rel}: {exc}")
        signed = struct.unpack(f"{VALUE_COUNT}b", sample)
        if min(signed) != 0 or max(signed) != x["max"] or max(signed) > 33:
            fail(f"{rel}: int8 range {min(signed)}..{max(signed)}")
        if abs(prof["fill_fraction"] - x["fill_fraction"]) > 1e-6 or prof["distinct_classes"] != x["distinct_classes"]:
            fail(f"{rel}: profile differs from index")
        if psha in seen:
            fail(f"{rel}: duplicate sample")
        seen.add(psha)
        union.update(prof["classes_present"])
        total += len(sample)
        print(f"ok {rel} fill={prof['fill_fraction']:.4f} classes={prof['distinct_classes']}")
    if len(union) != 33:
        fail(f"series covers only {len(union)} of 33 seascape classes")
    s = manifest_series(Path(args.manifest))
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total:
        fail("manifest totals do not match realized output")
    extra = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*") if p.name not in
                   {Path(sample_rel(r)).name for r in rows})
    if extra:
        fail(f"unexpected files in sample dir: {extra[:5]}")
    print(f"verify ok: {len(index)} samples, {total} bytes, all 33 classes present across the series")


# ---------------------------------------------------------------- selftest

def synthetic(epoch: int, payload: bytes, **over) -> bytes:
    gatts = [("title", 2, over.get("title", TITLE)), ("license", 2, LICENSE),
             ("reprocessing_info", 2, REPROCESSING_INFO), ("reprocessing_date", 2, REPROCESSING_DATE),
             ("history", 2, "synthetic")]
    lat = [-89.975 + 0.05 * i for i in range(NY)]
    if over.get("flip"):
        lat = lat[::-1]
    lon = [0.025 + 0.05 * j for j in range(NX)]
    class_type = over.get("class_type", 1)
    variables = [
        ("time", [0], [("units", 2, "seconds since 1970-01-01T00:00:00Z")], 6, struct.pack(">d", epoch)),
        ("latitude", [1], [], 5, struct.pack(f">{NY}f", *lat)),
        ("longitude", [2], [], 5, struct.pack(f">{NX}f", *lon)),
        ("CLASS", [0, 1, 2], [("_FillValue", 1, [over.get("fill", 0)]), ("flag_values", 2, FLAG_VALUES),
                              ("flag_meanings", 2, " ".join(f"C{i}" for i in range(1, 34)))],
         class_type, payload),
    ]
    return nc3.encode_classic([("time", 1), ("latitude", NY), ("longitude", over.get("nx", NX))], gatts, variables)


def cmd_selftest(_args) -> None:
    epoch = iso_to_epoch("2015-04-07T12:00:00Z")
    # 60 % fill, then classes 1..33 cycling
    n_fill = int(VALUE_COUNT * 0.6)
    body = bytes(1 + (i % 33) for i in range(VALUE_COUNT - n_fill))
    good_payload = bytes(n_fill) + body
    good = synthetic(epoch, good_payload)
    assert parse_class_file(good, epoch) == good_payload
    assert good[-VALUE_COUNT:] == good_payload
    prof = check_profile(profile_counter(good_payload))
    assert prof == check_profile(profile_count_method(good_payload))
    assert prof["distinct_classes"] == 33 and abs(prof["fill_fraction"] - 0.6) < 1e-6

    def rejects(data: bytes, epoch_: int = epoch, payload_check: bool = False) -> bool:
        try:
            p = parse_class_file(data, epoch_)
            if payload_check:
                check_profile(profile_counter(p))
        except SourceError:
            return True
        return False

    assert rejects(good, epoch + 1), "wrong time"
    assert rejects(good[:-1]), "truncated"
    assert rejects(good + b"\0\0\0\0"), "trailing bytes"
    assert rejects(synthetic(epoch, good_payload, title="x")), "title"
    assert rejects(synthetic(epoch, good_payload, flip=True)), "lat flipped"
    assert rejects(synthetic(epoch, good_payload, fill=-1)), "fill value"
    assert rejects(synthetic(epoch, good_payload[:VALUE_COUNT // 2] * 2 + b"", class_type=2)), "char type"
    bad = bytearray(good_payload)
    bad[-1] = 34
    assert rejects(synthetic(epoch, bytes(bad)), payload_check=True), "value 34"
    bad[-1] = 0xFF
    assert rejects(synthetic(epoch, bytes(bad)), payload_check=True), "value -1"
    hi_fill = bytes(int(VALUE_COUNT * 0.81)) + body[: VALUE_COUNT - int(VALUE_COUNT * 0.81)]
    assert rejects(synthetic(epoch, hi_fill), payload_check=True), "fill >= 80%"
    few = bytes(n_fill) + bytes(1 + (i % 5) for i in range(VALUE_COUNT - n_fill))
    assert rejects(synthetic(epoch, few), payload_check=True), "too few classes"
    try:
        nc3.parse_header(b"CDF\x05" + good[4:100])
        raise AssertionError("bad magic accepted")
    except nc3.NcError:
        pass
    print("selftest ok: synthetic netCDF-3 decode and 11 rejection cases")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("select"); p.add_argument("--axis", required=True); p.add_argument("--out", required=True)
    p.add_argument("--pin", action="append", help="time_index=payload_sha256")
    p = sub.add_parser("check-axis"); p.add_argument("--axis", required=True); p.add_argument("--list", required=True)
    p = sub.add_parser("plan"); p.add_argument("--list", required=True); p.add_argument("--downloads", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("check-file"); p.add_argument("--list", required=True); p.add_argument("--name", required=True)
    p.add_argument("--path", required=True)
    p = sub.add_parser("check-downloads"); p.add_argument("--list", required=True); p.add_argument("--downloads", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--list", required=True); p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True); p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    a = ap.parse_args()
    {"select": cmd_select, "check-axis": cmd_check_axis, "plan": cmd_plan, "check-file": cmd_check_file,
     "check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify,
     "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
