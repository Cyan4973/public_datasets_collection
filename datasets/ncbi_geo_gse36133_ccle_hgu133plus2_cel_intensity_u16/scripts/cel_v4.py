#!/usr/bin/env python3
"""Affymetrix GCOS CEL v4 decoding, download validation and build for
ncbi_geo_gse36133_ccle_hgu133plus2_cel_intensity_u16 (GEO GSE36133, CCLE,
HG-U133_Plus_2 arrays).

Pure standard library; no network I/O (download.sh fetches with curl).

Subcommands
  selftest        parser self-test on synthetic CEL v4 inputs (incl. rejects)
  check-license   README.ftp still carries the NCBI public-data sentence
  check-filelist  every pinned (name, size) appears unchanged in filelist.txt
  check-matrix    series-matrix header prefix: GSE36133, every pinned GSM is
                  Homo sapiens and lists exactly <GSM>.CEL.gz
  check-cels      full structural + value validation of every downloaded CEL
  build           emit one uint16 MEAN sample per CEL plus the sample index

GCOS CEL v4 layout (little-endian): int32 magic=64, int32 version=4,
int32 cols, int32 rows, int32 ncells, int32 header_len, header text,
int32 alg_len, algorithm name, int32 param_len, algorithm parameters,
int32 cell_margin, uint32 n_outliers, uint32 n_masked, int32 n_subgrids,
then ncells x {float32 mean, float32 stdev, int16 npixels} (10 bytes, cell
index = x + y*cols, i.e. row-major with x fastest), then n_masked x {int16 x,
int16 y}, n_outliers x {int16 x, int16 y}, and n_subgrids subgrid records
(required to be 0 here). Only MEAN is emitted.
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import io
import json
import os
import re
import struct
import sys
import zlib
from array import array
from pathlib import Path

DATASET_ID = "ncbi_geo_gse36133_ccle_hgu133plus2_cel_intensity_u16"
SERIES_ID = "hgu133plus2_cel_mean_u16"
SERIES_ACCESSION = "GSE36133"
ORGANISM = "Homo sapiens"
COLS = ROWS = 1164
NCELLS = COLS * ROWS
CHIP_TYPE = "HG-U133_Plus_2"
ALGORITHM = "Percentile"
PARAMS_PREFIX = "Percentile:75;CellMargin:2;"
LICENSE_SENTENCE = (
    "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING "
    "AMONG SCIENTIFIC COMMUNITIES"
)
EXPECTED_FILES = 80
EXPECTED_BYTES = 409_290_763

# Degenerate-array policy (verify_cel.py re-declares the same thresholds).
MIN_DISTINCT = 2_000
MIN_MEDIAN = 30
MAX_MEDIAN = 5_000
MIN_P99 = 2_000
MIN_MAX = 10_000
MAX_SATURATED_FRACTION = 0.001

GSM_RE = re.compile(r"^GSM\d+$")


class CelError(ValueError):
    pass


def parse_cel_v4(data: bytes, cols: int = COLS, rows: int = ROWS, strict_meta: bool = True) -> dict:
    """Parse a decompressed GCOS CEL v4 file. Returns header fields and the
    uint16 MEAN array. Raises CelError on any structural/value violation."""
    if data[:1] == b";":
        raise CelError("Calvin/AGCC (command console) CEL, not GCOS v4")
    if data[:5] == b"[CEL]":
        raise CelError("text CEL v3, not GCOS v4")
    if len(data) < 24:
        raise CelError("truncated header")
    magic, version, c, r, ncells, hlen = struct.unpack_from("<6i", data, 0)
    if magic != 64 or version != 4:
        raise CelError(f"magic/version {magic}/{version} != 64/4")
    if c != cols or r != rows or ncells != cols * rows:
        raise CelError(f"geometry cols={c} rows={r} ncells={ncells}")
    if hlen <= 0 or 24 + hlen > len(data):
        raise CelError("bad header length")
    header = data[24 : 24 + hlen].decode("latin-1")
    pos = 24 + hlen
    (alen,) = struct.unpack_from("<i", data, pos)
    alg = data[pos + 4 : pos + 4 + alen].decode("latin-1")
    pos += 4 + alen
    (plen,) = struct.unpack_from("<i", data, pos)
    params = data[pos + 4 : pos + 4 + plen].decode("latin-1")
    pos += 4 + plen
    margin, n_out, n_mask, n_sub = struct.unpack_from("<iIIi", data, pos)
    pos += 16
    chip_m = re.search(r"(\S+)\.1sq", header)
    chip = chip_m.group(1) if chip_m else ""
    if strict_meta:
        if alg != ALGORITHM or not params.startswith(PARAMS_PREFIX) or "AlgVersion:6.0" not in params:
            raise CelError(f"algorithm {alg!r} params {params[:60]!r}")
        if chip != CHIP_TYPE:
            raise CelError(f"chip type {chip!r}")
        if margin != 2:
            raise CelError(f"cell margin {margin}")
    if n_sub != 0:
        raise CelError(f"n_subgrids={n_sub} (unsupported)")
    expected_len = pos + 10 * ncells + 4 * n_mask + 4 * n_out
    if len(data) != expected_len:
        raise CelError(f"length {len(data)} != expected {expected_len}")
    rec = memoryview(data)[pos : pos + 10 * ncells]
    means = array("H")
    npix_other = 0
    nonint = 0
    out_of_range = 0
    for m, _sd, npx in struct.iter_unpack("<ffh", rec):
        if npx != 25:
            npix_other += 1
        if not (m == m) or m != int(m):
            nonint += 1
            continue
        if m < 0 or m > 65535:
            out_of_range += 1
            continue
        means.append(int(m))
    if nonint or out_of_range:
        raise CelError(f"MEAN not exact uint16: non_integral={nonint} out_of_range={out_of_range}")
    dat = re.search(r"DatHeader=([^\n]*)", header)
    date_m = re.search(r"(\d\d/\d\d/\d\d \d\d:\d\d:\d\d)", dat.group(1)) if dat else None
    range_m = re.search(r"\[(\d+)\.\.(\d+)\]", dat.group(1)) if dat else None
    return {
        "means": means,
        "chip_type": chip,
        "algorithm": alg,
        "params": params,
        "cell_margin": margin,
        "n_outliers": n_out,
        "n_masked": n_mask,
        "npixels_not_25": npix_other,
        "scan_datetime": date_m.group(1) if date_m else "",
        "dat_range": [int(range_m.group(1)), int(range_m.group(2))] if range_m else None,
    }


def stats(means: array) -> dict:
    n = len(means)
    hist = collections.Counter(means)
    keys = sorted(hist)
    def q(frac: float) -> int:
        target = int(frac * (n - 1))
        acc = 0
        for k in keys:
            acc += hist[k]
            if acc > target:
                return k
        return keys[-1]
    gt255 = sum(v for k, v in hist.items() if k > 255)
    return {
        "min": keys[0],
        "max": keys[-1],
        "median": q(0.5),
        "p01": q(0.01),
        "p99": q(0.99),
        "distinct": len(keys),
        "share_gt_255": round(gt255 / n, 6),
        "saturated_65535": hist.get(65535, 0),
        "zero_count": hist.get(0, 0),
    }


def degenerate_reasons(s: dict, n: int) -> list[str]:
    bad = []
    if s["distinct"] < MIN_DISTINCT:
        bad.append(f"distinct={s['distinct']}<{MIN_DISTINCT}")
    if not (MIN_MEDIAN <= s["median"] <= MAX_MEDIAN):
        bad.append(f"median={s['median']} outside [{MIN_MEDIAN},{MAX_MEDIAN}]")
    if s["p99"] < MIN_P99:
        bad.append(f"p99={s['p99']}<{MIN_P99}")
    if s["max"] < MIN_MAX:
        bad.append(f"max={s['max']}<{MIN_MAX}")
    if s["saturated_65535"] > MAX_SATURATED_FRACTION * n:
        bad.append(f"saturated={s['saturated_65535']}")
    return bad


def read_pins(path: Path) -> list[dict]:
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["gsm", "file_name", "size_bytes", "sha256"]:
            raise SystemExit(f"FATAL: bad pin header {header}")
        for line in fh:
            gsm, name, size, sha = line.rstrip("\n").split("\t")
            if not GSM_RE.match(gsm) or name != f"{gsm}.CEL.gz" or not re.fullmatch(r"[0-9a-f]{64}", sha):
                raise SystemExit(f"FATAL: malformed pin row {line!r}")
            rows.append({"gsm": gsm, "file_name": name, "size": int(size), "sha256": sha})
    if len(rows) != EXPECTED_FILES or sum(r["size"] for r in rows) != EXPECTED_BYTES:
        raise SystemExit(f"FATAL: pins cover {len(rows)} files / {sum(r['size'] for r in rows)} bytes")
    if len({r["gsm"] for r in rows}) != len(rows):
        raise SystemExit("FATAL: duplicate GSM in pins")
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_cel(path: Path, pin: dict) -> dict:
    size = path.stat().st_size
    if size != pin["size"]:
        raise CelError(f"{path.name}: size {size} != pinned {pin['size']}")
    sha = sha256_file(path)
    if pin["sha256"] and sha != pin["sha256"]:
        raise CelError(f"{path.name}: sha256 {sha} != pinned {pin['sha256']}")
    try:
        with gzip.open(path, "rb") as fh:
            data = fh.read()
    except (OSError, EOFError, zlib.error) as exc:
        raise CelError(f"{path.name}: gzip error {exc}") from exc
    parsed = parse_cel_v4(data)
    parsed["sha256"] = sha
    return parsed


# ---------------------------------------------------------------- matrix

def parse_matrix_prefix(path: Path) -> dict:
    raw = path.read_bytes()
    text = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(raw)
    end = text.find(b"!series_matrix_table_begin")
    if end < 0:
        raise SystemExit("FATAL: series-matrix prefix does not reach !series_matrix_table_begin")
    fields: dict[str, list[list[str]]] = {}
    for line in text[:end].decode("utf-8", "replace").splitlines():
        if not line.startswith("!"):
            continue
        parts = line.split("\t")
        vals = [p.strip('"') for p in parts[1:]]
        fields.setdefault(parts[0], []).append(vals)
    if fields.get("!Series_geo_accession", [[""]])[0][0] != SERIES_ACCESSION:
        raise SystemExit("FATAL: series matrix is not GSE36133")
    accs = fields["!Sample_geo_accession"][0]
    def col(key: str, idx: int = 0) -> list[str]:
        rows = fields.get(key, [])
        return rows[idx] if idx < len(rows) else [""] * len(accs)
    out = {}
    chars = fields.get("!Sample_characteristics_ch1", [])
    for i, gsm in enumerate(accs):
        site = hist = ""
        for row in chars:
            v = row[i] if i < len(row) else ""
            if v.startswith("primary site: "):
                site = v[len("primary site: "):]
            elif v.startswith("histology: "):
                hist = v[len("histology: "):]
        out[gsm] = {
            "title": col("!Sample_title")[i],
            "organism": col("!Sample_organism_ch1")[i],
            "supplementary_file": col("!Sample_supplementary_file")[i],
            "primary_site": site,
            "histology": hist,
        }
    return out


# ---------------------------------------------------------------- commands

def cmd_check_license(a) -> int:
    text = Path(a.readme).read_text(errors="replace")
    if LICENSE_SENTENCE not in " ".join(text.split()):
        raise SystemExit("FATAL: README.ftp no longer carries the NCBI public-data sentence")
    print("license_sentence=ok")
    return 0


def cmd_check_filelist(a) -> int:
    listed = {}
    for line in Path(a.filelist).read_text().splitlines():
        f = line.split("\t")
        if len(f) >= 4 and f[0] == "File":
            listed[f[1]] = int(f[3])
    pins = read_pins(Path(a.pins))
    for p in pins:
        if listed.get(p["file_name"]) != p["size"]:
            raise SystemExit(f"FATAL: {p['file_name']} listed size {listed.get(p['file_name'])} != pinned {p['size']}")
    print(f"filelist=ok listed_cel={len(listed)} pinned={len(pins)}")
    return 0


def cmd_check_matrix(a) -> int:
    meta = parse_matrix_prefix(Path(a.matrix))
    pins = read_pins(Path(a.pins))
    for p in pins:
        m = meta.get(p["gsm"])
        if m is None:
            raise SystemExit(f"FATAL: {p['gsm']} not in series matrix")
        if m["organism"] != ORGANISM:
            raise SystemExit(f"FATAL: {p['gsm']} organism {m['organism']!r}")
        if not m["supplementary_file"].endswith(f"/{p['gsm']}/suppl/{p['file_name']}"):
            raise SystemExit(f"FATAL: {p['gsm']} supplementary file {m['supplementary_file']!r}")
    print(f"matrix=ok samples_in_matrix={len(meta)} pinned={len(pins)}")
    return 0


def cmd_check_cels(a) -> int:
    pins = read_pins(Path(a.pins))
    cel_dir = Path(a.cel_dir)
    failures = 0
    for p in pins:
        path = cel_dir / p["file_name"]
        try:
            parsed = load_cel(path, p)
            s = stats(parsed["means"])
            bad = degenerate_reasons(s, NCELLS)
            if bad:
                raise CelError(f"{p['file_name']}: degenerate {bad}")
            print(f"ok {p['gsm']} sha256={parsed['sha256']} outliers={parsed['n_outliers']} "
                  f"median={s['median']} max={s['max']} gt255={s['share_gt_255']} sat={s['saturated_65535']}")
        except CelError as exc:
            failures += 1
            print(f"FAIL {p['gsm']}: {exc}")
            if a.delete_corrupt and "gzip error" in str(exc):
                path.unlink(missing_ok=True)
                print(f"deleted corrupt {path.name}")
    if failures:
        raise SystemExit(f"FATAL: {failures} CEL files failed validation")
    print(f"check_cels=ok files={len(pins)}")
    return 0


def cmd_build(a) -> int:
    pins = read_pins(Path(a.pins))
    meta = parse_matrix_prefix(Path(a.matrix))
    data_root = Path(a.data_root).resolve()
    out_dir = Path(a.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_path = Path(a.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    total_values = total_gt255 = total_sat = 0
    for p in pins:
        parsed = load_cel(Path(a.cel_dir) / p["file_name"], p)
        means = parsed["means"]
        s = stats(means)
        bad = degenerate_reasons(s, NCELLS)
        if bad:
            raise SystemExit(f"FATAL: {p['gsm']} degenerate {bad}")
        if sys.byteorder != "little":
            means.byteswap()
        out = out_dir / f"{p['gsm']}.bin"
        tmp = out.with_suffix(".bin.tmp")
        with open(tmp, "wb") as fh:
            means.tofile(fh)
        os.replace(tmp, out)
        m = meta[p["gsm"]]
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.resolve().relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": 2 * len(means),
            "value_count": len(means),
            "sample_shape": [ROWS, COLS],
            "gsm": p["gsm"],
            "source_file": p["file_name"],
            "source_sha256": parsed["sha256"],
            "cell_line": m["title"],
            "primary_site": m["primary_site"],
            "histology": m["histology"],
            "scan_datetime": parsed["scan_datetime"],
            "dat_range": parsed["dat_range"],
            "n_outliers": parsed["n_outliers"],
            "npixels_not_25": parsed["npixels_not_25"],
            **s,
        }
        rows.append(row)
        total_values += len(means)
        total_gt255 += round(s["share_gt_255"] * len(means))
        total_sat += s["saturated_65535"]
        print(f"wrote {out.name} values={len(means)} median={s['median']} max={s['max']}")
    tmp = index_path.with_suffix(".jsonl.tmp")
    with open(tmp, "w") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(tmp, index_path)
    summary = {
        "dataset_id": DATASET_ID,
        "samples": len(rows),
        "values": total_values,
        "bytes": 2 * total_values,
        "share_gt_255": round(total_gt255 / total_values, 6),
        "saturated_65535": total_sat,
        "max": max(r["max"] for r in rows),
        "min": min(r["min"] for r in rows),
    }
    stats_path = Path(a.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    return 0


# ---------------------------------------------------------------- selftest

def synth_cel(cols: int, rows: int, means: list[float], outliers: int = 3, masked: int = 1,
              alg: str = ALGORITHM, params: str = PARAMS_PREFIX + "AlgVersion:6.0;",
              chip: str = CHIP_TYPE, magic: int = 64, version: int = 4) -> bytes:
    header = (f"Cols={cols}\nRows={rows}\nDatHeader=[18..46000]  x:CLS=1 RWS=1 "
              f"\x14 \x14 07/15/08 12:12:24 \x14 \x14 {chip}.1sq \x14\n").encode("latin-1")
    b = io.BytesIO()
    b.write(struct.pack("<6i", magic, version, cols, rows, cols * rows, len(header)))
    b.write(header)
    b.write(struct.pack("<i", len(alg)) + alg.encode())
    b.write(struct.pack("<i", len(params)) + params.encode())
    b.write(struct.pack("<iIIi", 2, outliers, masked, 0))
    for i, m in enumerate(means):
        b.write(struct.pack("<ffh", m, 1.5 + i, 25))
    for i in range(masked + outliers):
        b.write(struct.pack("<hh", i, i))
    return b.getvalue()


def cmd_selftest(_a) -> int:
    cols, rows = 4, 3
    vals = [0.0, 1.0, 255.0, 256.0, 65535.0, 113.0, 10915.0, 129.0, 11772.0, 46.0, 51601.0, 7.0]
    data = synth_cel(cols, rows, vals)
    gz = gzip.decompress(gzip.compress(data))
    p = parse_cel_v4(gz, cols, rows)
    assert list(p["means"]) == [int(v) for v in vals], p["means"]
    assert p["n_outliers"] == 3 and p["n_masked"] == 1 and p["scan_datetime"] == "07/15/08 12:12:24"
    assert p["dat_range"] == [18, 46000] and p["chip_type"] == CHIP_TYPE
    assert p["means"].tobytes()[:8] == struct.pack("<4H", 0, 1, 255, 256)
    rejects = {
        "nonint": synth_cel(cols, rows, vals[:-1] + [7.5]),
        "neg": synth_cel(cols, rows, vals[:-1] + [-1.0]),
        "big": synth_cel(cols, rows, vals[:-1] + [65536.0]),
        "nan": synth_cel(cols, rows, vals[:-1] + [float("nan")]),
        "truncated": synth_cel(cols, rows, vals)[:-2],
        "trailing": synth_cel(cols, rows, vals) + b"\0",
        "alg": synth_cel(cols, rows, vals, alg="Mean"),
        "params": synth_cel(cols, rows, vals, params="Percentile:50;CellMargin:2;AlgVersion:6.0;"),
        "chip": synth_cel(cols, rows, vals, chip="HG-U133A"),
        "version": synth_cel(cols, rows, vals, version=3),
        "calvin": b";" + b"\0" * 64,
        "text": b"[CEL]\nVersion=3\n",
    }
    for name, blob in rejects.items():
        try:
            parse_cel_v4(blob, cols, rows)
        except (CelError, struct.error):
            continue
        raise SystemExit(f"FATAL selftest: {name} was not rejected")
    try:
        parse_cel_v4(data)  # wrong geometry for real dims
        raise SystemExit("FATAL selftest: geometry not enforced")
    except CelError:
        pass
    s = stats(array("H", [1, 2, 3, 300, 65535]))
    assert s["median"] == 3 and s["max"] == 65535 and s["saturated_65535"] == 1 and s["share_gt_255"] == 0.4
    print("selftest=ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("check-license"); s.add_argument("--readme", required=True)
    s = sub.add_parser("check-filelist"); s.add_argument("--filelist", required=True); s.add_argument("--pins", required=True)
    s = sub.add_parser("check-matrix"); s.add_argument("--matrix", required=True); s.add_argument("--pins", required=True)
    s = sub.add_parser("check-cels"); s.add_argument("--cel-dir", required=True); s.add_argument("--pins", required=True)
    s.add_argument("--delete-corrupt", action="store_true")
    s = sub.add_parser("build")
    for k in ("--cel-dir", "--pins", "--matrix", "--samples-dir", "--index", "--stats", "--data-root"):
        s.add_argument(k, required=True)
    a = ap.parse_args()
    return {
        "selftest": cmd_selftest,
        "check-license": cmd_check_license,
        "check-filelist": cmd_check_filelist,
        "check-matrix": cmd_check_matrix,
        "check-cels": cmd_check_cels,
        "build": cmd_build,
    }[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
