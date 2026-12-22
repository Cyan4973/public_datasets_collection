#!/usr/bin/env python3
"""Validation and table-derivation commands used by download.sh.

Subcommands:
  check-listing   the ScienceDB getAllUrl V6 listing contains every pinned URL
  check-datacite  DataCite record: V6, CC BY 4.0 (cc-by-4.0), expected title
  check-range     curl -D header dump ends in 206 with the exact Content-Range
  derive          parse archive tails into archives/members tables
  compare         derived tables equal the pinned tables
  plan            print the fetch plan (archive, member, start, end, total, out)
  check-prefix    decode one member's leading slice (row structure, int16, cycles)
  extract-signs   inflate the event-label members from a sign block (CRC-32 checked)
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tdha_csv  # noqa: E402
import tdha_zip  # noqa: E402

TAIL_BYTES = 65536
URL_TEMPLATE = "https://download.scidb.cn/download?fileId={file_id}&path=/V6/{archive}&fileName={archive}"
DATASET_TITLE = "Transient dataset of household appliances with Intensive switching events"
ARCHIVE_FIELDS = ["archive", "file_id", "size_bytes", "zip64", "cd_offset", "cd_size", "cd_sha256", "entries"]
MEMBER_FIELDS = [
    "archive",
    "member",
    "kind",
    "method",
    "crc32",
    "compressed_size",
    "uncompressed_size",
    "local_header_offset",
]


def read_tsv(path: str) -> list[dict]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def write_tsv(path: str, fields: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def archive_url(row: dict) -> str:
    return URL_TEMPLATE.format(file_id=row["file_id"], archive=row["archive"])


def member_kind(name: str) -> str:
    if name.endswith("/"):
        return "dir"
    base = name.rsplit("/", 1)[-1]
    if not base.endswith(".csv"):
        raise SystemExit(f"FATAL: unexpected member {name!r}")
    return "sign" if "_sign_" in base else "data"


def safe_stem(member: str) -> str:
    base = member.rsplit("/", 1)[-1]
    stem = base[:-4]
    if not all(c.isalnum() or c in "-_" for c in stem):
        raise SystemExit(f"FATAL: unsafe member name {member!r}")
    return stem


def cmd_check_listing(args) -> None:
    lines = {ln.strip() for ln in open(args.listing, encoding="utf-8", errors="replace") if ln.strip()}
    archives = read_tsv(args.archives)
    missing = [a["archive"] for a in archives if archive_url(a) not in lines]
    if missing:
        raise SystemExit(f"FATAL: V6 listing lacks pinned URLs for {missing}")
    zips = [ln for ln in lines if ln.split("fileName=")[-1].endswith(".zip")]
    if len(zips) != len(archives):
        raise SystemExit(f"FATAL: V6 listing has {len(zips)} zip URLs, pinned {len(archives)}")
    print(f"listing ok: {len(archives)} pinned archive URLs present")


def cmd_check_datacite(args) -> None:
    attrs = json.load(open(args.json))["data"]["attributes"]
    titles = [t.get("title") for t in attrs.get("titles", [])]
    if DATASET_TITLE not in titles:
        raise SystemExit(f"FATAL: DataCite titles {titles}")
    if attrs.get("version") != "V6":
        raise SystemExit(f"FATAL: DataCite version {attrs.get('version')!r} != V6")
    ids = [r.get("rightsIdentifier", "").lower() for r in attrs.get("rightsList", [])]
    if "cc-by-4.0" not in ids:
        raise SystemExit(f"FATAL: DataCite rightsList lacks cc-by-4.0: {attrs.get('rightsList')}")
    print("datacite ok: V6, cc-by-4.0")


def cmd_check_range(args) -> None:
    status, content_range = tdha_zip.parse_final_http_status(open(args.headers, errors="replace").read())
    expected = (args.start, args.end, args.total)
    if status != 206 or content_range != expected:
        raise SystemExit(f"FATAL: HTTP {status} Content-Range {content_range} != 206 {expected}")
    size = os.path.getsize(args.body)
    if size != args.end - args.start + 1:
        raise SystemExit(f"FATAL: body {size} bytes != {args.end - args.start + 1}")


def cmd_derive(args) -> None:
    archives = read_tsv(args.archives)
    out_archives, out_members = [], []
    for a in archives:
        size = int(a["size_bytes"])
        tail = open(os.path.join(args.tails_dir, a["archive"] + ".tail"), "rb").read()
        loc = tdha_zip.locate_central_directory(tail, size - len(tail), size)
        rel = loc.cd_offset - (size - len(tail))
        if rel < 0:
            raise SystemExit(f"FATAL: {a['archive']} central directory extends before the fetched tail")
        cd = tail[rel : rel + loc.cd_size]
        members = tdha_zip.parse_central_directory(cd, loc.entries)
        out_archives.append(
            {
                "archive": a["archive"],
                "file_id": a["file_id"],
                "size_bytes": size,
                "zip64": int(loc.zip64),
                "cd_offset": loc.cd_offset,
                "cd_size": loc.cd_size,
                "cd_sha256": hashlib.sha256(cd).hexdigest(),
                "entries": loc.entries,
            }
        )
        for m in members:
            kind = member_kind(m.name)
            if kind == "dir":
                if m.compressed_size or m.uncompressed_size:
                    raise SystemExit(f"FATAL: directory entry {m.name!r} has data")
                continue
            if m.method != 8:
                raise SystemExit(f"FATAL: {m.name} compression method {m.method} != 8")
            safe_stem(m.name)
            out_members.append(
                {
                    "archive": a["archive"],
                    "member": m.name,
                    "kind": kind,
                    "method": m.method,
                    "crc32": f"{m.crc32:08x}",
                    "compressed_size": m.compressed_size,
                    "uncompressed_size": m.uncompressed_size,
                    "local_header_offset": m.local_header_offset,
                }
            )
    write_tsv(args.out_archives, ARCHIVE_FIELDS, out_archives)
    write_tsv(args.out_members, MEMBER_FIELDS, out_members)
    n_data = sum(1 for m in out_members if m["kind"] == "data")
    print(f"derived {len(out_archives)} archives, {n_data} data members, {len(out_members) - n_data} sign members")


def cmd_compare(args) -> None:
    for derived, pinned in ((args.derived_archives, args.archives), (args.derived_members, args.members)):
        if open(derived).read() != open(pinned).read():
            raise SystemExit(f"FATAL: {derived} differs from pinned {pinned}")
    print("derived tables equal the pinned tables")


def cmd_plan(args) -> None:
    archives = {a["archive"]: a for a in read_tsv(args.archives)}
    members = read_tsv(args.members)
    if args.what == "prefix":
        for m in members:
            if m["kind"] != "data":
                continue
            a = archives[m["archive"]]
            start = int(m["local_header_offset"])
            end = start + tdha_csv.range_length(m["member"]) - 1
            stem = safe_stem(m["member"])
            print("\t".join([m["archive"], m["member"], str(start), str(end), a["size_bytes"], archive_url(a),
                             f"{m['archive'][:-4]}/{stem}.prefix"]))
    else:
        for name, a in archives.items():
            signs = [m for m in members if m["archive"] == name and m["kind"] == "sign"]
            if not signs:
                continue
            start = min(int(m["local_header_offset"]) for m in signs)
            end = int(a["cd_offset"]) - 1
            print("\t".join([name, str(start), str(end), a["size_bytes"], archive_url(a)]))


def cmd_check_prefix(args) -> None:
    m = next(r for r in read_tsv(args.members) if r["archive"] == args.archive and r["member"] == args.member)
    payload = open(args.file, "rb").read()
    if len(payload) != tdha_csv.range_length(m["member"]):
        raise SystemExit(f"FATAL: {args.file} has {len(payload)} bytes")
    res = tdha_csv.decode_prefix(payload, m["member"], int(m["method"]), int(m["compressed_size"]))
    print(
        f"prefix ok {m['member']}: current_cycles={res.cycles_current} voltage_cycles={res.cycles_voltage} "
        f"min={min(res.values)} max={max(res.values)} index_breaks={res.cycle_index_breaks}"
    )


def cmd_extract_signs(args) -> None:
    members = [r for r in read_tsv(args.members) if r["archive"] == args.archive and r["kind"] == "sign"]
    block = open(args.block, "rb").read()
    os.makedirs(args.out_dir, exist_ok=True)
    for m in members:
        rel = int(m["local_header_offset"]) - args.block_start
        payload = block[rel:]
        off = tdha_zip.local_data_offset(payload, m["member"], int(m["method"]))
        comp = payload[off : off + int(m["compressed_size"])]
        inflater = zlib.decompressobj(-zlib.MAX_WBITS)
        data = inflater.decompress(comp) + inflater.flush()
        if not inflater.eof or inflater.unused_data:
            raise SystemExit(f"FATAL: {m['member']} DEFLATE boundary mismatch")
        if len(data) != int(m["uncompressed_size"]) or f"{zlib.crc32(data) & 0xFFFFFFFF:08x}" != m["crc32"]:
            raise SystemExit(f"FATAL: {m['member']} size/CRC-32 mismatch")
        if not data.startswith(b'"id","Time","event"'):
            raise SystemExit(f"FATAL: {m['member']} unexpected header {data[:40]!r}")
        with open(os.path.join(args.out_dir, safe_stem(m["member"]) + ".csv"), "wb") as fh:
            fh.write(data)
    print(f"signs ok {args.archive}: {len(members)} members CRC-32 verified")


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("check-listing")
    s.add_argument("--listing", required=True)
    s.add_argument("--archives", required=True)
    s = sub.add_parser("check-datacite")
    s.add_argument("--json", required=True)
    s = sub.add_parser("check-range")
    s.add_argument("--headers", required=True)
    s.add_argument("--body", required=True)
    s.add_argument("--start", type=int, required=True)
    s.add_argument("--end", type=int, required=True)
    s.add_argument("--total", type=int, required=True)
    s = sub.add_parser("derive")
    s.add_argument("--tails-dir", required=True)
    s.add_argument("--archives", required=True)
    s.add_argument("--out-archives", required=True)
    s.add_argument("--out-members", required=True)
    s = sub.add_parser("compare")
    s.add_argument("--derived-archives", required=True)
    s.add_argument("--derived-members", required=True)
    s.add_argument("--archives", required=True)
    s.add_argument("--members", required=True)
    s = sub.add_parser("plan")
    s.add_argument("--archives", required=True)
    s.add_argument("--members", required=True)
    s.add_argument("--what", choices=["prefix", "signs"], required=True)
    s = sub.add_parser("check-prefix")
    s.add_argument("--members", required=True)
    s.add_argument("--archive", required=True)
    s.add_argument("--member", required=True)
    s.add_argument("--file", required=True)
    s = sub.add_parser("extract-signs")
    s.add_argument("--members", required=True)
    s.add_argument("--archive", required=True)
    s.add_argument("--block", required=True)
    s.add_argument("--block-start", type=int, required=True)
    s.add_argument("--out-dir", required=True)
    args = p.parse_args()
    {
        "check-listing": cmd_check_listing,
        "check-datacite": cmd_check_datacite,
        "check-range": cmd_check_range,
        "derive": cmd_derive,
        "compare": cmd_compare,
        "plan": cmd_plan,
        "check-prefix": cmd_check_prefix,
        "extract-signs": cmd_extract_signs,
    }[args.cmd](args)


if __name__ == "__main__":
    main()
