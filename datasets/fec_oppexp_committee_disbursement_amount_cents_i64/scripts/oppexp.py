#!/usr/bin/env python3
"""FEC Operating Expenditures (oppexp) TRANSACTION_AMT -> exact int64 cents.

Pure standard library. Subcommands:
  selftest                      synthetic checks of the amount parser, the
                                S3 multipart-ETag routine and the zip parser
  parse-head  --headers F       print "status size etag last_modified" of the
                                final response block of a `curl -sIL -D` dump
  validate-zip ...              semantic validation of one downloaded zip and
                                provenance record (called by download.sh)
  build ...                     emit one little-endian int64 sample per cycle

Source rows: oppexp.txt inside oppexpYY.zip, no header line, '|' separated,
25 documented columns plus an empty trailing field (26 fields per line).
Field index 13 is TRANSACTION_AMT, NUMBER(14,2) US dollars.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import struct
import sys
import zipfile
from array import array
from decimal import Decimal, InvalidOperation

DATASET_ID = "fec_oppexp_committee_disbursement_amount_cents_i64"
SERIES_ID = "oppexp_transaction_amount_cents_i64"
N_FIELDS = 26          # 25 documented columns + empty trailing field
AMT_FIELD = 13         # TRANSACTION_AMT
MEMO_FIELD = 18        # MEMO_CD
MAX_MALFORMED_FRAC = 1e-4
MAX_EMPTY_FRAC = 0.01
MIN_ROWS = 100_000
AMT_RE = re.compile(rb"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)$")
# Part sizes tried when recomputing an S3 multipart ETag. The FEC uploads
# observed: s3cmd 15 MiB parts (2004-2014), 8 MiB parts (2016-2024).
PART_SIZES_MIB = (8, 15, 16, 5, 10, 25, 32, 50, 64, 100)
CHUNK = 1 << 22


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(1)


# --------------------------------------------------------------------------
# resources / provenance

RES_COLS = ["cycle", "url", "size_bytes", "etag", "last_modified", "s3cmd_md5",
            "drift", "member", "member_crc32", "member_uncompressed_bytes"]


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
            r["cycle"] = int(r["cycle"])
            r["size_bytes"] = int(r["size_bytes"])
            r["member_uncompressed_bytes"] = int(r["member_uncompressed_bytes"])
            if r["drift"] not in ("pinned", "live"):
                die(f"bad drift flag {r['drift']}")
            r["name"] = r["url"].rsplit("/", 1)[1]
            rows.append(r)
    cycles = [r["cycle"] for r in rows]
    if cycles != list(range(2004, 2025, 2)):
        die(f"resources.tsv must list cycles 2004..2024 in order, got {cycles}")
    return rows


def file_digests(path: str) -> dict:
    """sha256, md5 and per-part md5 digests for every candidate part size."""
    sha = hashlib.sha256()
    md5 = hashlib.md5()
    parts = {mib: [[], hashlib.md5(), 0] for mib in PART_SIZES_MIB}
    with open(path, "rb") as fh:
        while True:
            buf = fh.read(1 << 20)  # 1 MiB divides every candidate part size
            if not buf:
                break
            sha.update(buf)
            md5.update(buf)
            for mib, st in parts.items():
                st[1].update(buf)
                st[2] += len(buf)
                if st[2] == mib << 20:
                    st[0].append(st[1].digest())
                    st[1] = hashlib.md5()
                    st[2] = 0
    etags = {}
    for mib, (digs, cur, n) in parts.items():
        digs = list(digs)
        if n:
            digs.append(cur.digest())
        etags[mib] = multipart_etag_from_digests(digs)
    return {"sha256": sha.hexdigest(), "md5": md5.hexdigest(), "etags": etags}


def multipart_etag_from_digests(digs: list[bytes]) -> str:
    if len(digs) == 1:
        return digs[0].hex()
    return hashlib.md5(b"".join(digs)).hexdigest() + f"-{len(digs)}"


def multipart_etag_bytes(data: bytes, part: int) -> str:
    digs = [hashlib.md5(data[i:i + part]).digest() for i in range(0, len(data), part)] or [hashlib.md5(b"").digest()]
    return multipart_etag_from_digests(digs)


# --------------------------------------------------------------------------
# amount parsing (build side: Decimal)

def amount_cents(tok: bytes) -> int:
    if not AMT_RE.match(tok):
        raise ValueError(f"non-numeric TRANSACTION_AMT token {tok!r}")
    try:
        c = Decimal(tok.decode("ascii")) * 100
    except InvalidOperation as exc:
        raise ValueError(f"bad TRANSACTION_AMT token {tok!r}") from exc
    if c != c.to_integral_value():
        raise ValueError(f"TRANSACTION_AMT {tok!r} is not a whole number of cents")
    return int(c)


def new_stats() -> dict:
    return {"lines": 0, "blank_lines": 0, "crlf_lines": 0, "malformed": 0,
            "malformed_examples": [], "empty_amount": 0, "memo_x": 0, "values": 0}


def parse_lines(fh, st: dict, out: array) -> None:
    """fh yields raw byte lines. Appends cents to out, counts in st."""
    for raw in fh:
        st["lines"] += 1
        line = raw[:-1] if raw.endswith(b"\n") else raw
        if line.endswith(b"\r"):
            st["crlf_lines"] += 1
            line = line[:-1]
        if not line.strip():
            st["blank_lines"] += 1
            continue
        f = line.split(b"|")
        if len(f) != N_FIELDS or f[N_FIELDS - 1] != b"":
            st["malformed"] += 1
            if len(st["malformed_examples"]) < 5:
                st["malformed_examples"].append(f"line {st['lines']}: {len(f)} fields: {line[:160].decode('latin-1')}")
            continue
        if f[MEMO_FIELD] == b"X":
            st["memo_x"] += 1
        tok = f[AMT_FIELD].strip(b" \t")
        if not tok:
            st["empty_amount"] += 1
            continue
        try:
            out.append(amount_cents(tok))
        except ValueError as exc:
            die(f"line {st['lines']}: {exc}")
        st["values"] += 1


def check_thresholds(label: str, st: dict) -> None:
    data = st["lines"] - st["blank_lines"]
    if data < MIN_ROWS:
        die(f"{label}: only {data} data lines (< {MIN_ROWS})")
    if st["malformed"] > MAX_MALFORMED_FRAC * data:
        die(f"{label}: {st['malformed']} malformed lines (> {MAX_MALFORMED_FRAC:%} of {data}); examples {st['malformed_examples']}")
    if st["empty_amount"] > MAX_EMPTY_FRAC * data:
        die(f"{label}: {st['empty_amount']} empty TRANSACTION_AMT (> {MAX_EMPTY_FRAC:%} of {data})")


def le_bytes(a: array) -> bytes:
    if sys.byteorder != "little":
        a = array("q", a)
        a.byteswap()
    return a.tobytes()


def sample_stats(a: array) -> dict:
    return {
        "min": min(a), "max": max(a),
        "negatives": sum(1 for v in a if v < 0),
        "zeros": sum(1 for v in a if v == 0),
        "abs_ge_2_31": sum(1 for v in a if v >= 2**31 or v < -(2**31)),
        "whole_dollar": sum(1 for v in a if v % 100 == 0),
        "distinct": len(set(a)),
    }


# --------------------------------------------------------------------------
# zip handling

def open_member(zip_path: str, res: dict):
    zf = zipfile.ZipFile(zip_path)
    infos = zf.infolist()
    if len(infos) != 1 or infos[0].filename != res["member"]:
        die(f"{zip_path}: expected single member {res['member']}, got {[i.filename for i in infos]}")
    return zf, infos[0]


def read_provenance(downloads: str, res: dict) -> dict:
    p = os.path.join(downloads, "provenance", f"{res['cycle']}.json")
    try:
        with open(p, encoding="utf-8") as fh:
            prov = json.load(fh)
    except OSError:
        die(f"missing provenance record {p}; run download.sh")
    return prov


def check_provenance(res: dict, prov: dict, zip_path: str, check_sha: bool = True) -> None:
    size = os.path.getsize(zip_path)
    if size != prov["size_bytes"]:
        die(f"{zip_path}: size {size} != provenance {prov['size_bytes']}")
    if res["drift"] == "pinned":
        for k in ("size_bytes", "etag", "member_crc32", "member_uncompressed_bytes"):
            if str(prov[k]) != str(res[k]):
                die(f"{zip_path}: provenance {k}={prov[k]} != pinned {res[k]}")
    if check_sha:
        h = hashlib.sha256()
        with open(zip_path, "rb") as fh:
            for buf in iter(lambda: fh.read(CHUNK), b""):
                h.update(buf)
        if h.hexdigest() != prov["sha256"]:
            die(f"{zip_path}: sha256 {h.hexdigest()} != provenance {prov['sha256']}")


# --------------------------------------------------------------------------
# subcommands

def cmd_parse_head(args) -> int:
    text = open(args.headers, encoding="latin-1").read().replace("\r", "")
    blocks = [b for b in text.split("\n\n") if b.strip()]
    # drop proxy "HTTP/1.1 200 Connection established" blocks
    blocks = [b for b in blocks if "connection established" not in b.splitlines()[0].lower()]
    if not blocks:
        die("no HTTP response block in HEAD output")
    last = blocks[-1].splitlines()
    status = last[0].split()[1] if len(last[0].split()) > 1 else "?"
    hdr = {}
    for ln in last[1:]:
        if ":" in ln:
            k, v = ln.split(":", 1)
            hdr[k.strip().lower()] = v.strip()
    etag = hdr.get("etag", "").strip('"')
    size = hdr.get("content-length", "")
    lm = hdr.get("last-modified", "")
    if status != "200" or not etag or not size.isdigit():
        die(f"bad HEAD response status={status} etag={etag!r} size={size!r}")
    print(f"{status}\t{size}\t{etag}\t{lm}")
    return 0


def cmd_validate_zip(args) -> int:
    res = {r["cycle"]: r for r in read_resources(args.resources)}[args.cycle]
    size = os.path.getsize(args.zip)
    if size != args.size:
        die(f"{args.zip}: size {size} != expected {args.size}")
    if res["drift"] == "pinned" and (args.size != res["size_bytes"] or args.etag != res["etag"]):
        die(f"cycle {args.cycle}: served size/etag {args.size}/{args.etag} != pinned {res['size_bytes']}/{res['etag']} (upstream re-published; re-pin deliberately)")
    dig = file_digests(args.zip)
    matched = [mib for mib, e in dig["etags"].items() if e == args.etag]
    if not matched:
        die(f"{args.zip}: no part size reproduces ETag {args.etag} (computed {dig['etags']})")
    if res["s3cmd_md5"] != "-" and dig["md5"] != res["s3cmd_md5"]:
        die(f"{args.zip}: md5 {dig['md5']} != pinned s3cmd md5 {res['s3cmd_md5']}")
    zf, info = open_member(args.zip, res)
    if info.compress_type != zipfile.ZIP_DEFLATED:
        die(f"{args.zip}: member compression {info.compress_type} != deflate")
    crc = f"{info.CRC:08x}"
    if res["drift"] == "pinned" and (crc != res["member_crc32"] or info.file_size != res["member_uncompressed_bytes"]):
        die(f"{args.zip}: member crc/size {crc}/{info.file_size} != pinned {res['member_crc32']}/{res['member_uncompressed_bytes']}")
    # full re-inflate: zipfile verifies CRC-32 at EOF; check row shape on the way
    st = new_stats()
    sink = array("q")
    with zf.open(info) as raw:
        parse_lines(io.BufferedReader(raw, CHUNK), st, sink)
    zf.close()
    check_thresholds(f"cycle {args.cycle}", st)
    prov = {
        "cycle": args.cycle, "url": res["url"], "drift": res["drift"],
        "size_bytes": size, "etag": args.etag, "last_modified": args.last_modified,
        "etag_part_size_mib": matched[0], "md5": dig["md5"], "sha256": dig["sha256"],
        "member": info.filename, "member_crc32": crc, "member_uncompressed_bytes": info.file_size,
        "fetched_at": args.fetched_at, "data_lines": st["lines"] - st["blank_lines"],
        "malformed": st["malformed"], "empty_amount": st["empty_amount"],
    }
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(prov, fh, indent=1, sort_keys=True)
    os.replace(tmp, args.out)
    print(f"validated cycle={args.cycle} bytes={size} etag={args.etag} part_mib={matched[0]} md5={dig['md5']} "
          f"member_crc32={crc} lines={st['lines']} values={st['values']} empty={st['empty_amount']} malformed={st['malformed']}")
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
        if not os.path.isfile(zpath):
            die(f"missing {zpath}; run download.sh")
        prov = read_provenance(args.downloads, res)
        check_provenance(res, prov, zpath)
        zf, info = open_member(zpath, res)
        if f"{info.CRC:08x}" != prov["member_crc32"]:
            die(f"{zpath}: member crc differs from provenance")
        st = new_stats()
        vals = array("q")
        with zf.open(info) as raw:
            parse_lines(io.BufferedReader(raw, CHUNK), st, vals)
        zf.close()
        label = f"cycle {res['cycle']}"
        check_thresholds(label, st)
        if len(vals) != st["values"]:
            die(f"{label}: value count mismatch")
        data = le_bytes(vals)
        name = f"oppexp_{res['cycle']}.bin"
        out = os.path.join(sdir, name)
        with open(out + ".tmp", "wb") as fh:
            fh.write(data)
        os.replace(out + ".tmp", out)
        ss = sample_stats(vals)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, args.data_root),
            "numeric_kind": "int", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(data), "value_count": len(vals),
            "cycle": res["cycle"], "source_url": res["url"], "source_etag": prov["etag"],
            "source_last_modified": prov["last_modified"], "source_sha256": prov["sha256"],
            "source_drift": res["drift"], "data_lines": st["lines"] - st["blank_lines"],
            "blank_lines": st["blank_lines"], "malformed": st["malformed"],
            "empty_amount": st["empty_amount"], "memo_x_rows": st["memo_x"],
            "sha256": hashlib.sha256(data).hexdigest(), **ss,
        }
        rows.append(row)
        all_stats[str(res["cycle"])] = {**st, **ss, "source_etag": prov["etag"]}
        print(f"{label}: lines={st['lines']} values={len(vals)} empty={st['empty_amount']} malformed={st['malformed']} "
              f"memo_x={st['memo_x']} min={ss['min']} max={ss['max']} neg={ss['negatives']} "
              f"abs>=2^31={ss['abs_ge_2_31']} distinct={ss['distinct']} bytes={len(data)}", flush=True)
    with open(args.index + ".tmp", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(args.index + ".tmp", args.index)
    with open(args.stats + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(all_stats, fh, indent=1, sort_keys=True)
    os.replace(args.stats + ".tmp", args.stats)
    tv = sum(r["value_count"] for r in rows)
    tb = sum(r["sample_size_bytes"] for r in rows)
    print(f"samples={len(rows)} total_values={tv} total_bytes={tb} "
          f"abs_ge_2_31_total={sum(r['abs_ge_2_31'] for r in rows)} empty_total={sum(r['empty_amount'] for r in rows)} "
          f"malformed_total={sum(r['malformed'] for r in rows)}")
    return 0


def cmd_selftest(_args) -> int:
    # amount parser
    cases = {b"512.34": 51234, b"75": 7500, b"-40000": -4000000, b".5": 50, b"12.3": 1230,
             b"0": 0, b"-0.01": -1, b"94880000.00": 9488000000, b"+3.10": 310, b"7.": 700}
    for tok, want in cases.items():
        got = amount_cents(tok)
        assert got == want, (tok, got, want)
    for bad in (b"1.234", b"1e5", b"abc", b"1,000.00", b"--1", b"."):
        try:
            amount_cents(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted bad token {bad!r}")
    # multipart etag: streamed routine == direct definition
    import tempfile
    blob = bytes((i * 131 + 7) % 251 for i in range(int(8.5 * (1 << 20))))
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "b.bin")
        with open(p, "wb") as fh:
            fh.write(blob)
        dig = file_digests(p)
        assert dig["md5"] == hashlib.md5(blob).hexdigest()
        assert dig["etags"][8] == multipart_etag_bytes(blob, 8 << 20) and dig["etags"][8].endswith("-2")
        assert dig["etags"][15] == hashlib.md5(blob).hexdigest()  # single part -> plain md5
        # synthetic zip round trip through parse_lines
        rows = [
            b"C001|N|2020|Q1|1|17|F3|SB|A B|X|VA|1|01/02/2020|512.34||P|||||ORG|1|2|T1||",
            b"C001|A|2020|Q1|1|17|F3|SB|A B|X|VA|1|01/02/2020|-75||P|||X||IND|1|2|T2||",
            b"",
            b"C001|N|2020|Q1|1|17|F3|SB|A B|X|VA|1|01/02/2020|||P|||||ORG|1|2|T3||",
            b"C001|N|2020|Q1|1|17|F3|SB|A B|X|VA|1|01/02/2020|94880000.00||P|||||ORG|1|2|T4||\r",
            b"C001|N|2020|Q1|1|17|F3|SB|broken line",
            b"C001|N|2020|Q1|1|17|F3|SB|A \xe9|X|VA|1|01/02/2020|.5||P|||||ORG|1|2|T5||",
        ]
        payload = b"\n".join(rows) + b"\n"
        zp = os.path.join(td, "t.zip")
        with zipfile.ZipFile(zp, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("oppexp.txt", payload)
        zf, info = open_member(zp, {"member": "oppexp.txt"})
        st = new_stats()
        out = array("q")
        with zf.open(info) as raw:
            parse_lines(io.BufferedReader(raw, CHUNK), st, out)
        zf.close()
        assert list(out) == [51234, -7500, 9488000000, 50], list(out)
        assert st["blank_lines"] == 1 and st["empty_amount"] == 1 and st["malformed"] == 1, st
        assert st["crlf_lines"] == 1 and st["memo_x"] == 1 and st["lines"] == 7, st
        assert le_bytes(out)[:8] == struct.pack("<q", 51234)
    # parse-head on a proxied redirect dump
    with tempfile.TemporaryDirectory() as td:
        hp = os.path.join(td, "h.txt")
        with open(hp, "w") as fh:
            fh.write("HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 302 \r\ncontent-length: 138\r\nlocation: x\r\n\r\n"
                     "HTTP/1.1 200 Connection established\r\n\r\nHTTP/2 200 \r\netag: \"ab-2\"\r\ncontent-length: 99\r\n"
                     "last-modified: Sun, 20 Dec 2026 19:07:06 GMT\r\n\r\n")
        import contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_parse_head(argparse.Namespace(headers=hp))
        assert buf.getvalue().strip().split("\t") == ["200", "99", "ab-2", "Sun, 20 Dec 2026 19:07:06 GMT"], buf.getvalue()
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("parse-head")
    p.add_argument("--headers", required=True)
    p = sub.add_parser("validate-zip")
    p.add_argument("--resources", required=True)
    p.add_argument("--cycle", type=int, required=True)
    p.add_argument("--zip", required=True)
    p.add_argument("--size", type=int, required=True)
    p.add_argument("--etag", required=True)
    p.add_argument("--last-modified", required=True)
    p.add_argument("--fetched-at", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("build")
    for a in ("--resources", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(a, required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "parse-head": cmd_parse_head,
            "validate-zip": cmd_validate_zip, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
