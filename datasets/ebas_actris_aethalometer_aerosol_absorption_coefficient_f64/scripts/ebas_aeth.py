#!/usr/bin/env python3
"""EBAS DOI aethalometer (AE31) OPeNDAP helpers: download validation and sample build.

Subcommands:
  plan        <files.tsv>                 print one line per DAP request
  check-meta  <dds> <das> <row-json>      validate DDS/DAS of one pinned file
  check-wl    <dods> <row-json>           validate the wavelength coordinate (exact 880.0 at k880)
  check-row   <dods> <row-json>           validate the 880 nm amean row response
  check-file  <dir> <row-json>            probe-slice SHA-256 of the downloaded row
  build       --recipe-dir --data-root

Pure standard library. A DAP2 binary (.dods) response for the projection
`V.V[k:1:k][0:1:T-1]` of a Grid is a DDS text header declaring
`Structure { Float64 V[<wl_dim> = 1][time = T]; } V;` followed by the literal
"\\nData:\\n", two equal big-endian uint32 XDR length words (T), and T
big-endian IEEE-754 float64 values. Nothing follows the last value.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from array import array
from pathlib import Path

DATASET_ID = "ebas_actris_aethalometer_aerosol_absorption_coefficient_f64"
SERIES_ID = "ebas_ae31_absorption_coefficient_880nm_f64"
VAR = "v_aerosol_absorption_coefficient_amean"
SEPARATOR = b"\nData:\n"
MAX_ROW_VALUES = 1_048_576  # one DAP request per file; every pinned T is far below this
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
WAVELENGTH_NM = 880.0
LATTICE_DECIMALS = 6
MIN_LATTICE_SHARE = 0.8  # share of non-zero finite values with exactly 6 decimals (full row)
MIN_FINITE = 1000
MIN_DISTINCT = 100
ABS_LIMIT = 2000.0  # 1/Mm; finite |value| beyond this is a scale/structural error
COLUMNS = ["doi", "url_path", "station", "time_coverage_start", "time_coverage_end", "model",
           "wl_dim", "n_wavelength", "k880", "n_time", "matrix", "instrument_name", "revision_date",
           "probe_time_stride", "probe_finite", "probe_sha256_be"]
INT_COLUMNS = ("n_wavelength", "k880", "n_time", "probe_time_stride", "probe_finite")


def read_files_tsv(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != len(COLUMNS):
            raise SystemExit(f"bad files.tsv row: {line!r}")
        row = dict(zip(COLUMNS, parts))
        for k in INT_COLUMNS:
            row[k] = int(row[k])
        d = row["doi"]
        if row["url_path"] != f"ebas_doi/{d[0:2]}/{d[2:4]}/{d[5:7]}/{d}.nc":
            raise SystemExit(f"url_path does not match DOI layout: {line!r}")
        if row["model"] != "AE31" or not re.fullmatch(r"d_Wavelength\w*", row["wl_dim"]):
            raise SystemExit(f"unexpected model/wavelength dimension: {line!r}")
        if not 0 <= row["k880"] < row["n_wavelength"] or not 0 < row["n_time"] <= MAX_ROW_VALUES:
            raise SystemExit(f"bad k880/n_time: {line!r}")
        rows.append(row)
    return rows


def split_dods(payload: bytes, url_path: str) -> tuple[str, int]:
    cut = payload.find(SEPARATOR)
    if cut < 0:
        head = payload[:300].decode("latin-1", "replace")
        raise ValueError(f"no DAP2 Data separator (error response?): {head!r}")
    dds = payload[:cut].decode("ascii", "strict")
    if not dds.lstrip().startswith("Dataset {"):
        raise ValueError("DDS header does not start with 'Dataset {'")
    if not dds.rstrip().endswith(f"}} {url_path};"):
        raise ValueError("DDS dataset name does not match the requested url path")
    return dds, cut + len(SEPARATOR)


def decode_row(payload: bytes, row: dict) -> bytes:
    """Validate the 880 nm amean row response; return its raw big-endian value bytes."""
    T = row["n_time"]
    dds, start = split_dods(payload, row["url_path"])
    decl = re.findall(r"\b(\w+) (\w+)\[(\w+) = (\d+)\]\[time = (\d+)\];", dds)
    if decl != [("Float64", VAR, row["wl_dim"], "1", str(T))]:
        raise ValueError(f"unexpected DDS declarations: {decl}")
    if not re.search(r"\}\s*" + VAR + r";", dds):
        raise ValueError("DDS lacks the structure terminator")
    if len(payload) < start + 8:
        raise ValueError("truncated before XDR length words")
    n1, n2 = struct.unpack_from(">II", payload, start)
    if n1 != n2 or n1 != T:
        raise ValueError(f"XDR length words {n1},{n2} != expected {T}")
    body = start + 8
    if len(payload) != body + 8 * n1:
        raise ValueError(f"payload length {len(payload)} != {body + 8 * n1}")
    return payload[body:]


def decode_wavelengths(payload: bytes, row: dict) -> list[float]:
    dds, start = split_dods(payload, row["url_path"])
    W, dim = row["n_wavelength"], row["wl_dim"]
    if not re.search(rf"Float64 {dim}\[{dim} = {W}\];", dds):
        raise ValueError(f"{dim} is not Float64[{W}]")
    n1, n2 = struct.unpack_from(">II", payload, start)
    if n1 != n2 or n1 != W or len(payload) != start + 8 + 8 * W:
        raise ValueError("wavelength length words / payload length mismatch")
    wl = list(struct.unpack_from(f">{W}d", payload, start + 8))
    if wl[row["k880"]] != WAVELENGTH_NM:
        raise ValueError(f"{dim}[{row['k880']}] = {wl[row['k880']]}, expected exactly {WAVELENGTH_NM}")
    if any(b <= a for a, b in zip(wl, wl[1:])) or not all(300.0 <= v <= 1000.0 for v in wl):
        raise ValueError(f"implausible wavelength grid {wl}")
    return wl


def das_block(das: str, name: str) -> str:
    m = re.search(r"\n    " + re.escape(name) + r" \{(.*?)\n    \}", das, re.S)
    if not m:
        raise ValueError(f"DAS lacks attribute block {name}")
    return m.group(1)


def attr(block: str, key: str) -> str | None:
    m = re.search(r'\b' + re.escape(key) + r' "([^"]*)";', block)
    return m.group(1) if m else None


def check_meta(dds_path: Path, das_path: Path, row: dict) -> None:
    dds = dds_path.read_text(encoding="ascii")
    das = das_path.read_text(encoding="utf-8", errors="replace")
    W, T, dim = row["n_wavelength"], row["n_time"], row["wl_dim"]
    if not re.search(rf"Float64 time\[time = {T}\];", dds):
        raise ValueError(f"time length changed (expected {T})")
    if not re.search(rf"Float64 {VAR}\[{dim} = {W}\]\[time = {T}\];", dds):
        raise ValueError(f"{VAR} is not Float64[{dim}={W}][time={T}]")
    g = das_block(das, "NC_GLOBAL")
    v = das_block(das, VAR)
    checks = {
        ("global", "license"): (attr(g, "license"), LICENSE),
        ("var", "ebas_data_license"): (attr(v, "ebas_data_license"), LICENSE),
        ("var", "ebas_instrument_type"): (attr(v, "ebas_instrument_type"), "filter_absorption_photometer"),
        ("var", "ebas_instrument_manufacturer"): (attr(v, "ebas_instrument_manufacturer"), "Magee"),
        ("var", "ebas_instrument_model"): (attr(v, "ebas_instrument_model"), row["model"]),
        ("var", "ebas_component"): (attr(v, "ebas_component"), "aerosol_absorption_coefficient"),
        ("var", "ebas_statistics"): (attr(v, "ebas_statistics"), "arithmetic mean"),
        ("var", "ebas_data_level"): (attr(v, "ebas_data_level"), "2"),
        ("var", "units"): (attr(v, "units"), "1/Mm"),
        ("var", "ebas_station_code"): (attr(v, "ebas_station_code"), row["station"]),
        ("var", "ebas_matrix"): (attr(v, "ebas_matrix"), row["matrix"]),
        ("var", "ebas_instrument_name"): (attr(v, "ebas_instrument_name"), row["instrument_name"]),
        ("global", "ebas_resolution_code"): (attr(g, "ebas_resolution_code"), "1h"),
        ("global", "time_coverage_start"): (attr(g, "time_coverage_start"), row["time_coverage_start"]),
        ("global", "time_coverage_end"): (attr(g, "time_coverage_end"), row["time_coverage_end"]),
        ("global", "ebas_file_name"): (attr(g, "ebas_file_name"), row["doi"] + ".nc"),
    }
    for (where, key), (got, want) in checks.items():
        if got != want:
            raise ValueError(f"{where} attribute {key} = {got!r}, expected {want!r}")
    fill = re.search(r"Float64 _FillValue (\S+);", v)
    if not fill or fill.group(1) != "NaN":
        raise ValueError("amean _FillValue is not NaN")
    print(f"meta_ok {row['doi']} station={row['station']} model={row['model']} T={T} license=CC-BY-4.0")


def row_path(directory: Path, row: dict) -> Path:
    return directory / f"{row['doi']}.amean880.dods"


def probe_sha(raw_be: bytes, row: dict) -> str:
    T, s = row["n_time"], row["probe_time_stride"]
    h = hashlib.sha256()
    for t in range(0, T, s):
        h.update(raw_be[t * 8:t * 8 + 8])
    return h.hexdigest()


def check_file(directory: Path, row: dict) -> None:
    raw = decode_row(row_path(directory, row).read_bytes(), row)
    got = probe_sha(raw, row)
    if got != row["probe_sha256_be"]:
        raise ValueError(f"probe-slice SHA-256 drift: {got} != pinned {row['probe_sha256_be']}")
    print(f"file_ok {row['doi']} values={len(raw) // 8} probe_sha256=match")


def decimals(v: float) -> int:
    r = repr(v)
    if "e" in r or "E" in r:
        mant, exp = r.lower().split("e")
        frac = len(mant.split(".")[1]) if "." in mant else 0
        return max(0, frac - int(exp))
    if r.endswith(".0"):
        return 0
    return len(r.split(".")[1]) if "." in r else 0


def finite_and_stats(values) -> tuple[list[float], dict]:
    """NaN policy: drop NaN (counted). Infinite values are fatal."""
    nan = 0
    finite = []
    for v in values:
        if v != v:
            nan += 1
        elif math.isinf(v):
            raise ValueError("infinite value")
        else:
            finite.append(v)
    nonzero = [v for v in finite if v != 0.0]
    dec_hist: dict[int, int] = {}
    for v in nonzero:
        k = decimals(v)
        dec_hist[k] = dec_hist.get(k, 0) + 1
    st = {
        "nan_dropped": nan,
        "finite_count": len(finite),
        "zero_count": len(finite) - len(nonzero),
        "negative_count": sum(1 for v in finite if v < 0),
        "min": min(finite) if finite else None,
        "max": max(finite) if finite else None,
        "distinct_finite": len(set(finite)),
        "max_decimals": max(dec_hist) if dec_hist else None,
        "lattice_share": (dec_hist.get(LATTICE_DECIMALS, 0) / len(nonzero)) if nonzero else 0.0,
        "decimal_histogram": {str(k): dec_hist[k] for k in sorted(dec_hist)},
    }
    return finite, st


def policy_errors(st: dict) -> list[str]:
    errs = []
    if st["finite_count"] < MIN_FINITE:
        errs.append(f"only {st['finite_count']} finite values")
    if st["distinct_finite"] < MIN_DISTINCT:
        errs.append(f"only {st['distinct_finite']} distinct finite values")
    if st["max_decimals"] != LATTICE_DECIMALS:
        errs.append(f"max decimals {st['max_decimals']} != {LATTICE_DECIMALS}")
    if st["lattice_share"] < MIN_LATTICE_SHARE:
        errs.append(f"6-decimal share {st['lattice_share']:.3f} < {MIN_LATTICE_SHARE}")
    if st["min"] is not None and max(abs(st["min"]), abs(st["max"])) > ABS_LIMIT:
        errs.append(f"finite |value| beyond {ABS_LIMIT:g} 1/Mm")
    return errs


def build(recipe_dir: Path, data_root: Path) -> None:
    rows = read_files_tsv(recipe_dir / "files.tsv")
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    filtered = data_root / "filtered" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    for d in (out_dir, filtered, index_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f64"):
        old.unlink()
    index_rows, failures = [], []
    concat = hashlib.sha256()
    totals = {"values": 0, "bytes": 0, "nan": 0, "hours": 0}
    for row in rows:
        fdir = downloads / row["doi"]
        raw_be = decode_row(row_path(fdir, row).read_bytes(), row)
        if probe_sha(raw_be, row) != row["probe_sha256_be"]:
            raise SystemExit(f"FATAL: {row['doi']}: probe-slice SHA-256 drift")
        wl = decode_wavelengths((fdir / f"{row['doi']}.wavelength.dods").read_bytes(), row)
        arr = array("d")
        arr.frombytes(raw_be)
        if sys.byteorder == "little":
            arr.byteswap()  # XDR big-endian -> native little-endian, bit-exact
        finite, st = finite_and_stats(arr)
        errs = policy_errors(st)
        if errs:
            failures.append(f"{row['doi']} ({row['station']}): " + "; ".join(errs))
            continue
        out_arr = array("d", finite)  # time order kept, NaN hours dropped
        if sys.byteorder != "little":
            out_arr.byteswap()
        raw_le = out_arr.tobytes()
        stored = struct.unpack(f"<{len(finite)}d", raw_le)
        out = out_dir / f"{row['station']}_{row['doi']}.f64"
        out.write_bytes(raw_le)
        concat.update(raw_le)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(raw_le), "value_count": len(finite),
            "doi": f"10.48597/{row['doi']}", "source_url_path": row["url_path"],
            "station": row["station"], "matrix": row["matrix"], "instrument_model": row["model"],
            "instrument_name": row["instrument_name"], "wavelength_nm": wl[row["k880"]],
            "wavelength_index": row["k880"], "wavelength_grid_nm": wl,
            "time_coverage_start": row["time_coverage_start"], "time_coverage_end": row["time_coverage_end"],
            "source_hours": row["n_time"], "nan_dropped": st["nan_dropped"],
            "zero_count": st["zero_count"], "negative_count": st["negative_count"],
            "distinct_count": st["distinct_finite"],
            "min": min(stored), "max": max(stored),
            "lattice_share": round(st["lattice_share"], 6), "decimal_histogram": st["decimal_histogram"],
            "sha256": hashlib.sha256(raw_le).hexdigest(),
        })
        totals["values"] += len(finite)
        totals["bytes"] += len(raw_le)
        totals["nan"] += st["nan_dropped"]
        totals["hours"] += row["n_time"]
        print(f"sample {row['station']} {row['doi']} T={row['n_time']} finite={len(finite)} "
              f"nan_dropped={st['nan_dropped']} neg={st['negative_count']} share6={st['lattice_share']:.3f} "
              f"min={min(stored)} max={max(stored)}")
    if failures:
        for f in failures:
            print(f"POLICY FAIL {f}", file=sys.stderr)
        raise SystemExit(f"FATAL: {len(failures)} pinned file(s) violate the lattice/finite policy")
    with index_path.open("w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
             "values": totals["values"], "bytes": totals["bytes"], "source_hours": totals["hours"],
             "nan_dropped": totals["nan"], "stations": sorted({r["station"] for r in index_rows}),
             "sha256_concat": concat.hexdigest()}
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"index rows={len(index_rows)} values={totals['values']} bytes={totals['bytes']} "
          f"source_hours={totals['hours']} nan_dropped={totals['nan']}")


def plan(files_tsv: Path) -> None:
    for row in read_files_tsv(files_tsv):
        rj = json.dumps(row, separators=(",", ":"))
        d = row["doi"]
        for kind, name in (("meta", "-"), ("wl", f"{d}.wavelength.dods"), ("row", f"{d}.amean880.dods"),
                           ("ascii", f"{d}.amean880.probe.ascii"), ("file", "-")):
            print("\t".join([kind, d, row["url_path"], name, rj]))


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan"); s.add_argument("files_tsv")
    s = sub.add_parser("check-meta"); s.add_argument("dds"); s.add_argument("das"); s.add_argument("row")
    s = sub.add_parser("check-wl"); s.add_argument("dods"); s.add_argument("row")
    s = sub.add_parser("check-row"); s.add_argument("dods"); s.add_argument("row")
    s = sub.add_parser("check-file"); s.add_argument("dir"); s.add_argument("row")
    s = sub.add_parser("build"); s.add_argument("--recipe-dir", required=True); s.add_argument("--data-root", required=True)
    a = p.parse_args()
    try:
        if a.cmd == "plan":
            plan(Path(a.files_tsv))
        elif a.cmd == "check-meta":
            check_meta(Path(a.dds), Path(a.das), json.loads(a.row))
        elif a.cmd == "check-wl":
            wl = decode_wavelengths(Path(a.dods).read_bytes(), json.loads(a.row))
            print(f"wl_ok {wl}")
        elif a.cmd == "check-row":
            row = json.loads(a.row)
            body = decode_row(Path(a.dods).read_bytes(), row)
            print(f"row_ok {row['doi']} values={len(body) // 8}")
        elif a.cmd == "check-file":
            check_file(Path(a.dir), json.loads(a.row))
        else:
            build(Path(a.recipe_dir), Path(a.data_root))
    except ValueError as exc:
        raise SystemExit(f"FATAL: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
