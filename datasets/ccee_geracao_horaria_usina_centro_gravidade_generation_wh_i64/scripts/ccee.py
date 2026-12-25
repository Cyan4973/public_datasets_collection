#!/usr/bin/env python3
"""CCEE geracao_horaria_usina: GERACAO_CENTRO_GRAVIDADE (MWh, <= 6 decimals)
-> exact signed int64 watt-hours.

Pure standard library. Subcommands:
  selftest                    synthetic checks of the Wh parser and CSV reader
  resolve  --package --resources --out
                              license check + map pinned resource names to the
                              current pda-download URLs (download.sh)
  validate-gz --resources --month --gz --provenance --url
                              semantic validation of one downloaded month,
                              writes its provenance record (download.sh)
  build ...                   emit one little-endian int64 sample per month

Source rows: geracao_horaria_usina_YYYYMM.csv.gz, one gzip member, UTF-8 text,
';'-separated, LF line ends, RFC-4180 style double quotes (SIGLA_USINA can be
quoted and contain an embedded newline), 36 columns, one header line.
GERACAO_CENTRO_GRAVIDADE is located by header name. The text is decoded as
latin-1 only to make it byte-transparent for the csv module (all delimiters
are ASCII); only the numeric column is read.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import io
import json
import os
import re
import sys
import zlib
from array import array
from decimal import Decimal

DATASET_ID = "ccee_geracao_horaria_usina_centro_gravidade_generation_wh_i64"
SERIES_ID = "geracao_centro_gravidade_wh_i64"
FIELD = "GERACAO_CENTRO_GRAVIDADE"
REQUIRED_HEADER_PREFIX = [
    "MES_REFERENCIA", "DATA", "PERIODO_COMERCIALIZACAO", "CODIGO_PARCELA_USINA",
    "SIGLA_USINA", "FONTE_PRIMARIA", "SUBMERCADO", "TIPO_USINA", FIELD,
]
N_COLS = 36
LICENSE_ID = "CC-BY-4.0"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"
TOKEN_RE = re.compile(r"^-?[0-9]+(?:\.[0-9]{1,6})?$")
ABS_MAX_WH = 1 << 40          # sanity bound: ~1.1 TWh in one hour is impossible
MAX_BLANK_FRACTION = 0.01     # blanks are dropped and counted; above 1% is fatal
MIN_ROWS = 1_000_000
RES_COLS = ["month", "resource_name", "resource_id", "url_at_authoring", "size_bytes"]
MONTHS = [f"{y}{m:02d}" for y in (2024, 2025, 2026) for m in range(1, 13)]
MONTHS = [m for m in MONTHS if "202403" <= m <= "202610"]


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
            r["size_bytes"] = int(r["size_bytes"])
            if r["resource_name"] != f"geracao_horaria_usina_{r['month']}":
                die(f"resource naming mismatch for {r['month']}")
            rows.append(r)
    if [r["month"] for r in rows] != MONTHS:
        die("resources.tsv must list every month 202403..202610 in order")
    return rows


# --------------------------------------------------------------------------
# parsing

def wh(tok: str) -> int:
    """Exact MWh decimal text -> integer Wh (Decimal path)."""
    if not TOKEN_RE.match(tok):
        raise ValueError(f"not a plain decimal: {tok!r}")
    d = Decimal(tok) * (10 ** 6)
    if d != d.to_integral_value():
        raise ValueError(f"not on the 1 Wh lattice: {tok!r}")
    v = int(d)
    if abs(v) >= ABS_MAX_WH:
        raise ValueError(f"implausible magnitude: {tok!r}")
    return v


def open_rows(fh):
    """csv.reader over a binary stream of the uncompressed CSV."""
    text = io.TextIOWrapper(fh, encoding="latin-1", newline="")
    return csv.reader(text, delimiter=";", quotechar='"', doublequote=True, strict=True)


def parse_stream(fh, month: str, stats: dict | None = None) -> array:
    rd = open_rows(fh)
    try:
        hdr = next(rd)
    except StopIteration:
        raise ValueError("empty file")
    if len(hdr) != N_COLS or hdr[:len(REQUIRED_HEADER_PREFIX)] != REQUIRED_HEADER_PREFIX:
        raise ValueError(f"unexpected header {hdr[:10]} ({len(hdr)} cols)")
    ci = hdr.index(FIELD)
    mi = hdr.index("MES_REFERENCIA")
    out = array("q")
    rows = blanks = zeros = neg = big31 = big32 = quoted_rows = 0
    vmin = vmax = None
    for f in rd:
        rows += 1
        if len(f) != N_COLS:
            raise ValueError(f"row {rows}: {len(f)} fields, expected {N_COLS}")
        if f[mi] != month:
            raise ValueError(f"row {rows}: MES_REFERENCIA {f[mi]!r} != {month}")
        t = f[ci]
        if t == "":
            blanks += 1
            continue
        v = wh(t)
        out.append(v)
        if v == 0:
            zeros += 1
        elif v < 0:
            neg += 1
        a = abs(v)
        if a >= 1 << 31:
            big31 += 1
        if a >= 1 << 32:
            big32 += 1
        vmin = v if vmin is None or v < vmin else vmin
        vmax = v if vmax is None or v > vmax else vmax
    if rows == 0:
        raise ValueError("no data rows")
    if blanks > MAX_BLANK_FRACTION * rows:
        raise ValueError(f"{blanks} blank {FIELD} cells of {rows} rows exceeds {MAX_BLANK_FRACTION:.0%}")
    if stats is not None:
        stats.update(rows=rows, values=len(out), blanks_dropped=blanks, zeros=zeros,
                     negatives=neg, abs_ge_2_31=big31, abs_ge_2_32=big32,
                     min_wh=vmin, max_wh=vmax)
    return out


def to_le_bytes(a: array) -> bytes:
    if sys.byteorder != "little":
        a = array("q", a)
        a.byteswap()
    return a.tobytes()


# --------------------------------------------------------------------------
# selftest

def selftest() -> None:
    assert wh("320.33756") == 320337560
    assert wh("0") == 0
    assert wh("130.459087") == 130459087
    assert wh("-0.000001") == -1
    assert wh("10551.448683") == 10551448683
    assert wh("7") == 7_000_000
    for bad in ("1.0000001", "1e3", "", " 1", "1.", ".5", "+1", "1,5", "NaN", "--1"):
        try:
            wh(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted {bad!r}")
    hdr = ";".join(REQUIRED_HEADER_PREFIX + [f"C{i}" for i in range(N_COLS - len(REQUIRED_HEADER_PREFIX))])
    tail = ";" * (N_COLS - len(REQUIRED_HEADER_PREFIX))
    body = (
        f"202610;01/10/2026;001;201;FURNAS;Hidr\u00e1ulica;SUDESTE;X;130.459087{tail}\n"
        f"202610;01/10/2026;001;896708;\"SAO SIMAO\nB;x\";Solar;SE;X;0{tail}\n"
        f"202610;01/10/2026;002;5;A;B;C;D;-1.5{tail}\n"
        f"202610;01/10/2026;002;6;A;B;C;D;4294.967296{tail}\n"
    )
    data = (hdr + "\n" + body).encode("utf-8")
    st: dict = {}
    a = parse_stream(io.BytesIO(data), "202610", st)
    assert list(a) == [130459087, 0, -1500000, 4294967296], list(a)
    assert st["zeros"] == 1 and st["negatives"] == 1 and st["abs_ge_2_32"] == 1 and st["rows"] == 4
    # gzip round trip through the same path
    a2 = parse_stream(gzip.GzipFile(fileobj=io.BytesIO(gzip.compress(data))), "202610")
    assert list(a2) == list(a)
    assert to_le_bytes(array("q", [1, -1]))[:9] == b"\x01" + b"\x00" * 7 + b"\xff"
    for badbody, why in (
        (body.replace("202610;01/10/2026;002;5", "202609;01/10/2026;002;5"), "month"),
        (body.replace("-1.5", "1.2345678"), "lattice"),
        (body.replace(f";-1.5{tail}", ";-1.5"), "field count"),
    ):
        try:
            parse_stream(io.BytesIO((hdr + "\n" + badbody).encode()), "202610")
        except ValueError:
            pass
        else:
            raise AssertionError(f"accepted bad {why}")
    print("selftest ok")


# --------------------------------------------------------------------------
# download helpers

def cmd_resolve(args) -> None:
    with open(args.package, encoding="utf-8") as fh:
        pkg = json.load(fh)
    if not pkg.get("success"):
        die("package_show success != true")
    res = pkg["result"]
    if res.get("license_id") != LICENSE_ID or res.get("license_url") != LICENSE_URL:
        die(f"license changed: {res.get('license_id')!r} {res.get('license_url')!r}")
    print(f"license_id={res['license_id']} license_title={res.get('license_title')!r} license_url={res['license_url']}")
    by_name: dict = {}
    for r in res.get("resources", []):
        by_name.setdefault(r.get("name"), []).append(r)
    lines = []
    for p in read_resources(args.resources):
        cands = by_name.get(p["resource_name"], [])
        if len(cands) != 1:
            die(f"{p['resource_name']}: {len(cands)} CKAN resources with that name")
        r = cands[0]
        url = r.get("url", "")
        if not re.match(r"^https://pda-download\.ccee\.org\.br/[A-Za-z0-9_-]+/content$", url):
            die(f"{p['resource_name']}: unexpected url {url!r}")
        if (r.get("format") or "").upper() != "GZIP":
            die(f"{p['resource_name']}: format {r.get('format')!r} != GZIP")
        if r.get("id") != p["resource_id"]:
            print(f"WARNING: {p['resource_name']} CKAN id {r.get('id')} != pinned {p['resource_id']}")
        if url != p["url_at_authoring"]:
            print(f"note: {p['resource_name']} url rotated {p['url_at_authoring']} -> {url}")
        lines.append(f"{p['month']}\t{url}\t{p['size_bytes']}")
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"resolved {len(lines)} monthly resources")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def gzip_integrity(path: str) -> tuple[int, bytes]:
    """Inflate every member with CRC/ISIZE checks; return (members, head bytes)."""
    members = 0
    head = b""
    pending = False          # current member has consumed input but not ended
    with open(path, "rb") as fh:
        d = zlib.decompressobj(31)
        while True:
            chunk = fh.read(1 << 22)
            if not chunk:
                break
            while chunk:
                pending = True
                out = d.decompress(chunk)
                if len(head) < 65536:
                    head += out[:65536 - len(head)]
                if d.eof:
                    members += 1
                    pending = False
                    chunk = d.unused_data
                    d = zlib.decompressobj(31)
                else:
                    chunk = b""
    if pending or members == 0:
        raise ValueError("truncated gzip stream")
    return members, head


def cmd_validate_gz(args) -> None:
    pins = {r["month"]: r for r in read_resources(args.resources)}
    p = pins[args.month]
    size = os.path.getsize(args.gz)
    if size != p["size_bytes"]:
        die(f"{args.month}: size {size} != pinned {p['size_bytes']}")
    try:
        members, head = gzip_integrity(args.gz)
    except (zlib.error, ValueError) as e:
        die(f"{args.month}: gzip integrity failure: {e}")
    if FIELD.encode() not in head.split(b"\n", 1)[0]:
        die(f"{args.month}: gunzipped header lacks {FIELD}")
    first = head.split(b"\n", 2)[1] if head.count(b"\n") >= 2 else b""
    if not first.startswith(args.month.encode() + b";"):
        die(f"{args.month}: first row does not start with MES_REFERENCIA {args.month}")
    prov = {"month": args.month, "url": args.url, "size_bytes": size,
            "sha256": sha256_file(args.gz), "gzip_members": members}
    with open(args.provenance + ".part", "w", encoding="utf-8") as fh:
        json.dump(prov, fh, indent=1, sort_keys=True)
    os.replace(args.provenance + ".part", args.provenance)
    print(f"validated month={args.month} size={size} members={members} sha256={prov['sha256']}")


# --------------------------------------------------------------------------
# build

def cmd_build(args) -> None:
    pins = read_resources(args.resources)
    os.makedirs(os.path.join(args.samples_dir, SERIES_ID), exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    rows_out = []
    all_stats = {}
    for p in pins:
        m = p["month"]
        gz = os.path.join(args.downloads, f"geracao_horaria_usina_{m}.csv.gz")
        prov_path = os.path.join(args.downloads, "provenance", f"{m}.json")
        if not (os.path.isfile(gz) and os.path.isfile(prov_path)):
            die(f"{m}: missing download or provenance record (run download.sh)")
        with open(prov_path, encoding="utf-8") as fh:
            prov = json.load(fh)
        if os.path.getsize(gz) != p["size_bytes"] or sha256_file(gz) != prov["sha256"]:
            die(f"{m}: local file does not match its provenance record")
        st: dict = {}
        try:
            with gzip.open(gz, "rb") as fh:
                a = parse_stream(fh, m, st)
        except (ValueError, csv.Error, EOFError, OSError) as e:
            die(f"{m}: {e}")
        if len(a) < MIN_ROWS:
            die(f"{m}: only {len(a)} values")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/geracao_horaria_usina_{m}.bin"
        out_path = os.path.join(args.data_root, rel)
        blob = to_le_bytes(a)
        with open(out_path + ".part", "wb") as fh:
            fh.write(blob)
        os.replace(out_path + ".part", out_path)
        st["sha256_gz"] = prov["sha256"]
        all_stats[m] = st
        rows_out.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(blob), "value_count": len(a),
            "source_month": m, "source_resource": p["resource_name"],
            "min": st["min_wh"], "max": st["max_wh"],
        })
        print(f"month={m} rows={st['rows']} values={st['values']} blanks={st['blanks_dropped']} "
              f"zeros={st['zeros']} ({st['zeros'] / st['values']:.1%}) neg={st['negatives']} "
              f">=2^32={st['abs_ge_2_32']} min={st['min_wh']} max={st['max_wh']}")
    with open(args.index + ".part", "w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(args.index + ".part", args.index)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(all_stats, fh, indent=1, sort_keys=True)
    tot_v = sum(r["value_count"] for r in rows_out)
    tot_b = sum(r["sample_size_bytes"] for r in rows_out)
    print(f"samples={len(rows_out)} values={tot_v} bytes={tot_b}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    s = sub.add_parser("resolve")
    s.add_argument("--package", required=True)
    s.add_argument("--resources", required=True)
    s.add_argument("--out", required=True)
    s = sub.add_parser("validate-gz")
    s.add_argument("--resources", required=True)
    s.add_argument("--month", required=True)
    s.add_argument("--gz", required=True)
    s.add_argument("--provenance", required=True)
    s.add_argument("--url", required=True)
    s = sub.add_parser("build")
    for k in ("resources", "downloads", "samples-dir", "index", "stats", "data-root"):
        s.add_argument(f"--{k}", required=True)
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "resolve":
        cmd_resolve(args)
    elif args.cmd == "validate-gz":
        cmd_validate_gz(args)
    else:
        cmd_build(args)


if __name__ == "__main__":
    main()
