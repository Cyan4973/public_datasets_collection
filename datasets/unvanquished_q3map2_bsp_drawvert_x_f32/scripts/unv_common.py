"""Shared helpers for the Unvanquished q3map2 BSP drawvert recipe (download validation + build).

Pure standard library. verify.sh deliberately does NOT import this module; it
re-decodes the BSPs with its own independent code path (scripts/verify_unv.py).
"""
import hashlib
import os
import struct
import zipfile

DATASET_ID = "unvanquished_q3map2_bsp_drawvert_x_f32"
EXPECTED_MAPS = 11

IBSP_MAGIC = b"IBSP"
IBSP_VERSION = 46
N_LUMPS = 17
HEADER_SIZE = 8 + 8 * N_LUMPS          # 144
LUMP_SHADERS = 1                        # dshader_t: char name[64]; int surfaceFlags; int contentFlags -> 72 B
LUMP_DRAWVERTS = 10                     # drawVert_t: xyz f32[3], st f32[2], lm f32[2], normal f32[3], color u8[4] -> 44 B
LUMP_SURFACES = 13                      # dsurface_t: 26 x int32/float -> 104 B
SHADER_STRIDE = 72
DRAWVERT_STRIDE = 44
SURFACE_STRIDE = 104

# Phrases each package README.md must contain (the per-map licence grant relied on).
LICENSE_PHRASE = {
    "CC-BY-SA-3.0": "Creative Commons Attribution-Share Alike 3.0 license",
    "CC-BY-SA-4.0": "Creative Commons Attribution-ShareAlike 4.0 International License",
}


def read_files_tsv(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            f = line.split("\t")
            if len(f) != 12:
                raise SystemExit(f"FATAL: files.tsv row has {len(f)} fields: {line!r}")
            rows.append(dict(
                map=f[0], version=f[1], dpk_file=f[2], size_bytes=int(f[3]), md5=f[4],
                release_zip_crc32=f[5], cd_sha256=f[6], bsp_member=f[7], bsp_crc32=int(f[8], 16),
                bsp_size=int(f[9]), license_spdx=f[10], authors=f[11]))
    if len(rows) != EXPECTED_MAPS:
        raise SystemExit(f"FATAL: files.tsv lists {len(rows)} maps, expected {EXPECTED_MAPS}")
    return rows


def central_directory_sha256(path):
    """sha256 of the zip bytes from the central-directory offset (from EOCD) to EOF."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        fh.seek(max(0, size - 65536 - 22))
        tail = fh.read()
        i = tail.rfind(b"PK\x05\x06")
        if i < 0:
            raise ValueError("no end-of-central-directory record")
        cd_offset = struct.unpack_from("<I", tail, i + 16)[0]
        fh.seek(cd_offset)
        return hashlib.sha256(fh.read()).hexdigest()


def parse_ibsp_header(buf):
    """Return list of (offset, length) for the 17 lumps; raise ValueError on any inconsistency."""
    if len(buf) < HEADER_SIZE:
        raise ValueError("BSP shorter than header")
    if buf[:4] != IBSP_MAGIC:
        raise ValueError(f"bad magic {buf[:4]!r}")
    version = struct.unpack_from("<i", buf, 4)[0]
    if version != IBSP_VERSION:
        raise ValueError(f"bad IBSP version {version}")
    lumps = [struct.unpack_from("<ii", buf, 8 + 8 * k) for k in range(N_LUMPS)]
    for k, (ofs, ln) in enumerate(lumps):
        if ofs < 0 or ln < 0 or ofs + ln > len(buf):
            raise ValueError(f"lump {k} out of range ofs={ofs} len={ln} file={len(buf)}")
    ofs, ln = lumps[LUMP_DRAWVERTS]
    if ln == 0 or ln % DRAWVERT_STRIDE:
        raise ValueError(f"drawverts lump length {ln} not a positive multiple of {DRAWVERT_STRIDE}")
    if lumps[LUMP_SHADERS][1] % SHADER_STRIDE or lumps[LUMP_SURFACES][1] % SURFACE_STRIDE:
        raise ValueError("shader/surface lump length not a multiple of its stride")
    return lumps


def read_member(zf, name, expect_crc=None, expect_size=None):
    info = zf.getinfo(name)
    if expect_crc is not None and info.CRC != expect_crc:
        raise ValueError(f"{name}: central-directory CRC {info.CRC:08x} != pinned {expect_crc:08x}")
    if expect_size is not None and info.file_size != expect_size:
        raise ValueError(f"{name}: size {info.file_size} != pinned {expect_size}")
    return zf.read(name)  # zipfile verifies the CRC32 of the inflated bytes


def open_dpk(path):
    return zipfile.ZipFile(path)
