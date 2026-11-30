"""Shared constants and parsers for nist_ambench2022_ti64_photron_keyhole_xray_frames_u16.

Pure standard library. Build path: zip central directory -> local header ->
raw-deflate inflate (CRC-checked) -> little-endian baseline TIFF IFD ->
contiguous strips -> uint16 values written unchanged.
"""
from __future__ import annotations

import re
import struct
import zlib

DATASET_ID = "nist_ambench2022_ti64_photron_keyhole_xray_frames_u16"
SERIES_ID = "xray_frame_dn_u16"
NATURAL_RECORD_KIND = "photron_xray_camera_frame"
RMM_URL = "https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2525"
LICENSE_URL = "https://www.nist.gov/open/license"
README_URL = "https://data.nist.gov/od/ds/ark:/88434/mds2-2525/2525_README_v200.txt"
README_NAME = "2525_README_v200.txt"
README_SIZE = 21907
README_SHA256 = "936f4c166b448f4b5a27d1e2b2465f9c2db1be073a7bffd54d45eb4259120a65"

# run key, RMM filepath, percent-encoded downloadURL, size, sha256, zip directory,
# file stem, width, height, frames
RUNS = [
    {
        "run": "scan",
        "filepath": "Scan on Bare Metal_XrayImages_Raw.zip",
        "url": "https://data.nist.gov/od/ds/mds2-2525/Scan%20on%20Bare%20Metal_XrayImages_Raw.zip",
        "local": "scan_on_bare_metal_xrayimages_raw.zip",
        "size": 210482529,
        "sha256": "734870226b6fa5ec30e93becd3d8c7c032c3fbc36e39aed16a7b99841aa779ae",
        "dir": "Scan on Bare Metal_XrayImages_Raw",
        "stem": "031_Ti64_P40S700_S2F2.8mm_U18G12",
        "width": 1024,
        "height": 400,
        "frames": 451,
        "has_cih": True,
    },
    {
        "run": "spot",
        "filepath": "Spot on Bare Metal_XrayImages_Raw.zip",
        "url": "https://data.nist.gov/od/ds/mds2-2525/Spot%20on%20Bare%20Metal_XrayImages_Raw.zip",
        "local": "spot_on_bare_metal_xrayimages_raw.zip",
        "size": 178878695,
        "sha256": "9b2bf101742fb2bfd175a2e237da3b10ae4de512c3daa983133aae36eda949e3",
        "dir": "Spot on Bare Metal_XrayImages_Raw",
        "stem": "015_Ti64_P23t2077um_S2F2.8mm_U18G12",
        "width": 640,
        "height": 600,
        "frames": 451,
        "has_cih": False,
    },
]

FRAME_RATE_FPS = 50000
FRAME_PERIOD_US = 20
# Uniform temporal stride: keep frame numbers 1, 4, 7, ... (60 us apart).
STRIDE = 3
# A frame is a full-field beam-on frame when its lower 1st percentile DN
# (sorted(values)[(n-1)//100]) is >= 4096 (code 256 of 4096). Measured over
# all 902 frames: steady beam-on frames have p1 6176-7216; when the X-ray
# shutter closes it blanks the top and bottom bands of the field first, so
# fading frames keep a bright median but their p1 drops to <= 1520 (scan p1
# 6688 at f419 -> 1120 at f420; spot 6400 at f416 -> 1520 at f417). The
# remaining frames are camera dark frames (median 16-48). A median rule would
# admit partly blanked frames (scan 421, spot 418, spot 421), so p1 is used.
BEAM_ON_P1_MIN = 4096
LSB_MASK = 0x000F  # 12 significant bits MSB-aligned: low 4 bits must be zero
SATURATION = 65520
MAX_MODE_FRACTION = 0.5
MIN_BEAM_ON_FRAMES_PER_RUN = 380
MAX_PRIMARY_BYTES = 1_000_000_000

EXPECTED_TIFF_TAGS = {256: None, 257: None, 258: 16, 259: 1, 262: 1, 277: 1}


def member_regex(run: dict) -> re.Pattern:
    return re.compile(r"^" + re.escape(run["dir"] + "/" + run["stem"]) + r"(\d{5})\.tif$")


def allowed_other(run: dict) -> set[str]:
    names = {run["dir"] + "/Thumbs.db"}
    if run["has_cih"]:
        names.add(run["dir"] + "/" + run["stem"] + ".cih")
    return names


def selected(frame_number: int) -> bool:
    return (frame_number - 1) % STRIDE == 0


def sample_name(run: dict, frame_number: int) -> str:
    return f"{run['run']}_f{frame_number:03d}_{run['height']}x{run['width']}.u16le"


# ---------------------------------------------------------------- zip ----

def read_central_directory(fh, file_size: int) -> list[dict]:
    """Parse the end-of-central-directory record and every central entry."""
    tail_len = min(file_size, 65536 + 22)
    fh.seek(file_size - tail_len)
    tail = fh.read(tail_len)
    e = tail.rfind(b"PK\x05\x06")
    if e < 0:
        raise ValueError("no end-of-central-directory record")
    (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off, _clen) = struct.unpack_from("<IHHHHIIH", tail, e)
    if disk or cd_disk or n_disk != n_total:
        raise ValueError("multi-disk zip not supported")
    if cd_off == 0xFFFFFFFF or n_total == 0xFFFF:
        raise ValueError("zip64 not expected")
    if cd_off + cd_size != file_size - tail_len + e:
        raise ValueError("central directory does not end at EOCD")
    fh.seek(cd_off)
    cd = fh.read(cd_size)
    entries, p = [], 0
    for _ in range(n_total):
        f = struct.unpack_from("<IHHHHHHIIIHHHHHII", cd, p)
        if f[0] != 0x02014B50:
            raise ValueError(f"bad central header signature at {p}")
        name_len, extra_len, comment_len = f[10], f[11], f[12]
        name = cd[p + 46:p + 46 + name_len].decode("cp437")
        entries.append({
            "name": name, "flags": f[3], "method": f[4], "crc": f[7],
            "csize": f[8], "usize": f[9], "offset": f[16],
        })
        p += 46 + name_len + extra_len + comment_len
    if p != cd_size:
        raise ValueError("central directory size mismatch")
    return entries


def read_member(fh, entry: dict) -> bytes:
    """Read and inflate one member via its local header; check size and CRC."""
    if entry["flags"] & 0x0001:
        raise ValueError(f"{entry['name']}: encrypted member")
    fh.seek(entry["offset"])
    lh = fh.read(30)
    sig, _ver, _flg, method, _t, _d, _crc, _cs, _us, nlen, xlen = struct.unpack("<IHHHHHIIIHH", lh)
    if sig != 0x04034B50:
        raise ValueError(f"{entry['name']}: bad local header signature")
    name = fh.read(nlen).decode("cp437")
    if name != entry["name"] or method != entry["method"]:
        raise ValueError(f"{entry['name']}: local header disagrees with central directory")
    fh.seek(xlen, 1)
    comp = fh.read(entry["csize"])
    if len(comp) != entry["csize"]:
        raise ValueError(f"{entry['name']}: truncated member")
    if method == 8:
        d = zlib.decompressobj(-15)
        data = d.decompress(comp) + d.flush()
        if not d.eof:
            raise ValueError(f"{entry['name']}: deflate stream incomplete")
    elif method == 0:
        data = comp
    else:
        raise ValueError(f"{entry['name']}: unsupported compression method {method}")
    if len(data) != entry["usize"] or (zlib.crc32(data) & 0xFFFFFFFF) != entry["crc"]:
        raise ValueError(f"{entry['name']}: size or CRC mismatch after inflate")
    return data


def check_zip_layout(run: dict, entries: list[dict]) -> list[tuple[int, dict]]:
    """Return [(frame_number, entry)] sorted by frame; reject unexpected members."""
    rx = member_regex(run)
    others = allowed_other(run)
    frames = {}
    usize = 8 + 2 * run["width"] * run["height"] + 2 + 11 * 12 + 4 + 8 * 100
    # Probe-observed uncompressed size: strips (W*H*2) + 8-byte header + IFD
    # (2 + 11*12 + 4) + StripOffsets/StripByteCounts arrays (2 x 100 x 4).
    for e in entries:
        m = rx.match(e["name"])
        if m:
            fn = int(m.group(1))
            if fn in frames:
                raise ValueError(f"duplicate frame {fn} in {run['filepath']}")
            if e["usize"] != usize:
                raise ValueError(f"{e['name']}: uncompressed size {e['usize']} != expected {usize}")
            frames[fn] = e
        elif e["name"] not in others:
            raise ValueError(f"unexpected member {e['name']!r} in {run['filepath']}")
    if sorted(frames) != list(range(1, run["frames"] + 1)):
        raise ValueError(f"{run['filepath']}: frame numbers are not 1..{run['frames']}")
    return [(fn, frames[fn]) for fn in sorted(frames)]


# --------------------------------------------------------------- tiff ----

def read_ifd(data: bytes) -> dict[int, tuple[int, int, tuple]]:
    if data[:4] != b"II*\x00":
        raise ValueError("not a little-endian classic TIFF")
    ifd = struct.unpack_from("<I", data, 4)[0]
    n = struct.unpack_from("<H", data, ifd)[0]
    sizes = {1: 1, 3: 2, 4: 4}
    fmts = {1: "B", 3: "H", 4: "I"}
    tags = {}
    for i in range(n):
        tag, typ, cnt, raw = struct.unpack_from("<HHI4s", data, ifd + 2 + 12 * i)
        if typ not in sizes:
            tags[tag] = (typ, cnt, ())
            continue
        nbytes = sizes[typ] * cnt
        if nbytes <= 4:
            vals = struct.unpack_from(f"<{cnt}{fmts[typ]}", raw, 0)
        else:
            off = struct.unpack("<I", raw)[0]
            vals = struct.unpack_from(f"<{cnt}{fmts[typ]}", data, off)
        tags[tag] = (typ, cnt, vals)
    if struct.unpack_from("<I", data, ifd + 2 + 12 * n)[0] != 0:
        raise ValueError("multi-page TIFF")
    return tags


def frame_pixels(data: bytes, width: int, height: int) -> bytes:
    """Validate the Photron TIFF layout and return the W*H*2 pixel bytes."""
    tags = read_ifd(data)
    for tag, want in EXPECTED_TIFF_TAGS.items():
        if tag not in tags:
            raise ValueError(f"missing TIFF tag {tag}")
        if want is not None and tags[tag][2] != (want,):
            raise ValueError(f"TIFF tag {tag}={tags[tag][2]} expected {want}")
    if tags[256][2] != (width,) or tags[257][2] != (height,):
        raise ValueError(f"TIFF geometry {tags[256][2]}x{tags[257][2]} expected {width}x{height}")
    if 284 in tags and tags[284][2] != (1,):
        raise ValueError("PlanarConfiguration != 1")
    if 339 in tags and tags[339][2] != (1,):
        raise ValueError("SampleFormat != 1 (unsigned)")
    offs, cnts = tags[273][2], tags[279][2]
    if len(offs) != len(cnts) or not offs:
        raise ValueError("strip arrays malformed")
    rps = tags[278][2][0] if 278 in tags else height
    if len(offs) != -(-height // rps):
        raise ValueError("strip count inconsistent with RowsPerStrip")
    total = 2 * width * height
    if sum(cnts) != total:
        raise ValueError(f"strip byte counts sum {sum(cnts)} != {total}")
    for i in range(len(offs) - 1):
        if offs[i] + cnts[i] != offs[i + 1]:
            raise ValueError("strips are not contiguous")
    start = offs[0]
    if start + total > len(data):
        raise ValueError("strips run past end of file")
    return data[start:start + total]


# -------------------------------------------------------------- stats ----

def frame_stats(pix: bytes) -> dict:
    n = len(pix) // 2
    vals = struct.unpack(f"<{n}H", pix)
    counts: dict[int, int] = {}
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    keys = sorted(counts)
    half = (n - 1) // 2  # lower median
    pct1 = (n - 1) // 100  # lower 1st percentile
    acc, median, p1 = 0, None, None
    for k in keys:
        acc += counts[k]
        if p1 is None and acc > pct1:
            p1 = k
        if acc > half:
            median = k
            break
    mode_value = max(keys, key=lambda k: (counts[k], -k))
    or_all = 0
    for k in keys:
        or_all |= k
    return {
        "min": keys[0], "max": keys[-1], "median": median, "p1": p1,
        "mean": round(sum(k * c for k, c in counts.items()) / n, 3),
        "distinct_values": len(keys), "mode_value": mode_value,
        "mode_fraction": round(counts[mode_value] / n, 6),
        "saturated_count": counts.get(SATURATION, 0),
        "lsb_nonzero_values": sum(1 for k in keys if k & LSB_MASK),
        "bitwise_or": or_all,
    }


def classify(st: dict) -> str | None:
    """None if the frame is a valid beam-on frame, else the exclusion reason."""
    if st["distinct_values"] == 1:
        return "constant"
    if st["p1"] < BEAM_ON_P1_MIN:
        return "beam_off_or_shutter_fade"
    if st["mode_fraction"] > MAX_MODE_FRACTION:
        return "mode_dominated"
    return None


# ---------------------------------------------------------------- cih ----

def parse_cih(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        if ":" in line and not line.startswith("#"):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    keep = ["Camera Type", "Date", "Time", "Record Rate(fps)", "Shutter Speed(s)",
            "Shutter Type2(nsec)", "Total Frame", "Original Total Frame", "Image Width",
            "Image Height", "Color Bit", "EffectiveBit Depth", "EffectiveBit Side",
            "Color Type", "Shading", "Pre LUT Mode", "Pre LUT Gain", "Pre LUT Gamma"]
    return {k: out.get(k) for k in keep}
