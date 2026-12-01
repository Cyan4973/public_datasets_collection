#!/usr/bin/env python3
"""IRRMC / JCSG SSRL BL12-2 PILATUS 6M (S/N 60-0101) CBF frames: shared logic.

Pure standard library. Network I/O is done by download.sh with curl; this
module only parses what curl fetched.

Subcommands
  pins                         tab rows for download.sh (project, url, archive size)
  check-license FILE           IRRMC home page must carry the CC0 sentence
  check-page PROJECT FILE      project page must name the project, its DOI, URL and BL12-2 at SSRL
  check-range-headers HDR FROM END TOTAL
                               the last response in HDR must be 206 with exactly this Content-Range
  prefix-status PROJECT FILE   exit 0 if the gzip prefix holds the complete, valid pinned CBF member,
                               10 if it is valid so far but truncated, 1 if invalid
  build                        decode every prefix and write samples, index and ingest stats
"""
from __future__ import annotations

import argparse
import array
import base64
import collections
import csv
import hashlib
import html
import itertools
import json
import re
import struct
import sys
import zlib
from pathlib import Path

DATASET_ID = "irrmc_ssrl_bl122_pilatus6m_cbf_frames_i32"
SERIES_ID = "pilatus6m_sn60_0101_diffraction_frame_i32"
SCRIPT_DIR = Path(__file__).resolve().parent
PINS_PATH = SCRIPT_DIR / "projects.tsv"

FAST = 2463
SLOW = 2527
PIXELS = FAST * SLOW              # 6,224,001
FRAME_BYTES = PIXELS * 4          # 24,896,004
MODULE_FAST, GAP_FAST, N_MOD_FAST = 487, 7, 5
MODULE_SLOW, GAP_SLOW, N_MOD_SLOW = 195, 17, 12
BINARY_MARKER = b"\x0c\x1a\x04\xd5"
LICENSE_SENTENCE = "Data downloaded from IRRMC may be freely used under the Creative Commons license CC0"

# Exact detector regime: each of these lines must occur exactly once in the
# CBF text header (before the binary marker).
REQUIRED_LINES = [
    "###CBF: VERSION 1.5, CBFlib v0.7.8 - SLS/DECTRIS PILATUS detectors",
    '_array_data.header_convention "SLS_1.0"',
    "# Detector: PILATUS 6M, S/N 60-0101 SSRL",
    "# Pixel_size 172e-6 m x 172e-6 m",
    "# Silicon sensor, thickness 0.000320 m",
    "# Tau = 110.0e-09 s",
    "# Threshold_setting 6000 eV",
    "# Excluded_pixels: badpix_mask.tif",
    "# Flat_field: (nil)",
    "# Trim_directory: p6m0101_T8p0_vrf_m0p3_090729",
    "# Energy_range (0, 0) eV",
    "# Detector_Voffset 0.00000 m",
    "# Detector_2theta 0.0000 deg.",
    "# Polarization 0.990",
    "# Oscillation_axis X, CW",
    "# N_oscillations 1",
    "--CIF-BINARY-FORMAT-SECTION--",
    "Content-Type: application/octet-stream;",
    '     conversions="x-CBF_BYTE_OFFSET"',
    "Content-Transfer-Encoding: BINARY",
    "X-Binary-ID: 1",
    'X-Binary-Element-Type: "signed 32-bit integer"',
    "X-Binary-Element-Byte-Order: LITTLE_ENDIAN",
    f"X-Binary-Number-of-Elements: {PIXELS}",
    f"X-Binary-Size-Fastest-Dimension: {FAST}",
    f"X-Binary-Size-Second-Dimension: {SLOW}",
    "X-Binary-Size-Padding: 4095",
]

# Per-frame header values pinned in projects.tsv: column -> regex on the header text.
PINNED_FIELDS = {
    "cbf_timestamp": r"^# (\d{4}/[A-Za-z]{3}/\d{2} \d{2}:\d{2}:\d{2}\.\d{3})$",
    "exposure_s": r"^# Exposure_time ([0-9.]+) s$",
    "exposure_period_s": r"^# Exposure_period ([0-9.]+) s$",
    "count_cutoff": r"^# Count_cutoff (\d+) counts$",
    "n_excluded_pixels": r"^# N_excluded_pixels = (\d+)$",
    "wavelength_a": r"^# Wavelength ([0-9.]+) A$",
    "distance_m": r"^# Detector_distance ([0-9.]+) m$",
    "beam_xy_px": r"^# Beam_xy \(([0-9.]+, [0-9.]+)\) pixels$",
    "start_angle_deg": r"^# Start_angle (-?[0-9.]+) deg\.$",
    "angle_increment_deg": r"^# Angle_increment ([0-9.]+) deg\.$",
    "binary_size": r"^X-Binary-Size: (\d+)$",
    "content_md5": r"^Content-MD5: ([A-Za-z0-9+/=]{24})$",
}

# Degeneracy / plausibility floor, applied identically by build and verify.
MIN_VALUE = -2                    # -1 gap / -2 excluded are the only negatives allowed
MIN_DISTINCT = 128
MAX_MODAL_FRACTION = 0.5
MIN_ACTIVE_FRACTION = 0.85        # pixels >= 0
MIN_SPOT_MAX = 256
MIN_PIXELS_GE_100 = 20
MAX_EXTRA_CONSTANT_ROWS = 16      # beyond the 187 inter-module gap rows


class SourceError(Exception):
    pass


# ---------------------------------------------------------------- pins

def load_pins() -> list[dict[str, str]]:
    with PINS_PATH.open(newline="", encoding="utf-8") as handle:
        rows = [{k: ("" if v == "-" else v) for k, v in row.items()} for row in csv.DictReader(handle, delimiter="\t")]
    if not rows:
        raise SourceError("empty pin table")
    names = [row["project"] for row in rows]
    if len(set(names)) != len(names) or names != sorted(names):
        raise SourceError("pin table projects must be unique and sorted")
    return rows


def pin_for(project: str) -> dict[str, str]:
    for row in load_pins():
        if row["project"] == project:
            return row
    raise SourceError(f"unknown project {project}")


def prefix_name(project: str) -> str:
    return f"{project}.tgz.prefix"


# ---------------------------------------------------------------- gzip + tar

def inflate_prefix(data: bytes, need: int) -> tuple[bytes, int]:
    """Inflate a (possibly truncated, possibly multi-member) gzip prefix.

    Stops once at least `need` output bytes are available. Returns the output
    and the number of completed gzip members. Corrupt data raises SourceError.
    """
    out = bytearray()
    members = 0
    dec = zlib.decompressobj(31)
    pos = 0
    piece = 256 * 1024
    try:
        while pos < len(data) and len(out) < need:
            chunk = data[pos:pos + piece]
            pos += len(chunk)
            out += dec.decompress(chunk)
            while dec.eof:
                members += 1
                rest = dec.unused_data
                dec = zlib.decompressobj(31)
                if not rest:
                    break
                out += dec.decompress(rest)
    except zlib.error as exc:
        raise SourceError(f"gzip decode error: {exc}") from exc
    return bytes(out), members


def _tar_number(field: bytes) -> int:
    if field and field[0] & 0x80:
        raise SourceError("base-256 tar number not expected here")
    text = field.split(b"\0", 1)[0].strip()
    return int(text, 8) if text else 0


def tar_header(block: bytes) -> dict[str, object]:
    if len(block) != 512:
        raise SourceError("short tar header")
    stored = _tar_number(block[148:156])
    calc = sum(block[:148]) + 8 * 32 + sum(block[156:])
    if stored != calc:
        raise SourceError(f"tar header checksum mismatch ({stored} != {calc})")
    name = block[0:100].split(b"\0", 1)[0].decode("utf-8")
    if block[257:263] == b"ustar\0":           # POSIX ustar: prefix field
        prefix = block[345:500].split(b"\0", 1)[0].decode("utf-8")
        if prefix:
            name = prefix + "/" + name
    typ = chr(block[156]) if block[156] else "0"
    return {"name": name, "size": _tar_number(block[124:136]), "type": typ}


def first_cbf_member(buf: bytes) -> tuple[str, int, int] | None:
    """Walk tar headers; return (name, data_offset, size) of the first regular
    *.cbf member, or None if the buffer ends before one is reached. Symlinks
    ('2'), hard links ('1'), directories ('5'), pax headers ('x', 'g') and
    other regular files are skipped; GNU long names ('L') are honoured and
    GNU long link names ('K') are skipped."""
    pos = 0
    long_name = None
    while pos + 512 <= len(buf):
        block = buf[pos:pos + 512]
        if block == b"\0" * 512:
            raise SourceError("tar end marker before any .cbf member")
        hdr = tar_header(block)
        size = int(hdr["size"])
        data_off = pos + 512
        nxt = data_off + ((size + 511) // 512) * 512
        typ = str(hdr["type"])
        if typ == "L":
            if nxt > len(buf):
                return None
            long_name = buf[data_off:data_off + size].split(b"\0", 1)[0].decode("utf-8")
            pos = nxt
            continue
        name = long_name or str(hdr["name"])
        long_name = None
        if typ in ("0", "7") and name.endswith(".cbf"):
            return name, data_off, size
        pos = nxt
    return None


# ---------------------------------------------------------------- CBF

def split_cbf(member_head: bytes) -> tuple[str, int]:
    """Return (header text, offset of the binary section) of a CBF member."""
    if not member_head.startswith(b"###CBF: "):
        raise SourceError("member does not start with '###CBF: '")
    mark = member_head.find(BINARY_MARKER)
    if mark < 0:
        raise SourceError("CBF binary marker not found in the first 64 KiB")
    text = member_head[:mark].decode("ascii")
    return text, mark + len(BINARY_MARKER)


def check_cbf_header(text: str, pin: dict[str, str] | None) -> dict[str, str]:
    lines = text.split("\r\n")
    for want in REQUIRED_LINES:
        n = lines.count(want)
        if n != 1:
            raise SourceError(f"CBF header line {want!r} occurs {n} times (regime requires exactly 1)")
    found: dict[str, str] = {}
    norm = "\n".join(lines)
    for col, pattern in PINNED_FIELDS.items():
        hits = re.findall(pattern, norm, re.M)
        if len(hits) != 1:
            raise SourceError(f"CBF header field {col}: {len(hits)} matches")
        found[col] = hits[0]
        if pin is not None and pin.get(col) and pin[col] != hits[0]:
            raise SourceError(f"CBF header {col}={hits[0]!r} != pinned {pin[col]!r}")
    if pin is not None:
        for col in PINNED_FIELDS:
            if not pin.get(col):
                raise SourceError(f"pin column {col} empty")
    return found


def decode_byte_offset(buf: bytes, start: int, nbytes: int, count: int) -> array.array:
    """CBF byte-offset decompression (CBFlib x-CBF_BYTE_OFFSET).

    Each delta is an int8; 0x80 escapes to a little-endian int16; an int16 of
    -32768 (0x8000) escapes to an int32; an int32 of -2**31 (0x80000000)
    escapes to an int64. Values are the running sum from 0. The stream must
    hold exactly `count` values in exactly `nbytes` bytes, and every value
    must fit int32.
    """
    end = start + nbytes
    if end > len(buf):
        raise SourceError("binary section truncated")
    parts: list = []            # int8 segments (array 'b') and escaped deltas ((d,))
    n = 0
    pos = start
    while pos < end and n < count:
        j = buf.find(b"\x80", pos, end)
        seg_end = end if j < 0 else j
        if seg_end > pos:
            parts.append(array.array("b", buf[pos:seg_end]))
            n += seg_end - pos
            pos = seg_end
        if j < 0:
            break
        # escape at pos
        if pos + 3 > end:
            raise SourceError("byte-offset escape truncated (int16)")
        d = struct.unpack_from("<h", buf, pos + 1)[0]
        pos += 3
        if d == -32768:
            if pos + 4 > end:
                raise SourceError("byte-offset escape truncated (int32)")
            d = struct.unpack_from("<i", buf, pos)[0]
            pos += 4
            if d == -2147483648:
                if pos + 8 > end:
                    raise SourceError("byte-offset escape truncated (int64)")
                d = struct.unpack_from("<q", buf, pos)[0]
                pos += 8
        parts.append((d,))
        n += 1
    if n != count:
        raise SourceError(f"byte-offset stream decoded {n} values, header says {count}")
    if pos != end:
        raise SourceError(f"byte-offset stream used {pos - start} of {nbytes} bytes")
    try:
        values = array.array("i", itertools.accumulate(itertools.chain.from_iterable(parts)))
    except OverflowError as exc:
        raise SourceError("decoded value outside int32") from exc
    return values


def to_le_bytes(values: array.array) -> bytes:
    if values.itemsize != 4:
        raise SourceError("array item size is not 4")
    if sys.byteorder != "little":
        values = array.array("i", values)
        values.byteswap()
    return values.tobytes()


def decode_member(member: bytes, pin: dict[str, str] | None) -> tuple[bytes, dict[str, str]]:
    text, bin_off = split_cbf(member[:65536])
    fields = check_cbf_header(text, pin)
    nbytes = int(fields["binary_size"])
    if bin_off + nbytes + 4095 > len(member):
        raise SourceError("member shorter than header + binary + padding")
    binary = member[bin_off:bin_off + nbytes]
    md5 = base64.b64encode(hashlib.md5(binary).digest()).decode("ascii")
    if md5 != fields["content_md5"]:
        raise SourceError(f"Content-MD5 mismatch ({md5} != {fields['content_md5']})")
    values = decode_byte_offset(member, bin_off, nbytes, PIXELS)
    return to_le_bytes(values), fields


def extract_frame(project: str, data: bytes) -> tuple[bytes | None, dict[str, object]]:
    """Return (LE int32 pixel bytes or None if the prefix is truncated, report)."""
    pin = pin_for(project)
    member_size = int(pin["member_size"])
    head, _ = inflate_prefix(data, 256 * 1024)
    found = first_cbf_member(head)
    if found is None:
        if len(head) < 256 * 1024:
            return None, {}
        raise SourceError("no .cbf member within the first inflated 256 KiB")
    name, off, size = found
    if name != pin["member"]:
        raise SourceError(f"first .cbf member {name!r} != pinned {pin['member']!r}")
    if size != member_size:
        raise SourceError(f"member size {size} != pinned {member_size}")
    out, members = inflate_prefix(data, off + size)
    # header checks as soon as the header is available
    text, _ = split_cbf(out[off:off + 65536])
    check_cbf_header(text, pin)
    if len(out) < off + size:
        return None, {"gzip_members_completed": members}
    pixels, fields = decode_member(out[off:off + size], pin)
    return pixels, {"gzip_members_completed": members, "fields": fields,
                    "header_sha256": hashlib.sha256(text.encode("ascii")).hexdigest()}


# ---------------------------------------------------------------- statistics

def gap_masks() -> tuple[list[bool], list[bool]]:
    col_gap = [False] * FAST
    for k in range(1, N_MOD_FAST):
        start = k * MODULE_FAST + (k - 1) * GAP_FAST
        for x in range(start, start + GAP_FAST):
            col_gap[x] = True
    row_gap = [False] * SLOW
    for k in range(1, N_MOD_SLOW):
        start = k * MODULE_SLOW + (k - 1) * GAP_SLOW
        for y in range(start, start + GAP_SLOW):
            row_gap[y] = True
    return col_gap, row_gap


def frame_stats(pixels: bytes) -> dict[str, object]:
    if len(pixels) != FRAME_BYTES:
        raise SourceError(f"frame has {len(pixels)} bytes, expected {FRAME_BYTES}")
    a = array.array("i")
    a.frombytes(pixels)
    if sys.byteorder != "little":
        a.byteswap()
    hist = collections.Counter(a)
    modal_value, modal_count = hist.most_common(1)[0]
    active = sorted(v for v in hist if v >= 0)
    n_active = sum(hist[v] for v in active)
    median_active = None
    cum = 0
    for v in active:
        cum += hist[v]
        if 2 * cum > n_active:
            median_active = v
            break
    col_gap, row_gap = gap_masks()
    gap_cols = [x for x in range(FAST) if col_gap[x]]
    gap_not_minus1 = 0
    gap_pixels = 0
    constant_rows = 0
    extra_constant_rows = 0
    for y in range(SLOW):
        row = a[y * FAST:(y + 1) * FAST]
        if row_gap[y]:
            gap_pixels += FAST
            gap_not_minus1 += FAST - row.count(-1)
        else:
            for x in gap_cols:
                gap_pixels += 1
                if row[x] != -1:
                    gap_not_minus1 += 1
        if min(row) == max(row):
            constant_rows += 1
            if not row_gap[y]:
                extra_constant_rows += 1
    n_m1 = hist.get(-1, 0)
    n_m2 = hist.get(-2, 0)
    gt16 = sum(c for v, c in hist.items() if v > 65535)
    return {
        "min": min(hist),
        "max": max(hist),
        "distinct_values": len(hist),
        "modal_value": modal_value,
        "modal_fraction": round(modal_count / PIXELS, 6),
        "count_minus1": n_m1,
        "count_minus2": n_m2,
        "fraction_minus1": round(n_m1 / PIXELS, 6),
        "gap_pixels": gap_pixels,
        "gap_pixels_not_minus1": gap_not_minus1,
        "minus1_outside_gaps": n_m1 - (gap_pixels - gap_not_minus1),
        "active_fraction": round(n_active / PIXELS, 6),
        "median_active": median_active,
        "pixels_ge_100": sum(c for v, c in hist.items() if v >= 100),
        "pixels_gt_32767": sum(c for v, c in hist.items() if v > 32767),
        "pixels_gt_65535": gt16,
        "fraction_gt_65535": round(gt16 / PIXELS, 9),
        "constant_rows": constant_rows,
        "extra_constant_rows": extra_constant_rows,
    }


def check_stats(stats: dict[str, object], label: str) -> None:
    problems = []
    if stats["min"] == stats["max"]:
        problems.append("constant frame")
    if stats["min"] < MIN_VALUE:
        problems.append(f"value {stats['min']} below -2 (unknown sentinel)")
    if stats["distinct_values"] < MIN_DISTINCT:
        problems.append(f"only {stats['distinct_values']} distinct values")
    if stats["modal_fraction"] > MAX_MODAL_FRACTION:
        problems.append(f"modal fraction {stats['modal_fraction']}")
    if stats["active_fraction"] < MIN_ACTIVE_FRACTION:
        problems.append(f"active fraction {stats['active_fraction']}")
    if stats["gap_pixels_not_minus1"] != 0:
        problems.append(f"{stats['gap_pixels_not_minus1']} inter-module gap pixels are not -1 (geometry mismatch)")
    if stats["max"] < MIN_SPOT_MAX or stats["pixels_ge_100"] < MIN_PIXELS_GE_100:
        problems.append("no diffraction signal above background")
    if stats["extra_constant_rows"] > MAX_EXTRA_CONSTANT_ROWS:
        problems.append(f"{stats['extra_constant_rows']} constant rows outside the module gaps")
    if problems:
        raise SourceError(f"{label}: " + "; ".join(problems))


# ---------------------------------------------------------------- small checks

def page_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    raw = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", html.unescape(raw))


def cmd_check_license(path: Path) -> None:
    if LICENSE_SENTENCE not in page_text(path):
        raise SourceError("IRRMC home page lacks the CC0 sentence")
    print("license ok: " + LICENSE_SENTENCE)


def cmd_check_page(project: str, path: Path) -> None:
    pin = pin_for(project)
    text = page_text(path)
    if f"Diffraction project datasets {project}" not in text:
        raise SourceError(f"{path.name}: not the page of {project}")
    if "BL12-2 at SSRL" not in text:
        raise SourceError(f"{path.name}: no 'BL12-2 at SSRL' dataset")
    if pin["doi"].lower() not in text.lower():
        raise SourceError(f"{path.name}: DOI {pin['doi']} missing")
    if pin["url"] not in path.read_text(encoding="utf-8", errors="replace"):
        raise SourceError(f"{path.name}: download URL {pin['url']} missing")


def cmd_check_range_headers(path: Path, start: int, end: int, total: int) -> None:
    text = path.read_text(encoding="latin1")
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    if not blocks:
        raise SourceError("no response headers")
    last = blocks[-1]
    status = re.match(r"HTTP/\S+\s+(\d+)", last)
    if not status or status.group(1) != "206":
        raise SourceError(f"expected 206, got {last.splitlines()[0]!r}")
    cr = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", last)
    if not cr or (int(cr.group(1)), int(cr.group(2)), int(cr.group(3))) != (start, end, total):
        raise SourceError(f"Content-Range mismatch (want {start}-{end}/{total})")
    cl = re.search(r"(?im)^content-length:\s*(\d+)\s*$", last)
    if cl and int(cl.group(1)) != end - start + 1:
        raise SourceError(f"Content-Length {cl.group(1)} != range length {end - start + 1}")


def cmd_prefix_status(project: str, path: Path) -> int:
    data = path.read_bytes()
    pixels, _ = extract_frame(project, data)
    if pixels is None:
        print(f"{project}: incomplete at {len(data)} bytes (CBF member not yet covered)")
        return 10
    sha = hashlib.sha256(pixels).hexdigest()
    print(f"{project}: complete at {len(data)} bytes, Content-MD5 ok, frame sha256 {sha}")
    return 0


# ---------------------------------------------------------------- build

def sample_name(pin: dict[str, str]) -> str:
    stem = Path(pin["member"]).name[:-4]
    return f"{pin['project']}__{stem}.i32le"


def index_row(pin: dict[str, str], report: dict[str, object], stats: dict[str, object], sha: str,
              sample_path: str) -> dict[str, object]:
    fields = report["fields"]
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_path,
        "numeric_kind": "int",
        "bit_width": 32,
        "endianness": "little",
        "element_size_bytes": 4,
        "sample_size_bytes": FRAME_BYTES,
        "value_count": PIXELS,
        "shape": [SLOW, FAST],
        "axes": ["detector_slow_y", "detector_fast_x"],
        "sha256": sha,
        "min": stats["min"],
        "max": stats["max"],
        "project": pin["project"],
        "doi": pin["doi"],
        "source_url": pin["url"],
        "source_member": pin["member"],
        "detector": "DECTRIS PILATUS 6M S/N 60-0101, SSRL BL12-2",
        "threshold_ev": 6000,
        "trim_directory": "p6m0101_T8p0_vrf_m0p3_090729",
        "cbf_timestamp": fields["cbf_timestamp"],
        "exposure_s": float(fields["exposure_s"]),
        "wavelength_a": float(fields["wavelength_a"]),
        "distance_m": float(fields["distance_m"]),
        "angle_increment_deg": float(fields["angle_increment_deg"]),
        "count_cutoff": int(fields["count_cutoff"]),
        "n_excluded_pixels": int(fields["n_excluded_pixels"]),
        "content_md5": fields["content_md5"],
        "count_minus1": stats["count_minus1"],
        "count_minus2": stats["count_minus2"],
        "fraction_minus1": stats["fraction_minus1"],
        "pixels_gt_65535": stats["pixels_gt_65535"],
        "fraction_gt_65535": stats["fraction_gt_65535"],
        "median_active": stats["median_active"],
    }


def cmd_build(download_dir: Path, data_root: Path) -> None:
    pins = load_pins()
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    sample_dir.mkdir(parents=True, exist_ok=True)
    for stale in sample_dir.iterdir():
        stale.unlink()
    rows, reports = [], []
    seen: dict[str, str] = {}
    for pin in pins:
        project = pin["project"]
        path = download_dir / prefix_name(project)
        if not path.is_file():
            raise SourceError(f"missing {path}; run download.sh")
        data = path.read_bytes()
        pixels, report = extract_frame(project, data)
        if pixels is None:
            raise SourceError(f"{project}: prefix does not cover the CBF member")
        sha = hashlib.sha256(pixels).hexdigest()
        if sha in seen:
            raise SourceError(f"{project}: frame identical to {seen[sha]}")
        seen[sha] = project
        stats = frame_stats(pixels)
        check_stats(stats, project)
        out = sample_dir / sample_name(pin)
        out.write_bytes(pixels)
        rel = out.relative_to(data_root).as_posix()
        rows.append(index_row(pin, report, stats, sha, rel))
        reports.append({"project": project, "prefix_bytes": len(data),
                        "prefix_sha256": hashlib.sha256(data).hexdigest(), "frame_sha256": sha,
                        "header": report, "stats": stats})
        print(f"ok {project} exp={report['fields']['exposure_s']} min={stats['min']} max={stats['max']} "
              f"median_active={stats['median_active']} frac_-1={stats['fraction_minus1']} "
              f"n_-2={stats['count_minus2']} n_gt_65535={stats['pixels_gt_65535']} "
              f"distinct={stats['distinct_values']}", flush=True)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index_path.parent.mkdir(parents=True, exist_ok=True)
    with index_path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": FRAME_BYTES * len(rows),
        "total_values": PIXELS * len(rows),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
        "frames_with_values_gt_65535": sum(1 for r in rows if r["pixels_gt_65535"] > 0),
        "download_prefix_bytes": sum(r["prefix_bytes"] for r in reports),
    }
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.write_text(json.dumps({**summary, "frames": reports}, indent=2, sort_keys=True) + "\n",
                          encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))


# ---------------------------------------------------------------- main

def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("pins")
    p = sub.add_parser("check-license"); p.add_argument("path", type=Path)
    p = sub.add_parser("check-page"); p.add_argument("project"); p.add_argument("path", type=Path)
    p = sub.add_parser("check-range-headers"); p.add_argument("path", type=Path)
    p.add_argument("start", type=int); p.add_argument("end", type=int); p.add_argument("total", type=int)
    p = sub.add_parser("prefix-status"); p.add_argument("project"); p.add_argument("path", type=Path)
    p = sub.add_parser("build"); p.add_argument("--download-dir", type=Path, required=True)
    p.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.cmd == "pins":
            for row in load_pins():
                print("\t".join([row["project"], row["url"], row["archive_size"]]))
        elif args.cmd == "check-license":
            cmd_check_license(args.path)
        elif args.cmd == "check-page":
            cmd_check_page(args.project, args.path)
        elif args.cmd == "check-range-headers":
            cmd_check_range_headers(args.path, args.start, args.end, args.total)
        elif args.cmd == "prefix-status":
            return cmd_prefix_status(args.project, args.path)
        elif args.cmd == "build":
            cmd_build(args.download_dir, args.data_root)
    except SourceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
