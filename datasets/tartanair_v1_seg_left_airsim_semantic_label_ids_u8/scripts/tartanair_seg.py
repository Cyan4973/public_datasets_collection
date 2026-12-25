#!/usr/bin/env python3
"""TartanAir V1 left-camera segmentation label maps (standard library only).

The upstream `<env>/<Easy|Hard>/seg_left.zip` archives (36 of them, 10-495 MB
each, 4.04 GB in total) hold one `Pxxx/seg_left/NNNNNN_left_seg.npy` member per
rendered frame: a 480 x 640 uint8 array of AirSim segmentation object IDs.
download.sh never fetches a whole archive.  It range-fetches each archive
tail, the exact central directory, and the exact local-header-plus-DEFLATE
span of the selected members.  This module parses what curl fetched; it
never performs network I/O itself.

Subcommands
  sources-from-tree  turn a pinned HF tree listing into sources.tsv rows
  check-repo         validate HF revision metadata + tree against sources.tsv
  check-license-page soft check of the CC BY 4.0 notice on theairlab.org
  check-headers      validate curl --dump-header output of one range request
  tail-info          locate the central directory from an archive tail
  slots              list the slots of one archive (after the CD is cached)
  next               for one slot: say which candidate span to fetch next, or
                     print the final selection row
  check-member       validate one fetched member span (CRC32 + npy header)
  build              decode selected members into raw uint8 samples + index
  verify             independently re-derive every sample and check the index
  selftest           exercise the ZIP/npy parsers on synthetic archives
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import html
import io
import json
import os
import re
import struct
import sys
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

DATASET_ID = "tartanair_v1_seg_left_airsim_semantic_label_ids_u8"
SERIES_ID = "tartanair_left_camera_segmentation_ids_u8"
REPO_ID = "theairlabcmu/tartanair"
REVISION = "65e00180ea952475878a748543e11e9ec20beaac"
HF_LICENSE = "bsd-3-clause"
ARCHIVE_NAME = "seg_left.zip"
TAIL_BYTES = 65536
SLOTS_PER_ARCHIVE = 12
# A frame whose most frequent ID covers >= 80% of its pixels (open sky or
# water views) is skipped in favour of the next candidate of its slot.
DOMINANCE_LIMIT_PPM = 800_000
SKIP_STEP = 10
MAX_CANDIDATES = 16
SEG_SHAPE = (480, 640)
SEG_VALUES = SEG_SHAPE[0] * SEG_SHAPE[1]
MEMBER_RE_TEMPLATE = r"^{env}/{difficulty}/(P\d{{3}})/seg_left/(\d{{6}})_left_seg\.npy$"

SIG_EOCD = 0x06054B50
SIG_Z64_LOCATOR = 0x07064B50
SIG_Z64_EOCD = 0x06064B50
SIG_CENTRAL = 0x02014B50
SIG_LOCAL = 0x04034B50
SIG_DESCRIPTOR = 0x08074B50


class RecipeError(RuntimeError):
    pass


def fail(message: str) -> None:
    raise RecipeError(message)


# --------------------------------------------------------------------------
# sources.tsv
# --------------------------------------------------------------------------

SOURCE_COLUMNS = ["zip_path", "environment", "difficulty", "size_bytes", "lfs_sha256", "xet_hash"]


@dataclass(frozen=True)
class Source:
    zip_path: str
    environment: str
    difficulty: str
    size_bytes: int
    lfs_sha256: str
    xet_hash: str


def load_sources(path: Path) -> list[Source]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != SOURCE_COLUMNS:
        fail(f"{path}: unexpected header {lines[:1]!r}")
    sources: list[Source] = []
    for number, line in enumerate(lines[1:], 2):
        parts = line.split("\t")
        if len(parts) != len(SOURCE_COLUMNS):
            fail(f"{path}:{number}: expected {len(SOURCE_COLUMNS)} columns")
        zip_path, env, difficulty, size, sha, xet = parts
        if zip_path != f"{env}/{difficulty}/{ARCHIVE_NAME}" or difficulty not in {"Easy", "Hard"}:
            fail(f"{path}:{number}: inconsistent source row {parts!r}")
        if not re.fullmatch(r"[0-9a-f]{64}", sha) or not re.fullmatch(r"[0-9a-f]{64}", xet):
            fail(f"{path}:{number}: malformed hashes")
        sources.append(Source(zip_path, env, difficulty, int(size), sha, xet))
    if len({s.zip_path for s in sources}) != len(sources):
        fail(f"{path}: duplicate archives")
    return sources


def source_by_path(sources_path: Path, zip_path: str) -> Source:
    source = next((s for s in load_sources(sources_path) if s.zip_path == zip_path), None)
    if source is None:
        fail(f"{zip_path} not in sources.tsv")
    return source


def cmd_sources_from_tree(args: argparse.Namespace) -> None:
    tree = json.loads(Path(args.tree).read_text(encoding="utf-8"))
    rows = []
    for item in tree:
        path = str(item.get("path", ""))
        if item.get("type") != "file" or not path.endswith("/" + ARCHIVE_NAME):
            continue
        env, difficulty, _ = path.split("/")
        lfs = item.get("lfs") or {}
        if int(lfs.get("size", -1)) != int(item["size"]):
            fail(f"{path}: LFS size disagrees with listing size")
        rows.append((path, env, difficulty, str(item["size"]), str(lfs["oid"]), str(item["xetHash"])))
    rows.sort()
    print("\t".join(SOURCE_COLUMNS))
    for row in rows:
        print("\t".join(row))


def cmd_check_repo(args: argparse.Namespace) -> None:
    info = json.loads(Path(args.repo_json).read_text(encoding="utf-8"))
    tree = json.loads(Path(args.tree_json).read_text(encoding="utf-8"))
    sources = load_sources(Path(args.sources))
    if info.get("id") != REPO_ID or info.get("sha") != REVISION:
        fail(f"unexpected repo identity {info.get('id')!r}@{info.get('sha')!r}")
    if info.get("private") or info.get("gated") not in (False, None) or info.get("disabled"):
        fail(f"repo is not public/ungated: private={info.get('private')} gated={info.get('gated')}")
    card_license = (info.get("cardData") or {}).get("license")
    if card_license != HF_LICENSE:
        fail(f"HF dataset card license changed: {card_license!r}")
    listing = {str(item.get("path")): item for item in tree if isinstance(item, dict)}
    for source in sources:
        item = listing.get(source.zip_path)
        if item is None:
            fail(f"{source.zip_path} missing from the pinned tree listing")
        lfs = item.get("lfs") or {}
        if (
            int(item.get("size", -1)) != source.size_bytes
            or lfs.get("oid") != source.lfs_sha256
            or item.get("xetHash") != source.xet_hash
        ):
            fail(f"{source.zip_path}: size/LFS sha256/xet hash differ from sources.tsv")
    listed = sorted(p for p in listing if p.endswith("/" + ARCHIVE_NAME))
    if listed != sorted(s.zip_path for s in sources):
        fail(f"sources.tsv does not cover exactly the {len(listed)} {ARCHIVE_NAME} archives at {REVISION}")
    if any("/seg_right" in s.zip_path for s in sources):
        fail("seg_right archives must never be listed")
    total = sum(s.size_bytes for s in sources)
    print(
        f"repo_validation=ok repo={REPO_ID} revision={REVISION} license={card_license} "
        f"archives={len(sources)} archive_bytes_total={total}"
    )


def cmd_check_license_page(args: argparse.Namespace) -> None:
    page = Path(args.page).read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", page, flags=re.S | re.I)
    text = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    needle = "licensed under a Creative Commons Attribution 4.0 International License"
    if needle in text and "creativecommons.org/licenses/by/4.0" in page:
        print("license_page=ok notice='This work is licensed under a Creative Commons Attribution 4.0 International License.'")
    else:
        print("WARNING license_page: CC BY 4.0 notice not found on theairlab.org/tartanair-dataset; re-check rights before acceptance")


# --------------------------------------------------------------------------
# HTTP range response validation
# --------------------------------------------------------------------------

def parse_header_blocks(text: str) -> list[tuple[int, dict[str, list[str]]]]:
    blocks: list[tuple[int, dict[str, list[str]]]] = []
    for chunk in re.split(r"(?=^HTTP/)", text, flags=re.M):
        lines = [line.rstrip("\r") for line in chunk.splitlines()]
        if not lines or not lines[0].startswith("HTTP/"):
            continue
        match = re.match(r"HTTP/\S+\s+(\d{3})", lines[0])
        status = int(match.group(1)) if match else 0
        headers: dict[str, list[str]] = {}
        for line in lines[1:]:
            if ":" in line:
                name, value = line.split(":", 1)
                headers.setdefault(name.strip().lower(), []).append(value.strip())
        blocks.append((status, headers))
    return blocks


def check_headers(text: str, size: int, etag: str, start: int, end: int) -> str:
    blocks = parse_header_blocks(text)
    # Proxy CONNECT replies ("HTTP/1.1 200 Connection established") carry no
    # content headers; ignore them when looking for the final response.
    real = [(s, h) for s, h in blocks if not (s == 200 and "content-length" not in h and "content-range" not in h)]
    if not real:
        fail("no HTTP response headers captured")
    status, final = real[-1]
    if status != 206:
        fail(f"final response status {status}, expected 206 Partial Content")
    content_range = (final.get("content-range") or [""])[-1]
    match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", content_range)
    if not match or tuple(map(int, match.groups())) != (start, end, size):
        fail(f"unexpected Content-Range {content_range!r}; wanted bytes {start}-{end}/{size}")
    commits = [v for _, h in blocks for v in h.get("x-repo-commit", [])]
    etags = [v.strip('"') for _, h in blocks for v in h.get("x-linked-etag", [])]
    sizes = [v for _, h in blocks for v in h.get("x-linked-size", [])]
    if not commits or any(c != REVISION for c in commits):
        fail(f"resolver did not confirm revision {REVISION}: {commits!r}")
    if not etags or any(e != etag for e in etags):
        fail(f"resolver x-linked-etag {etags!r} != pinned LFS sha256 {etag}")
    if sizes and any(int(s) != size for s in sizes):
        fail(f"resolver x-linked-size {sizes!r} != pinned size {size}")
    return f"range_headers=ok status=206 range={start}-{end}/{size} commit={REVISION[:12]} etag={etag[:12]}"


def cmd_check_headers(args: argparse.Namespace) -> None:
    text = Path(args.headers).read_text(encoding="iso-8859-1")
    print(check_headers(text, args.size, args.etag, args.start, args.end))
    body = Path(args.body)
    if body.stat().st_size != args.end - args.start + 1:
        fail(f"{body}: {body.stat().st_size} bytes, expected {args.end - args.start + 1}")


# --------------------------------------------------------------------------
# ZIP structures (classic and ZIP64, handled defensively)
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Directory:
    cd_offset: int
    cd_size: int
    entries: int
    zip64: bool


@dataclass(frozen=True)
class Entry:
    name: str
    local_offset: int
    compressed_size: int
    uncompressed_size: int
    crc32: int
    method: int
    flags: int


def parse_tail(tail: bytes, zip_size: int) -> Directory:
    base = zip_size - len(tail)
    if base < 0:
        fail("tail longer than archive")
    eocd = tail.rfind(struct.pack("<I", SIG_EOCD))
    if eocd < 0 or eocd + 22 > len(tail):
        fail("end-of-central-directory record not found in tail")
    _, disk, cd_disk, n_disk, n_total, cd_size32, cd_off32, comment_len = struct.unpack_from("<IHHHHIIH", tail, eocd)
    if eocd + 22 + comment_len != len(tail):
        fail("EOCD comment does not end at the archive end")
    if disk != 0 or cd_disk != 0 or n_disk != n_total:
        fail("multi-disk archives are not supported")
    locator = eocd - 20
    has_locator = locator >= 0 and struct.unpack_from("<I", tail, locator)[0] == SIG_Z64_LOCATOR
    if not has_locator:
        if 0xFFFF == n_total or 0xFFFFFFFF in (cd_size32, cd_off32):
            fail("classic EOCD carries ZIP64 sentinels but no ZIP64 locator")
        if cd_off32 + cd_size32 != base + eocd:
            fail("central directory does not end at the EOCD record")
        if n_total <= 0 or cd_size32 <= 0:
            fail("empty central directory")
        return Directory(cd_off32, cd_size32, n_total, False)
    _, z64_disk, z64_offset, total_disks = struct.unpack_from("<IIQI", tail, locator)
    if z64_disk != 0 or total_disks != 1:
        fail("unexpected ZIP64 locator disk fields")
    rel = z64_offset - base
    if rel < 0 or rel + 56 > locator:
        fail("ZIP64 EOCD record is outside the fetched tail")
    (sig, record_size, _made, _need, disk64, cd_disk64, n_disk64, n_total64, cd_size, cd_offset) = struct.unpack_from(
        "<IQHHIIQQQQ", tail, rel
    )
    if sig != SIG_Z64_EOCD or disk64 != 0 or cd_disk64 != 0 or n_disk64 != n_total64:
        fail("malformed ZIP64 EOCD record")
    if rel + 12 + record_size != locator:
        fail("ZIP64 EOCD record size does not reach the locator")
    if cd_offset + cd_size != z64_offset:
        fail("central directory does not end at the ZIP64 EOCD record")
    for small, big, sentinel in ((n_total, n_total64, 0xFFFF), (cd_size32, cd_size, 0xFFFFFFFF), (cd_off32, cd_offset, 0xFFFFFFFF)):
        if small != sentinel and small != big:
            fail("classic EOCD fields disagree with ZIP64 EOCD fields")
    if n_total64 <= 0 or cd_size <= 0:
        fail("empty central directory")
    return Directory(cd_offset, cd_size, n_total64, True)


def parse_central_directory(cd: bytes, directory: Directory) -> list[Entry]:
    if len(cd) != directory.cd_size:
        fail(f"central directory is {len(cd)} bytes, expected {directory.cd_size}")
    entries: list[Entry] = []
    pos = 0
    while pos < len(cd):
        if pos + 46 > len(cd):
            fail("truncated central directory header")
        (sig, _made, _need, flags, method, _t, _d, crc, csize, usize, nlen, xlen, clen, disk, _ia, _ea, offset) = (
            struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, pos)
        )
        if sig != SIG_CENTRAL:
            fail(f"bad central directory signature at +{pos}")
        if pos + 46 + nlen + xlen + clen > len(cd):
            fail("central directory entry overruns the directory")
        name_raw = cd[pos + 46 : pos + 46 + nlen]
        name = name_raw.decode("utf-8" if flags & 0x800 else "cp437")
        extra = cd[pos + 46 + nlen : pos + 46 + nlen + xlen]
        q = 0
        while q + 4 <= len(extra):
            header_id, size = struct.unpack_from("<HH", extra, q)
            body = extra[q + 4 : q + 4 + size]
            if header_id == 0x0001:
                r = 0
                if usize == 0xFFFFFFFF:
                    usize = struct.unpack_from("<Q", body, r)[0]
                    r += 8
                if csize == 0xFFFFFFFF:
                    csize = struct.unpack_from("<Q", body, r)[0]
                    r += 8
                if offset == 0xFFFFFFFF:
                    offset = struct.unpack_from("<Q", body, r)[0]
                    r += 8
                if disk == 0xFFFF:
                    r += 4
                if r > len(body):
                    fail(f"{name}: ZIP64 extra field too short")
            q += 4 + size
        if q != len(extra):
            fail(f"{name}: malformed extra field block")
        if 0xFFFFFFFF in (usize, csize, offset):
            fail(f"{name}: ZIP64 sentinel without a ZIP64 extra field")
        entries.append(Entry(name, offset, csize, usize, crc, method, flags))
        pos += 46 + nlen + xlen + clen
    if pos != len(cd) or len(entries) != directory.entries:
        fail(f"central directory parsed {len(entries)} entries, EOCD declares {directory.entries}")
    return entries


# --------------------------------------------------------------------------
# deterministic selection plan
# --------------------------------------------------------------------------

@dataclass(frozen=True)
class Candidate:
    entry: Entry
    trajectory: str
    frame: int
    span_start: int
    span_end: int  # inclusive


@dataclass(frozen=True)
class Slot:
    slot: int
    trajectory: str
    candidates: tuple[Candidate, ...]


def plan_slots(entries: list[Entry], directory: Directory, env: str, difficulty: str) -> list[Slot]:
    """Deterministic slot plan for one archive.

    Members `<env>/<difficulty>/Pxxx/seg_left/NNNNNN_left_seg.npy` are grouped
    by trajectory; trajectory names are sorted (n of them).  Slot k
    (k = 0..11) goes to trajectory index floor((2k+1) n / 24).  A trajectory
    that receives c slots, with its m frames sorted by member name, is cut into
    c windows [floor(j m / c), floor((j+1) m / c)); slot j's first candidate is
    the window-centre position floor((2j+1) m / (2c)), and further candidates
    step forward by SKIP_STEP frames, wrapping inside the window, up to
    MAX_CANDIDATES distinct positions.
    """
    ordered = sorted(entries, key=lambda e: e.local_offset)
    offsets = [e.local_offset for e in ordered]
    if len(set(offsets)) != len(offsets):
        fail("duplicate local header offsets")
    if offsets and offsets[-1] >= directory.cd_offset:
        fail("local header offset beyond the central directory")
    span_end = {}
    for index, entry in enumerate(ordered):
        span_end[entry.name] = (offsets[index + 1] if index + 1 < len(ordered) else directory.cd_offset) - 1
    pattern = re.compile(MEMBER_RE_TEMPLATE.format(env=re.escape(env), difficulty=re.escape(difficulty)))
    by_traj: dict[str, list[tuple[str, int, Entry]]] = {}
    for entry in entries:
        if "seg_right" in entry.name:
            fail(f"{entry.name}: right-camera member inside a seg_left archive")
        match = pattern.match(entry.name)
        if not match:
            continue
        if entry.method != 8:
            fail(f"{entry.name}: unexpected compression method {entry.method}")
        if entry.uncompressed_size < SEG_VALUES + 64 or entry.uncompressed_size > SEG_VALUES + 4096:
            fail(f"{entry.name}: implausible uncompressed size {entry.uncompressed_size}")
        by_traj.setdefault(match.group(1), []).append((entry.name, int(match.group(2)), entry))
    trajectories = sorted(by_traj)
    n = len(trajectories)
    if n == 0:
        fail(f"{env}/{difficulty}: no seg_left members found")
    counts: dict[str, int] = {}
    order: list[str] = []
    for k in range(SLOTS_PER_ARCHIVE):
        traj = trajectories[(2 * k + 1) * n // (2 * SLOTS_PER_ARCHIVE)]
        if traj not in counts:
            order.append(traj)
        counts[traj] = counts.get(traj, 0) + 1
    slots: list[Slot] = []
    for traj in order:
        frames = sorted(by_traj[traj], key=lambda item: item[0])
        if len({f for _, f, _ in frames}) != len(frames):
            fail(f"{env}/{difficulty}/{traj}: duplicate frame indices")
        c, m = counts[traj], len(frames)
        if m < c:
            fail(f"{env}/{difficulty}/{traj}: only {m} frames for {c} slots")
        for j in range(c):
            ws, we = j * m // c, (j + 1) * m // c
            base = (2 * j + 1) * m // (2 * c)
            length = we - ws
            positions: list[int] = []
            for i in range(MAX_CANDIDATES):
                pos = ws + ((base - ws) + i * SKIP_STEP) % length
                if pos not in positions:
                    positions.append(pos)
            cands = tuple(
                Candidate(frames[p][2], traj, frames[p][1], frames[p][2].local_offset, span_end[frames[p][0]])
                for p in positions
            )
            slots.append(Slot(len(slots), traj, cands))
    if len(slots) != SLOTS_PER_ARCHIVE:
        fail(f"{env}/{difficulty}: planned {len(slots)} slots")
    return slots


def load_plan(source: Source, zdir: Path) -> list[Slot]:
    tail = (zdir / "tail.bin").read_bytes()
    cd = (zdir / "cd.bin").read_bytes()
    directory = parse_tail(tail, source.size_bytes)
    return plan_slots(parse_central_directory(cd, directory), directory, source.environment, source.difficulty)


def candidate_file(zdir: Path, cand: Candidate) -> Path:
    return zdir / "members" / f"{cand.trajectory}__{cand.entry.name.rsplit('/', 1)[1]}.zipentry"


# --------------------------------------------------------------------------
# member span -> npy -> uint8 payload
# --------------------------------------------------------------------------

def parse_npy(raw: bytes) -> tuple[int, dict]:
    if raw[:6] != b"\x93NUMPY":
        fail("member is not an .npy file")
    major, minor = raw[6], raw[7]
    if major == 1:
        header_len = struct.unpack_from("<H", raw, 8)[0]
        prefix = 10 + header_len
    elif major in (2, 3):
        header_len = struct.unpack_from("<I", raw, 8)[0]
        prefix = 12 + header_len
    else:
        fail(f"unexpected .npy version {major}.{minor}")
    header_text = raw[prefix - header_len : prefix].decode("utf-8" if major == 3 else "latin1")
    if not header_text.endswith("\n"):
        fail(".npy header is not newline-terminated")
    header = ast.literal_eval(header_text.strip())
    if not isinstance(header, dict) or set(header) != {"descr", "fortran_order", "shape"}:
        fail(f"unexpected .npy header {header_text!r}")
    if header["descr"] != "|u1" or header["fortran_order"] is not False or tuple(header["shape"]) != SEG_SHAPE:
        fail(f"unexpected .npy dtype/order/shape {header!r}")
    if len(raw) - prefix != SEG_VALUES:
        fail(f".npy payload is {len(raw) - prefix} bytes, expected {SEG_VALUES}")
    return prefix, header


def decode_member_span(span: bytes, entry: Entry, *, streaming: bool = True) -> bytes:
    """Validate a local header + data span against the CD entry and inflate it."""
    name = entry.name
    if len(span) < 30:
        fail(f"{name}: span too short")
    (sig, _need, flags, method, _t, _d, lcrc, lcsize, lusize, nlen, xlen) = struct.unpack_from("<IHHHHHIIIHH", span, 0)
    if sig != SIG_LOCAL:
        fail(f"{name}: missing local file header signature")
    lname = span[30 : 30 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
    if lname != name:
        fail(f"local header names {lname!r}, expected {name!r}")
    if method != 8 or method != entry.method or flags & 0x1:
        fail(f"{name}: unexpected method {method} / flags {flags:#x}")
    data_start = 30 + nlen + xlen
    csize = entry.compressed_size
    if data_start + csize > len(span):
        fail(f"{name}: span shorter than local header + compressed size")
    trailer = span[data_start + csize :]
    if not flags & 0x8:
        if lcrc != entry.crc32 or (lcsize != 0xFFFFFFFF and lcsize != csize) or (lusize != 0xFFFFFFFF and lusize != entry.uncompressed_size):
            fail(f"{name}: local header CRC/sizes disagree with the central directory")
        if trailer:
            fail(f"{name}: span has {len(trailer)} bytes after the compressed data")
    else:
        # Data descriptor: optional signature, CRC32, 32- or 64-bit sizes.
        body = trailer[4:] if trailer[:4] == struct.pack("<I", SIG_DESCRIPTOR) else trailer
        if len(body) == 12:
            dcrc, dcs, dus = struct.unpack("<III", body)
        elif len(body) == 20:
            dcrc, dcs, dus = struct.unpack("<IQQ", body)
        else:
            fail(f"{name}: unexpected data descriptor length {len(trailer)}")
        if (dcrc, dcs, dus) != (entry.crc32, csize, entry.uncompressed_size):
            fail(f"{name}: data descriptor disagrees with the central directory")
    compressed = memoryview(span)[data_start : data_start + csize]
    if streaming:
        inflater = zlib.decompressobj(-zlib.MAX_WBITS)
        raw = inflater.decompress(compressed) + inflater.flush()
        if not inflater.eof or inflater.unused_data:
            fail(f"{name}: DEFLATE stream does not end exactly at the compressed size")
    else:
        raw = zlib.decompress(bytes(compressed), -zlib.MAX_WBITS)
    if len(raw) != entry.uncompressed_size or zlib.crc32(raw) & 0xFFFFFFFF != entry.crc32:
        fail(f"{name}: inflated size/CRC32 mismatch")
    return raw


def frame_stats(payload: bytes) -> dict:
    counts = Counter(payload)
    top_id, top_count = min(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return {
        "min": min(counts),
        "max": max(counts),
        "distinct_ids": len(counts),
        "top_id": top_id,
        "top_share_ppm": top_count * 1_000_000 // len(payload),
    }


def payload_of(span: bytes, entry: Entry, *, streaming: bool = True) -> bytes:
    raw = decode_member_span(span, entry, streaming=streaming)
    prefix, _ = parse_npy(raw)
    return raw[prefix:]


# --------------------------------------------------------------------------
# slot resolution (shared by download, build and verify)
# --------------------------------------------------------------------------

SELECTION_COLUMNS = [
    "zip_path", "slot", "member", "trajectory", "frame", "span_start", "span_end",
    "compressed_size", "uncompressed_size", "crc32", "candidate_rank", "skipped_dominant",
    "top_id", "top_share_ppm", "distinct_ids", "fallback",
]


def resolve_slot(slot: Slot, zdir: Path, *, streaming: bool = True, allow_missing: bool = False):
    """Walk a slot's candidates in order.

    Returns ("fetch", candidate) for the first candidate whose cached span is
    missing or invalid (only when allow_missing), otherwise ("done", row).
    The first candidate whose top ID covers < 80% of its pixels is selected;
    if all MAX_CANDIDATES candidates are dominated, the least dominated one
    (earliest on ties) is taken and flagged fallback=1.
    """
    tried = []
    for rank, cand in enumerate(slot.candidates):
        path = candidate_file(zdir, cand)
        payload = None
        if path.is_file() and path.stat().st_size == cand.span_end - cand.span_start + 1:
            try:
                payload = payload_of(path.read_bytes(), cand.entry, streaming=streaming)
            except (RecipeError, zlib.error, ValueError, SyntaxError, struct.error, UnicodeDecodeError):
                if not allow_missing:
                    raise
                payload = None
        if payload is None:
            if allow_missing:
                return "fetch", cand
            fail(f"{cand.entry.name}: candidate span missing from {path}")
        stats = frame_stats(payload)
        tried.append((rank, cand, stats))
        if stats["top_share_ppm"] < DOMINANCE_LIMIT_PPM:
            return "done", selection_row(slot, rank, cand, stats, rank, False)
    rank, cand, stats = min(tried, key=lambda t: (t[2]["top_share_ppm"], t[0]))
    return "done", selection_row(slot, rank, cand, stats, len(tried) - 1, True)


def selection_row(slot: Slot, rank: int, cand: Candidate, stats: dict, skipped: int, fallback: bool) -> list[str]:
    e = cand.entry
    zip_path = "/".join(e.name.split("/")[:2]) + "/" + ARCHIVE_NAME
    return [
        zip_path, str(slot.slot), e.name, cand.trajectory, f"{cand.frame:06d}", str(cand.span_start), str(cand.span_end),
        str(e.compressed_size), str(e.uncompressed_size), f"{e.crc32:08x}", str(rank), str(skipped),
        str(stats["top_id"]), str(stats["top_share_ppm"]), str(stats["distinct_ids"]), "1" if fallback else "0",
    ]


def cmd_tail_info(args: argparse.Namespace) -> None:
    tail = Path(args.tail).read_bytes()
    if len(tail) != min(TAIL_BYTES, args.zip_size):
        fail(f"tail is {len(tail)} bytes")
    directory = parse_tail(tail, args.zip_size)
    print(directory.cd_offset, directory.cd_size, directory.entries, int(directory.zip64))


def cmd_slots(args: argparse.Namespace) -> None:
    source = source_by_path(Path(args.sources), args.zip_path)
    slots = load_plan(source, Path(args.zdir))
    for slot in slots:
        print(slot.slot, slot.trajectory, len(slot.candidates))


def cmd_next(args: argparse.Namespace) -> None:
    source = source_by_path(Path(args.sources), args.zip_path)
    zdir = Path(args.zdir)
    slot = load_plan(source, zdir)[args.slot]
    action, value = resolve_slot(slot, zdir, allow_missing=True)
    if action == "fetch":
        cand = value
        e = cand.entry
        print("\t".join(["fetch", str(cand.span_start), str(cand.span_end), str(candidate_file(zdir, cand)), e.name]))
    else:
        print("\t".join(["done"] + value))


def cmd_check_member(args: argparse.Namespace) -> None:
    source = source_by_path(Path(args.sources), args.zip_path)
    zdir = Path(args.zdir)
    for slot in load_plan(source, zdir):
        for cand in slot.candidates:
            if cand.entry.name == args.name:
                payload = payload_of(Path(args.entry).read_bytes(), cand.entry)
                stats = frame_stats(payload)
                verdict = "dominated" if stats["top_share_ppm"] >= DOMINANCE_LIMIT_PPM else "ok"
                print(
                    f"member_validation=ok name={args.name} crc32={cand.entry.crc32:08x} "
                    f"ids={stats['distinct_ids']} top_id={stats['top_id']} top_share={stats['top_share_ppm'] / 1e6:.3f} {verdict}"
                )
                return
    fail(f"{args.name} is not a planned candidate of {args.zip_path}")


# --------------------------------------------------------------------------
# build / verify
# --------------------------------------------------------------------------

def paths(repo_root: Path, data_dir: str) -> dict[str, Path]:
    root = (repo_root / data_dir).resolve()
    return {
        "data": root,
        "downloads": root / "downloads" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID / "samples.jsonl",
        "filtered": root / "filtered" / DATASET_ID,
    }


def zdir_of(download_root: Path, source: Source) -> Path:
    return download_root / "zips" / source.environment / source.difficulty


def read_selection_file(path: Path) -> list[list[str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    if not lines or lines[0].split("\t") != SELECTION_COLUMNS:
        fail(f"{path}: unexpected header")
    return [line.split("\t") for line in lines[1:] if line]


def sample_name(row: list[str]) -> str:
    env, difficulty, _ = row[0].split("/")
    return f"{env}__{difficulty}__{row[3]}__{row[4]}.u8"


def derive_selection(sources: list[Source], download_root: Path, *, streaming: bool) -> list[tuple[list[str], Candidate]]:
    out = []
    for source in sources:
        zdir = zdir_of(download_root, source)
        for slot in load_plan(source, zdir):
            _, row = resolve_slot(slot, zdir, streaming=streaming)
            cand = slot.candidates[int(row[10])]
            out.append((row, cand))
    return out


def cmd_build(args: argparse.Namespace) -> None:
    p = paths(Path(args.repo_root), args.data_dir)
    sources = load_sources(Path(args.sources))
    derived = derive_selection(sources, p["downloads"], streaming=True)
    recorded = read_selection_file(p["downloads"] / "selection.tsv")
    if recorded != [row for row, _ in derived]:
        fail("downloads/selection.tsv differs from the selection re-derived from the local cache")
    p["samples"].mkdir(parents=True, exist_ok=True)
    for stale in p["samples"].iterdir():
        if stale.is_file():
            stale.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    rows_out = []
    hashes = set()
    for row, cand in derived:
        zip_path = row[0]
        source = next(s for s in sources if s.zip_path == zip_path)
        span = candidate_file(zdir_of(p["downloads"], source), cand).read_bytes()
        payload = payload_of(span, cand.entry)
        stats = frame_stats(payload)
        if stats["distinct_ids"] < 2:
            fail(f"{cand.entry.name}: constant label map")
        digest = hashlib.sha256(payload).hexdigest()
        if digest in hashes:
            fail(f"{cand.entry.name}: duplicate payload")
        hashes.add(digest)
        name = sample_name(row)
        out = p["samples"] / name
        tmp = out.with_suffix(".part")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        rows_out.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(p["data"])),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(payload),
                "value_count": len(payload),
                "shape": list(SEG_SHAPE),
                "axes": ["image_row", "image_column"],
                "environment": source.environment,
                "difficulty": source.difficulty,
                "trajectory": cand.trajectory,
                "frame": cand.frame,
                "slot": int(row[1]),
                "candidate_rank": int(row[10]),
                "skipped_dominant": int(row[11]),
                "fallback": row[15] == "1",
                "source_archive": zip_path,
                "source_member": cand.entry.name,
                "member_crc32": row[9],
                "payload_sha256": digest,
                "min": stats["min"],
                "max": stats["max"],
                "distinct_ids": stats["distinct_ids"],
                "top_id": stats["top_id"],
                "top_share_ppm": stats["top_share_ppm"],
            }
        )
        print(f"sample {name} ids={stats['distinct_ids']} top={stats['top_id']}@{stats['top_share_ppm'] / 1e6:.3f} rank={row[10]}")
    tmp_index = p["index"].with_suffix(".part")
    with tmp_index.open("w", encoding="utf-8") as handle:
        for item in rows_out:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    os.replace(tmp_index, p["index"])
    ids = sorted(r["distinct_ids"] for r in rows_out)
    summary = {
        "dataset_id": DATASET_ID,
        "revision": REVISION,
        "archives": len({r["source_archive"] for r in rows_out}),
        "trajectories": len({(r["environment"], r["difficulty"], r["trajectory"]) for r in rows_out}),
        "samples": len(rows_out),
        "values": sum(r["value_count"] for r in rows_out),
        "bytes": sum(r["sample_size_bytes"] for r in rows_out),
        "slots_with_skips": sum(1 for r in rows_out if r["candidate_rank"] > 0),
        "dominated_candidates_skipped": sum(r["skipped_dominant"] for r in rows_out if not r["fallback"]),
        "fallback_slots": sum(1 for r in rows_out if r["fallback"]),
        "distinct_ids_min_median_max": [ids[0], ids[len(ids) // 2], ids[-1]],
        "max_top_share_ppm": max(r["top_share_ppm"] for r in rows_out),
        "global_min": min(r["min"] for r in rows_out),
        "global_max": max(r["max"] for r in rows_out),
    }
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print("build_summary " + json.dumps(summary, sort_keys=True))


def cmd_verify(args: argparse.Namespace) -> None:
    import tomllib

    p = paths(Path(args.repo_root), args.data_dir)
    sources = load_sources(Path(args.sources))
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("role") == "primary"]
    if len(series) != 1 or series[0].get("id") != SERIES_ID:
        fail("manifest must declare exactly one primary series " + SERIES_ID)
    series = series[0]
    if (series.get("numeric_kind"), series.get("bit_width"), series.get("endianness")) != ("uint", 8, "little"):
        fail("manifest series type is not uint8")

    # Independent re-derivation: one-shot inflate of every cached candidate,
    # without reading downloads/selection.tsv first.
    expected: dict[str, tuple[list[str], Candidate, Source]] = {}
    for source in sources:
        zdir = zdir_of(p["downloads"], source)
        slots = load_plan(source, zdir)
        for slot in slots:
            chosen = None
            share = []
            for rank, cand in enumerate(slot.candidates):
                path = candidate_file(zdir, cand)
                if not path.is_file():
                    break
                payload = payload_of(path.read_bytes(), cand.entry, streaming=False)
                top = max(payload.count(bytes([v])) for v in set(payload))
                share.append(top * 1_000_000 // SEG_VALUES)
                if share[-1] < DOMINANCE_LIMIT_PPM:
                    chosen = rank
                    break
            if chosen is None:
                if len(share) != len(slot.candidates):
                    fail(f"{source.zip_path} slot {slot.slot}: candidate spans missing before a non-dominated frame")
                chosen = min(range(len(share)), key=lambda r: (share[r], r))
            cand = slot.candidates[chosen]
            row = [source.zip_path, str(slot.slot), cand.entry.name, cand.trajectory, f"{cand.frame:06d}"]
            expected[sample_name(row)] = (row, cand, source)
    if len(expected) != SLOTS_PER_ARCHIVE * len(sources):
        fail(f"re-derived {len(expected)} selections for {len(sources)} archives")
    recorded = read_selection_file(p["downloads"] / "selection.tsv")
    if [r[:5] for r in recorded] != [v[0] for v in expected.values()]:
        fail("downloads/selection.tsv disagrees with the independently re-derived selection")

    rows = [json.loads(line) for line in p["index"].read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, expected {len(expected)}")
    on_disk = sorted(f.name for f in p["samples"].iterdir() if f.is_file())
    if on_disk != sorted(expected):
        fail("sample directory contents differ from the re-derived selection")
    seen_hashes: set[str] = set()
    total_bytes = 0
    fallbacks = 0
    for row in rows:
        name = Path(row["sample_path"]).name
        if name not in expected:
            fail(f"index row for unexpected sample {name}")
        sel, cand, source = expected.pop(name)
        fixed = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": SEG_VALUES,
            "value_count": SEG_VALUES,
            "source_archive": source.zip_path,
            "source_member": cand.entry.name,
            "trajectory": cand.trajectory,
            "member_crc32": f"{cand.entry.crc32:08x}",
        }
        for key, value in fixed.items():
            if row.get(key) != value:
                fail(f"{name}: index field {key}={row.get(key)!r}, expected {value!r}")
        sample = (p["data"] / row["sample_path"]).read_bytes()
        payload = payload_of(candidate_file(zdir_of(p["downloads"], source), cand).read_bytes(), cand.entry, streaming=False)
        if sample != payload:
            fail(f"{name}: sample bytes differ from the decoded upstream uint8 array")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row.get("payload_sha256") or digest in seen_hashes:
            fail(f"{name}: payload hash mismatch or duplicate sample")
        seen_hashes.add(digest)
        present = sorted(set(sample))
        top_id = max(present, key=lambda v: (sample.count(bytes([v])), -v))
        top_ppm = sample.count(bytes([top_id])) * 1_000_000 // SEG_VALUES
        checks = {"min": present[0], "max": present[-1], "distinct_ids": len(present), "top_id": top_id, "top_share_ppm": top_ppm}
        for key, value in checks.items():
            if row.get(key) != value:
                fail(f"{name}: index {key}={row.get(key)!r} but the stored bytes give {value!r}")
        if len(present) < 2:
            fail(f"{name}: constant label map")
        if top_ppm >= DOMINANCE_LIMIT_PPM:
            if not row.get("fallback"):
                fail(f"{name}: dominated frame ({top_ppm} ppm) not flagged as fallback")
            fallbacks += 1
        total_bytes += len(sample)
    if expected:
        fail(f"{len(expected)} selected members missing from the index")
    if series.get("sample_count") != len(rows) or series.get("total_size_bytes") != total_bytes:
        fail(
            f"manifest sample_count/total_size_bytes {series.get('sample_count')}/{series.get('total_size_bytes')} "
            f"!= realized {len(rows)}/{total_bytes}"
        )
    print(f"verify_summary samples={len(rows)} archives={len(sources)} bytes={total_bytes} fallback_slots={fallbacks}")


# --------------------------------------------------------------------------
# self-test on synthetic archives
# --------------------------------------------------------------------------

def _npy_bytes(payload: bytes, version: int = 1) -> bytes:
    header = "{'descr': '|u1', 'fortran_order': False, 'shape': (480, 640), }"
    lead = 10 if version == 1 else 12
    pad = 64 - (lead + len(header) + 1) % 64
    text = (header + " " * pad + "\n").encode("latin1")
    size = struct.pack("<H", len(text)) if version == 1 else struct.pack("<I", len(text))
    return b"\x93NUMPY" + bytes([version, 0]) + size + text + payload


def cmd_selftest(args: argparse.Namespace) -> None:
    import random
    import tempfile
    import zipfile

    rng = random.Random(7)
    env, diff = "testenv", "Easy"
    frames: dict[str, bytes] = {}
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / "seg_left.zip"
        with zipfile.ZipFile(zpath, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr(f"{env}/", b"")
            for t in range(5):
                zf.writestr(f"{env}/{diff}/P{t:03d}/pose_left.txt", b"0 0 0\n" * 40)
                for f in range(60 + 13 * t):
                    if (t + f) % 4 == 0:  # dominated frame (sky)
                        dom = bytearray([200]) * SEG_VALUES
                        for _ in range(500):
                            dom[rng.randrange(SEG_VALUES)] = 3
                        data = bytes(dom)
                    else:
                        data = bytes(rng.choice((5, 17, 99, 250)) for _ in range(64)) * (SEG_VALUES // 64)
                        data = bytes([f % 251]) + data[1:]
                    name = f"{env}/{diff}/P{t:03d}/seg_left/{f:06d}_left_seg.npy"
                    frames[name] = data
                    zf.writestr(name, _npy_bytes(data, 2 if f == 1 else 1))
        blob = zpath.read_bytes()
        directory = parse_tail(blob[-TAIL_BYTES:], len(blob))
        assert not directory.zip64
        cd = blob[directory.cd_offset : directory.cd_offset + directory.cd_size]
        entries = parse_central_directory(cd, directory)
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            infos = {i.filename: i for i in zf.infolist()}
        assert len(entries) == len(infos)
        for e in entries:
            i = infos[e.name]
            assert (e.local_offset, e.compressed_size, e.uncompressed_size, e.crc32) == (
                i.header_offset, i.compress_size, i.file_size, i.CRC)
        slots = plan_slots(entries, directory, env, diff)
        zdir = Path(tmp) / "z"
        (zdir / "members").mkdir(parents=True)
        fetches = 0
        rows = []
        for slot in slots:
            while True:
                action, value = resolve_slot(slot, zdir, allow_missing=True)
                if action == "done":
                    rows.append(value)
                    break
                cand = value
                candidate_file(zdir, cand).write_bytes(blob[cand.span_start : cand.span_end + 1])
                fetches += 1
        for row, slot in zip(rows, slots):
            cand = slot.candidates[int(row[10])]
            payload = payload_of(candidate_file(zdir, cand).read_bytes(), cand.entry, streaming=False)
            assert payload == frames[cand.entry.name], cand.entry.name
            assert int(row[13]) < DOMINANCE_LIMIT_PPM and row[15] == "0"
        skipped = sum(int(r[10]) > 0 for r in rows)
        # Corruption must be detected.
        cand = slots[0].candidates[0]
        bad = bytearray(blob[cand.span_start : cand.span_end + 1])
        bad[-5] ^= 0xFF
        try:
            payload_of(bytes(bad), cand.entry)
        except (RecipeError, zlib.error):
            pass
        else:
            fail("corrupted span was not rejected")
        # Wrong npy dtype must be rejected.
        try:
            parse_npy(_npy_bytes(frames[cand.entry.name]).replace(b"|u1", b"<i1"))
        except RecipeError:
            pass
        else:
            fail("wrong dtype accepted")
        # ZIP64 tail path: force ZIP64 records with zipfile's allowZip64 + large count.
        z64 = Path(tmp) / "z64.zip"
        with zipfile.ZipFile(z64, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as zf:
            for k in range(70000):
                zf.writestr(f"d/{k}", b"")
        b64 = z64.read_bytes()
        d64 = parse_tail(b64[-TAIL_BYTES:], len(b64))
        assert d64.zip64 and d64.entries == 70000
        assert len(parse_central_directory(b64[d64.cd_offset : d64.cd_offset + d64.cd_size], d64)) == 70000
    print(f"selftest=ok slots={len(slots)} fetches={fetches} slots_with_skips={skipped} zip64_tail=ok")


# --------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    s = sub.add_parser("sources-from-tree")
    s.add_argument("--tree", required=True)
    s.set_defaults(func=cmd_sources_from_tree)

    s = sub.add_parser("check-repo")
    s.add_argument("--repo-json", required=True)
    s.add_argument("--tree-json", required=True)
    s.add_argument("--sources", required=True)
    s.set_defaults(func=cmd_check_repo)

    s = sub.add_parser("check-license-page")
    s.add_argument("--page", required=True)
    s.set_defaults(func=cmd_check_license_page)

    s = sub.add_parser("check-headers")
    s.add_argument("--headers", required=True)
    s.add_argument("--body", required=True)
    s.add_argument("--size", type=int, required=True)
    s.add_argument("--etag", required=True)
    s.add_argument("--start", type=int, required=True)
    s.add_argument("--end", type=int, required=True)
    s.set_defaults(func=cmd_check_headers)

    s = sub.add_parser("tail-info")
    s.add_argument("--tail", required=True)
    s.add_argument("--zip-size", type=int, required=True)
    s.set_defaults(func=cmd_tail_info)

    for name, func in (("slots", cmd_slots), ("next", cmd_next), ("check-member", cmd_check_member)):
        s = sub.add_parser(name)
        s.add_argument("--sources", required=True)
        s.add_argument("--zip-path", required=True)
        s.add_argument("--zdir", required=True)
        if name == "next":
            s.add_argument("--slot", type=int, required=True)
        if name == "check-member":
            s.add_argument("--entry", required=True)
            s.add_argument("--name", required=True)
        s.set_defaults(func=func)

    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        s = sub.add_parser(name)
        s.add_argument("--repo-root", required=True)
        s.add_argument("--data-dir", required=True)
        s.add_argument("--sources", required=True)
        if name == "verify":
            s.add_argument("--manifest", required=True)
        s.set_defaults(func=func)

    s = sub.add_parser("selftest")
    s.set_defaults(func=cmd_selftest)

    args = parser.parse_args()
    try:
        args.func(args)
    except (RecipeError, OSError, ValueError, struct.error, zlib.error, SyntaxError, AssertionError) as exc:
        print(f"FATAL {args.command}: {exc!r}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
