#!/usr/bin/env python3
"""EBAS DOI SMPS OPeNDAP helpers: download validation and sample build.

Subcommands:
  plan        <files.tsv>                      print one line per DAP request
  check-meta  <dds> <das> <row-json>           validate DDS/DAS of one pinned file
  check-grid  <dods> <row-json>                validate the d_D coordinate response
  check-chunk <dods> <row-json> <t0> <t1>      validate one amean time-hyperslab response
  check-file  <dir> <row-json>                 probe-slice SHA-256 over all chunks of one file
  build       --recipe-dir --data-root

Pure standard library. A DAP2 binary (.dods) response for the projection
`V.V[0:1:D-1][t0:1:t1]` of a Grid is a DDS text header declaring
`Structure { Float64 V[d_D = D][time = n]; } V;` followed by the literal
"\\nData:\\n", two equal big-endian uint32 XDR length words (D*n), and D*n
big-endian IEEE-754 float64 values in row-major [d_D][time] order. Nothing
follows the last value.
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

DATASET_ID = "ebas_actris_smps_aerosol_number_size_distribution_f64"
SERIES_ID = "ebas_smps_pnsd_amean_f64"
VAR = "v_particle_number_size_distribution_amean"
SEPARATOR = b"\nData:\n"
CHUNK_VALUES = 1_048_576  # max values per DAP hyperslab request (8 MiB)
LICENSE = "https://creativecommons.org/licenses/by/4.0/"
MAX_NAN_SHARE = 0.5
LATTICE_DECIMALS = 3
MIN_LATTICE_SHARE = 0.8  # share of non-zero finite values that use the 3rd decimal
MIN_FINITE = 1000
ABS_LIMIT = 1.0e9  # finite |value| beyond this is structural corruption
COLUMNS = ["doi", "url_path", "station", "time_coverage_start", "time_coverage_end",
           "n_diameter", "n_time", "matrix", "instrument_name", "revision_date",
           "probe_time_stride", "probe_sha256_be"]


def read_files_tsv(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if len(parts) != len(COLUMNS):
            raise SystemExit(f"bad files.tsv row: {line!r}")
        row = dict(zip(COLUMNS, parts))
        for k in ("n_diameter", "n_time", "probe_time_stride"):
            row[k] = int(row[k])
        d = row["doi"]
        if row["url_path"] != f"ebas_doi/{d[0:2]}/{d[2:4]}/{d[5:7]}/{d}.nc":
            raise SystemExit(f"url_path does not match DOI layout: {line!r}")
        rows.append(row)
    return rows


def chunks(row: dict) -> list[tuple[int, int]]:
    """Inclusive time ranges [t0, t1] of at most CHUNK_VALUES values each."""
    step = max(1, CHUNK_VALUES // row["n_diameter"])
    return [(t, min(row["n_time"], t + step) - 1) for t in range(0, row["n_time"], step)]


def chunk_name(row: dict, t0: int, t1: int) -> str:
    return f"{row['doi']}.amean.t{t0:06d}-{t1:06d}.dods"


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


def decode_amean(payload: bytes, row: dict, t0: int, t1: int) -> bytes:
    """Validate one amean hyperslab response; return its raw big-endian value bytes."""
    n = t1 - t0 + 1
    dds, start = split_dods(payload, row["url_path"])
    decl = re.findall(r"\b(\w+) (\w+)\[d_D = (\d+)\]\[time = (\d+)\];", dds)
    if decl != [("Float64", VAR, str(row["n_diameter"]), str(n))]:
        raise ValueError(f"unexpected DDS declarations: {decl}")
    if not re.search(r"\}\s*" + VAR + r";", dds):
        raise ValueError("DDS lacks the structure terminator")
    if len(payload) < start + 8:
        raise ValueError("truncated before XDR length words")
    n1, n2 = struct.unpack_from(">II", payload, start)
    expected = row["n_diameter"] * n
    if n1 != n2 or n1 != expected:
        raise ValueError(f"XDR length words {n1},{n2} != expected {expected}")
    body = start + 8
    if len(payload) != body + 8 * n1:
        raise ValueError(f"payload length {len(payload)} != {body + 8 * n1}")
    return payload[body:]


def decode_grid(payload: bytes, row: dict) -> list[float]:
    dds, start = split_dods(payload, row["url_path"])
    D = row["n_diameter"]
    if not re.search(rf"Float64 d_D\[d_D = {D}\];", dds):
        raise ValueError(f"d_D is not Float64[{D}]")
    n1, n2 = struct.unpack_from(">II", payload, start)
    if n1 != n2 or n1 != D or len(payload) != start + 8 + 8 * D:
        raise ValueError("d_D length words / payload length mismatch")
    grid = list(struct.unpack_from(f">{D}d", payload, start + 8))
    if not all(math.isfinite(v) and 0.5 < v < 20000.0 for v in grid):
        raise ValueError(f"d_D outside 0.5..20000 nm: {grid[:3]}..{grid[-3:]}")
    if any(b <= a for a, b in zip(grid, grid[1:])):
        raise ValueError("d_D is not strictly increasing")
    return grid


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
    D, T = row["n_diameter"], row["n_time"]
    if not re.search(rf"Float64 time\[time = {T}\];", dds):
        raise ValueError(f"time length changed (expected {T})")
    if not re.search(rf"Float64 {VAR}\[d_D = {D}\]\[time = {T}\];", dds):
        raise ValueError(f"{VAR} is not Float64[d_D={D}][time={T}]")
    amean_vars = set(re.findall(r"Float64 (v_particle_number_size_distribution_amean\w*)\[", dds))
    if amean_vars != {VAR}:
        raise ValueError(f"unexpected amean variables {sorted(amean_vars)}")
    g = das_block(das, "NC_GLOBAL")
    v = das_block(das, VAR)
    checks = {
        ("global", "license"): (attr(g, "license"), LICENSE),
        ("var", "ebas_data_license"): (attr(v, "ebas_data_license"), LICENSE),
        ("var", "ebas_instrument_type"): (attr(v, "ebas_instrument_type"), "smps"),
        ("var", "ebas_component"): (attr(v, "ebas_component"), "particle_number_size_distribution"),
        ("var", "ebas_statistics"): (attr(v, "ebas_statistics"), "arithmetic mean"),
        ("var", "ebas_data_level"): (attr(v, "ebas_data_level"), "2"),
        ("var", "units"): (attr(v, "units"), "1/cm3"),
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
    print(f"meta_ok {row['doi']} station={row['station']} D={D} T={T} license=CC-BY-4.0")


def file_raw_be(directory: Path, row: dict) -> bytes:
    """Reassemble the full native [d_D][time] big-endian byte array from the chunks."""
    D = row["n_diameter"]
    parts = []
    for t0, t1 in chunks(row):
        p = directory / chunk_name(row, t0, t1)
        parts.append((t1 - t0 + 1, decode_amean(p.read_bytes(), row, t0, t1)))
    out = bytearray()
    for d in range(D):
        for n, body in parts:
            out += body[d * n * 8:(d + 1) * n * 8]
    if len(out) != 8 * D * row["n_time"]:
        raise ValueError("reassembled length mismatch")
    return bytes(out)


def probe_sha(raw_be: bytes, row: dict) -> str:
    D, T, s = row["n_diameter"], row["n_time"], row["probe_time_stride"]
    h = hashlib.sha256()
    for d in range(D):
        base = d * T
        for t in range(0, T, s):
            i = (base + t) * 8
            h.update(raw_be[i:i + 8])
    return h.hexdigest()


def check_file(directory: Path, row: dict) -> None:
    raw = file_raw_be(directory, row)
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


def file_stats(values) -> dict:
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
    return {
        "nan_count": nan,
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


def policy_errors(st: dict, total: int) -> list[str]:
    errs = []
    if st["nan_count"] / total > MAX_NAN_SHARE:
        errs.append(f"NaN share {st['nan_count'] / total:.3f} > {MAX_NAN_SHARE}")
    if st["finite_count"] < MIN_FINITE:
        errs.append(f"only {st['finite_count']} finite values")
    if st["max_decimals"] != LATTICE_DECIMALS:
        errs.append(f"max decimals {st['max_decimals']} != {LATTICE_DECIMALS}")
    if st["lattice_share"] < MIN_LATTICE_SHARE:
        errs.append(f"3-decimal share {st['lattice_share']:.3f} < {MIN_LATTICE_SHARE}")
    if st["distinct_finite"] < 2:
        errs.append("constant finite values")
    if st["min"] is not None and max(abs(st["min"]), abs(st["max"])) > ABS_LIMIT:
        errs.append(f"finite |value| beyond {ABS_LIMIT:g}")
    return errs


def build(recipe_dir: Path, data_root: Path) -> None:
    rows = read_files_tsv(recipe_dir / "files.tsv")
    downloads = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    filtered = data_root / "filtered" / DATASET_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    for d in (out_dir, filtered / "grids", index_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f64"):
        old.unlink()
    index_rows, failures = [], []
    concat = hashlib.sha256()
    totals = {"values": 0, "bytes": 0, "nan": 0}
    for row in rows:
        fdir = downloads / row["doi"]
        raw_be = file_raw_be(fdir, row)
        if probe_sha(raw_be, row) != row["probe_sha256_be"]:
            raise SystemExit(f"FATAL: {row['doi']}: probe-slice SHA-256 drift")
        grid = decode_grid((fdir / f"{row['doi']}.d_D.dods").read_bytes(), row)
        arr = array("d")
        arr.frombytes(raw_be)
        if sys.byteorder == "little":
            arr.byteswap()  # XDR big-endian -> native little-endian, bit-exact (NaN payload kept)
        total = len(arr)
        st = file_stats(arr)
        errs = policy_errors(st, total)
        if errs:
            failures.append(f"{row['doi']} ({row['station']}): " + "; ".join(errs))
            continue
        raw_le = arr.tobytes() if sys.byteorder == "little" else bytes(
            b for i in range(0, len(raw_be), 8) for b in raw_be[i:i + 8][::-1])
        out = out_dir / f"{row['station']}_{row['doi']}.f64"
        out.write_bytes(raw_le)
        concat.update(raw_le)
        sha = hashlib.sha256(raw_le).hexdigest()
        (filtered / "grids" / f"{row['doi']}.json").write_text(json.dumps({
            "doi": row["doi"], "station": row["station"], "d_D_nm": grid,
            "n_time": row["n_time"], "time_coverage_start": row["time_coverage_start"],
            "time_coverage_end": row["time_coverage_end"]}), encoding="utf-8")
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(raw_le), "value_count": total,
            "sample_axes": ["d_D", "time"], "n_diameter": row["n_diameter"], "n_time": row["n_time"],
            "doi": f"10.48597/{row['doi']}", "source_url_path": row["url_path"],
            "station": row["station"], "matrix": row["matrix"], "instrument_name": row["instrument_name"],
            "time_coverage_start": row["time_coverage_start"], "time_coverage_end": row["time_coverage_end"],
            "d_D_min_nm": grid[0], "d_D_max_nm": grid[-1],
            "nan_count": st["nan_count"], "zero_count": st["zero_count"],
            "negative_count": st["negative_count"], "min": st["min"], "max": st["max"],
            "lattice_share": round(st["lattice_share"], 6), "decimal_histogram": st["decimal_histogram"],
            "sha256": sha,
        })
        totals["values"] += total
        totals["bytes"] += len(raw_le)
        totals["nan"] += st["nan_count"]
        print(f"sample {row['station']} {row['doi']} D={row['n_diameter']} T={row['n_time']} "
              f"nan={st['nan_count'] / total:.3f} share3={st['lattice_share']:.3f} max={st['max']}")
    if failures:
        for f in failures:
            print(f"POLICY FAIL {f}", file=sys.stderr)
        raise SystemExit(f"FATAL: {len(failures)} pinned file(s) violate the lattice/NaN policy")
    with index_path.open("w", encoding="utf-8") as handle:
        for r in index_rows:
            handle.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "samples": len(index_rows),
             "values": totals["values"], "bytes": totals["bytes"],
             "nan_share": totals["nan"] / max(1, totals["values"]),
             "stations": sorted({r["station"] for r in index_rows}),
             "sha256_concat": concat.hexdigest()}
    (filtered / "ingest_stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(f"index rows={len(index_rows)} values={totals['values']} bytes={totals['bytes']} "
          f"nan_share={stats['nan_share']:.4f}")


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("plan"); s.add_argument("files_tsv")
    s = sub.add_parser("check-meta"); s.add_argument("dds"); s.add_argument("das"); s.add_argument("row")
    s = sub.add_parser("check-grid"); s.add_argument("dods"); s.add_argument("row")
    s = sub.add_parser("check-chunk"); s.add_argument("dods"); s.add_argument("row"); s.add_argument("t0", type=int); s.add_argument("t1", type=int)
    s = sub.add_parser("check-file"); s.add_argument("dir"); s.add_argument("row")
    s = sub.add_parser("build"); s.add_argument("--recipe-dir", required=True); s.add_argument("--data-root", required=True)
    a = p.parse_args()
    try:
        if a.cmd == "plan":
            for row in read_files_tsv(Path(a.files_tsv)):
                rj = json.dumps(row, separators=(",", ":"))
                print("\t".join(["meta", row["doi"], row["url_path"], "-", "-", "-", rj]))
                print("\t".join(["grid", row["doi"], row["url_path"], "-", "-", f"{row['doi']}.d_D.dods", rj]))
                for t0, t1 in chunks(row):
                    print("\t".join(["chunk", row["doi"], row["url_path"], str(t0), str(t1),
                                     chunk_name(row, t0, t1), rj]))
                print("\t".join(["ascii", row["doi"], row["url_path"], "0", str(min(row["n_time"], 10) - 1),
                                 f"{row['doi']}.amean.head.ascii", rj]))
                print("\t".join(["file", row["doi"], row["url_path"], "-", "-", "-", rj]))
        elif a.cmd == "check-meta":
            check_meta(Path(a.dds), Path(a.das), json.loads(a.row))
        elif a.cmd == "check-grid":
            g = decode_grid(Path(a.dods).read_bytes(), json.loads(a.row))
            print(f"grid_ok D={len(g)} {g[0]}..{g[-1]} nm")
        elif a.cmd == "check-chunk":
            row = json.loads(a.row)
            body = decode_amean(Path(a.dods).read_bytes(), row, a.t0, a.t1)
            print(f"chunk_ok {row['doi']} t={a.t0}..{a.t1} values={len(body) // 8}")
        elif a.cmd == "check-file":
            check_file(Path(a.dir), json.loads(a.row))
        else:
            build(Path(a.recipe_dir), Path(a.data_root))
    except ValueError as exc:
        raise SystemExit(f"FATAL: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
