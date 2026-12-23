#!/usr/bin/env python3
"""ZIP64 helpers for range-extracting mic1 FLAC members from VCTK-Corpus-0.92.zip.

Pure standard library, no network access. discover.sh and download.sh fetch
the bytes with curl, then call this helper to parse and validate them.

Subcommands
  centraldir  parse the ZIP64 end records and the central directory from the
              tail range (pinned entry count, size and offset)
  select      apply the deterministic per-speaker mic1 selection rule
  pin         combine the selection with fetched local-header/head probes
              -> sources.tsv (data offset, range end, STREAMINFO fields)
  check       compare a freshly derived selection with the pinned sources.tsv
  cached      exit 0 if an inflated FLAC already matches the pinned size/CRC32
  member      validate one fetched member range and write the inflated FLAC:
              local header vs pin, raw DEFLATE ending exactly at range end,
              CRC32 + size, FLAC profile/vendor/total_samples/MD5 vs pin
"""
from __future__ import annotations

import argparse
import csv
import re
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flacres  # noqa: E402

ARCHIVE_BYTES = 11747302977
ARCHIVE_ENTRIES = 133135
CD_SIZE = 12911688
CD_OFFSET = 11734391133
EXPECTED_SPEAKERS = 110
EXPECTED_MIC1 = 44455
MIC_RE = re.compile(r"^wav48_silence_trimmed/((?:p|s)\d+)/\1_(\d{3})_mic([12])\.flac$")
CD_FIELDS = ["member", "method", "flags", "crc32", "csize", "usize", "lho"]
SEL_FIELDS = ["speaker", "member", "lho", "csize", "usize", "crc32"]
PIN_FIELDS = SEL_FIELDS + ["data_offset", "range_end", "range_bytes", "total_samples", "streaminfo_md5"]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def parse_central_directory(tail: bytes, archive_bytes: int) -> list:
    base = archive_bytes - len(tail)
    i = tail.rfind(b"PK\x05\x06")
    if i < 0:
        fail("no end-of-central-directory record in tail")
    k = tail.rfind(b"PK\x06\x07", 0, i)
    if k < 0:
        fail("no ZIP64 end-of-central-directory locator")
    (_sig, _disk, z64_off, _ndisks) = struct.unpack("<IIQI", tail[k:k + 20])
    j = z64_off - base
    if j < 0 or tail[j:j + 4] != b"PK\x06\x06":
        fail("ZIP64 end-of-central-directory record not where the locator says")
    (_sig, _rsize, _vm, _vn, _disk, _cddisk, n_disk, n_total, cd_size, cd_off) = struct.unpack("<IQHHIIQQQQ", tail[j:j + 56])
    if (n_disk, n_total, cd_size, cd_off) != (ARCHIVE_ENTRIES, ARCHIVE_ENTRIES, CD_SIZE, CD_OFFSET):
        fail(f"ZIP64 EOCD changed: entries={n_total} cd_size={cd_size} cd_offset={cd_off}")
    p = cd_off - base
    if p < 0 or p + cd_size > len(tail):
        fail("central directory not contained in tail range")
    entries = []
    for _ in range(n_total):
        (sig, _vm, _vn, flags, method, _mt, _md, crc, csize, usize, nl, el, cl, _dn, _ia, _ea, lho) = struct.unpack(
            "<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        if sig != 0x02014B50:
            fail(f"bad central directory signature at {base + p}")
        name = tail[p + 46:p + 46 + nl].decode("utf-8")
        extra = tail[p + 46 + nl:p + 46 + nl + el]
        q = 0
        while q + 4 <= len(extra):
            hid, hl = struct.unpack("<HH", extra[q:q + 4])
            data = extra[q + 4:q + 4 + hl]
            if hid == 1:  # ZIP64 extended information, fields present only when saturated
                r = 0
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack("<Q", data[r:r + 8])[0]
                    r += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack("<Q", data[r:r + 8])[0]
                    r += 8
                if lho == 0xFFFFFFFF:
                    lho = struct.unpack("<Q", data[r:r + 8])[0]
                    r += 8
            q += 4 + hl
        entries.append({"member": name, "method": method, "flags": flags, "crc32": crc,
                        "csize": csize, "usize": usize, "lho": lho})
        p += 46 + nl + el + cl
    if p != cd_off - base + cd_size:
        fail("central directory length mismatch")
    return entries


def read_tsv(path: Path) -> list:
    with path.open(encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def write_tsv(path: Path, fields: list, rows: list) -> None:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row[k] for k in fields})


def select(entries: list, per_speaker: int) -> list:
    """Per speaker (sorted by id), take per_speaker mic1 files evenly spaced
    over the name-sorted mic1 list: index floor((2i+1) n / (2 per_speaker))."""
    mic1: dict = {}
    for e in entries:
        m = MIC_RE.match(e["member"])
        if m and m.group(3) == "1":
            mic1.setdefault(m.group(1), []).append(e)
    total = sum(len(v) for v in mic1.values())
    if len(mic1) != EXPECTED_SPEAKERS or total != EXPECTED_MIC1:
        fail(f"expected {EXPECTED_SPEAKERS} speakers / {EXPECTED_MIC1} mic1 files, found {len(mic1)} / {total}")
    out = []
    for spk in sorted(mic1):
        files = sorted(mic1[spk], key=lambda e: e["member"])
        n = len(files)
        if n < per_speaker:
            fail(f"speaker {spk} has only {n} mic1 files")
        for i in range(per_speaker):
            e = files[((2 * i + 1) * n) // (2 * per_speaker)]
            if int(e["method"]) != 8 or int(e["flags"]) & 0x8:
                fail(f"unexpected method/flags for {e['member']}")
            out.append(dict(e, speaker=spk))
    return out


def local_header(buf: bytes, member: str):
    """Return (header_length, crc32, csize, usize, flags) after checking name/method."""
    if len(buf) < 30:
        fail(f"short local header for {member}")
    sig, _ver, flags, method, _mt, _md, crc, cs, us, nl, el = struct.unpack("<IHHHHHIIIHH", buf[:30])
    if sig != 0x04034B50:
        fail(f"bad local header signature for {member}")
    if method != 8:
        fail(f"local header method {method} for {member}")
    if len(buf) < 30 + nl + el:
        fail(f"local header truncated for {member}")
    name = buf[30:30 + nl].decode("utf-8")
    if name != member:
        fail(f"local header name {name!r} != {member!r}")
    return 30 + nl + el, crc, cs, us, flags


def cmd_centraldir(args) -> None:
    entries = parse_central_directory(Path(args.tail).read_bytes(), args.archive_bytes)
    write_tsv(Path(args.out), CD_FIELDS, entries)
    print(f"centraldir=ok entries={len(entries)}")


def cmd_select(args) -> None:
    rows = select(read_tsv(Path(args.cd)), args.per_speaker)
    write_tsv(Path(args.out), SEL_FIELDS, rows)
    print(f"select=ok members={len(rows)} speakers={len({r['speaker'] for r in rows})} "
          f"csize_total={sum(int(r['csize']) for r in rows)}")


def head_path(heads_dir: Path, member: str) -> Path:
    return heads_dir / (member.split("/")[-1] + ".head")


def cmd_pin(args) -> None:
    rows = read_tsv(Path(args.selection))
    out = []
    for r in rows:
        buf = head_path(Path(args.heads_dir), r["member"]).read_bytes()
        hlen, crc, _cs, _us, flags = local_header(buf, r["member"])
        if flags & 0x8 or crc != int(r["crc32"]):
            fail(f"local header crc/flags disagree for {r['member']}")
        inflater = zlib.decompressobj(-15)
        prefix = inflater.decompress(buf[hlen:])
        info = flacres.read_metadata(prefix)
        flacres.check_profile(info)
        lho = int(r["lho"])
        data_offset = lho + hlen
        range_end = data_offset + int(r["csize"]) - 1
        out.append(dict(r, data_offset=data_offset, range_end=range_end, range_bytes=range_end - lho + 1,
                        total_samples=info["total_samples"], streaminfo_md5=info["md5"]))
    write_tsv(Path(args.out), PIN_FIELDS, out)
    print(f"pin=ok members={len(out)} range_bytes={sum(int(r['range_bytes']) for r in out)} "
          f"total_samples={sum(int(r['total_samples']) for r in out)}")


def cmd_check(args) -> None:
    derived = read_tsv(Path(args.selection))
    pinned = read_tsv(Path(args.pinned))
    a = [tuple(str(r[k]) for k in SEL_FIELDS) for r in derived]
    b = [tuple(str(r[k]) for k in SEL_FIELDS) for r in pinned]
    if a != b:
        diff = next((x, y) for x, y in zip(a + [None], b + [None]) if x != y)
        fail(f"derived selection differs from pinned sources.tsv: derived={len(a)} pinned={len(b)} first_diff={diff}")
    print(f"selection=ok members={len(a)}")


def validate_member(range_file: Path, r: dict) -> bytes:
    raw = range_file.read_bytes()
    if len(raw) != int(r["range_bytes"]):
        fail(f"{r['member']}: range file {len(raw)} B != pinned {r['range_bytes']} B")
    hlen, crc, _cs, _us, flags = local_header(raw[:1024], r["member"])
    if int(r["lho"]) + hlen != int(r["data_offset"]):
        fail(f"{r['member']}: data offset changed")
    if flags & 0x8 or crc != int(r["crc32"]):
        fail(f"{r['member']}: local crc/flags disagree with central directory")
    inflater = zlib.decompressobj(-15)
    data = inflater.decompress(raw[hlen:]) + inflater.flush()
    if not inflater.eof:
        fail(f"{r['member']}: DEFLATE stream truncated")
    if inflater.unused_data:
        fail(f"{r['member']}: DEFLATE stream ends before range end")
    if len(data) != int(r["usize"]) or zlib.crc32(data) != int(r["crc32"]):
        fail(f"{r['member']}: inflated size/CRC32 {len(data)}/{zlib.crc32(data):08x} != pinned "
             f"{r['usize']}/{int(r['crc32']):08x}")
    try:
        info = flacres.read_metadata(data)
        flacres.check_profile(info)
    except flacres.FlacError as exc:
        fail(f"{r['member']}: {exc}")
    if info["total_samples"] != int(r["total_samples"]) or info["md5"] != r["streaminfo_md5"]:
        fail(f"{r['member']}: STREAMINFO total_samples/MD5 differ from pin")
    return data


def cmd_member(args) -> None:
    pinned = {r["member"]: r for r in read_tsv(Path(args.pinned))}
    r = pinned.get(args.member)
    if r is None:
        fail(f"{args.member} not pinned")
    data = validate_member(Path(args.range_file), r)
    out = Path(args.out_flac)
    tmp = out.with_name(out.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(out)
    print(f"member=ok {args.member} flac_bytes={len(data)} crc32={int(r['crc32']):08x}")


def cmd_cached(args) -> None:
    """Exit 0 if an already-inflated FLAC matches the pinned size and CRC32."""
    pinned = {r["member"]: r for r in read_tsv(Path(args.pinned))}
    r = pinned[args.member]
    p = Path(args.flac)
    if not p.is_file():
        sys.exit(1)
    data = p.read_bytes()
    sys.exit(0 if len(data) == int(r["usize"]) and zlib.crc32(data) == int(r["crc32"]) else 1)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("centraldir")
    p.add_argument("--tail", required=True)
    p.add_argument("--archive-bytes", type=int, default=ARCHIVE_BYTES)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_centraldir)
    p = sub.add_parser("select")
    p.add_argument("--cd", required=True)
    p.add_argument("--per-speaker", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_select)
    p = sub.add_parser("pin")
    p.add_argument("--selection", required=True)
    p.add_argument("--heads-dir", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_pin)
    p = sub.add_parser("check")
    p.add_argument("--selection", required=True)
    p.add_argument("--pinned", required=True)
    p.set_defaults(func=cmd_check)
    p = sub.add_parser("member")
    p.add_argument("--range-file", required=True)
    p.add_argument("--member", required=True)
    p.add_argument("--pinned", required=True)
    p.add_argument("--out-flac", required=True)
    p.set_defaults(func=cmd_member)
    p = sub.add_parser("cached")
    p.add_argument("--flac", required=True)
    p.add_argument("--member", required=True)
    p.add_argument("--pinned", required=True)
    p.set_defaults(func=cmd_cached)
    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
