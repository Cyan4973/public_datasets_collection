"""Shared constants and parsers for nist_ambench2018_in625_lpbf_thermography_radiant_temp_u16.

Pure standard library. Path: pinned zip byte range (one local file record) ->
raw-deflate inflate (CRC32 and size checked against the pinned central
directory values) -> layer .mat file, which NIST published in two formats:

* MAT v5 ("MATLAB 5.0 MAT-file", Build 1 layers 5-575): one miCOMPRESSED
  element (zlib) -> miMATRIX struct 'Layer' -> field 'RadiantTemp' (class
  uint16, storage miUINT16, dims R x 360 x N, column-major);
* MAT v7.3 ("MATLAB 7.3 MAT-file" = HDF5 behind a 512-byte userblock, Build 2
  and Build 1 tab layers): group /Layer -> dataset RadiantTemp, HDF5 uint16
  little-endian of shape (N, 360, R) (MATLAB R x 360 x N), deflate-chunked
  (scripts/mat73.py).

Either way frame k is the contiguous block of R*360 values starting at
k*R*360, row index fastest (MATLAB column-major); it is written unchanged.
"""
from __future__ import annotations

import csv
import struct
import zlib
from pathlib import Path

import mat73

DATASET_ID = "nist_ambench2018_in625_lpbf_thermography_radiant_temp_u16"
SERIES_ID = "radiant_temp_frame_u16"
NATURAL_RECORD_KIND = "thermal_camera_frame"
RMM_URL = "https://data.nist.gov/rmm/records?@id=ark:/88434/mds11dn8h01j"
LICENSE_URL = "https://www.nist.gov/open/license"
DS_BASE = "https://data.nist.gov/od/ds/6F0C74FF99CC53D5E05324570681FA761935"
MATFUN_NAME = "MATLAB functions.zip"
MATFUN_URL = DS_BASE + "/MATLAB%20functions.zip"
MATFUN_SIZE = 4890
MATFUN_SHA256 = "6abbee23623b91e2aeaad05e2a22653c3b0dd432f1bc3a62efb2e2ac6880f34b"

COLS = 360
ALLOWED_ROWS = (126, 127)  # camera window height: 126 (Build 1 v5 files), 127 (v7.3 files)
# A frame is "active" when at least 1% of its pixels are nonzero (0 is the
# source's "not measurable / below the calibrated range" value).
ACTIVE_FRACTION_PERCENT = 1
FRAMES_PER_LAYER = 12
MIN_LAYERS = 100
MAX_PRIMARY_BYTES = 1_000_000_000


def active_min_nonzero(frame_values: int) -> int:
    return (frame_values * ACTIVE_FRACTION_PERCENT + 99) // 100


# Fields that must be present (selected by name; real files also carry
# Website and ContactEmail, which are never read).
REQUIRED_FIELDS = [
    "FileName", "Material", "LaserPower", "ScanSpeed", "LayerThickness", "HatchSpacing",
    "Resolution", "SHvariable_A", "SHvariable_B", "SHvariable_C", "RawFrameNumber",
    "BuildTime", "RadiantTemp",
]

MI_SIZE = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 4, 9: 8, 12: 8, 13: 8}
MI_FMT = {1: "b", 2: "B", 3: "h", 4: "H", 5: "i", 6: "I", 7: "f", 9: "d", 12: "q", 13: "Q"}
MX = {1: "cell", 2: "struct", 3: "object", 4: "char", 5: "sparse", 6: "double",
      7: "single", 8: "int8", 9: "uint8", 10: "int16", 11: "uint16", 12: "int32",
      13: "uint32", 14: "int64", 15: "uint64"}


class MatError(ValueError):
    pass


# ------------------------------------------------------------ members ----

def load_members(recipe_dir: Path) -> list[dict]:
    rows = []
    with (Path(recipe_dir) / "scripts" / "members.tsv").open(newline="") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            for k in ("build", "layer", "zip_size", "range_start", "range_end", "csize", "usize"):
                r[k] = int(r[k])
            rows.append(r)
    return rows


def local_name(row: dict) -> str:
    return f"build{row['build']}_layer{row['layer']:03d}.mat"


def inflate_zip_record(raw: bytes, row: dict) -> bytes:
    """raw = bytes [range_start, range_end] of the zip: one local file record."""
    if len(raw) != row["range_end"] - row["range_start"] + 1:
        raise ValueError(f"{row['member']}: range length {len(raw)} != pinned")
    sig, _ver, flags, method, _t, _d, _crc, _cs, _us, nlen, xlen = struct.unpack_from("<IHHHHHIIIHH", raw, 0)
    if sig != 0x04034B50:
        raise ValueError(f"{row['member']}: bad local header signature")
    name = raw[30:30 + nlen].decode("cp437")
    if name != row["member"] or method != 8 or flags & 0x1:
        raise ValueError(f"{row['member']}: local header name/method/flags mismatch ({name!r}, {method}, {flags})")
    start = 30 + nlen + xlen
    comp = raw[start:start + row["csize"]]
    if len(comp) != row["csize"]:
        raise ValueError(f"{row['member']}: truncated compressed data")
    tail = len(raw) - start - row["csize"]
    if tail not in (0, 12, 16):  # optional data descriptor
        raise ValueError(f"{row['member']}: {tail} unexpected bytes after member data")
    d = zlib.decompressobj(-15)
    data = d.decompress(comp) + d.flush()
    if not d.eof or d.unused_data:
        raise ValueError(f"{row['member']}: deflate stream incomplete or trailing data")
    if len(data) != row["usize"] or f"{zlib.crc32(data) & 0xFFFFFFFF:08x}" != row["crc32"]:
        raise ValueError(f"{row['member']}: size or CRC32 mismatch after inflate")
    return data


# ---------------------------------------------------------------- MAT ----

def _pad8(n: int) -> int:
    return (n + 7) & ~7


def _tag(buf, off: int):
    """Return (type, nbytes, data_offset, next_offset); handles small data elements."""
    if off + 8 > len(buf):
        raise MatError(f"tag at {off} past end {len(buf)}")
    t, n = struct.unpack_from("<II", buf, off)
    if t >> 16:
        nb, t = t >> 16, t & 0xFFFF
        if nb > 4:
            raise MatError(f"bad small data element at {off}")
        return t, nb, off + 4, off + 8
    if off + 8 + n > len(buf):
        raise MatError(f"element at {off} (type {t}, {n} bytes) overruns buffer {len(buf)}")
    end = off + 8 + (n if t == 15 else _pad8(n))
    end = min(end, len(buf)) if off + 8 + n == len(buf) else end
    return t, n, off + 8, end


def _numeric(buf, t: int, n: int, doff: int):
    if t not in MI_FMT or n % MI_SIZE[t]:
        raise MatError(f"bad numeric element type {t} size {n}")
    return list(struct.unpack_from(f"<{n // MI_SIZE[t]}{MI_FMT[t]}", buf, doff))


def parse_matrix(buf, off: int) -> dict:
    """Parse one miMATRIX element at off (tag included)."""
    t, n, doff, end = _tag(buf, off)
    if t != 14:
        raise MatError(f"expected miMATRIX at {off}, got type {t}")
    info = {"end": end}
    if n == 0:
        info.update(cls="empty", dims=[0, 0], name="")
        return info
    ft, fn, fdo, p = _tag(buf, doff)
    if ft != 6 or fn != 8:
        raise MatError(f"bad array flags at {doff}")
    flags = struct.unpack_from("<I", buf, fdo)[0]
    cls = MX.get(flags & 0xFF, f"class{flags & 0xFF}")
    if flags & 0x800:
        raise MatError("complex arrays not expected")
    info["cls"] = cls
    dt, dn, ddo, p = _tag(buf, p)
    if dt != 5 or dn % 4:
        raise MatError(f"bad dimensions element at {p}")
    info["dims"] = _numeric(buf, 5, dn, ddo)
    nt, nn, ndo, p = _tag(buf, p)
    if nt not in (1, 2):
        raise MatError(f"bad array name element at {ndo}")
    info["name"] = bytes(buf[ndo:ndo + nn]).decode("latin-1")
    if cls == "struct":
        lt, ln, ldo, p = _tag(buf, p)
        if lt != 5 or ln != 4:
            raise MatError("bad field-name length element")
        flen = struct.unpack_from("<i", buf, ldo)[0]
        fnt, fnn, fndo, p = _tag(buf, p)
        if fnt != 1 or flen <= 0 or fnn % flen:
            raise MatError("bad field-name element")
        raw = bytes(buf[fndo:fndo + fnn])
        names = [raw[i:i + flen].split(b"\x00")[0].decode("latin-1") for i in range(0, fnn, flen)]
        count = 1
        for d in info["dims"]:
            count *= d
        if count != 1:
            raise MatError(f"struct array of {count} elements not expected")
        fields = {}
        q = p
        for nm in names:
            sub = parse_matrix(buf, q)
            fields[nm] = sub
            q = sub["end"]
        if q != end:
            raise MatError(f"struct fields end at {q}, element ends at {end}")
        info["field_names"] = names
        info["fields"] = fields
    elif cls == "char":
        rt, rn, rdo, p = _tag(buf, p)
        if rt in (16, 2, 1):
            info["value"] = bytes(buf[rdo:rdo + rn]).decode("utf-8" if rt == 16 else "latin-1")
        elif rt in (4, 3):
            info["value"] = "".join(chr(c) for c in _numeric(buf, rt, rn, rdo))
        else:
            raise MatError(f"unexpected char storage type {rt}")
    elif cls in ("double", "single", "int8", "uint8", "int16", "uint16", "int32", "uint32", "int64", "uint64"):
        rt, rn, rdo, p = _tag(buf, p)
        info["data_type"], info["data_nbytes"], info["data_offset"] = rt, rn, rdo
    else:
        raise MatError(f"unexpected class {cls}")
    return info


def mat_layer(mat: bytes) -> tuple[dict, bytes]:
    """Return (Layer struct info, decompressed element buffer) of a layer .mat."""
    if len(mat) < 136 or not mat.startswith(b"MATLAB 5.0 MAT-file"):
        raise MatError("not a MAT v5 file")
    ver = struct.unpack_from("<H", mat, 124)[0]
    if mat[126:128] != b"IM" or ver != 0x0100:
        raise MatError(f"unsupported MAT header version={ver:#x} endian={mat[126:128]!r} (expected little-endian 'IM')")
    t, n, doff, end = _tag(mat, 128)
    if t != 15:
        raise MatError(f"first element type {t}, expected miCOMPRESSED (15)")
    if end != len(mat):
        raise MatError(f"miCOMPRESSED element ends at {end}, file has {len(mat)} bytes (expected a single variable)")
    d = zlib.decompressobj()
    buf = d.decompress(mat[doff:doff + n]) + d.flush()
    if not d.eof or d.unused_data:
        raise MatError("miCOMPRESSED zlib stream incomplete or trailing data")
    info = parse_matrix(buf, 0)
    if info["end"] != len(buf):
        raise MatError("trailing bytes after Layer miMATRIX")
    if info.get("cls") != "struct" or info["name"] != "Layer":
        raise MatError(f"top variable is {info.get('cls')} {info.get('name')!r}, expected struct 'Layer'")
    return info, buf


def scalar(info: dict, buf) -> float:
    return _numeric(buf, info["data_type"], info["data_nbytes"], info["data_offset"])[0]


def _v5_layer(mat: bytes) -> dict:
    info, buf = mat_layer(mat)
    f = info["fields"]
    missing = [x for x in REQUIRED_FIELDS if x not in f]
    if missing or len(set(info["field_names"])) != len(info["field_names"]):
        raise MatError(f"Layer fields {info['field_names']}: missing {missing} or duplicated")
    rt = f["RadiantTemp"]
    if rt["cls"] != "uint16" or rt["data_type"] != 4:
        raise MatError(f"RadiantTemp class {rt['cls']} storage {rt.get('data_type')} (expected uint16/miUINT16)")
    dims = rt["dims"]
    if len(dims) != 3 or dims[0] not in ALLOWED_ROWS or dims[1] != COLS or dims[2] < 1:
        raise MatError(f"RadiantTemp dims {dims} (expected [126|127, {COLS}, N])")
    rows, n = dims[0], dims[2]
    if rt["data_nbytes"] != 2 * rows * COLS * n:
        raise MatError("RadiantTemp byte count does not match dims")
    rfn = f["RawFrameNumber"]
    if rfn["dims"] not in ([n, 1], [1, n]):
        raise MatError(f"RawFrameNumber dims {rfn['dims']} != N={n}")
    o = rt["data_offset"]
    return {
        "mat_format": "mat_v5",
        "rows": rows, "cols": COLS, "frames": n,
        "data": memoryview(buf)[o:o + 2 * rows * COLS * n],
        "raw_frame_numbers": [int(x) for x in _numeric(buf, rfn["data_type"], rfn["data_nbytes"], rfn["data_offset"])],
        "laser_power_w": scalar(f["LaserPower"], buf),
        "scan_speed_mm_s": scalar(f["ScanSpeed"], buf),
        "material": f["Material"].get("value"),
    }


def _v73_vector_f64(m: mat73.MatFile, path: str, n: int) -> list[float]:
    ds = m.dataset(path)
    dt = ds.dtype
    if dt.get("class") != 1 or dt.get("size") != 8 or dt.get("bits", 0) & 0x41:
        raise MatError(f"{path}: not little-endian IEEE f64")
    if tuple(sorted(ds.shape)) != (1, n):
        raise MatError(f"{path}: shape {ds.shape} != (1, {n})")
    if ds.layout["class"] == "contiguous":
        # Some MATLAB-written files store this small vector unchunked.
        if ds.layout["size"] != 8 * n:
            raise MatError(f"{path}: contiguous size {ds.layout['size']} != {8 * n}")
        return list(struct.unpack(f"<{n}d", m.rd(ds.layout["addr"], 8 * n)))
    if ds.layout["class"] == "compact":
        if ds.layout["size"] != 8 * n:
            raise MatError(f"{path}: compact size {ds.layout['size']} != {8 * n}")
        return list(struct.unpack(f"<{n}d", ds.layout["data"]))
    if ds.layout["class"] != "chunked" or len(ds.layout["chunk"]) != 2:
        raise MatError(f"{path}: unsupported layout {ds.layout['class']}")
    vals = [0.0] * n
    got = 0
    for offs, addr, csize, mask in m.chunk_index(ds):
        raw = m.read_chunk(ds, addr, csize, mask)
        start = max(offs)
        cnt = min(len(raw) // 8, n - start)
        vals[start:start + cnt] = struct.unpack(f"<{cnt}d", raw[:8 * cnt])
        got += cnt
    if got != n:
        raise MatError(f"{path}: chunks cover {got} of {n} values")
    return vals


def _v73_layer(mat: bytes) -> dict:
    if not mat.startswith(b"MATLAB 7.3 MAT-file") or mat[126:128] != b"IM":
        raise MatError("not a little-endian MATLAB 7.3 MAT-file")
    m = mat73.MatFile(mat, userblock=512)
    members = m.group_members(m.resolve("Layer"))
    missing = [x for x in REQUIRED_FIELDS if x not in members]
    if missing:
        raise MatError(f"/Layer members {sorted(members)}: missing {missing}")
    ds = m.dataset("Layer/RadiantTemp")
    buf, n, c, r = mat73.uint16_frames(m, ds)
    if c != COLS or r not in ALLOWED_ROWS or n < 1:
        raise MatError(f"RadiantTemp HDF5 shape {ds.shape} (expected (N, {COLS}, 126|127))")
    rfn = _v73_vector_f64(m, "Layer/RawFrameNumber", n)
    if any(x != int(x) or x < 0 for x in rfn):
        raise MatError("RawFrameNumber values are not non-negative integers")
    return {
        "mat_format": "mat_v7.3_hdf5",
        "rows": r, "cols": c, "frames": n,
        "data": memoryview(buf),
        "raw_frame_numbers": [int(x) for x in rfn],
    }


def layer_frames(mat: bytes) -> dict:
    """Decode one layer .mat (either format) into a dict with the frame buffer."""
    head = mat[:19]
    if head == b"MATLAB 5.0 MAT-file":
        return _v5_layer(mat)
    if head == b"MATLAB 7.3 MAT-file":
        return _v73_layer(mat)
    raise MatError(f"unknown MAT header {mat[:40]!r}")


def frame_view(layer: dict, k: int) -> memoryview:
    fb = 2 * layer["rows"] * layer["cols"]
    return layer["data"][k * fb:(k + 1) * fb]


def frame_nonzero(layer: dict, k: int) -> int:
    fr = frame_view(layer, k).cast("H")
    return len(fr) - fr.tolist().count(0)


def select_frames(active: list[int], k: int = FRAMES_PER_LAYER) -> list[int]:
    """Evenly spaced pick of k frames from the sorted active-frame list (midpoint rule)."""
    n = len(active)
    if n <= k:
        return list(active)
    return [active[((2 * j + 1) * n) // (2 * k)] for j in range(k)]


def sample_name(row: dict, frame_index0: int, rows: int) -> str:
    return f"b{row['build']}_l{row['layer']:03d}_f{frame_index0 + 1:04d}_{rows}x{COLS}cm.u16le"
