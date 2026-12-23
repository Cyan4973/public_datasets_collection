#!/usr/bin/env python3
"""Validators called by download.sh (no network I/O here; curl does that).

  study    <study.json>                         accession, DOI, CC BY 4.0, FLIM
  filelist <submission-file.json> <selection>   every selected file listed with pinned size/attrs
  range    <headers> <start> <end> <total> <chunk>  HTTP 206 + exact Content-Range, body
           not zero-filled (the EBI front end occasionally serves zero-filled 206 bodies)
  sdt      <range_file> <selection> <file_name> semantic check of a fetched block-0 prefix:
           header/regime, pinned layout, PKZIP member CRC32 + size after inflate;
           prints the SHA-256 of the range file
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sdt_layout import EXPECTED_BLOCK_LENGTH, parse_header, regime_errors  # noqa: E402

PREFIX = "sperm_FLIM/in_vivo/NADH/1_raw/"


def read_selection(path: str) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader((l for l in fh if not l.startswith("#")), delimiter="\t"))


def fail(msg: str) -> None:
    raise SystemExit(f"INVALID: {msg}")


def cmd_study(path: str) -> None:
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    if d.get("accno") != "S-BIAD1085":
        fail("accession")
    top = {a["name"]: a.get("value") for a in d.get("attributes", [])}
    if top.get("DOI") != "10.6019/S-BIAD1085":
        fail("DOI")
    sec = {a["name"]: a.get("value") for a in d["section"].get("attributes", [])}
    if sec.get("License") != "CC BY 4.0":
        fail(f"license {sec.get('License')!r}")
    if "FLIM" not in json.dumps(d):
        fail("imaging method")
    print(f"study_ok accno=S-BIAD1085 license={sec['License']} title={sec.get('Title', '')[:80]!r}")


def cmd_filelist(path: str, sel_path: str) -> None:
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    by_path = {e["path"]: e for e in entries if e.get("type") == "file"}
    n_pop = sum(1 for p, e in by_path.items() if p.startswith(PREFIX) and p.endswith(".sdt"))
    if n_pop != 311:
        fail(f"expected 311 in-vivo NADH raw .sdt files, found {n_pop}")
    for row in read_selection(sel_path):
        e = by_path.get(PREFIX + row["file_name"])
        if e is None:
            fail(f"{row['file_name']} not listed")
        a = {x["name"]: x.get("value") for x in e.get("attributes", [])}
        if int(e["size"]) != int(row["file_size"]):
            fail(f"{row['file_name']} size {e['size']} != {row['file_size']}")
        want = {"image_type": "FLIM raw", "environment": "in vivo", "fluorophore": "NADH", "magn": "low",
                "anonym_fly_id": row["anonym_fly_id"]}
        for k, v in want.items():
            if a.get(k) != v:
                fail(f"{row['file_name']} attribute {k}={a.get(k)!r} != {v!r}")
    print(f"filelist_ok entries={len(entries)} in_vivo_nadh_raw={n_pop}")


def cmd_range(headers: str, start: str, end: str, total: str, chunk: str) -> None:
    txt = Path(headers).read_text(encoding="latin-1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", txt) if b.strip()]
    last = [b for b in blocks if re.match(r"HTTP/\S+ \d{3}", b) and not re.match(r"HTTP/\S+ 200 Connection", b)][-1]
    status = int(last.split()[1])
    if status != 206:
        fail(f"status {status}")
    m = re.search(r"(?im)^content-range:\s*bytes (\d+)-(\d+)/(\d+)", last)
    if not m or (m.group(1), m.group(2), m.group(3)) != (start, end, total):
        fail(f"content-range {m.groups() if m else None} != {(start, end, total)}")
    body = Path(chunk).read_bytes()
    if len(body) != int(end) - int(start) + 1:
        fail(f"body length {len(body)}")
    if body.count(0) == len(body):
        fail("zero-filled body")


def cmd_sdt(range_file: str, sel_path: str, file_name: str) -> None:
    row = next((r for r in read_selection(sel_path) if r["file_name"] == file_name), None)
    if row is None:
        fail(f"{file_name} not in selection")
    buf = Path(range_file).read_bytes()
    if len(buf) != int(row["block0_end"]):
        fail(f"range length {len(buf)} != {row['block0_end']}")
    h = parse_header(buf)
    errs = regime_errors(h)
    if errs:
        fail(f"{file_name}: {'; '.join(errs)}")
    pk = h["pk"]
    if (pk["payload_offset"], pk["compressed_size"], f"{pk['crc32']:08x}") != (
            int(row["pk_payload_offset"]), int(row["pk_compressed_size"]), row["pk_crc32"]):
        fail(f"{file_name}: PK member differs from pinned selection row")
    d = zlib.decompressobj(-15)
    view = memoryview(buf)[pk["payload_offset"]: pk["payload_offset"] + pk["compressed_size"]]
    crc, size = 0, 0
    step = 1 << 22
    for i in range(0, len(view), step):
        out = d.decompress(view[i:i + step])
        crc = zlib.crc32(out, crc)
        size += len(out)
    out = d.flush()
    crc = zlib.crc32(out, crc)
    size += len(out)
    if not d.eof or size != EXPECTED_BLOCK_LENGTH or crc != pk["crc32"]:
        fail(f"{file_name}: inflate eof={d.eof} size={size} crc={crc:08x} pinned={pk['crc32']:08x}")
    sha = hashlib.sha256(buf).hexdigest()
    if row["range_sha256"] not in ("-", sha):
        fail(f"{file_name}: range SHA-256 {sha} != pinned {row['range_sha256']}")
    print(sha)


def main() -> int:
    cmd, args = sys.argv[1], sys.argv[2:]
    {"study": cmd_study, "filelist": cmd_filelist, "range": cmd_range, "sdt": cmd_sdt}[cmd](*args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
