#!/usr/bin/env python3
"""Shared pins and helpers for the CFC26 ARIS 1800 raw-echo recipe.

Pure standard library. Imported by cfc_build.py, cfc_verify.py and selftest.py
(cfc_verify.py re-implements the PNG decode independently and only borrows the
pins, the tar walker and the metadata matcher from here).
"""
from __future__ import annotations

import json
import re
import tarfile
from pathlib import Path

DATASET_ID = "caltechdata_cfc26_aris1800_sonar_raw_echo_channel_u8"
SERIES_ID = "aris1800_raw_echo_frame_u8"
RECORD_ID = "c4y7r-zrc03"
OSN_BASE = "https://caltech1.osn.mghpcc.org/cfc26/frames/unwarped/3_channel"
CAMERA_TYPE = "ARIS1800_96"
BEAMS = 96
MIN_RANGE_ROWS = 1000
MAX_RANGE_ROWS = 1400
FRAME_STRIDE = 3          # keep frames whose source frame index % 3 == 0
WINDOW_BYTES = 8 * 1024 * 1024

METADATA = {
    "file": "metadata.tar.gz",
    "url": f"https://data.caltech.edu/records/{RECORD_ID}/files/metadata.tar.gz?download=1",
    "size": 1157457,
    "md5": "e88c0b6b13e80d4603e86d2675b38b5c",
}

# Object pins (S3 HEAD / ListObjectsV2 on caltech1.osn.mghpcc.org, 2026-12-25).
# dungeness is a single-part upload, so its ETag is the MD5 of the whole tar.
TARS = {
    "dungeness": {
        "size": 182169600,
        "etag": "2e80b83d6f0ed89e8fba518823f6d1c6",
        "sha256": "c534dcebfa9193d3823012050866462e1e9e1240a27cd2ccc500a91b6687a670",
        "mode": "whole",
        "windows": 0,
    },
    "chemainus": {
        "size": 3650529280,
        "etag": "d2c20d11b03d348708e713690e1792f1-697",
        "mode": "windows",
        "windows": 24,
    },
    "elwha": {
        "size": 25534484480,
        "etag": "30e11e49573196acecc58286c7879f17-4871",
        "mode": "windows",
        "windows": 72,
    },
}
SITES = ("dungeness", "chemainus", "elwha")


def window_offsets(site: str) -> list[int]:
    """Deterministic, 512-aligned window starts spread evenly over the tar."""
    spec = TARS[site]
    n = spec["windows"]
    size = spec["size"]
    return [((k * size) // n) // 512 * 512 for k in range(n)]


def window_name(site: str, k: int, offset: int) -> str:
    return f"{site}.w{k:03d}.{offset:012d}.bin"


def tar_url(site: str) -> str:
    return f"{OSN_BASE}/{site}.tar"


def load_pins(scripts_dir: Path) -> list[dict]:
    """Read windows.tsv and check it against the computed window plan."""
    rows = []
    with open(scripts_dir / "windows.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != ["site", "k", "offset", "length", "file", "sha256"]:
            raise SystemExit(f"windows.tsv: unexpected header {header}")
        for line in fh:
            site, k, off, length, name, sha = line.rstrip("\n").split("\t")
            sha = "" if sha == "-" else sha  # "-" = not pinned yet
            rows.append({"site": site, "k": int(k), "offset": int(off), "length": int(length), "file": name, "sha256": sha})
    expected = []
    for site in SITES:
        if TARS[site]["mode"] != "windows":
            continue
        for k, off in enumerate(window_offsets(site)):
            expected.append((site, k, off, WINDOW_BYTES, window_name(site, k, off)))
    got = [(r["site"], r["k"], r["offset"], r["length"], r["file"]) for r in rows]
    if got != expected:
        raise SystemExit("windows.tsv does not match the computed window plan")
    for r in rows:
        if r["offset"] + r["length"] > TARS[r["site"]]["size"]:
            raise SystemExit(f"window {r['file']} runs past the end of {r['site']}.tar")
        if r["sha256"] and not re.fullmatch(r"[0-9a-f]{64}", r["sha256"]):
            raise SystemExit(f"window {r['file']}: malformed sha256 pin")
    return rows


# ---------------------------------------------------------------- tar walking

class TarError(ValueError):
    pass


def header_ok(h: bytes) -> bool:
    if len(h) != 512 or h[257:263] not in (b"ustar ", b"ustar\x00"):
        return False
    field = h[148:156].replace(b"\x00", b" ").strip()
    if not field or any(c not in b"01234567" for c in field):
        return False
    return sum(h[:148]) + 256 + sum(h[156:]) == int(field, 8)


def _size(h: bytes) -> int:
    field = h[124:136]
    if field[0] & 0x80:
        raise TarError("base-256 size field not expected")
    field = field.replace(b"\x00", b" ").strip()
    return int(field or b"0", 8)


def walk_members(buf: bytes, *, whole: bool):
    """Yield (relative_offset, name, data_start, size) for every complete
    regular-file member of a tar buffer.

    whole=True: buf is a complete archive starting at offset 0; every header
    must be valid and the walk must end on the zero end-of-archive blocks.
    whole=False: buf is a 512-aligned window from the middle of an archive;
    the walk resyncs on the first valid GNU ././@LongLink ('L') or directory
    ('5') header and stops silently at the first member (or LongLink/member
    pair) that does not fit completely inside the window.
    Handled typeflags: '5' directory, 'L' GNU long name, '0'/NUL regular file.
    Anything else is fatal.
    """
    n = len(buf)
    p = 0
    if not whole:
        while p + 512 <= n:
            h = buf[p:p + 512]
            if header_ok(h) and h[156:157] in (b"L", b"5"):
                break
            p += 512
        else:
            return
    long_name = None
    while p + 512 <= n:
        h = buf[p:p + 512]
        if h == b"\x00" * 512:
            if long_name is not None:
                raise TarError("dangling LongLink before end of archive")
            return
        if not header_ok(h):
            raise TarError(f"invalid tar header at +{p}")
        size = _size(h)
        typ = h[156:157]
        data = p + 512
        nxt = data + (size + 511) // 512 * 512
        if data + size > n:
            if whole:
                raise TarError(f"truncated member at +{p}")
            return
        if typ == b"L":
            if long_name is not None:
                raise TarError("two consecutive LongLink entries")
            long_name = buf[data:data + size].rstrip(b"\x00").decode("utf-8")
        elif typ in (b"0", b"\x00"):
            name = long_name if long_name is not None else h[:100].rstrip(b"\x00").decode("utf-8")
            long_name = None
            yield p, name, data, size
        elif typ == b"5":
            if long_name is not None:
                long_name = None
        else:
            raise TarError(f"unsupported tar typeflag {typ!r} at +{p}")
        p = nxt
    if whole:
        raise TarError("archive ended without end-of-archive blocks")


FRAME_RE = re.compile(r"^(?P<site>[a-z\-]+)/(?P<clip>[^/]+)/(?P=clip)_(?P<idx>\d{6})\.png$")
CLIP_TAIL_RE = re.compile(r"_\d{6}_\d{6}$")


def parse_frame_name(name: str):
    m = FRAME_RE.match(name)
    if not m:
        return None
    return m.group("site"), m.group("clip"), int(m.group("idx"))


# ---------------------------------------------------------------- metadata

def load_metadata(path: Path) -> dict[str, dict[str, dict]]:
    """site -> {metadata stem -> {camera_type, unwarped_shape, numbeams}}."""
    out: dict[str, dict[str, dict]] = {}
    with tarfile.open(path, "r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile():
                continue
            parts = member.name.split("/")
            if len(parts) != 3 or parts[0] != "metadata" or not parts[2].endswith(".json") or parts[2].startswith("._"):
                continue
            site, stem = parts[1], parts[2][:-5]
            if site not in SITES:
                continue
            fh = tf.extractfile(member)
            d = json.loads(fh.read().decode("utf-8"))
            out.setdefault(site, {})[stem] = {
                "camera_type": d.get("camera_type"),
                "unwarped_shape": d.get("unwarped_shape"),
                "numbeams": d.get("numbeams"),
                "BeamCount": d.get("BeamCount"),
            }
    return out


def match_clip(meta_site: dict[str, dict], clip: str):
    """Map a frame clip directory to its metadata stem.

    The clip name is the metadata stem plus a trailing _<start>_<end> sub-clip
    range (dungeness, chemainus) or ends with '_' + stem (elwha stems are
    'YYYY-MM-DD_HHMMSS'). Exactly one stem must match.
    """
    base = CLIP_TAIL_RE.sub("", clip)
    hits = [s for s in meta_site if base == s or base.endswith("_" + s)]
    if len(hits) != 1:
        return None
    return hits[0]


def clip_ok(meta: dict, height: int, width: int) -> tuple[bool, str]:
    if meta["camera_type"] != CAMERA_TYPE:
        return False, f"camera_type={meta['camera_type']}"
    shape = meta["unwarped_shape"]
    if not isinstance(shape, list) or len(shape) != 2:
        return False, "no unwarped_shape"
    if [height, width] != [int(shape[0]), int(shape[1])]:
        return False, f"png {height}x{width} != unwarped_shape {shape}"
    if width != BEAMS:
        return False, f"width {width} != {BEAMS}"
    return True, ""


def sample_rel_path(site: str, clip: str, idx: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{site}/{clip}/{idx:06d}.u8"


def degenerate(plane: bytes) -> str:
    """Shared degenerate rule: fewer than 16 distinct codes or a modal code
    above 90 % of the frame."""
    hist = [0] * 256
    for v in plane:
        hist[v] += 1
    distinct = sum(1 for c in hist if c)
    if distinct < 16:
        return f"only {distinct} distinct codes"
    if max(hist) > 0.9 * len(plane):
        return "modal code above 90 %"
    return ""
