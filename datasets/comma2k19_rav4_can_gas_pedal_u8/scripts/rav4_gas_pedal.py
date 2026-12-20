#!/usr/bin/env python3
"""comma2k19 Toyota RAV4 raw-CAN GAS_PEDAL (0x2C1) extraction (stdlib only).

Adapted from the accepted comma2k19_civic_can_steer_angle_rpm_i16 parser
(same ZIP64 range-fetch machinery), for the RAV4 chunks 1-2.

Network I/O lives in download.sh (curl). This module only parses what curl
fetched:

  check-small    validate the pinned small evidence files (card, licenses, DBC,
                 openpilot Toyota checksum / carstate sources)
  check-head     validate a resolve-URL HEAD dump (commit, size, LFS sha256)
  check-tail     validate the ZIP64 end-of-central-directory tail of one chunk
  plan           parse one chunk's central directory into one contiguous byte
                 range per segment covering raw_can/{src,data,t,address}
  pending        list planned segment ranges not yet present at exact length
  validate       validate every fetched range (local headers, inflate, CRC32,
                 NPY headers); delete transport-corrupt ranges
  build          emit one uint8 GAS_PEDAL sample per segment + index
  verify         independently re-derive everything from the downloads
  selftest       exercise ZIP64/NPY/CAN parsers on synthetic inputs
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import re
import statistics
import struct
import sys
import tomllib
import zipfile
import zlib
from array import array
from pathlib import Path

DATASET_ID = "comma2k19_rav4_can_gas_pedal_u8"
REVISION = "4bff77c7254c654c28d4c2726186b4e825adccee"
BASE_URL = f"https://huggingface.co/datasets/commaai/comma2k19/resolve/{REVISION}/raw_data"
RAV4_DONGLE = "b0c9d2329ad1606b"
CHUNKS = (1, 2)
LEAVES = ("src", "data", "t", "address")
RAW_CAN_DIR = "processed_log/CAN/raw_can"
TAIL_BYTES = 4096
EXPECTED_SEGMENTS = 382
NATURAL_RECORD_KIND = "comma2k19_one_minute_segment_raw_can_log"
SERIES_ID = "rav4_gas_pedal_u8"
CAN_ADDRESS = 0x2C1          # 705, GAS_PEDAL
PEDAL_BYTE = 6               # DBC GAS_PEDAL 55|8@0+ (Motorola start bit 55 -> byte 6, whole byte)
RELEASED_MASK = 0x08         # DBC GAS_RELEASED 3|1@0+ -> byte 0, bit 3
# Degenerate-series rule (identical in build and verify).
MIN_MESSAGES = 1000          # valid src-0 0x2C1 frames per segment
MAX_CHECKSUM_FAIL_FRAC = 0.01
MAX_RELEASED_VIOLATION_FRAC = 0.01   # whole-recipe cap on GAS_RELEASED=1 with pedal != 0
GAP_FLAG_S = 0.1             # inter-message gap flagged (~3x the ~32 ms period)
ROUTE_RE = re.compile(r"^([0-9a-f]{16})\|(\d{4}-\d{2}-\d{2}--\d{2}-\d{2}-\d{2})$")
SEGMENT_RE = re.compile(r"^\d{1,3}$")

# Exact lines the decode relies on (openpilot v0.5.13 commit pinned in small_files.tsv).
DBC_REQUIRED = {
    "toyota_rav4_2017_pt_generated.dbc": [
        "BO_ 705 GAS_PEDAL: 8 XXX",
        ' SG_ GAS_RELEASED : 3|1@0+ (1,0) [0|1] "" XXX',
        ' SG_ GAS_PEDAL : 55|8@0+ (0.005,0) [0|1] "" XXX',
    ],
    "toyotacan.py": [
        "  checksum = idh + idl + len(msg) + 1",
        "    checksum += ord(d_byte)",
    ],
    "carstate.py": [
        '    ("GAS_PEDAL", "GAS_PEDAL", 0),',
        '    ("GAS_PEDAL", 33),',
    ],
}

PLAN_BASE = ["chunk", "route", "segment", "range_start", "range_end", "relpath"]
PLAN_LEAF = ["offset", "end", "method", "flags", "crc32", "csize", "usize"]
PLAN_FIELDS = PLAN_BASE + [f"{leaf}_{k}" for leaf in LEAVES for k in PLAN_LEAF]

SIG_LOCAL = 0x04034B50
SIG_CENTRAL = 0x02014B50
SIG_EOCD = 0x06054B50
SIG_EOCD64 = 0x06064B50
SIG_LOCATOR64 = 0x07064B50


class TransportError(Exception):
    """Fetched bytes are not the expected member bytes (refetch may help)."""


class SemanticError(Exception):
    """Bytes are the exact published member but violate the content contract."""


# --------------------------------------------------------------------------
# pins
# --------------------------------------------------------------------------

def load_chunks(path: Path) -> dict[int, dict]:
    lines = path.read_text(encoding="ascii").splitlines()
    header = lines[0].split("\t")
    chunks: dict[int, dict] = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        row = dict(zip(header, line.split("\t")))
        k = int(row["chunk"])
        chunks[k] = {key: (value if key.endswith("sha256") else int(value)) for key, value in row.items()}
    if tuple(sorted(chunks)) != CHUNKS:
        raise SystemExit(f"chunks table must list chunks 1..2, got {sorted(chunks)}")
    return chunks


def load_small(path: Path) -> list[dict]:
    lines = path.read_text(encoding="ascii").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]


def check_dbc_texts(small_dir: Path) -> None:
    for name, needles in DBC_REQUIRED.items():
        lines = (small_dir / name).read_text(encoding="utf-8").splitlines()
        for needle in needles:
            if needle not in lines:
                raise SystemExit(f"{name} lacks the exact line {needle!r}")
    # GAS_PEDAL must be the only DBC message at 705 and carry exactly the two signals.
    dbc = (small_dir / "toyota_rav4_2017_pt_generated.dbc").read_text(encoding="utf-8")
    if len(re.findall(r"^BO_ 705 ", dbc, flags=re.MULTILINE)) != 1:
        raise SystemExit("DBC defines BO_ 705 more than once")
    block = dbc.split("BO_ 705 GAS_PEDAL: 8 XXX", 1)[1].split("\nBO_ ", 1)[0]
    sigs = re.findall(r"^ SG_ (\w+) :", block, flags=re.MULTILINE)
    if sorted(sigs) != ["GAS_PEDAL", "GAS_RELEASED"]:
        raise SystemExit(f"GAS_PEDAL block has unexpected signals {sigs}")


# --------------------------------------------------------------------------
# ZIP parsing
# --------------------------------------------------------------------------

def parse_zip64_extra(extra: bytes, usize: int, csize: int, offset: int) -> tuple[int, int, int]:
    pos = 0
    while pos + 4 <= len(extra):
        header_id, size = struct.unpack_from("<HH", extra, pos)
        body = extra[pos + 4 : pos + 4 + size]
        if len(body) != size:
            raise ValueError("truncated extra field")
        if header_id == 0x0001:
            cursor = 0
            if usize == 0xFFFFFFFF:
                (usize,) = struct.unpack_from("<Q", body, cursor)
                cursor += 8
            if csize == 0xFFFFFFFF:
                (csize,) = struct.unpack_from("<Q", body, cursor)
                cursor += 8
            if offset == 0xFFFFFFFF:
                (offset,) = struct.unpack_from("<Q", body, cursor)
                cursor += 8
        pos += 4 + size
    if 0xFFFFFFFF in (usize, csize, offset):
        raise ValueError("ZIP64 sentinel without matching zip64 extra field")
    return usize, csize, offset


def parse_central_directory(buf: bytes) -> list[dict]:
    entries = []
    pos = 0
    while pos < len(buf):
        if len(buf) - pos < 46:
            raise ValueError(f"truncated central directory header at {pos}")
        (sig, _made, _need, flags, method, _mtime, _mdate, crc, csize, usize,
         nlen, elen, clen, disk, _iattr, _eattr, offset) = struct.unpack_from("<IHHHHHHIIIHHHHHII", buf, pos)
        if sig != SIG_CENTRAL:
            raise ValueError(f"bad central directory signature at {pos}: {sig:#x}")
        if disk not in (0, 0xFFFF):
            raise ValueError("multi-disk archives are not supported")
        raw_name = buf[pos + 46 : pos + 46 + nlen]
        extra = buf[pos + 46 + nlen : pos + 46 + nlen + elen]
        if len(raw_name) != nlen or len(extra) != elen:
            raise ValueError(f"truncated central directory entry at {pos}")
        usize, csize, offset = parse_zip64_extra(extra, usize, csize, offset)
        name = raw_name.decode("utf-8" if flags & 0x800 else "cp437")
        entries.append({
            "name": name, "flags": flags, "method": method, "crc32": crc,
            "compressed_bytes": csize, "uncompressed_bytes": usize, "offset": offset,
        })
        pos += 46 + nlen + elen + clen
    if pos != len(buf):
        raise ValueError("central directory overran its declared size")
    return entries


def parse_tail(tail: bytes, archive_bytes: int) -> dict:
    """Locate the EOCD, ZIP64 locator and ZIP64 EOCD inside the archive tail."""
    base = archive_bytes - len(tail)
    eocd = tail.rfind(struct.pack("<I", SIG_EOCD))
    if eocd < 0 or len(tail) - eocd < 22:
        raise ValueError("end-of-central-directory record not found")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size32, cd_off32, comment_len) = struct.unpack_from("<IHHHHIIH", tail, eocd)
    if eocd + 22 + comment_len != len(tail):
        raise ValueError("EOCD comment does not end at the archive end")
    info = {"eocd_offset": base + eocd, "entries": n_total, "cd_bytes": cd_size32, "cd_offset": cd_off32, "zip64": False}
    locator = eocd - 20
    if locator >= 0 and struct.unpack_from("<I", tail, locator)[0] == SIG_LOCATOR64:
        _sig, _disk, eocd64_abs, total_disks = struct.unpack_from("<IIQI", tail, locator)
        rel = eocd64_abs - base
        if rel < 0 or rel + 56 > locator:
            raise ValueError("ZIP64 EOCD record lies outside the fetched tail")
        (sig64, rec_size, _made, _need, disk64, cd_disk64, n_disk64, n_total64,
         cd_size64, cd_off64) = struct.unpack_from("<IQHHIIQQQQ", tail, rel)
        if sig64 != SIG_EOCD64 or total_disks != 1 or disk64 != 0 or cd_disk64 != 0:
            raise ValueError("invalid ZIP64 EOCD record")
        if rel + 12 + rec_size != locator:
            raise ValueError("ZIP64 EOCD record is not followed by its locator")
        info.update({"zip64": True, "eocd64_offset": eocd64_abs, "entries": n_total64,
                     "cd_bytes": cd_size64, "cd_offset": cd_off64})
        if n_disk64 != n_total64:
            raise ValueError("multi-disk ZIP64 archive")
    elif 0xFFFFFFFF in (cd_size32, cd_off32) or 0xFFFF in (n_disk, n_total):
        raise ValueError("ZIP64 sentinels without ZIP64 locator")
    if disk or cd_disk:
        raise ValueError("multi-disk archive")
    if info["cd_offset"] + info["cd_bytes"] != info.get("eocd64_offset", info["eocd_offset"]):
        raise ValueError("central directory does not end where the EOCD begins")
    return info


def decode_local_entry(blob: bytes, member: str, flags_cd: int, method_cd: int, crc_cd: int,
                       csize_cd: int, usize_cd: int) -> bytes:
    """Validate one local-header+data slice and return the inflated member."""
    if len(blob) < 30:
        raise TransportError("shorter than a local file header")
    (sig, _need, flags, method, _mtime, _mdate, crc, csize, usize, nlen, elen) = struct.unpack_from("<IHHHHHIIIHH", blob, 0)
    if sig != SIG_LOCAL:
        raise TransportError(f"bad local header signature {sig:#x}")
    name = blob[30 : 30 + nlen].decode("utf-8" if flags & 0x800 else "cp437", errors="replace")
    if name != member:
        raise TransportError(f"local header names {name!r}, planned {member!r}")
    if flags != flags_cd or method != method_cd:
        raise TransportError("local header flags/method disagree with central directory")
    if flags & 0x1:
        raise SemanticError("encrypted member")
    extra = blob[30 + nlen : 30 + nlen + elen]
    if flags & 0x8:
        csize, usize, crc = csize_cd, usize_cd, crc_cd
    else:
        usize, csize, _ = parse_zip64_extra(extra, usize, csize, 0)
    if (crc, csize, usize) != (crc_cd, csize_cd, usize_cd):
        raise TransportError("local header crc/sizes disagree with central directory")
    data_start = 30 + nlen + elen
    trailer = len(blob) - data_start - csize
    allowed = {0} if not flags & 0x8 else {12, 16, 20, 24}
    if trailer not in allowed:
        raise TransportError(f"slice has {trailer} unexpected bytes after member data")
    data = blob[data_start : data_start + csize]
    if method == 8:
        inflater = zlib.decompressobj(-zlib.MAX_WBITS)
        try:
            raw = inflater.decompress(data) + inflater.flush()
        except zlib.error as exc:
            raise TransportError(f"inflate failed: {exc}") from exc
        if not inflater.eof or inflater.unused_data:
            raise TransportError("deflate stream does not end at the member boundary")
    elif method == 0:
        raw = data
    else:
        raise SemanticError(f"unsupported compression method {method}")
    if len(raw) != usize or (zlib.crc32(raw) & 0xFFFFFFFF) != crc:
        raise TransportError("inflated size/CRC32 mismatch")
    return raw


# --------------------------------------------------------------------------
# NPY + raw_can contract (build path)
# --------------------------------------------------------------------------

EXPECTED_DESCR = {"src": "<i8", "data": "|S8", "t": "<f8", "address": "<i8"}


def parse_npy_1d(raw: bytes, leaf: str) -> tuple[int, bytes]:
    if raw[:6] != b"\x93NUMPY":
        raise SemanticError(f"{leaf}: member lacks the NPY magic")
    major = raw[6]
    if major == 1:
        (header_len,) = struct.unpack_from("<H", raw, 8)
        start = 10
    elif major in (2, 3):
        (header_len,) = struct.unpack_from("<I", raw, 8)
        start = 12
    else:
        raise SemanticError(f"{leaf}: unsupported NPY version {major}")
    header_bytes = raw[start : start + header_len]
    if len(header_bytes) != header_len:
        raise SemanticError(f"{leaf}: truncated NPY header")
    header = ast.literal_eval(header_bytes.decode("utf-8" if major == 3 else "latin1"))
    if not isinstance(header, dict) or header.get("descr") != EXPECTED_DESCR[leaf] or header.get("fortran_order") is not False:
        raise SemanticError(f"{leaf}: unexpected NPY header {header!r}")
    shape = header.get("shape")
    if not (isinstance(shape, tuple) and len(shape) == 1 and isinstance(shape[0], int) and shape[0] > 0):
        raise SemanticError(f"{leaf}: unexpected NPY shape {shape!r}")
    body = raw[start + header_len :]
    if len(body) != shape[0] * 8:
        raise SemanticError(f"{leaf}: NPY body {len(body)} bytes != {shape[0]}*8")
    return shape[0], body


def member_name(chunk: int, route: str, segment: str, leaf: str) -> str:
    return f"Chunk_{chunk}/{route}/{segment}/{RAW_CAN_DIR}/{leaf}"


def decode_segment_blob(blob: bytes, row: dict) -> dict[str, bytes]:
    """Split a fetched segment range into its four members and inflate each."""
    expected_len = row["range_end"] - row["range_start"] + 1
    if len(blob) != expected_len:
        raise TransportError(f"length {len(blob)} != planned {expected_len}")
    out = {}
    for leaf in LEAVES:
        lo = row[f"{leaf}_offset"] - row["range_start"]
        hi = row[f"{leaf}_end"] - row["range_start"]
        out[leaf] = decode_local_entry(
            blob[lo:hi], member_name(row["chunk"], row["route"], row["segment"], leaf),
            row[f"{leaf}_flags"], row[f"{leaf}_method"], row[f"{leaf}_crc32"],
            row[f"{leaf}_csize"], row[f"{leaf}_usize"])
    return out


def raw_can_arrays(members: dict[str, bytes]) -> tuple[int, dict[str, bytes]]:
    bodies = {}
    counts = set()
    for leaf in LEAVES:
        n, body = parse_npy_1d(members[leaf], leaf)
        counts.add(n)
        bodies[leaf] = body
    if len(counts) != 1:
        raise SemanticError(f"raw_can arrays disagree in length: {sorted(counts)}")
    return counts.pop(), bodies


def toyota_checksum(address: int, frame: bytes) -> int:
    """openpilot v0.5.13 toyotacan.fix(): (addr_hi + addr_lo + len + sum(payload[:-1])) & 0xFF."""
    s = (address >> 8) + (address & 0xFF) + len(frame)
    for x in frame[:-1]:
        s += x
    return s & 0xFF


def extract_pedal(n: int, bodies: dict[str, bytes]) -> dict:
    """Build-path decode: select src-0 0x2C1 frames, checksum, stable sort by t, take byte 6."""
    addr = array("q")
    addr.frombytes(bodies["address"])
    src = array("q")
    src.frombytes(bodies["src"])
    t = array("d")
    t.frombytes(bodies["t"])
    if sys.byteorder != "little":
        addr.byteswap(); src.byteswap(); t.byteswap()
    data = bodies["data"]
    all_target = [i for i, a in enumerate(addr) if a == CAN_ADDRESS]
    selected = [i for i in all_target if src[i] == 0]
    good = []
    fails = 0
    for i in selected:
        frame = data[8 * i : 8 * i + 8]
        if toyota_checksum(CAN_ADDRESS, frame) == frame[7]:
            good.append(i)
        else:
            fails += 1
    order = sorted(good, key=lambda i: t[i])
    reordered = order != good
    values = [data[8 * i + PEDAL_BYTE] for i in order]
    released = [bool(data[8 * i] & RELEASED_MASK) for i in order]
    times = [t[i] for i in order]
    for x in times:
        if x != x or x in (float("inf"), float("-inf")):
            raise SemanticError("non-finite raw_can t")
    dts = [times[k + 1] - times[k] for k in range(len(times) - 1)]
    return {"values": values, "selected": len(selected), "other_src": len(all_target) - len(selected),
            "checksum_failures": fails, "reordered": reordered,
            "released_frames": sum(released),
            "released_violations": sum(1 for v, r in zip(values, released) if r and v != 0),
            "t_first": times[0] if times else None, "t_last": times[-1] if times else None,
            "dt_median": statistics.median(dts) if dts else None, "dt_max": max(dts) if dts else None,
            "gaps": sum(1 for d in dts if d > GAP_FLAG_S)}


def reject_reason(selected: int, fails: int, values: list[int]) -> str | None:
    if selected and fails / selected > MAX_CHECKSUM_FAIL_FRAC:
        return f"checksum_failures {fails}/{selected} > {MAX_CHECKSUM_FAIL_FRAC}"
    if len(values) < MIN_MESSAGES:
        return f"messages {len(values)} < {MIN_MESSAGES}"
    if min(values) == max(values):
        return f"constant value {values[0]}"
    return None


# --------------------------------------------------------------------------
# plan files
# --------------------------------------------------------------------------

def segment_stem(route: str, segment: str) -> str:
    match = ROUTE_RE.match(route)
    if not match or not SEGMENT_RE.match(segment):
        raise ValueError(f"unexpected route/segment {route!r}/{segment!r}")
    return f"{match.group(1)}_{match.group(2)}_seg{int(segment):02d}"


def build_plan_rows(chunk: int, entries: list[dict], cd_offset: int) -> list[dict]:
    ordered = sorted(entries, key=lambda e: e["offset"])
    offsets = [e["offset"] for e in ordered]
    if len(set(offsets)) != len(offsets):
        raise SystemExit(f"chunk {chunk}: duplicate local header offsets")
    position = {}
    for i, e in enumerate(ordered):
        parts = e["name"].split("/")
        if len(parts) >= 3 and parts[0] == f"Chunk_{chunk}" and "|" in parts[1]:
            if not parts[1].startswith(RAV4_DONGLE + "|"):
                raise SystemExit(f"chunk {chunk}: non-RAV4 segment directory {e['name']!r}")
        if len(parts) == 7 and "/".join(parts[3:6]) == RAW_CAN_DIR and parts[6] in LEAVES:
            if parts[0] != f"Chunk_{chunk}":
                raise SystemExit(f"chunk {chunk}: unexpected member path {e['name']!r}")
            position.setdefault((parts[1], parts[2]), {})[parts[6]] = i
    rows = []
    for (route, segment), leaf_pos in position.items():
        if set(leaf_pos) != set(LEAVES):
            raise SystemExit(f"chunk {chunk}: {route}/{segment} lacks raw_can members {set(LEAVES) - set(leaf_pos)}")
        idx = sorted(leaf_pos.values())
        if idx[-1] - idx[0] != len(LEAVES) - 1:
            raise SystemExit(f"chunk {chunk}: raw_can members of {route}/{segment} are not contiguous")
        row = {"chunk": chunk, "route": route, "segment": segment,
               "relpath": f"chunk_{chunk:02d}/{segment_stem(route, segment)}.rawcan"}
        for leaf, i in leaf_pos.items():
            e = ordered[i]
            end = ordered[i + 1]["offset"] if i + 1 < len(ordered) else cd_offset
            if e["method"] not in (0, 8) or e["flags"] & 0x1:
                raise SystemExit(f"chunk {chunk}: unsupported member encoding {e['name']!r}")
            if end - e["offset"] < 30 + len(e["name"].encode()) + e["compressed_bytes"]:
                raise SystemExit(f"chunk {chunk}: range too short for {e['name']!r}")
            row.update({f"{leaf}_offset": e["offset"], f"{leaf}_end": end, f"{leaf}_method": e["method"],
                        f"{leaf}_flags": e["flags"], f"{leaf}_crc32": e["crc32"],
                        f"{leaf}_csize": e["compressed_bytes"], f"{leaf}_usize": e["uncompressed_bytes"]})
        row["range_start"] = min(row[f"{leaf}_offset"] for leaf in LEAVES)
        row["range_end"] = max(row[f"{leaf}_end"] for leaf in LEAVES) - 1
        rows.append(row)
    rows.sort(key=lambda r: r["range_start"])
    return rows


def plan_text(rows: list[dict]) -> str:
    lines = ["\t".join(PLAN_FIELDS)]
    for r in rows:
        lines.append("\t".join(str(r[f]) for f in PLAN_FIELDS))
    return "\n".join(lines) + "\n"


def read_plans(plan_dir: Path) -> list[dict]:
    rows = []
    files = sorted(plan_dir.glob("chunk_*.plan.tsv"))
    if len(files) != len(CHUNKS):
        raise SystemExit(f"expected {len(CHUNKS)} plan files in {plan_dir}, found {len(files)}")
    for path in files:
        lines = path.read_text(encoding="utf-8").splitlines()
        if lines[0].split("\t") != PLAN_FIELDS:
            raise SystemExit(f"unexpected plan header in {path}")
        for line in lines[1:]:
            row = dict(zip(PLAN_FIELDS, line.split("\t")))
            for key in PLAN_FIELDS:
                if key not in ("route", "segment", "relpath"):
                    row[key] = int(row[key])
            rows.append(row)
    rows.sort(key=lambda r: (r["chunk"], r["range_start"]))
    if len(rows) != EXPECTED_SEGMENTS or len({r["relpath"] for r in rows}) != EXPECTED_SEGMENTS:
        raise SystemExit(f"plans list {len(rows)} segments; expected {EXPECTED_SEGMENTS} unique")
    return rows


# --------------------------------------------------------------------------
# subcommands: download-side
# --------------------------------------------------------------------------

def cmd_check_small(args: argparse.Namespace) -> int:
    small_dir = Path(args.dir)
    for item in load_small(Path(args.table)):
        path = small_dir / item["name"]
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if digest != item["sha256"] or len(data) != int(item["size_bytes"]):
            path.unlink()
            raise SystemExit(f"{item['name']}: sha256/size {digest}/{len(data)} != pinned {item['sha256']}/{item['size_bytes']}")
    card = (small_dir / "hf_dataset_card_README.md").read_text(encoding="utf-8")
    front = card.split("---", 2)
    if len(front) < 3 or not re.search(r"^license:\s*mit\s*$", front[1], flags=re.MULTILINE):
        raise SystemExit("HF dataset card front matter does not declare license: mit")
    if "processed_log__CAN__raw_can__data" not in card:
        raise SystemExit("HF dataset card does not list the raw_can members")
    gh_readme = (small_dir / "comma2k19_github_README.md").read_text(encoding="utf-8")
    if "Chunks 1-2 of the dataset are of the RAV4 and the rest is the civic" not in gh_readme or RAV4_DONGLE not in gh_readme:
        raise SystemExit("GitHub README lacks the RAV4 chunk/dongle statement")
    for lic in ("comma2k19_github_LICENSE", "openpilot_LICENSE"):
        text = (small_dir / lic).read_text(encoding="utf-8")
        if "Permission is hereby granted, free of charge" not in text:
            raise SystemExit(f"{lic} is not the MIT grant")
    check_dbc_texts(small_dir)
    print("small_files_ok license=MIT dbc_layout_ok toyota_checksum_source_ok rav4_dongle_documented")
    return 0


def cmd_check_head(args: argparse.Namespace) -> int:
    text = Path(args.headers).read_text(encoding="iso-8859-1")
    blocks = [b for b in re.split(r"(?=^HTTP/)", text, flags=re.MULTILINE) if b.strip()]
    hub = None
    for block in blocks:
        if re.search(r"^x-repo-commit:", block, flags=re.IGNORECASE | re.MULTILINE):
            hub = block
    if hub is None:
        raise SystemExit("resolve response carries no x-repo-commit header")

    def header(name: str) -> str:
        match = re.search(rf"^{name}:\s*(.+?)\s*$", hub, flags=re.IGNORECASE | re.MULTILINE)
        if not match:
            raise SystemExit(f"resolve response lacks {name}")
        return match.group(1).strip().strip('"')
    status = int(re.match(r"HTTP/\S+\s+(\d+)", hub).group(1))
    commit, size, etag = header("x-repo-commit"), int(header("x-linked-size")), header("x-linked-etag")
    if status not in (200, 301, 302, 303, 307, 308):
        raise SystemExit(f"unexpected resolve status {status}")
    if commit != REVISION or size != args.size or etag != args.sha256:
        raise SystemExit(f"archive identity changed: commit={commit} size={size} etag={etag}")
    print(f"head_ok chunk={args.chunk} commit={commit} bytes={size} lfs_sha256={etag}")
    return 0


def cmd_check_tail(args: argparse.Namespace) -> int:
    pins = load_chunks(Path(args.chunks))[args.chunk]
    tail = Path(args.tail).read_bytes()
    if len(tail) != TAIL_BYTES:
        raise SystemExit(f"chunk {args.chunk}: tail is {len(tail)} bytes, expected {TAIL_BYTES}")
    info = parse_tail(tail, pins["archive_bytes"])
    got = (info["zip64"], info.get("eocd64_offset"), info["cd_offset"], info["cd_bytes"], info["entries"])
    want = (True, pins["eocd64_offset"], pins["cd_offset"], pins["cd_bytes"], pins["cd_entries"])
    if got != want:
        raise SystemExit(f"chunk {args.chunk}: EOCD {got} disagrees with pins {want}")
    print(f"tail_ok chunk={args.chunk} cd_offset={info['cd_offset']} cd_bytes={info['cd_bytes']} entries={info['entries']}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    pins = load_chunks(Path(args.chunks))[args.chunk]
    cd = Path(args.cd).read_bytes()
    if hashlib.sha256(cd).hexdigest() != pins["cd_sha256"] or len(cd) != pins["cd_bytes"]:
        raise SystemExit(f"chunk {args.chunk}: central directory bytes do not match the pin")
    entries = parse_central_directory(cd)
    if len(entries) != pins["cd_entries"]:
        raise SystemExit(f"chunk {args.chunk}: {len(entries)} entries, pinned {pins['cd_entries']}")
    rows = build_plan_rows(args.chunk, entries, pins["cd_offset"])
    text = plan_text(rows)
    range_bytes = sum(r["range_end"] - r["range_start"] + 1 for r in rows)
    npy_bytes = sum(r[f"{leaf}_usize"] for r in rows for leaf in LEAVES)
    digest = hashlib.sha256(text.encode()).hexdigest()
    got = (len(rows), range_bytes, npy_bytes)
    want = (pins["segments"], pins["range_bytes"], pins["npy_bytes"])
    if got != want:
        raise SystemExit(f"chunk {args.chunk}: plan {got} disagrees with pins {want}")
    if pins["plan_sha256"] != digest:
        raise SystemExit(f"chunk {args.chunk}: plan sha256 {digest} != pinned {pins['plan_sha256']}")
    out = Path(args.out)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(out)
    print(f"plan_ok chunk={args.chunk} segments={len(rows)} range_bytes={range_bytes} npy_bytes={npy_bytes} plan_sha256={digest}")
    return 0


def cmd_plan_digest(args: argparse.Namespace) -> int:
    """Developer helper: print plan pins for a central directory (no pin check)."""
    cd = Path(args.cd).read_bytes()
    entries = parse_central_directory(cd)
    rows = build_plan_rows(args.chunk, entries, args.cd_offset)
    text = plan_text(rows)
    print(args.chunk, len(rows), sum(r["range_end"] - r["range_start"] + 1 for r in rows),
          sum(r[f"{leaf}_usize"] for r in rows for leaf in LEAVES), hashlib.sha256(text.encode()).hexdigest())
    return 0


def cmd_pending(args: argparse.Namespace) -> int:
    members_dir = Path(args.members_dir)
    count = 0
    for row in read_plans(Path(args.plan_dir)):
        if args.chunk is not None and row["chunk"] != args.chunk:
            continue
        path = members_dir / row["relpath"]
        if path.is_file() and path.stat().st_size == row["range_end"] - row["range_start"] + 1:
            continue
        count += 1
        if not args.count:
            print(row["chunk"], row["range_start"], row["range_end"], row["relpath"])
    if args.count:
        print(count)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    members_dir = Path(args.members_dir)
    rows = read_plans(Path(args.plan_dir))
    missing = corrupt = 0
    messages = 0
    for row in rows:
        path = members_dir / row["relpath"]
        if not path.is_file():
            missing += 1
            continue
        try:
            members = decode_segment_blob(path.read_bytes(), row)
        except TransportError as exc:
            corrupt += 1
            print(f"corrupt_range deleted path={row['relpath']} reason={exc}")
            path.unlink()
            continue
        except SemanticError as exc:
            raise SystemExit(f"FATAL semantic error in {row['route']}/{row['segment']}: {exc}")
        try:
            n, _bodies = raw_can_arrays(members)
        except SemanticError as exc:
            raise SystemExit(f"FATAL semantic error in {row['route']}/{row['segment']}: {exc}")
        messages += n
    print(f"validate segments={len(rows)} missing={missing} corrupt_deleted={corrupt} raw_can_messages={messages}")
    if missing or corrupt:
        return 3
    if args.summary:
        Path(args.summary).write_text(json.dumps({
            "dataset_id": DATASET_ID, "revision": REVISION, "segments": len(rows),
            "raw_can_messages": messages,
            "range_bytes": sum(r["range_end"] - r["range_start"] + 1 for r in rows),
        }, indent=1) + "\n", encoding="utf-8")
    return 0


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    check_dbc_texts(downloads / "small")
    rows = read_plans(downloads / "plan")
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    out_dir = Path(args.samples_dir) / SERIES_ID
    for path in (index_path.parent, stats_path.parent, out_dir):
        path.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    agg = hashlib.sha256()
    hashes: dict[str, str] = {}
    index_rows: list[dict] = []
    rejected: list[dict] = []
    reordered_segments = 0
    released_frames = released_violations = frames_seen = other_src = 0
    for row in rows:
        members = decode_segment_blob((downloads / "members" / row["relpath"]).read_bytes(), row)
        n, bodies = raw_can_arrays(members)
        stem = segment_stem(row["route"], row["segment"])
        sig = extract_pedal(n, bodies)
        values = sig["values"]
        frames_seen += len(values)
        released_frames += sig["released_frames"]
        released_violations += sig["released_violations"]
        other_src += sig["other_src"]
        reason = reject_reason(sig["selected"], sig["checksum_failures"], values)
        payload = bytes(values)
        digest = hashlib.sha256(payload).hexdigest()
        if reason is None and digest in hashes:
            reason = f"duplicate payload of {hashes[digest]}"
        if reason:
            rejected.append({"route": row["route"], "segment": int(row["segment"]), "reason": reason,
                             "frames": len(values)})
            continue
        hashes[digest] = f"{row['route']}/{row['segment']}"
        reordered_segments += sig["reordered"]
        out = out_dir / f"{stem}.bin"
        if out.exists():
            raise SystemExit(f"sample name collision {out}")
        out.write_bytes(payload)
        agg.update(payload)
        zeros = values.count(0)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": out.relative_to(data_root).as_posix(),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "role": "primary",
            "natural_record_kind": NATURAL_RECORD_KIND,
            "sample_rank": 1,
            "sample_shape": [len(values)],
            "sample_axes": ["can_message_33hz"],
            "source_url": f"{BASE_URL}/Chunk_{row['chunk']}.zip",
            "source_member": member_name(row["chunk"], row["route"], row["segment"], "data"),
            "source_member_crc32": {leaf: f"{row[f'{leaf}_crc32']:08x}" for leaf in LEAVES},
            "chunk": row["chunk"],
            "dongle_id": row["route"].split("|")[0],
            "route": row["route"],
            "segment": int(row["segment"]),
            "can_address": CAN_ADDRESS,
            "can_src": 0,
            "dbc_message": "GAS_PEDAL",
            "dbc_signal": "GAS_PEDAL",
            "dbc_scale": 0.005,
            "raw_can_messages": n,
            "selected_messages": sig["selected"],
            "checksum_failures": sig["checksum_failures"],
            "gas_released_frames": sig["released_frames"],
            "gas_released_nonzero_pedal": sig["released_violations"],
            "reordered_by_t": sig["reordered"],
            "t_first": sig["t_first"],
            "t_last": sig["t_last"],
            "dt_median_s": sig["dt_median"],
            "dt_max_s": sig["dt_max"],
            "gaps_over_100ms": sig["gaps"],
            "min": min(values),
            "max": max(values),
            "zero_fraction": round(zeros / len(values), 6),
            "distinct_values": len(set(values)),
            "sample_sha256": digest,
        })
    if other_src:
        print(f"note: {other_src} 0x2C1 frames on buses other than src 0 were ignored")
    if frames_seen and released_violations / frames_seen > MAX_RELEASED_VIOLATION_FRAC:
        raise SystemExit(f"GAS_RELEASED=1 with nonzero pedal in {released_violations}/{frames_seen} frames: "
                         "byte-6 layout does not behave as the pedal position")
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")
    if not index_rows:
        raise SystemExit("no samples kept")
    counts = [r["value_count"] for r in index_rows]
    if sum(counts) < 10_000 or statistics.median(counts) < 1_000:
        raise SystemExit("series misses the acceptance floors")
    all_zero = sum(round(r["zero_fraction"] * r["value_count"]) for r in index_rows)
    series_stats = {
        "samples": len(index_rows), "values": sum(counts), "bytes": total_bytes,
        "values_min": min(counts), "values_median": statistics.median(counts), "values_max": max(counts),
        "global_min": min(r["min"] for r in index_rows), "global_max": max(r["max"] for r in index_rows),
        "zero_fraction": round(all_zero / sum(counts), 6),
        "checksum_failures": sum(r["checksum_failures"] for r in index_rows),
        "segments_with_gaps": sum(1 for r in index_rows if r["gaps_over_100ms"]),
        "routes": len({r["route"] for r in index_rows}),
        "chunks": sorted({r["chunk"] for r in index_rows}),
        "rejected": rejected,
        "rejected_by_kind": dict(sorted(statistics_counter(item["reason"].split(" ")[0] for item in rejected).items())),
        "aggregate_sha256": agg.hexdigest(),
    }
    tmp_index = index_path.with_suffix(".tmp")
    with tmp_index.open("w", encoding="utf-8") as handle:
        for item in index_rows:
            handle.write(json.dumps(item, sort_keys=True) + "\n")
    tmp_index.replace(index_path)
    stats_doc = {"dataset_id": DATASET_ID, "revision": REVISION, "segments_planned": len(rows),
                 "segments_reordered_by_t": reordered_segments, "frames_all_segments": frames_seen,
                 "gas_released_frames_all_segments": released_frames,
                 "gas_released_nonzero_pedal_all_segments": released_violations,
                 "other_src_frames": other_src,
                 "series": {SERIES_ID: series_stats}, "samples": len(index_rows), "bytes": total_bytes}
    stats_path.write_text(json.dumps(stats_doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(SERIES_ID, json.dumps({k: v for k, v in series_stats.items() if k != "rejected"}, sort_keys=True))
    for item in rejected:
        print(f"  rejected {item['route']}/{item['segment']}: {item['reason']}")
    print(f"build_total samples={len(index_rows)} bytes={total_bytes} rejected={len(rejected)} "
          f"reordered_segments={reordered_segments} released_frames={released_frames} "
          f"released_nonzero_pedal={released_violations}")
    return 0


def statistics_counter(items) -> dict:
    out: dict[str, int] = {}
    for item in items:
        out[item] = out.get(item, 0) + 1
    return out


# --------------------------------------------------------------------------
# verify (independent re-derivation from downloaded central directories)
# --------------------------------------------------------------------------

NPY_HEADER_RE = re.compile(r"^\{'descr': '([^']+)', 'fortran_order': False, 'shape': \((\d+),\), \}\s*$")


def verify_npy(raw: bytes, descr: str) -> tuple[int, bytes]:
    if raw[:8] == b"\x93NUMPY\x01\x00":
        hl = int.from_bytes(raw[8:10], "little")
        header, body = raw[10 : 10 + hl].decode("latin1"), raw[10 + hl :]
    elif raw[:8] == b"\x93NUMPY\x02\x00":
        hl = int.from_bytes(raw[8:12], "little")
        header, body = raw[12 : 12 + hl].decode("latin1"), raw[12 + hl :]
    else:
        raise SystemExit("verify: NPY magic/version")
    m = NPY_HEADER_RE.match(header)
    if not m or m.group(1) != descr:
        raise SystemExit(f"verify: NPY header {header!r}")
    n = int(m.group(2))
    if len(body) != 8 * n:
        raise SystemExit("verify: NPY body length")
    return n, body


def verify_checksum(address: int, frame: bytes) -> bool:
    """Independent form: the checksum byte equals the byte sum of id bytes, DLC and payload, mod 256."""
    want = sum(address.to_bytes(2, "big")) + 8 + sum(frame[0:7])
    return want % 256 == frame[7]


def cmd_verify(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    chunks = load_chunks(Path(args.chunks))
    check_dbc_texts(downloads / "small")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    primaries = {s["id"]: s for s in manifest["series"] if s.get("role") == "primary"}
    if set(primaries) != {SERIES_ID}:
        raise SystemExit(f"verify: manifest primaries {sorted(primaries)} != [{SERIES_ID}]")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))

    # Re-derive the segment set straight from the central directories.
    segments = []
    for k, pins in chunks.items():
        cd = (downloads / "chunks" / f"Chunk_{k:02d}.central_directory.bin").read_bytes()
        if hashlib.sha256(cd).hexdigest() != pins["cd_sha256"]:
            raise SystemExit(f"verify: chunk {k} central directory hash")
        entries = parse_central_directory(cd)
        offsets = sorted(e["offset"] for e in entries) + [pins["cd_offset"]]
        next_offset = dict(zip(offsets[:-1], offsets[1:]))
        found: dict[tuple[str, str], dict] = {}
        for e in entries:
            name = e["name"]
            parts = name.split("/")
            if len(parts) >= 2 and "|" in parts[1] and not parts[1].startswith(RAV4_DONGLE + "|"):
                raise SystemExit(f"verify: non-RAV4 route {parts[1]}")
            prefix, sep, leaf = name.rpartition(f"/{RAW_CAN_DIR}/")
            if not sep or leaf not in LEAVES:
                continue
            _c, route, segment = prefix.split("/")
            e["end"] = next_offset[e["offset"]]
            found.setdefault((route, segment), {})[leaf] = e
        for (route, segment), leaves in sorted(found.items(), key=lambda kv: min(e["offset"] for e in kv[1].values())):
            segments.append((k, route, segment, leaves))
    if len(segments) != EXPECTED_SEGMENTS:
        raise SystemExit(f"verify: {len(segments)} segments in central directories")

    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("verify: duplicate index sample paths")
    expected_paths = set()
    n_ok = n_values = n_bytes = n_rejected = 0
    agg = hashlib.sha256()
    hashes: set[str] = set()
    frames_seen = violations = 0
    for k, route, segment, leaves in segments:
        start = min(e["offset"] for e in leaves.values())
        blob = (downloads / "members" / f"chunk_{k:02d}" / f"{segment_stem(route, segment)}.rawcan").read_bytes()
        if len(blob) != max(e["end"] for e in leaves.values()) - start:
            raise SystemExit(f"verify: range length {route}/{segment}")
        arrays = {}
        for leaf, e in leaves.items():
            piece = blob[e["offset"] - start : e["end"] - start]
            nlen, elen = struct.unpack_from("<HH", piece, 26)
            if piece[:4] != b"PK\x03\x04" or piece[30 : 30 + nlen].decode() != e["name"]:
                raise SystemExit(f"verify: local header {e['name']}")
            payload = piece[30 + nlen + elen : 30 + nlen + elen + e["compressed_bytes"]]
            raw = zlib.decompress(payload, -15) if e["method"] == 8 else payload
            if zlib.crc32(raw) != e["crc32"] or len(raw) != e["uncompressed_bytes"]:
                raise SystemExit(f"verify: CRC32 mismatch {e['name']}")
            arrays[leaf] = verify_npy(raw, EXPECTED_DESCR[leaf])
        n = arrays["address"][0]
        if {a[0] for a in arrays.values()} != {n}:
            raise SystemExit(f"verify: raw_can length mismatch {route}/{segment}")
        addr = struct.unpack(f"<{n}q", arrays["address"][1])
        src = struct.unpack(f"<{n}q", arrays["src"][1])
        tt = struct.unpack(f"<{n}d", arrays["t"][1])
        data = arrays["data"][1]
        msgs = []
        selected = fails = 0
        for i in range(n):
            if addr[i] != CAN_ADDRESS or src[i] != 0:
                continue
            selected += 1
            frame = data[8 * i : 8 * i + 8]
            if not verify_checksum(CAN_ADDRESS, frame):
                fails += 1
                continue
            # DBC GAS_PEDAL 55|8@0+: Motorola MSB at bit 55 = byte 55 // 8 = 6, bit 7, 8 bits -> whole byte 6.
            code = (int.from_bytes(frame, "big") >> (8 * (7 - 55 // 8))) & 0xFF
            released = (frame[3 // 8] >> (3 % 8)) & 1
            msgs.append((tt[i], i, code, released))
        msgs.sort()  # by t, ties by original position == stable sort by t
        values = [m[2] for m in msgs]
        frames_seen += len(values)
        violations += sum(1 for m in msgs if m[3] and m[2])
        path = f"samples/{DATASET_ID}/{SERIES_ID}/{segment_stem(route, segment)}.bin"
        reason = reject_reason(selected, fails, values)
        sample_want = bytes(values)
        digest_want = hashlib.sha256(sample_want).hexdigest()
        if reason is None and digest_want in hashes:
            reason = "duplicate payload"
        if reason:
            n_rejected += 1
            if path in by_path:
                raise SystemExit(f"verify: {path} should be rejected ({reason})")
            continue
        expected_paths.add(path)
        row = by_path.get(path)
        if row is None:
            raise SystemExit(f"verify: missing index row {path}")
        sample = (data_root / path).read_bytes()
        if sample != sample_want:
            raise SystemExit(f"verify: sample bytes differ from re-decoded CAN frames {path}")
        if len(set(sample)) < 2:
            raise SystemExit(f"verify: constant sample {path}")
        hashes.add(digest_want)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(sample),
            "value_count": len(values), "min": min(values), "max": max(values),
            "distinct_values": len(set(values)), "sample_sha256": digest_want, "checksum_failures": fails,
            "selected_messages": selected, "raw_can_messages": n, "chunk": k, "route": route,
            "segment": int(segment), "can_address": CAN_ADDRESS, "role": "primary",
            "natural_record_kind": NATURAL_RECORD_KIND,
        }
        for key, want_v in checks.items():
            if row.get(key) != want_v:
                raise SystemExit(f"verify: index field {key} for {path}: {row.get(key)!r} != {want_v!r}")
        n_ok += 1
        n_values += len(values)
        n_bytes += len(sample)
        agg.update(sample)
    if frames_seen and violations / frames_seen > MAX_RELEASED_VIOLATION_FRAC:
        raise SystemExit(f"verify: GAS_RELEASED/pedal disagreement {violations}/{frames_seen}")
    if expected_paths != set(by_path):
        raise SystemExit(f"verify: index has {len(set(by_path) - expected_paths)} unexpected rows")
    on_disk = {p.relative_to(data_root).as_posix() for p in (Path(args.samples_dir) / SERIES_ID).iterdir()}
    others = [p for p in Path(args.samples_dir).iterdir() if p.name != SERIES_ID]
    if on_disk != expected_paths or others:
        raise SystemExit(f"verify: sample directories have {len(on_disk ^ expected_paths) + len(others)} unexpected/missing entries")
    ms = primaries[SERIES_ID]
    if ms["sample_count"] != n_ok or ms["total_size_bytes"] != n_bytes:
        raise SystemExit(f"verify: manifest sample_count/total_size_bytes {ms['sample_count']}/{ms['total_size_bytes']} "
                         f"!= realized {n_ok}/{n_bytes}")
    if ms["numeric_kind"] != "uint" or ms["bit_width"] != 8:
        raise SystemExit("verify: manifest numeric kind/width")
    s = stats["series"][SERIES_ID]
    if s["aggregate_sha256"] != agg.hexdigest() or s["samples"] != n_ok or len(s["rejected"]) != n_rejected:
        raise SystemExit("verify: build stats disagree with re-derivation")
    if stats["gas_released_nonzero_pedal_all_segments"] != violations or stats["frames_all_segments"] != frames_seen:
        raise SystemExit("verify: GAS_RELEASED cross-check totals disagree with build stats")
    counts = sorted(r["value_count"] for r in rows)
    if n_values < 10_000 or statistics.median(counts) < 1_000:
        raise SystemExit("verify: acceptance floors")
    print(f"verify_ok series={SERIES_ID} samples={n_ok} values={n_values} bytes={n_bytes} "
          f"median_values={statistics.median(counts)} min_values={counts[0]} rejected={n_rejected} "
          f"released_nonzero_pedal={violations}/{frames_seen} aggregate_sha256={agg.hexdigest()}")
    return 0


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def make_npy(descr: str, body: bytes, n: int, major: int = 1) -> bytes:
    header = "{'descr': '%s', 'fortran_order': False, 'shape': (%d,), }" % (descr, n)
    prefix_len = 10 if major == 1 else 12
    pad = 64 - (prefix_len + len(header) + 1) % 64
    header = header + " " * pad + "\n"
    length = struct.pack("<H", len(header)) if major == 1 else struct.pack("<I", len(header))
    return b"\x93NUMPY" + bytes([major, 0]) + length + header.encode("latin1") + body


def make_frame(address: int, payload7: bytes) -> bytes:
    return payload7 + bytes([toyota_checksum(address, payload7 + b"\x00")])


def synthetic_raw_can(seed: int, n_each: int = 1200, bad_at: int | None = None) -> tuple[dict[str, bytes], list[int]]:
    """Interleave GAS_PEDAL frames, foreign traffic and a non-zero-src copy of 0x2C1."""
    src, addr, tt, data = [], [], [], []
    pedal = []
    t0 = 1000.0 + seed
    for k in range(n_each):
        p = max(0, (k * 3 + seed) % 180 - 60)
        b0 = RELEASED_MASK if p == 0 and k % 2 else 0
        f1 = make_frame(CAN_ADDRESS, bytes([b0, 0x0C, k & 0xFF, 0x0C, 0x4F, 0xBF, p]))
        if bad_at is not None and k == bad_at:
            f1 = f1[:7] + bytes([f1[7] ^ 0x01])
        else:
            pedal.append(p)
        for a, s, f in ((CAN_ADDRESS, 0, f1), (0x1D0, 0, b"\x01" * 8), (0x224, 0, b"\x02" * 8),
                        (CAN_ADDRESS, 128, f1[:6] + b"\x77" + f1[7:]), (0x2E4, 128, b"\x00" * 8)):
            src.append(s); addr.append(a); tt.append(t0 + 0.032 * k); data.append(f)
    n = len(src)
    members = {
        "src": make_npy("<i8", struct.pack(f"<{n}q", *src), n),
        "data": make_npy("|S8", b"".join(data), n),
        "t": make_npy("<f8", struct.pack(f"<{n}d", *tt), n, 2),
        "address": make_npy("<i8", struct.pack(f"<{n}q", *addr), n),
    }
    return members, pedal


def cmd_selftest(_args: argparse.Namespace) -> int:
    # Real 0x2C1 src-0 frames from the probe (Chunk_1 2018-07-30--13-44-30/8).
    for hexframe, value, released in (("000c620c4fbf0053", 0, 0), ("00081b07e7be0da7", 13, 0),
                                      ("0012bb0801be44a3", 68, 0)):
        frame = bytes.fromhex(hexframe)
        assert toyota_checksum(CAN_ADDRESS, frame) == frame[7] and verify_checksum(CAN_ADDRESS, frame), hexframe
        assert frame[PEDAL_BYTE] == value and bool(frame[0] & RELEASED_MASK) == bool(released)
        assert (int.from_bytes(frame, "big") >> 8) & 0xFF == value
        bad = frame[:7] + bytes([frame[7] ^ 0x02])
        assert toyota_checksum(CAN_ADDRESS, bad) != bad[7] and not verify_checksum(CAN_ADDRESS, bad)

    # Real zipfile archive: two segments, raw_can members contiguous, forced ZIP64 on one.
    segs = {}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for seg, method, bad in (("0", zipfile.ZIP_DEFLATED, 5), ("1", zipfile.ZIP_STORED, None)):
            base = f"Chunk_1/{RAV4_DONGLE}|2018-07-30--13-44-30/{seg}"
            zf.writestr(f"{base}/global_pose/frame_times", b"x" * 77, compress_type=method)
            zf.writestr(f"{base}/{RAW_CAN_DIR}/", b"")
            members, pedal = synthetic_raw_can(int(seg), bad_at=bad)
            segs[seg] = (members, pedal)
            for leaf in LEAVES:
                info = zipfile.ZipInfo(f"{base}/{RAW_CAN_DIR}/{leaf}")
                info.compress_type = method
                with zf.open(info, "w", force_zip64=(seg == "0")) as handle:
                    handle.write(members[leaf])
            zf.writestr(f"{base}/processed_log/CAN/speed/t", b"y" * 99, compress_type=method)
    archive = buf.getvalue()
    info = parse_tail(archive[-TAIL_BYTES:], len(archive))
    cd = archive[info["cd_offset"] : info["cd_offset"] + info["cd_bytes"]]
    rows = build_plan_rows(1, parse_central_directory(cd), info["cd_offset"])
    assert len(rows) == 2
    text = plan_text(rows)
    for row in rows:
        blob = archive[row["range_start"] : row["range_end"] + 1]
        members = decode_segment_blob(blob, row)
        want_members, pedal = segs[row["segment"]]
        assert members == want_members
        n, bodies = raw_can_arrays(members)
        s = extract_pedal(n, bodies)
        assert s["values"] == pedal, "signal decode mismatch"
        assert s["checksum_failures"] == (1 if row["segment"] == "0" else 0)
        assert s["selected"] == 1200 and s["other_src"] == 1200 and not s["reordered"]
        assert s["released_frames"] > 0 and s["released_violations"] == 0
        assert reject_reason(s["selected"], s["checksum_failures"], s["values"]) is None
        try:
            decode_segment_blob(blob[:-1] + bytes([blob[-1] ^ 0xFF]), row)
        except TransportError:
            pass
        else:
            raise AssertionError("corrupted range accepted")
        for leaf in LEAVES:
            assert verify_npy(members[leaf], EXPECTED_DESCR[leaf]) == parse_npy_1d(members[leaf], leaf)
    assert text.count("\n") == 3
    # Reordering by t is stable and applied.
    members, pedal = synthetic_raw_can(0)
    n, bodies = raw_can_arrays(members)
    t = list(struct.unpack(f"<{n}d", bodies["t"]))
    t[0], t[5] = t[5], t[0]  # swap times of the first and second 0x2C1 src-0 frames
    s2 = extract_pedal(n, dict(bodies, t=struct.pack(f"<{n}d", *t)))
    assert s2["reordered"] and s2["values"][:2] == [pedal[1], pedal[0]]
    # Degenerate rules.
    assert reject_reason(2000, 0, [0] * 2000).startswith("constant")
    assert reject_reason(999, 0, list(range(999))).startswith("messages")
    assert reject_reason(2000, 100, list(range(1900))).startswith("checksum")
    # Non-RAV4 dongle rejected by the planner.
    foreign = [dict(e) for e in parse_central_directory(cd)]
    foreign[0]["name"] = foreign[0]["name"].replace(RAV4_DONGLE, "99c94dc769b5d96e")
    try:
        build_plan_rows(1, foreign, info["cd_offset"])
    except SystemExit:
        pass
    else:
        raise AssertionError("Civic dongle accepted")
    # Bad NPY descr rejected.
    try:
        parse_npy_1d(segs["0"][0]["src"].replace(b"'<i8'", b"'<i4'"), "src")
    except SemanticError:
        pass
    else:
        raise AssertionError("bad NPY accepted")
    # Hand-built ZIP64 central directory entry with all three sentinels.
    name = f"Chunk_2/{RAV4_DONGLE}|2018-09-20--19-47-23/5/{RAW_CAN_DIR}/data".encode()
    extra = struct.pack("<HHQQQ", 1, 24, 1152128, 487000, 8_000_000_123)
    entry = struct.pack("<IHHHHHHIIIHHHHHII", SIG_CENTRAL, 45, 45, 0, 8, 0, 0, 0x1E113E18,
                        0xFFFFFFFF, 0xFFFFFFFF, len(name), len(extra), 0, 0, 0, 0, 0xFFFFFFFF) + name + extra
    (parsed,) = parse_central_directory(entry)
    assert (parsed["uncompressed_bytes"], parsed["compressed_bytes"], parsed["offset"]) == (1152128, 487000, 8_000_000_123)
    cd_off, cd_size, nn = 9_000_000_000, 1_234_567, 11_700
    eocd64_off = cd_off + cd_size
    rec = struct.pack("<IQHHIIQQQQ", SIG_EOCD64, 44, 45, 45, 0, 0, nn, nn, cd_size, cd_off)
    loc = struct.pack("<IIQI", SIG_LOCATOR64, 0, eocd64_off, 1)
    eocd = struct.pack("<IHHHHIIH", SIG_EOCD, 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    t_ = parse_tail(b"\0" * (TAIL_BYTES - 98) + rec + loc + eocd, eocd64_off + 98)
    assert (t_["cd_offset"], t_["cd_bytes"], t_["entries"]) == (cd_off, cd_size, nn)
    print("selftest_ok zip64 plan contiguous_ranges deflate stored crc npy toyota_checksum real_frames "
          "pedal_decode src0_only t_sort degenerate_rules rav4_only")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-small"); p.add_argument("--table", required=True); p.add_argument("--dir", required=True)
    p = sub.add_parser("check-head"); p.add_argument("--headers", required=True); p.add_argument("--chunk", type=int, required=True)
    p.add_argument("--size", type=int, required=True); p.add_argument("--sha256", required=True)
    p = sub.add_parser("check-tail"); p.add_argument("--chunks", required=True); p.add_argument("--chunk", type=int, required=True)
    p.add_argument("--tail", required=True)
    p = sub.add_parser("plan"); p.add_argument("--chunks", required=True); p.add_argument("--chunk", type=int, required=True)
    p.add_argument("--cd", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("plan-digest"); p.add_argument("--chunk", type=int, required=True); p.add_argument("--cd", required=True)
    p.add_argument("--cd-offset", type=int, required=True)
    p = sub.add_parser("pending"); p.add_argument("--plan-dir", required=True); p.add_argument("--members-dir", required=True)
    p.add_argument("--count", action="store_true"); p.add_argument("--chunk", type=int)
    p = sub.add_parser("validate"); p.add_argument("--plan-dir", required=True); p.add_argument("--members-dir", required=True)
    p.add_argument("--summary")
    p = sub.add_parser("build")
    for name in ("--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(name, required=True)
    p = sub.add_parser("verify")
    for name in ("--downloads", "--samples-dir", "--index", "--stats", "--data-root", "--chunks", "--manifest"):
        p.add_argument(name, required=True)
    sub.add_parser("selftest")
    args = parser.parse_args()
    handlers = {
        "check-small": cmd_check_small, "check-head": cmd_check_head, "check-tail": cmd_check_tail,
        "plan": cmd_plan, "plan-digest": cmd_plan_digest, "pending": cmd_pending, "validate": cmd_validate,
        "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
