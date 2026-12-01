#!/usr/bin/env python3
"""Dependency-free helpers for the Remoscope (S-BIAD4278) frame recipe.

Each experiment of BioImage Archive study S-BIAD4278 stores its camera frames
as a zarr v2 array inside one ZIP64 store (<exp>_images.zarr.zip, 6.9-15.9 GB)
whose members are STORED (method 0): '.zarray' plus one chunk '0.0.<k>' of
shape (772, 1032, 1) uint8 per frame.  The recipe never fetches a whole store.
download.sh (curl) fetches, per store:

  1. the last 4096 bytes (classic EOCD + ZIP64 locator + ZIP64 EOCD record),
  2. the exact central directory,
  3. the '.zarray' member (local header + JSON),
  4. the local header + payload of one chunk member (the middle present
     chunk; deterministic fallbacks if that frame is degenerate),
  5. a small window of <exp>_image_metadata.csv holding the telemetry row of
     the selected frame (provenance only, never emitted).

Python only parses files that curl fetched.  Subcommands are used by
download.sh, build.sh and verify.sh; the parsing functions are shared.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

EOCD_SIG = b"PK\x05\x06"
ZIP64_LOCATOR_SIG = b"PK\x06\x07"
ZIP64_EOCD_SIG = b"PK\x06\x06"
CD_SIG = b"PK\x01\x02"
LOCAL_SIG = b"PK\x03\x04"

FRAME_H = 772
FRAME_W = 1032
FRAME_BYTES = FRAME_H * FRAME_W  # 796,704
TAIL_BYTES = 4096
CHUNK_RE = re.compile(r"^0\.0\.(\d+)$")
EXPECTED_ZARRAY = {
    "chunks": [FRAME_H, FRAME_W, 1],
    "compressor": None,
    "dtype": "|u1",
    "fill_value": 0,
    "filters": None,
    "order": "C",
    "zarr_format": 2,
}
# Frame acceptance (identical in download, build and verify).
MIN_DISTINCT = 50
MIN_RANGE = 64
MAX_MODE_FRACTION = 0.5
# Deterministic fallback order around the middle present chunk.
FALLBACK_OFFSETS = (0, 1, -1, 2, -2, 3, -3, 4)
# Slack added after the CD-declared local extra length when fetching a member,
# because the local extra field may be longer than the central one.
LOCAL_SLACK = 64
TELEMETRY_FIELDS = ("im_counter", "timestamp", "led_pwm_val", "mean_pixel_val", "flowrate", "focus_error", "camera_temperature")


class FormatError(ValueError):
    pass


@dataclass(frozen=True)
class Member:
    name: str
    flags: int
    method: int
    crc32: int
    csize: int
    usize: int
    lho: int
    name_len: int
    extra_len: int


# ---------------------------------------------------------------- HTTP ----
def parse_final_http(headers_text: str) -> tuple[int, tuple[int, int, int] | None]:
    """(status, (start, end, total)) of the last response of a curl -D dump."""
    parts = re.split(r"(?=^HTTP/)", headers_text, flags=re.MULTILINE)
    final = ""
    for part in reversed(parts):
        if part.strip() and not re.match(r"HTTP/\S+\s+200 Connection established", part):
            final = part
            break
    m = re.search(r"^HTTP/\S+\s+(\d+)", final, flags=re.MULTILINE)
    status = int(m.group(1)) if m else 0
    r = re.search(r"^Content-Range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", final, flags=re.IGNORECASE | re.MULTILINE)
    cr = tuple(int(x) for x in r.groups()) if r else None
    return status, cr  # type: ignore[return-value]


def check_range(headers: Path, data: Path, start: int, end: int, total: int | None) -> None:
    status, cr = parse_final_http(headers.read_text(errors="replace"))
    if status != 206 or cr is None:
        raise FormatError(f"{data.name}: expected HTTP 206 with Content-Range, got {status}")
    if cr[0] != start or cr[1] != end or (total is not None and cr[2] != total):
        raise FormatError(f"{data.name}: Content-Range {cr} != ({start}, {end}, {total})")
    if data.stat().st_size != end - start + 1:
        raise FormatError(f"{data.name}: size {data.stat().st_size} != {end - start + 1}")


# ----------------------------------------------------------------- ZIP ----
def locate_cd(tail: bytes, archive_size: int) -> tuple[int, int, int]:
    """Return (cd_offset, cd_size, entries) from an archive tail (ZIP64 required)."""
    tail_start = archive_size - len(tail)
    eocd = len(tail) - 22
    if eocd < 0 or tail[eocd : eocd + 4] != EOCD_SIG:
        raise FormatError("classic EOCD (no comment) not at the end of the tail")
    _, disk, cd_disk, d_ent, t_ent, cd_size, cd_off, clen = struct.unpack_from("<4s4H2IH", tail, eocd)
    if clen != 0 or disk != 0 or cd_disk != 0:
        raise FormatError("unexpected EOCD comment or multi-disk archive")
    loc = eocd - 20
    if loc < 0 or tail[loc : loc + 4] != ZIP64_LOCATOR_SIG:
        raise FormatError("ZIP64 locator missing")
    _, ldisk, z64_abs, ndisks = struct.unpack_from("<4sIQI", tail, loc)
    if ldisk != 0 or ndisks != 1:
        raise FormatError("multi-disk ZIP64")
    z = z64_abs - tail_start
    if z < 0 or tail[z : z + 4] != ZIP64_EOCD_SIG:
        raise FormatError("ZIP64 EOCD record not found where the locator points")
    _, rsize, _vm, _vn, zd, zcd, zde, zt, zcs, zco = struct.unpack_from("<4sQ2H2I4Q", tail, z)
    if zd != 0 or zcd != 0 or zde != zt or z + 12 + rsize != loc:
        raise FormatError("inconsistent ZIP64 EOCD record")
    if t_ent != 0xFFFF and t_ent != zt:
        raise FormatError("classic/ZIP64 entry counts disagree")
    if cd_size != 0xFFFFFFFF and cd_size != zcs:
        raise FormatError("classic/ZIP64 CD sizes disagree")
    if cd_off != 0xFFFFFFFF and cd_off != zco:
        raise FormatError("classic/ZIP64 CD offsets disagree")
    if zco + zcs != z64_abs:
        raise FormatError("central directory not contiguous with ZIP64 EOCD")
    return zco, zcs, zt


def _zip64_fields(extra: bytes, usize: int, csize: int, lho: int) -> tuple[int, int, int]:
    pos = 0
    while pos + 4 <= len(extra):
        hid, dlen = struct.unpack_from("<HH", extra, pos)
        body = extra[pos + 4 : pos + 4 + dlen]
        if len(body) != dlen:
            raise FormatError("truncated extra field")
        if hid == 0x0001:
            cur = 0
            vals = []
            for v in (usize, csize, lho):
                if v == 0xFFFFFFFF:
                    if cur + 8 > dlen:
                        raise FormatError("short ZIP64 extra field")
                    v = struct.unpack_from("<Q", body, cur)[0]
                    cur += 8
                vals.append(v)
            return vals[0], vals[1], vals[2]
        pos += 4 + dlen
    if 0xFFFFFFFF in (usize, csize, lho):
        raise FormatError("saturated field without ZIP64 extra")
    return usize, csize, lho


def parse_cd(cd: bytes, entries: int) -> list[Member]:
    out: list[Member] = []
    p = 0
    while p < len(cd):
        if cd[p : p + 4] != CD_SIG:
            raise FormatError(f"bad central-directory signature at {p}")
        (_, _vm, _vn, flags, method, _t, _d, crc, cs, us, nl, el, cl, dn, _ia, _ea, lho) = struct.unpack_from(
            "<4s6H3I5H2I", cd, p
        )
        name = cd[p + 46 : p + 46 + nl].decode("utf-8")
        extra = cd[p + 46 + nl : p + 46 + nl + el]
        us, cs, lho = _zip64_fields(extra, us, cs, lho)
        if dn not in (0, 0xFFFF):
            raise FormatError("multi-disk member")
        out.append(Member(name, flags, method, crc, cs, us, lho, nl, el))
        p += 46 + nl + el + cl
    if p != len(cd) or len(out) != entries:
        raise FormatError(f"central directory holds {len(out)} entries, EOCD says {entries}")
    return out


def store_layout(members: list[Member], cd_offset: int) -> tuple[Member, dict[int, Member]]:
    """Validate members; return ('.zarray' member, {chunk index: member})."""
    zarray = None
    chunks: dict[int, Member] = {}
    for m in members:
        if m.flags & 0x0009:  # encrypted or data descriptor
            raise FormatError(f"{m.name}: unsupported flags {m.flags:#x}")
        if m.method != 0 or m.csize != m.usize:
            raise FormatError(f"{m.name}: not STORED")
        if m.lho + 30 + m.name_len + m.csize > cd_offset:
            raise FormatError(f"{m.name}: member overruns the central directory")
        if m.name == ".zarray":
            zarray = m
            continue
        mm = CHUNK_RE.match(m.name)
        if not mm:
            raise FormatError(f"unexpected member {m.name!r}")
        k = int(mm.group(1))
        if k in chunks:
            raise FormatError(f"duplicate chunk {m.name}")
        if m.usize != FRAME_BYTES:
            raise FormatError(f"{m.name}: size {m.usize} != {FRAME_BYTES}")
        chunks[k] = m
    if zarray is None:
        raise FormatError(".zarray member missing")
    return zarray, chunks


def candidate_order(chunks: dict[int, Member]) -> list[int]:
    present = sorted(chunks)
    mid = len(present) // 2
    order = []
    for off in FALLBACK_OFFSETS:
        i = mid + off
        if 0 <= i < len(present):
            order.append(present[i])
    return order


def member_range(m: Member) -> tuple[int, int]:
    """Inclusive byte range covering the local header, name, extra (+slack) and data."""
    start = m.lho
    end = m.lho + 30 + m.name_len + m.extra_len + LOCAL_SLACK + m.csize - 1
    return start, end


def parse_local(buf: bytes, m: Member) -> bytes:
    """Strip the local header (its OWN name/extra lengths) and return member data."""
    if buf[:4] != LOCAL_SIG:
        raise FormatError(f"{m.name}: bad local header signature")
    (_, _vn, flags, method, _t, _d, crc, cs, us, nl, el) = struct.unpack_from("<4s5H3I2H", buf, 0)
    name = buf[30 : 30 + nl].decode("utf-8")
    if name != m.name:
        raise FormatError(f"local name {name!r} != {m.name!r}")
    if method != 0 or flags & 0x0009:
        raise FormatError(f"{m.name}: local method {method} flags {flags:#x}")
    extra = buf[30 + nl : 30 + nl + el]
    us, cs, _ = _zip64_fields(extra, us, cs, 0)
    if us != m.usize or cs != m.csize:
        raise FormatError(f"{m.name}: local sizes {us}/{cs} != central {m.usize}")
    if crc != m.crc32:
        raise FormatError(f"{m.name}: local CRC differs from central CRC")
    start = 30 + nl + el
    data = buf[start : start + m.csize]
    if len(data) != m.csize:
        raise FormatError(f"{m.name}: truncated member data")
    if zlib.crc32(data) & 0xFFFFFFFF != m.crc32:
        raise FormatError(f"{m.name}: CRC-32 mismatch")
    return data


def check_zarray(data: bytes) -> dict:
    meta = json.loads(data.decode("utf-8"))
    for key, val in EXPECTED_ZARRAY.items():
        if meta.get(key) != val:
            raise FormatError(f".zarray {key}={meta.get(key)!r}, expected {val!r}")
    shape = meta.get("shape")
    if not (isinstance(shape, list) and len(shape) == 3 and shape[:2] == [FRAME_H, FRAME_W]):
        raise FormatError(f".zarray shape {shape!r}")
    return meta


def frame_stats(data: bytes) -> dict:
    hist = [0] * 256
    for v in data:
        hist[v] += 1
    n = len(data)
    distinct = sum(1 for c in hist if c)
    lo = next(i for i in range(256) if hist[i])
    hi = next(i for i in range(255, -1, -1) if hist[i])
    mode = max(range(256), key=lambda i: hist[i])
    mean = sum(i * c for i, c in enumerate(hist)) / n
    var = sum(c * (i - mean) ** 2 for i, c in enumerate(hist)) / n
    return {
        "min": lo,
        "max": hi,
        "mean": round(mean, 4),
        "std": round(var ** 0.5, 4),
        "distinct": distinct,
        "mode": mode,
        "mode_fraction": round(hist[mode] / n, 6),
        "zero_fraction": round(hist[0] / n, 6),
    }


def frame_problem(stats: dict) -> str | None:
    if stats["distinct"] < MIN_DISTINCT:
        return f"only {stats['distinct']} distinct values"
    if stats["max"] - stats["min"] < MIN_RANGE:
        return f"range {stats['min']}-{stats['max']} too narrow"
    if stats["mode_fraction"] > MAX_MODE_FRACTION:
        return f"modal value covers {stats['mode_fraction']:.3f} of pixels"
    return None


def load_pins(path: Path) -> dict[str, dict[str, int]]:
    lines = path.read_text().splitlines()
    head = lines[0].split("\t")
    out = {}
    for line in lines[1:]:
        if not line.strip():
            continue
        vals = line.split("\t")
        row = dict(zip(head, vals))
        out[row["experiment"]] = {k: int(v) for k, v in row.items() if k != "experiment"}
    return out


def store_members(cd_path: Path, pin: dict[str, int]) -> tuple[Member, dict[int, Member]]:
    cd = cd_path.read_bytes()
    if len(cd) != pin["cd_size"]:
        raise FormatError(f"{cd_path.name}: size {len(cd)} != pinned {pin['cd_size']}")
    members = parse_cd(cd, pin["zip_entries"])
    zarray, chunks = store_layout(members, pin["cd_offset"])
    if len(chunks) != pin["chunk_count"]:
        raise FormatError(f"{cd_path.name}: {len(chunks)} chunks, pinned {pin['chunk_count']}")
    if candidate_order(chunks)[0] != pin["mid_chunk_index"]:
        raise FormatError(f"{cd_path.name}: middle chunk {candidate_order(chunks)[0]} != pinned {pin['mid_chunk_index']}")
    return zarray, chunks


# ----------------------------------------------------------- telemetry ----
def telemetry_search(window: bytes, win_start: int, k: int, csv_size: int, header: list[str]):
    """Return ('found', row_dict) or ('next', start, end) or ('fail', reason)."""
    lines = window.split(b"\n")
    pos = win_start
    seen: list[tuple[int, int]] = []
    for i, raw in enumerate(lines):
        line_start = pos
        pos += len(raw) + 1
        if i == 0 and win_start != 0:
            continue  # partial line
        if i == len(lines) - 1 and win_start + len(window) < csv_size:
            continue  # possibly partial last line
        text = raw.decode("utf-8", "replace").rstrip("\r")
        cells = text.split(",")
        if not cells or not cells[0].isdigit():
            continue
        c = int(cells[0])
        seen.append((c, line_start))
        if c == k:
            if len(cells) != len(header):
                return ("fail", f"row {k} has {len(cells)} cells, header {len(header)}")
            row = dict(zip(header, cells))
            return ("found", row)
    if len(seen) < 2:
        return ("fail", "window holds fewer than two parsable rows")
    (c0, o0), (c1, o1) = seen[0], seen[-1]
    if c1 <= c0:
        return ("fail", "im_counter not increasing")
    per_row = (o1 - o0) / (c1 - c0)
    est = int(o0 + (k - c0) * per_row)
    half = len(window) // 2
    start = max(0, est - half)
    end = min(csv_size - 1, est + half)
    if c0 < k < c1:
        return ("fail", f"im_counter {k} absent between {c0} and {c1}")
    return ("next", start, end)


# ----------------------------------------------------------------- CLI ----
def cmd_check_study(a) -> None:
    study = json.loads(Path(a.study).read_text())
    if study.get("accno") != "S-BIAD4278":
        raise FormatError("study accession mismatch")
    found = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("name") == "License":
                found.append(o.get("value"))
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(study)
    if "CC BY 4.0" not in found:
        raise FormatError(f"license attribute 'CC BY 4.0' not found (got {found})")
    flist = json.loads(Path(a.filelist).read_text())
    pins = load_pins(Path(a.pins))
    seen = {}
    for e in flist:
        p = e["path"]
        m = re.fullmatch(r"remoscope_ICU_healthy/data/(\d{4})/\1_images\.zarr\.zip", p)
        if m:
            attrs = {x["name"]: x["value"] for x in e.get("attributes", [])}
            if "uint8" not in attrs.get("description", ""):
                raise FormatError(f"{p}: description does not declare uint8")
            seen[m.group(1)] = e["size"]
    if set(seen) != set(pins):
        raise FormatError(f"filelist stores {len(seen)} differ from the {len(pins)} pinned stores")
    for exp, size in seen.items():
        if size != pins[exp]["store_size"]:
            raise FormatError(f"{exp}: filelist size {size} != pinned {pins[exp]['store_size']}")
    csv = {}
    for e in flist:
        m = re.fullmatch(r"remoscope_ICU_healthy/data/(\d{4})/\1_image_metadata\.csv", e["path"])
        if m:
            csv[m.group(1)] = e["size"]
    if set(csv) != set(pins):
        raise FormatError("image_metadata.csv inventory differs from pinned stores")
    with open(a.csv_sizes_out, "w") as f:
        for exp in sorted(csv):
            f.write(f"{exp}\t{csv[exp]}\n")
    print(f"study ok: license CC BY 4.0, {len(seen)} image stores match pins")


def cmd_locate(a) -> None:
    pins = load_pins(Path(a.pins))[a.experiment]
    size = pins["store_size"]
    check_range(Path(a.headers), Path(a.tail), size - TAIL_BYTES, size - 1, size)
    off, csz, ent = locate_cd(Path(a.tail).read_bytes(), size)
    if (off, csz, ent) != (pins["cd_offset"], pins["cd_size"], pins["zip_entries"]):
        raise FormatError(f"{a.experiment}: tail gives ({off},{csz},{ent}), pinned differs")
    print(f"{off}\t{off + csz - 1}")


def cmd_check_range(a) -> None:
    check_range(Path(a.headers), Path(a.file), a.start, a.end, a.total)


def cmd_zarray_range(a) -> None:
    pin = load_pins(Path(a.pins))[a.experiment]
    zarray, _ = store_members(Path(a.cd), pin)
    s, e = member_range(zarray)
    print(f"{s}\t{min(e, pin['cd_offset'] - 1)}")


def cmd_check_zarray(a) -> None:
    pin = load_pins(Path(a.pins))[a.experiment]
    zarray, chunks = store_members(Path(a.cd), pin)
    data = parse_local(Path(a.file).read_bytes(), zarray)
    meta = check_zarray(data)
    if meta["shape"][2] < max(chunks) + 1:
        raise FormatError(".zarray shape smaller than present chunks")
    print(f"zarray ok shape={meta['shape']} chunks_present={len(chunks)}")


def cmd_candidate(a) -> None:
    pin = load_pins(Path(a.pins))[a.experiment]
    _, chunks = store_members(Path(a.cd), pin)
    order = candidate_order(chunks)
    if a.attempt >= len(order):
        print("NONE")
        return
    m = chunks[order[a.attempt]]
    s, e = member_range(m)
    print(f"{order[a.attempt]}\t{s}\t{min(e, pin['cd_offset'] - 1)}")


def cmd_check_member(a) -> None:
    """Exit 0 if the member decodes to an acceptable frame, 3 if degenerate."""
    pin = load_pins(Path(a.pins))[a.experiment]
    _, chunks = store_members(Path(a.cd), pin)
    m = chunks[a.chunk]
    data = parse_local(Path(a.file).read_bytes(), m)
    st = frame_stats(data)
    prob = frame_problem(st)
    if prob:
        print(f"REJECT {a.experiment} chunk {a.chunk}: {prob}", file=sys.stderr)
        sys.exit(3)
    sha = hashlib.sha256(data).hexdigest()
    if a.frame_pins and Path(a.frame_pins).exists():
        fpins = {}
        for line in Path(a.frame_pins).read_text().splitlines()[1:]:
            if line.strip():
                e, k, h = line.split("\t")[:3]
                fpins[e] = (int(k), h)
        if fpins.get(a.experiment) != (a.chunk, sha):
            print(f"FATAL: {a.experiment}: chunk {a.chunk} sha256 {sha} differs from frames_pinned.tsv {fpins.get(a.experiment)}", file=sys.stderr)
            sys.exit(1)
    print(f"frame ok exp={a.experiment} chunk={a.chunk} crc={m.crc32:08x} sha256={sha} {json.dumps(st)}")


def cmd_telemetry(a) -> None:
    header_text = Path(a.head).read_bytes().split(b"\n")[0].decode().rstrip("\r")
    header = header_text.split(",")
    for f in TELEMETRY_FIELDS:
        if f not in header:
            raise FormatError(f"telemetry header lacks {f}")
    if a.window:
        res = telemetry_search(Path(a.window).read_bytes(), a.start, a.chunk, a.csv_size, header)
    else:
        # first guess: proportional position, 256 KiB window
        est = int(a.csv_size * a.chunk / max(1, a.chunk_count))
        res = ("next", max(0, est - 131072), min(a.csv_size - 1, est + 131071))
    if res[0] == "found":
        row = res[1]
        Path(a.out).write_text(json.dumps({f: row[f] for f in TELEMETRY_FIELDS}) + "\n")
        print("FOUND")
    elif res[0] == "next":
        print(f"NEXT\t{res[1]}\t{res[2]}")
    else:
        print(f"FAIL\t{res[1]}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-study")
    p.add_argument("--study", required=True)
    p.add_argument("--filelist", required=True)
    p.add_argument("--pins", required=True)
    p.add_argument("--csv-sizes-out", required=True)
    p.set_defaults(fn=cmd_check_study)
    p = sub.add_parser("locate")
    for x in ("--pins", "--experiment", "--tail", "--headers"):
        p.add_argument(x, required=True)
    p.set_defaults(fn=cmd_locate)
    p = sub.add_parser("check-range")
    p.add_argument("--headers", required=True)
    p.add_argument("--file", required=True)
    p.add_argument("--start", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--total", type=int)
    p.set_defaults(fn=cmd_check_range)
    p = sub.add_parser("zarray-range")
    for x in ("--pins", "--experiment", "--cd"):
        p.add_argument(x, required=True)
    p.set_defaults(fn=cmd_zarray_range)
    p = sub.add_parser("check-zarray")
    for x in ("--pins", "--experiment", "--cd", "--file"):
        p.add_argument(x, required=True)
    p.set_defaults(fn=cmd_check_zarray)
    p = sub.add_parser("candidate")
    for x in ("--pins", "--experiment", "--cd"):
        p.add_argument(x, required=True)
    p.add_argument("--attempt", type=int, required=True)
    p.set_defaults(fn=cmd_candidate)
    p = sub.add_parser("check-member")
    for x in ("--pins", "--experiment", "--cd", "--file"):
        p.add_argument(x, required=True)
    p.add_argument("--chunk", type=int, required=True)
    p.add_argument("--frame-pins")
    p.set_defaults(fn=cmd_check_member)
    p = sub.add_parser("telemetry")
    p.add_argument("--head", required=True)
    p.add_argument("--window")
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--chunk", type=int, required=True)
    p.add_argument("--chunk-count", type=int, default=1)
    p.add_argument("--csv-size", type=int, required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_telemetry)
    a = ap.parse_args()
    try:
        a.fn(a)
    except FormatError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
