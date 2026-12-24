#!/usr/bin/env python3
"""CVM Informe Diario de Fundos: VL_PATRIM_LIQ -> exact int64 centavos.

Pure standard library. Subcommands:
  selftest                 synthetic checks of the cents parser and CSV reader
  check-meta  ...          license / data-dictionary checks (download.sh)
  validate-zip ...         semantic validation of one downloaded monthly zip,
                           writes its provenance record (download.sh)
  build ...                emit one little-endian int64 sample per month

Source rows: the single inf_diario_fi_YYYYMM.csv member of each monthly zip,
latin-1, ';'-separated, CRLF line ends, one header line. VL_PATRIM_LIQ is
located by header name (numeric(17,2) BRL in the CVM data dictionary).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import zipfile
from array import array
from decimal import Decimal

DATASET_ID = "cvm_inf_diario_fund_daily_net_assets_centavos_i64"
SERIES_ID = "vl_patrim_liq_centavos_i64"
FIELD = b"VL_PATRIM_LIQ"
# The two published header layouts (before / after CVM Resolution 175).
HEADERS = {
    "pre_res175": b"TP_FUNDO;CNPJ_FUNDO;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST",
    "res175": b"TP_FUNDO_CLASSE;CNPJ_FUNDO_CLASSE;ID_SUBCLASSE;DT_COMPTC;VL_TOTAL;VL_QUOTA;VL_PATRIM_LIQ;CAPTC_DIA;RESG_DIA;NR_COTST",
}
SCHEMA_SWITCH_MONTH = "202312"
AMT_RE = re.compile(rb"^-?[0-9]+(?:\.[0-9]{1,2})?$")
NUMERIC_17_2_MAX = 10 ** 17 - 1        # |centavos| bound of numeric(17,2)
MIN_ROWS = 100_000
CHUNK = 1 << 22
RES_COLS = ["month", "url", "size_bytes", "etag", "last_modified", "member", "method",
            "crc32", "compressed_size", "uncompressed_size"]


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


def read_resources(path: str) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != RES_COLS:
            die(f"unexpected resources.tsv header {header}")
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            f = line.split("\t")
            if len(f) != len(RES_COLS):
                die(f"bad resources.tsv line {line!r}")
            r = dict(zip(RES_COLS, f))
            for k in ("size_bytes", "method", "compressed_size", "uncompressed_size"):
                r[k] = int(r[k])
            r["name"] = r["url"].rsplit("/", 1)[1]
            if r["name"] != f"inf_diario_fi_{r['month']}.zip" or r["member"] != f"inf_diario_fi_{r['month']}.csv":
                die(f"resource naming mismatch for {r['month']}")
            rows.append(r)
    months = [r["month"] for r in rows]
    expect = [f"{y}{m:02d}" for y in range(2021, 2026) for m in range(1, 13)]
    if months != expect:
        die("resources.tsv must list every month 2021-01..2025-12 in order")
    return rows


# --------------------------------------------------------------------------
# parsing

def cents(tok: bytes) -> int:
    """Exact signed centavos of a numeric(17,2) decimal token; fatal otherwise."""
    if not AMT_RE.match(tok):
        raise ValueError(f"non-numeric or over-scaled VL_PATRIM_LIQ token {tok!r}")
    d = Decimal(tok.decode("ascii"))
    exp = d.as_tuple().exponent
    if not isinstance(exp, int) or exp < -2:
        raise ValueError(f"scale > 2 in {tok!r}")
    q = d.quantize(Decimal("0.01"))
    if q != d:
        raise ValueError(f"inexact quantize {tok!r}")
    v = int(q.scaleb(2))
    if Decimal(v) != q.scaleb(2):
        raise ValueError(f"non-integral centavos {tok!r}")
    if abs(v) > NUMERIC_17_2_MAX:
        raise ValueError(f"value outside numeric(17,2): {tok!r}")
    return v


def parse_csv(raw, out: array) -> dict:
    """Stream the member bytes; append centavos of every data row to `out`."""
    first = raw.readline()
    if not first.endswith(b"\r\n"):
        die("header line not CRLF-terminated")
    hdr = first[:-2]
    schema = next((k for k, v in HEADERS.items() if v == hdr), None)
    if schema is None:
        die(f"unknown header {hdr!r}")
    cols = hdr.split(b";")
    idx = cols.index(FIELD)
    ncol = len(cols)
    st = {"schema": schema, "rows": 0, "zero": 0}
    for lineno, line in enumerate(raw, start=2):
        if not line.endswith(b"\r\n"):
            die(f"line {lineno}: not CRLF-terminated")
        line = line[:-2]
        if not line:
            die(f"line {lineno}: blank line")
        f = line.split(b";")
        if len(f) != ncol:
            die(f"line {lineno}: {len(f)} fields, expected {ncol}")
        tok = f[idx]
        if not tok:
            die(f"line {lineno}: empty VL_PATRIM_LIQ")
        try:
            v = cents(tok)
        except ValueError as exc:
            die(f"line {lineno}: {exc}")
        out.append(v)
        st["rows"] += 1
    return st


def le_bytes(a: array) -> bytes:
    if sys.byteorder != "little":
        a = array("q", a)
        a.byteswap()
    return a.tobytes()


def sample_stats(a: array) -> dict:
    return {
        "min": min(a), "max": max(a),
        "negatives": sum(1 for v in a if v < 0),
        "zeros": a.count(0),
        "abs_ge_2_32": sum(1 for v in a if v >= 2 ** 32 or v <= -(2 ** 32)),
        "distinct": len(set(a)),
    }


def open_member(zip_path: str, res: dict):
    zf = zipfile.ZipFile(zip_path)
    infos = zf.infolist()
    if len(infos) != 1:
        die(f"{zip_path}: expected one member, found {len(infos)}")
    info = infos[0]
    if info.filename != res["member"]:
        die(f"{zip_path}: member {info.filename!r} != {res['member']!r}")
    if info.compress_type != res["method"] or f"{info.CRC:08x}" != res["crc32"] \
            or info.file_size != res["uncompressed_size"] or info.compress_size != res["compressed_size"]:
        die(f"{zip_path}: central directory differs from resources.tsv pin")
    return zf, info


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def read_member(zip_path: str, res: dict) -> tuple[array, dict]:
    zf, info = open_member(zip_path, res)
    vals = array("q")
    with zf.open(info) as raw:          # zipfile checks CRC-32 at EOF
        st = parse_csv(io.BufferedReader(raw, CHUNK), vals)
    zf.close()
    if st["rows"] < MIN_ROWS:
        die(f"{zip_path}: only {st['rows']} rows")
    # Probed at authoring: 2023-11 is the last pre-Res.175 header, 2023-12 the first new one.
    expect_schema = "pre_res175" if res["month"] < SCHEMA_SWITCH_MONTH else "res175"
    if st["schema"] != expect_schema:
        die(f"{zip_path}: unexpected schema {st['schema']}")
    return vals, st


# --------------------------------------------------------------------------
# commands

def cmd_check_meta(args) -> int:
    pkg = json.load(open(args.package, encoding="utf-8"))
    if not pkg.get("success"):
        die("package_show not successful")
    r = pkg["result"]
    if r.get("name") != "fi-doc-inf_diario" or r.get("license_id") != "odc-odbl":
        die(f"unexpected package/license: {r.get('name')} {r.get('license_id')}")
    print(f"license_id={r['license_id']} license_title={r.get('license_title')!r} license_url={r.get('license_url')}")
    meta = open(args.meta, encoding="latin-1").read()
    m = re.search(r"Campo: VL_PATRIM_LIQ\s*-+\s*(.*?)(?:\n-{5,}|\Z)", meta, re.S)
    if not m:
        die("VL_PATRIM_LIQ missing from data dictionary")
    block = re.sub(r"\s+", " ", m.group(1))
    if not re.search(r"Precis\S*o\s*: 17", block) or not re.search(r"Scale\s*: 2", block):
        die(f"VL_PATRIM_LIQ is not declared numeric(17,2): {block}")
    print("data_dictionary VL_PATRIM_LIQ numeric(17,2) ok")
    return 0


def cmd_validate_zip(args) -> int:
    res = {r["month"]: r for r in read_resources(args.resources)}[args.month]
    zpath = args.zip
    size = os.path.getsize(zpath)
    if size != res["size_bytes"]:
        die(f"{zpath}: size {size} != pinned {res['size_bytes']}")
    vals, st = read_member(zpath, res)
    prov = {
        "month": res["month"], "url": res["url"], "size_bytes": size,
        "sha256": sha256_file(zpath), "member_crc32": res["crc32"],
        "pinned_etag": res["etag"], "served_etag": args.etag,
        "pinned_last_modified": res["last_modified"], "served_last_modified": args.last_modified,
        "schema": st["schema"], "rows": st["rows"],
    }
    os.makedirs(os.path.dirname(args.provenance), exist_ok=True)
    with open(args.provenance + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(prov, fh, indent=1, sort_keys=True)
    os.replace(args.provenance + ".tmp", args.provenance)
    print(f"validated {res['name']} rows={st['rows']} schema={st['schema']} sha256={prov['sha256']}", flush=True)
    return 0


def cmd_build(args) -> int:
    resources = read_resources(args.resources)
    sdir = os.path.join(args.samples_dir, SERIES_ID)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    rows, all_stats = [], {}
    for res in resources:
        zpath = os.path.join(args.downloads, res["name"])
        ppath = os.path.join(args.downloads, "provenance", res["month"] + ".json")
        if not os.path.isfile(zpath) or not os.path.isfile(ppath):
            die(f"missing {zpath} or its provenance; run download.sh")
        prov = json.load(open(ppath, encoding="utf-8"))
        if os.path.getsize(zpath) != res["size_bytes"] or prov["size_bytes"] != res["size_bytes"]:
            die(f"{zpath}: size differs from pin")
        sha = sha256_file(zpath)
        if sha != prov["sha256"]:
            die(f"{zpath}: sha256 differs from provenance")
        vals, st = read_member(zpath, res)
        if st["rows"] != prov["rows"]:
            die(f"{zpath}: row count differs from provenance")
        data = le_bytes(vals)
        out = os.path.join(sdir, f"inf_diario_fi_{res['month']}.bin")
        with open(out + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(out + ".tmp", out)
        ss = sample_stats(vals)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, args.data_root),
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": len(vals),
            "month": res["month"], "source_url": res["url"], "source_sha256": sha,
            "source_member_crc32": res["crc32"], "header_schema": st["schema"],
            "sha256": hashlib.sha256(data).hexdigest(), **ss,
        }
        rows.append(row)
        all_stats[res["month"]] = {**st, **ss}
        print(f"{res['month']}: schema={st['schema']} rows={len(vals)} min={ss['min']} max={ss['max']} "
              f"neg={ss['negatives']} zero={ss['zeros']} abs>=2^32={ss['abs_ge_2_32']} distinct={ss['distinct']} "
              f"bytes={len(data)}", flush=True)
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    with open(args.stats + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(all_stats, fh, indent=1, sort_keys=True)
    os.replace(args.stats + ".tmp", args.stats)
    print(f"samples={len(rows)} total_values={sum(r['value_count'] for r in rows)} "
          f"total_bytes={sum(r['sample_size_bytes'] for r in rows)}")
    return 0


def cmd_selftest(_args) -> int:
    good = {b"0.00": 0, b"-0.50": -50, b"12.3": 1230, b"7": 700, b"-289312.42": -28931242,
            b"264101272788.14": 26410127278814, b"999999999999999.99": NUMERIC_17_2_MAX,
            b"0.01": 1, b"-0.01": -1}
    for tok, want in good.items():
        got = cents(tok)
        if got != want:
            die(f"selftest cents({tok!r})={got} want {want}")
    for tok in (b"", b"1.234", b"abc", b"NaN", b"1e5", b"1,00", b" 1.00", b"+1.00", b".5", b"1.",
                b"1000000000000000.00", b"--1.00"):
        try:
            cents(tok)
        except ValueError:
            continue
        die(f"selftest: cents accepted bad token {tok!r}")
    for schema, hdr in HEADERS.items():
        ncol = len(hdr.split(b";"))
        idx = hdr.split(b";").index(FIELD)
        body = []
        want = []
        for i, tok in enumerate([b"1095773.57", b"-0.50", b"0.00", b"264101272788.14"]):
            f = [b"x%d" % i] * ncol
            f[idx] = tok
            body.append(b";".join(f))
            want.append(cents(tok))
        blob = hdr + b"\r\n" + b"\r\n".join(body) + b"\r\n"
        out = array("q")
        st = parse_csv(io.BytesIO(blob), out)
        if list(out) != want or st["schema"] != schema or st["rows"] != 4:
            die(f"selftest parse_csv {schema}: {list(out)} {st}")
        b = le_bytes(out)
        if b[:8] != (1095773_57).to_bytes(8, "little", signed=True) or \
                b[8:16] != (-50).to_bytes(8, "little", signed=True):
            die("selftest little-endian packing")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("check-meta")
    p.add_argument("--package", required=True)
    p.add_argument("--meta", required=True)
    p = sub.add_parser("validate-zip")
    for a in ("--resources", "--month", "--zip", "--provenance"):
        p.add_argument(a, required=True)
    p.add_argument("--etag", default="")
    p.add_argument("--last-modified", default="")
    p = sub.add_parser("build")
    for a in ("--resources", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(a, required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "check-meta": cmd_check_meta,
            "validate-zip": cmd_validate_zip, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
