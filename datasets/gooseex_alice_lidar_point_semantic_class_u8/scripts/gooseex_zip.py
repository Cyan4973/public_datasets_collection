#!/usr/bin/env python3
"""ZIP helpers for range-fetching GOOSE-Ex 3D ALICE label members.

Pure standard library. The GOOSE-Ex 3D archives are big (train 9.5 GB, val
853 MB), so the recipe never downloads them whole. For each archive it fetches
the tail (central directory plus end records; the train archive needs the ZIP64
end record/locator), re-derives the pinned selection, then range-fetches only
the selected deflated (method 8) ALICE `*_goose.label` members and the small
LICENSE / CHANGELOG / goose_label_mapping.csv members.

A member's byte range is [its local-header offset, next member's offset - 1]
(or the central-directory offset for the last member). No member uses a data
descriptor (flag bit 3), so that range must hold exactly the 30-byte local
header, the local name, the LOCAL extra field (28 bytes here, against 24 in the
central directory: it is read from the local header, never reused from the
central record) and the compressed data.

Sub-commands:
  select          derive sources.tsv from the two tail fetches
  check-tail      validate tail fetches against pinned constants and sources.tsv
  plan            print the member range fetches still needed (resume support)
  extract         validate one member range fetch and store its payload
  check-payloads  check every stored label payload (size, inflate, CRC32, classes)
  self-test       exercise the parsers on synthetic archives
"""
from __future__ import annotations

import argparse
import bisect
import csv
import io
import re
import struct
import sys
import zlib
from pathlib import Path

ARCHIVES = {
    "train": {
        "url": "https://goose-dataset.de/storage/gooseEx_3d_train.zip",
        "bytes": 9_490_330_615,
        "etag": '"671b8199-235aaf3f7"',
        "cd_offset": 9_488_875_664,
        "cd_size": 1_454_853,
        "entries": 8_016,
        "alice_labels": 2_164,
    },
    "val": {
        "url": "https://goose-dataset.de/storage/gooseEx_3d_val.zip",
        "bytes": 853_249_779,
        "etag": '"671b8112-32db8ef3"',
        "cd_offset": 853_106_477,
        "cd_size": 143_280,
        "entries": 834,
        "alice_labels": 192,
    },
}
SPLITS = ("train", "val")
# Metadata members (identical CRC32 in both archives); fetched from the val archive.
META_SPLIT = "val"
META_MEMBERS = {
    "LICENSE": (20_138, 0xAE93_DC2C),
    "CHANGELOG": (68, 0x0FBB_96C3),
    "goose_label_mapping.csv": (1_427, 0xCC25_06CF),
}
LICENSE_FIRST_LINE = "Attribution-ShareAlike 4.0 International"
CHANGELOG_NEEDLE = "This version of the GOOSE-Ex 3D Dataset was uploaded on 2024-10-25."
MAPPING_HEADER = "class_name,label_key,has_instance,hex"
NUM_CLASSES = 64
STRIDE = 4  # keep frame-order indices 0, 4, 8, ... of every ALICE sequence
MEMBER_RE = re.compile(
    r"^gooseEx_3d_(?P<split>train|val)/labels/(?P=split)/(?P<scenario>alice_scenario\d{2})/"
    r"(?P=scenario)_(?P<sequence>sequence\d{2})_(?P<frame>\d{4})_(?P<ts>\d{19})_goose\.label$"
)
SOURCES_FIELDS = [
    "split",
    "scenario",
    "sequence",
    "frame",
    "timestamp_ns",
    "member_name",
    "local_header_offset",
    "range_start",
    "range_end",
    "compressed_bytes",
    "uncompressed_bytes",
    "crc32",
    "point_count",
]
SOURCES_INT_FIELDS = (
    "local_header_offset",
    "range_start",
    "range_end",
    "compressed_bytes",
    "uncompressed_bytes",
    "point_count",
)

LOCAL_HEADER = struct.Struct("<IHHHHHIIIHH")
CENTRAL_HEADER = struct.Struct("<IHHHHHHIIIHHHHHII")
EOCD = struct.Struct("<IHHHHIIH")


# ---------------------------------------------------------------- ZIP parsing
def parse_zip64_extra(extra: bytes, usize: int, csize: int, offset: int) -> tuple[int, int, int]:
    """Resolve 0xFFFFFFFF placeholders from a ZIP64 extended-information field.

    The 8-byte values appear in the order uncompressed size, compressed size,
    local-header offset, and only for fields whose 32-bit value is 0xFFFFFFFF.
    """
    pos = 0
    while pos + 4 <= len(extra):
        header_id, size = struct.unpack_from("<HH", extra, pos)
        body = extra[pos + 4 : pos + 4 + size]
        if len(body) != size:
            raise ValueError("truncated ZIP extra field")
        if header_id == 0x0001:
            cursor = 0

            def take() -> int:
                nonlocal cursor
                if cursor + 8 > len(body):
                    raise ValueError("ZIP64 extra field too short")
                (value,) = struct.unpack_from("<Q", body, cursor)
                cursor += 8
                return value

            if usize == 0xFFFFFFFF:
                usize = take()
            if csize == 0xFFFFFFFF:
                csize = take()
            if offset == 0xFFFFFFFF:
                offset = take()
            return usize, csize, offset
        pos += 4 + size
    if 0xFFFFFFFF in (usize, csize, offset):
        raise ValueError("ZIP64 placeholder without a ZIP64 extra field")
    return usize, csize, offset


def parse_central_directory(buf: bytes, buf_start: int, cd_offset: int, cd_size: int, count: int) -> list[dict]:
    pos = cd_offset - buf_start
    end = pos + cd_size
    if pos < 0 or end > len(buf):
        raise ValueError("central directory not inside the fetched buffer")
    entries = []
    while pos < end:
        fields = CENTRAL_HEADER.unpack_from(buf, pos)
        if fields[0] != 0x02014B50:
            raise ValueError(f"bad central-directory signature at buffer offset {pos}")
        (_, _, _, flags, method, _, _, crc, csize, usize, nlen, xlen, clen, _, _, _, lho) = fields
        name = buf[pos + 46 : pos + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        extra = buf[pos + 46 + nlen : pos + 46 + nlen + xlen]
        usize, csize, lho = parse_zip64_extra(extra, usize, csize, lho)
        entries.append(
            {"name": name, "flags": flags, "method": method, "crc32": crc, "csize": csize, "usize": usize, "offset": lho}
        )
        pos += 46 + nlen + xlen + clen
    if pos != end or len(entries) != count:
        raise ValueError(f"central directory size/count mismatch: parsed {len(entries)} of {count}")
    return entries


def parse_tail(buf: bytes, buf_start: int, archive_bytes: int) -> tuple[list[dict], int, int]:
    """Locate the EOCD (and ZIP64 end record if needed) in a tail buffer and parse the directory."""
    if buf_start + len(buf) != archive_bytes:
        raise ValueError("tail buffer does not end at the archive end")
    eocd_pos = buf.rfind(b"PK\x05\x06")
    if eocd_pos < 0:
        raise ValueError("no end-of-central-directory record")
    _, disk, cd_disk, n_disk, n_total, cd_size, cd_offset, comment_len = EOCD.unpack_from(buf, eocd_pos)
    if eocd_pos + 22 + comment_len != len(buf) or disk != 0 or cd_disk != 0 or n_disk != n_total:
        raise ValueError("unexpected EOCD layout")
    if 0xFFFFFFFF in (cd_size, cd_offset) or n_total == 0xFFFF:
        locator = eocd_pos - 20
        if locator < 0 or buf[locator : locator + 4] != b"PK\x06\x07":
            raise ValueError("ZIP64 EOCD locator missing")
        (record_offset,) = struct.unpack_from("<Q", buf, locator + 8)
        record = record_offset - buf_start
        if record < 0 or buf[record : record + 4] != b"PK\x06\x06":
            raise ValueError("ZIP64 EOCD record missing")
        n_disk64, n_total, cd_size, cd_offset = struct.unpack_from("<QQQQ", buf, record + 24)
        if n_disk64 != n_total:
            raise ValueError("unexpected ZIP64 EOCD layout")
    return parse_central_directory(buf, buf_start, cd_offset, cd_size, n_total), cd_offset, cd_size


def add_range_ends(entries: list[dict], cd_offset: int) -> None:
    """Each member's range ends right before the next local header (or the central directory)."""
    offsets = sorted({entry["offset"] for entry in entries} | {cd_offset})
    for entry in entries:
        idx = bisect.bisect_right(offsets, entry["offset"])
        entry["range_end"] = offsets[idx] - 1


def read_local_member(buf: bytes, buf_start: int, entry: dict, range_end: int | None = None) -> tuple[bytes, bytes]:
    """Validate the local header of `entry` and return (stored bytes, inflated bytes).

    If `range_end` is given, the local header + name + LOCAL extra + compressed
    data must end exactly at that absolute offset.
    """
    pos = entry["offset"] - buf_start
    if pos < 0 or pos + LOCAL_HEADER.size > len(buf):
        raise ValueError(f"local header of {entry['name']} not inside buffer")
    (sig, _, flags, method, _, _, crc, csize, usize, nlen, xlen) = LOCAL_HEADER.unpack_from(buf, pos)
    if sig != 0x04034B50:
        raise ValueError(f"bad local-header signature for {entry['name']}")
    name = buf[pos + 30 : pos + 30 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
    if name != entry["name"]:
        raise ValueError(f"local name {name!r} != central name {entry['name']!r}")
    if method != entry["method"] or method not in (0, 8):
        raise ValueError(f"{name}: unexpected compression method {method}")
    if flags & 0x0009:
        raise ValueError(f"{name}: encrypted or data-descriptor member (flags {flags:#x})")
    extra = buf[pos + 30 + nlen : pos + 30 + nlen + xlen]
    usize, csize, _ = parse_zip64_extra(extra, usize, csize, 0)
    if (crc, csize, usize) != (entry["crc32"], entry["csize"], entry["usize"]):
        raise ValueError(f"{name}: local header crc/size disagree with central directory")
    start = pos + 30 + nlen + xlen  # LOCAL extra length, not the central one
    stop = start + csize
    if stop > len(buf):
        raise ValueError(f"{name}: compressed data truncated")
    if range_end is not None and buf_start + stop - 1 != range_end:
        raise ValueError(f"{name}: member data ends at {buf_start + stop - 1}, expected {range_end}")
    stored = bytes(buf[start:stop])
    if method == 8:
        inflater = zlib.decompressobj(-15)
        raw = inflater.decompress(stored) + inflater.flush()
        if not inflater.eof or inflater.unused_data:
            raise ValueError(f"{name}: deflate stream is incomplete or has trailing data")
    else:
        raw = stored
    if len(raw) != usize:
        raise ValueError(f"{name}: inflated {len(raw)} bytes, expected {usize}")
    if zlib.crc32(raw) & 0xFFFFFFFF != entry["crc32"]:
        raise ValueError(f"{name}: CRC32 mismatch")
    return stored, raw


def check_label_words(raw: bytes, name: str) -> int:
    """SemanticKITTI label words: low 16 bits must be a GOOSE class key < 64. Returns N."""
    if len(raw) % 4:
        raise ValueError(f"{name}: {len(raw)} bytes is not a whole number of uint32 label words")
    n = len(raw) // 4
    if n == 0:
        raise ValueError(f"{name}: empty label file")
    # little-endian word: byte 0 = bits 0-7, byte 1 = bits 8-15 of the semantic key
    if raw[1::4].count(0) != n or max(raw[0::4]) >= NUM_CLASSES:
        raise ValueError(f"{name}: semantic key >= {NUM_CLASSES} present")
    return n


# ------------------------------------------------------------------ selection
def select_members(entries_by_split: dict[str, list[dict]], stride: int = STRIDE) -> list[dict]:
    """Every `stride`-th annotated sweep (frame order) of every ALICE sequence of each split."""
    chosen = []
    for split in sorted(entries_by_split):
        groups: dict[tuple[str, str], list[tuple[int, dict, re.Match]]] = {}
        for entry in entries_by_split[split]:
            if not (entry["name"].endswith(".label") and "/alice_scenario" in entry["name"]):
                continue
            match = MEMBER_RE.match(entry["name"])
            if not match or match["split"] != split:
                raise ValueError(f"unexpected ALICE label member name {entry['name']!r}")
            groups.setdefault((match["scenario"], match["sequence"]), []).append((int(match["frame"]), entry, match))
        for key in sorted(groups):
            members = sorted(groups[key], key=lambda item: item[0])
            frames = [frame for frame, _, _ in members]
            if len(set(frames)) != len(frames):
                raise ValueError(f"{split} {key}: duplicate frame numbers")
            for frame, entry, match in members[::stride]:
                chosen.append(
                    {
                        "split": split,
                        "scenario": match["scenario"],
                        "sequence": match["sequence"],
                        "frame": f"{frame:04d}",
                        "timestamp_ns": match["ts"],
                        "member_name": entry["name"],
                        "local_header_offset": entry["offset"],
                        "range_start": entry["offset"],
                        "range_end": entry["range_end"],
                        "compressed_bytes": entry["csize"],
                        "uncompressed_bytes": entry["usize"],
                        "crc32": f"{entry['crc32']:08x}",
                        "point_count": entry["usize"] // 4,
                    }
                )
    return chosen


def read_sources(path: Path) -> list[dict]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows or list(rows[0].keys()) != SOURCES_FIELDS:
        raise SystemExit(f"{path}: unexpected sources.tsv header")
    for row in rows:
        for key in SOURCES_INT_FIELDS:
            row[key] = int(row[key])
    return rows


def sources_row_text(row: dict) -> dict:
    return {key: (int(row[key]) if key in SOURCES_INT_FIELDS else str(row[key])) for key in SOURCES_FIELDS}


def payload_path(download_dir: Path, row: dict) -> Path:
    return download_dir / "labels" / row["split"] / row["scenario"] / (Path(row["member_name"]).name + ".deflate")


# -------------------------------------------------------------- HTTP headers
def http_final_response(headers_text: str) -> tuple[int, tuple[int, int, int] | None, str | None]:
    # curl --dump-header records every response, including a proxy CONNECT reply; the last one counts.
    responses = [part for part in re.split(r"(?=^HTTP/)", headers_text, flags=re.MULTILINE) if part.strip()]
    final = responses[-1] if responses else ""
    status = re.match(r"HTTP/\S+\s+(\d+)", final)
    content_range = re.search(
        r"^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", final, flags=re.IGNORECASE | re.MULTILINE
    )
    etag = re.search(r"^etag:\s*(\S+)\s*$", final, flags=re.IGNORECASE | re.MULTILINE)
    return (
        int(status.group(1)) if status else 0,
        tuple(int(v) for v in content_range.groups()) if content_range else None,
        etag.group(1) if etag else None,
    )


def check_range_headers(headers_path: Path, split: str, start: int, end: int) -> None:
    info = ARCHIVES[split]
    status, content_range, etag = http_final_response(headers_path.read_text(encoding="iso-8859-1"))
    # download.sh resumes interrupted ranges by requesting only the missing tail
    # [start + have, end]; the final response must be a 206 ending exactly at `end`.
    if (
        status != 206
        or content_range is None
        or not (start <= content_range[0] <= end)
        or content_range[1:] != (end, info["bytes"])
    ):
        raise SystemExit(
            f"{split}: server did not honor the range {start}-{end}: status={status} content_range={content_range}"
        )
    if etag is not None and etag != info["etag"]:
        raise SystemExit(f"{split}: archive ETag changed: {etag} != {info['etag']}")


# ------------------------------------------------------------------- tails
def tail_range(split: str) -> tuple[int, int]:
    info = ARCHIVES[split]
    return info["cd_offset"], info["bytes"] - 1


def load_tail(path: Path, split: str) -> tuple[list[dict], int, int]:
    info = ARCHIVES[split]
    start, end = tail_range(split)
    buf = path.read_bytes()
    if len(buf) != end - start + 1:
        raise SystemExit(f"{split} tail has {len(buf)} bytes, expected {end - start + 1}")
    entries, cd_offset, cd_size = parse_tail(buf, start, info["bytes"])
    add_range_ends(entries, cd_offset)
    return entries, cd_offset, cd_size


def validate_entries(split: str, entries: list[dict], cd_offset: int, cd_size: int) -> dict[str, dict]:
    info = ARCHIVES[split]
    if len(entries) != info["entries"]:
        raise SystemExit(f"{split}: archive entry count changed: {len(entries)} != {info['entries']}")
    if (cd_offset, cd_size) != (info["cd_offset"], info["cd_size"]):
        raise SystemExit(f"{split}: central directory location changed: offset={cd_offset} size={cd_size}")
    alice = [e for e in entries if e["name"].endswith(".label") and "/alice_scenario" in e["name"]]
    if len(alice) != info["alice_labels"]:
        raise SystemExit(f"{split}: ALICE label count changed: {len(alice)} != {info['alice_labels']}")
    for entry in alice:
        if not MEMBER_RE.match(entry["name"]):
            raise SystemExit(f"{split}: unexpected ALICE label member {entry['name']}")
        if entry["method"] != 8 or entry["flags"] & 0x0009 or entry["usize"] % 4 or entry["usize"] == 0:
            raise SystemExit(f"{entry['name']}: not a deflated whole-word label member")
    by_name = {entry["name"]: entry for entry in entries}
    for meta, (size, crc) in META_MEMBERS.items():
        entry = by_name.get(f"gooseEx_3d_{split}/{meta}")
        if entry is None or entry["usize"] != size or entry["crc32"] != crc:
            raise SystemExit(f"{split}: metadata member {meta} changed")
    return by_name


def load_all_tails(tail_dir: Path) -> dict[str, list[dict]]:
    out = {}
    for split in SPLITS:
        entries, cd_offset, cd_size = load_tail(tail_dir / f"{split}_tail.bin", split)
        validate_entries(split, entries, cd_offset, cd_size)
        out[split] = entries
    return out


# --------------------------------------------------------------- commands
def cmd_select(args: argparse.Namespace) -> int:
    chosen = select_members(load_all_tails(args.tail_dir), args.stride)
    with args.out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SOURCES_FIELDS, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(chosen)
    print(
        f"selected={len(chosen)} sequences={len({(r['split'], r['scenario'], r['sequence']) for r in chosen})} "
        f"range_bytes={sum(r['range_end'] - r['range_start'] + 1 for r in chosen)} "
        f"compressed_bytes={sum(r['compressed_bytes'] for r in chosen)} "
        f"points={sum(r['point_count'] for r in chosen)}"
    )
    return 0


def cmd_check_tail(args: argparse.Namespace) -> int:
    for split in SPLITS:
        start, end = tail_range(split)
        check_range_headers(args.tail_dir / f"{split}_tail.headers", split, start, end)
    tails = load_all_tails(args.tail_dir)
    rows = read_sources(args.sources)
    live = [sources_row_text(row) for row in select_members(tails, STRIDE)]
    if rows != live:
        raise SystemExit("pinned sources.tsv no longer matches the selection derived from the live central directories")
    print(
        f"tail_validation=ok train_entries={len(tails['train'])} val_entries={len(tails['val'])} "
        f"selected={len(rows)} sequences={len({(r['split'], r['scenario'], r['sequence']) for r in rows})}"
    )
    return 0


def meta_rows(tail_dir: Path) -> list[dict]:
    entries, cd_offset, cd_size = load_tail(tail_dir / f"{META_SPLIT}_tail.bin", META_SPLIT)
    by_name = validate_entries(META_SPLIT, entries, cd_offset, cd_size)
    rows = []
    for meta in META_MEMBERS:
        entry = by_name[f"gooseEx_3d_{META_SPLIT}/{meta}"]
        rows.append({"kind": "meta", "split": META_SPLIT, "member": entry["name"], "start": entry["offset"],
                     "end": entry["range_end"], "out": f"meta/{meta}"})
    return rows


def meta_ok(download_dir: Path, meta: str) -> bool:
    path = download_dir / "meta" / meta
    size, crc = META_MEMBERS[meta]
    return path.is_file() and path.stat().st_size == size and zlib.crc32(path.read_bytes()) & 0xFFFFFFFF == crc


def label_ok(download_dir: Path, row: dict) -> bool:
    path = payload_path(download_dir, row)
    if not path.is_file() or path.stat().st_size != row["compressed_bytes"]:
        return False
    try:
        raw = zlib.decompress(path.read_bytes(), -15)
        if len(raw) != row["uncompressed_bytes"] or f"{zlib.crc32(raw) & 0xFFFFFFFF:08x}" != row["crc32"]:
            return False
        check_label_words(raw, row["member_name"])
    except (zlib.error, ValueError):
        return False
    return True


def cmd_plan(args: argparse.Namespace) -> int:
    """Print `kind split member start end out_relpath` for every fetch still needed."""
    lines = []
    for row in meta_rows(args.tail_dir):
        if not meta_ok(args.download_dir, Path(row["out"]).name):
            lines.append(row)
    for row in read_sources(args.sources):
        if not label_ok(args.download_dir, row):
            out = payload_path(args.download_dir, row).relative_to(args.download_dir)
            lines.append({"kind": "label", "split": row["split"], "member": row["member_name"],
                          "start": row["range_start"], "end": row["range_end"], "out": str(out)})
    for row in lines:
        print("\t".join(str(row[k]) for k in ("kind", "split", "member", "start", "end", "out")))
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    split = args.split
    entries, cd_offset, cd_size = load_tail(args.tail_dir / f"{split}_tail.bin", split)
    by_name = validate_entries(split, entries, cd_offset, cd_size)
    entry = by_name.get(args.member)
    if entry is None:
        raise SystemExit(f"{args.member} not in the {split} central directory")
    if args.kind == "label":
        pinned = {row["member_name"]: row for row in read_sources(args.sources)}.get(args.member)
        if pinned is None or (pinned["range_start"], pinned["range_end"]) != (entry["offset"], entry["range_end"]):
            raise SystemExit(f"{args.member}: not pinned in sources.tsv or range changed")
    check_range_headers(args.headers, split, entry["offset"], entry["range_end"])
    buf = args.range_file.read_bytes()
    if len(buf) != entry["range_end"] - entry["offset"] + 1:
        raise SystemExit(f"{args.member}: range fetch has {len(buf)} bytes")
    try:
        stored, raw = read_local_member(buf, entry["offset"], entry, entry["range_end"])
        if args.kind == "label":
            n = check_label_words(raw, args.member)
    except ValueError as exc:
        raise SystemExit(f"invalid member: {exc}")
    if args.kind == "label":
        if entry["method"] != 8:
            raise SystemExit(f"{args.member}: label member is not deflated")
        args.out.write_bytes(stored)  # keep the raw deflate stream; build.sh inflates it
        print(f"member_validation=ok name={Path(args.member).name} points={n} deflate_bytes={len(stored)}")
    else:
        meta = Path(args.member).name
        text = raw.decode("utf-8")
        if meta == "LICENSE" and (text.splitlines()[0].strip() != LICENSE_FIRST_LINE or "ShareAlike" not in text):
            raise SystemExit("LICENSE member is not CC BY-SA 4.0")
        if meta == "CHANGELOG" and CHANGELOG_NEEDLE not in text:
            raise SystemExit("CHANGELOG no longer names the 2024-10-25 GOOSE-Ex 3D upload")
        if meta == "goose_label_mapping.csv":
            lines = text.strip().splitlines()
            keys = [int(line.split(",")[1]) for line in lines[1:]]
            if lines[0].strip() != MAPPING_HEADER or keys != list(range(NUM_CLASSES)):
                raise SystemExit("goose_label_mapping.csv no longer lists class keys 0..63")
        args.out.write_bytes(raw)
        print(f"meta_validation=ok name={meta} bytes={len(raw)}")
    return 0


def cmd_check_payloads(args: argparse.Namespace) -> int:
    bad = 0
    for meta in META_MEMBERS:
        if not meta_ok(args.download_dir, meta):
            bad += 1
            print(f"missing_or_invalid meta/{meta}")
    rows = read_sources(args.sources)
    for row in rows:
        if not label_ok(args.download_dir, row):
            bad += 1
            print(f"missing_or_invalid {row['member_name']}")
    print(f"payload_check labels={len(rows)} meta={len(META_MEMBERS)} missing_or_invalid={bad}")
    return 1 if bad else 0


# --------------------------------------------------------------- self-test
def _synthetic_zip(members, central_extra=b"", local_extra=b"", zip64=False, prefix=b""):
    """Hand-built ZIP with deflated members.

    zip64=True forces all three ZIP64 placeholders (usize, csize, offset) in the
    central records and writes a ZIP64 end record + locator. Local extras differ
    in length from central extras on purpose.
    """
    out = io.BytesIO()
    out.write(prefix)
    central = []
    for name, data, method in members:
        offset = out.tell()
        raw = name.encode()
        stored = data if method == 0 else (lambda c: c.compress(data) + c.flush())(zlib.compressobj(9, zlib.DEFLATED, -15))
        crc = zlib.crc32(data) & 0xFFFFFFFF
        out.write(LOCAL_HEADER.pack(0x04034B50, 20, 0, method, 0, 0, crc, len(stored), len(data), len(raw), len(local_extra)))
        out.write(raw + local_extra + stored)
        if zip64:
            extra = struct.pack("<HHQQQ", 1, 24, len(data), len(stored), offset) + central_extra
            c32 = u32 = lho = 0xFFFFFFFF
        else:
            extra = central_extra
            c32, u32, lho = len(stored), len(data), offset
        central.append(
            CENTRAL_HEADER.pack(0x02014B50, 798, 20, 0, method, 0, 0, crc, c32, u32, len(raw), len(extra), 0, 0, 0, 0, lho)
            + raw
            + extra
        )
    cd_offset = out.tell()
    for record in central:
        out.write(record)
    cd_size = out.tell() - cd_offset
    if zip64:
        record_offset = out.tell()
        out.write(struct.pack("<IQHHIIQQQQ", 0x06064B50, 44, 45, 45, 0, 0, len(members), len(members), cd_size, cd_offset))
        out.write(struct.pack("<IIQI", 0x07064B50, 0, record_offset, 1))
        out.write(EOCD.pack(0x06054B50, 0, 0, len(members), len(members), 0xFFFFFFFF, 0xFFFFFFFF, 0))
    else:
        out.write(EOCD.pack(0x06054B50, 0, 0, len(members), len(members), cd_size, cd_offset, 0))
    return out.getvalue()


def _labels(classes: list[int], instances: list[int]) -> bytes:
    return struct.pack(f"<{len(classes)}I", *[(i << 16) | c for c, i in zip(classes, instances)])


def cmd_self_test(_: argparse.Namespace) -> int:
    import zipfile

    sem = [31, 8, 8, 50, 0, 63, 27, 24] * 50
    lab = _labels(sem, [0, 3, 3, 0, 0, 1, 7, 0] * 50)
    names = [
        "gooseEx_3d_train/labels/train/alice_scenario01/alice_scenario01_sequence01_0002_1691677475842965000_goose.label",
        "gooseEx_3d_train/labels/train/alice_scenario01/alice_scenario01_sequence01_0000_1691677469824339000_goose.label",
        "gooseEx_3d_train/labels/train/alice_scenario01/alice_scenario01_sequence01_0001_1691677472841776000_goose.label",
        "gooseEx_3d_train/labels/train/alice_scenario01/alice_scenario01_sequence01_0004_1691677481842965000_goose.label",
        "gooseEx_3d_train/labels/train/alice_scenario01/alice_scenario01_sequence02_0000_1691677569824339000_goose.label",
        "gooseEx_3d_train/labels/train/spot_scenario01/spot_scenario01_sequence01_0000_1691677469824339000_goose.label",
        "gooseEx_3d_train/LICENSE",
    ]
    datas = [lab, lab[::-1][: len(lab)], lab[4:], lab * 2, lab[:400], lab, b"Attribution-ShareAlike 4.0 International\n"]
    datas[1] = _labels(sem[::-1], [2] * len(sem))
    members = [(n, d, 8) for n, d in zip(names, datas)]
    ux = b"\x55\x54\x09\x00\x03\x00\x00\x00\x00\x00\x00\x00\x00" + b"\x75\x78\x0b\x00\x01\x04\xe9\x03\x00\x00\x04\xeb\x03\x00\x00"
    for zip64 in (False, True):
        for local_extra in (b"", ux):
            archive = _synthetic_zip(members, central_extra=ux[:13] + b"\x00" * 0, local_extra=local_extra, zip64=zip64,
                                     prefix=b"junk" * 3)
            with zipfile.ZipFile(io.BytesIO(archive)) as zf:  # stdlib zipfile agrees
                assert [zf.read(n) for n in names] == datas
            tail_start = len(archive) - 2000 if len(archive) > 4000 else 13
            tail = archive[tail_start:]
            entries, cd_offset, _ = parse_tail(tail, tail_start, len(archive))
            add_range_ends(entries, cd_offset)
            assert [e["name"] for e in entries] == names
            for entry, expected in zip(entries, datas):
                buf = archive[entry["offset"] : entry["range_end"] + 1]
                stored, raw = read_local_member(buf, entry["offset"], entry, entry["range_end"])
                assert raw == expected and zlib.decompress(stored, -15) == expected
            chosen = select_members({"train": entries}, stride=2)
            # sequence01 frames 0,1,2,4 -> indices 0,2 = frames 0000,0002; sequence02 -> 0000; Spot excluded
            assert [(r["sequence"], r["frame"]) for r in chosen] == [
                ("sequence01", "0000"), ("sequence01", "0002"), ("sequence02", "0000")], chosen
            assert chosen[0]["point_count"] == len(sem)
            assert check_label_words(datas[0], "x") == len(sem)
    # Real Python-written archive with ZIP64 local extras (sizes) forced.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for n, d in zip(names, datas):
            with zf.open(n, "w", force_zip64=True) as handle:
                handle.write(d)
    archive = buffer.getvalue()
    entries, cd_offset, _ = parse_tail(archive, 0, len(archive))
    add_range_ends(entries, cd_offset)
    for entry, expected in zip(entries, datas):
        if entry["flags"] & 0x8:
            continue  # zipfile may use data descriptors when streaming; the real archive does not
        assert read_local_member(archive, 0, entry, entry["range_end"])[1] == expected
    # Corruption and invalid classes are rejected.
    archive = bytearray(_synthetic_zip(members))
    entries, cd_offset, _ = parse_tail(bytes(archive), 0, len(archive))
    add_range_ends(entries, cd_offset)
    first = entries[0]
    archive[first["range_end"] - 2] ^= 0x5A
    try:
        read_local_member(bytes(archive), 0, first, first["range_end"])
    except (ValueError, zlib.error):
        pass
    else:
        raise AssertionError("corruption not detected")
    try:
        read_local_member(_synthetic_zip(members), 0, entries[0], entries[0]["range_end"] + 1)
    except ValueError:
        pass
    else:
        raise AssertionError("range-end mismatch not detected")
    for bad in (_labels([31, 64], [0, 0]), _labels([31, 256 + 8], [0, 0]), b"\x01\x00\x00"):
        try:
            check_label_words(bad, "bad")
        except ValueError:
            pass
        else:
            raise AssertionError("invalid label words accepted")
    headers = (
        "HTTP/1.1 200 Connection established\r\nVia: proxy\r\n\r\n"
        'HTTP/2 206 \r\ncontent-range: bytes 10-20/853249779\r\netag: "671b8112-32db8ef3"\r\n\r\n'
    )
    assert http_final_response(headers) == (206, (10, 20, 853249779), '"671b8112-32db8ef3"')
    print("self_test=ok")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("select")
    p.add_argument("--tail-dir", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--stride", type=int, default=STRIDE)
    p.set_defaults(func=cmd_select)
    p = sub.add_parser("check-tail")
    p.add_argument("--tail-dir", type=Path, required=True)
    p.add_argument("--sources", type=Path, required=True)
    p.set_defaults(func=cmd_check_tail)
    p = sub.add_parser("plan")
    p.add_argument("--tail-dir", type=Path, required=True)
    p.add_argument("--sources", type=Path, required=True)
    p.add_argument("--download-dir", type=Path, required=True)
    p.set_defaults(func=cmd_plan)
    p = sub.add_parser("extract")
    p.add_argument("--kind", choices=("label", "meta"), required=True)
    p.add_argument("--split", choices=SPLITS, required=True)
    p.add_argument("--member", required=True)
    p.add_argument("--tail-dir", type=Path, required=True)
    p.add_argument("--sources", type=Path, required=True)
    p.add_argument("--range-file", type=Path, required=True)
    p.add_argument("--headers", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    p.set_defaults(func=cmd_extract)
    p = sub.add_parser("check-payloads")
    p.add_argument("--sources", type=Path, required=True)
    p.add_argument("--download-dir", type=Path, required=True)
    p.set_defaults(func=cmd_check_payloads)
    p = sub.add_parser("self-test")
    p.set_defaults(func=cmd_self_test)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
