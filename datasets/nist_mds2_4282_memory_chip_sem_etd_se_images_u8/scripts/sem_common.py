#!/usr/bin/env python3
"""Shared constants, pinned file table, and FEI Quanta TIFF parsing for
nist_mds2_4282_memory_chip_sem_etd_se_images_u8 (pure standard library).

Every mds2-4282 image is a classic little-endian TIFF written by the FEI xT
4.1 software of a Quanta 200 FEG ESEM:

  * 8-byte header, single IFD at byte 8 (next-IFD 0);
  * 2048 x 1887 RGB (PhotometricInterpretation 2, SamplesPerPixel 3,
    BitsPerSample 8,8,8, PlanarConfiguration 1, Compression 1);
  * RowsPerStrip 1: 1887 strips of 6144 bytes, the StripOffsets array at
    byte 206, StripByteCounts at 7754, the first strip at 15302;
  * FEI private tag 34682: ASCII INI block (sections [Beam], [Scan], [Image],
    [Detectors], [ETD], [PrivateFei], ...) at the end of the file.

Rows 0..1767 (INI [Image] ResolutionY=1768) are the scanned image; rows
1768..1886 are the instrument databar ([PrivateFei] DatabarHeight=119).
The greyscale detector signal is replicated into R, G and B except for a
small number of coloured overlay pixels; the sample is the R plane of the
image rows.
"""
from __future__ import annotations

import hashlib
import struct
from pathlib import Path

DATASET_ID = "nist_mds2_4282_memory_chip_sem_etd_se_images_u8"
SERIES_ID = "etd_se_grey_r_u8"
BASE_URL = "https://data.nist.gov/od/ds/ark:/88434/mds2-4282"
README_URL = "https://data.nist.gov/od/ds/mds2-4282/4282_README.txt"
README_NAME = "4282_README.txt"
README_SIZE = 4888
README_SHA256 = "7dd72c46712e2d21a163094812c730a78648c453a92f469acd9b8f6710d6b70a"

WIDTH = 2048            # TIFF ImageWidth = INI ResolutionX
TIFF_ROWS = 1887        # TIFF ImageLength (image + databar)
IMG_ROWS = 1768         # INI ResolutionY: scanned image rows
DATABAR_ROWS = 119      # INI [PrivateFei] DatabarHeight
ROW_BYTES = WIDTH * 3   # 6144: one RGB strip
VALUES = WIDTH * IMG_ROWS  # 3,620,864 values per sample
FEI_TAG = 34682

# Exact INI values every file must carry (fatal otherwise).
INI_REQUIRED = {
    ("Detectors", "Number"): "1",
    ("Detectors", "Name"): "ETD",
    ("ETD", "Mix"): "100",
    ("ETD", "Grid"): "250",
    ("Image", "ResolutionX"): str(WIDTH),
    ("Image", "ResolutionY"): str(IMG_ROWS),
    ("Image", "PostProcessing"): "None",
    ("Image", "DigitalContrast"): "1",
    ("Image", "DigitalBrightness"): "0",
    ("Image", "DigitalGamma"): "1",
    ("PrivateFei", "DatabarHeight"): str(DATABAR_ROWS),
    ("PrivateFei", "BitShift"): "0",
    ("Beam", "HV"): "30000",
    ("Beam", "Beam"): "EBeam",
    ("System", "SystemType"): "Quanta FEG",
    ("Vacuum", "UserMode"): "High vacuum",
}

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8}
TYPE_FMT = {1: "B", 3: "H", 4: "I"}


class TiffError(ValueError):
    pass


def recipe_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def local_rel(upstream_path: str) -> str:
    """'sample 3/004.tif' -> 'sample3/004.tif' (no spaces in local paths)."""
    folder, name = upstream_path.split("/")
    if not folder.startswith("sample ") or not folder[7:].isdigit():
        raise ValueError(f"unexpected upstream folder {folder!r}")
    return f"sample{int(folder[7:])}/{name}"


def sample_name(upstream_path: str) -> str:
    """'sample 3/004.tif' -> 'sample3_004.u8'."""
    return local_rel(upstream_path).replace("/", "_").replace(".tif", ".u8")


def url_for(upstream_path: str) -> str:
    return f"{BASE_URL}/{upstream_path.replace(' ', '%20')}"


def load_files(rdir: Path | None = None) -> list[dict]:
    rdir = rdir or recipe_dir()
    out = []
    for line in (rdir / "scripts" / "files.tsv").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        path, tsize, tsha, jsize, jsha = line.split("\t")
        out.append({"path": path, "local": local_rel(path), "tif_size": int(tsize),
                    "tif_sha256": tsha, "json_size": int(jsize), "json_sha256": jsha,
                    "sample": sample_name(path)})
    if len(out) != 62:
        raise SystemExit(f"FATAL: files.tsv lists {len(out)} images, expected 62")
    return out


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def parse_ifd(buf: bytes) -> dict[int, tuple[int, int, object]]:
    """Return {tag: (type, count, value)}; value is a tuple of ints, or bytes for ASCII."""
    if len(buf) < 16 or buf[:4] != b"II*\x00":
        raise TiffError("not a little-endian classic TIFF")
    off = struct.unpack_from("<I", buf, 4)[0]
    if off != 8:
        raise TiffError(f"IFD offset {off}, expected 8")
    n = struct.unpack_from("<H", buf, off)[0]
    if not 1 <= n <= 64 or off + 2 + 12 * n + 4 > len(buf):
        raise TiffError(f"implausible IFD entry count {n}")
    tags: dict[int, tuple[int, int, object]] = {}
    for i in range(n):
        tag, typ, cnt = struct.unpack_from("<HHI", buf, off + 2 + 12 * i)
        if typ not in TYPE_SIZE:
            raise TiffError(f"tag {tag}: unsupported type {typ}")
        size = TYPE_SIZE[typ] * cnt
        if size <= 4:
            pos = off + 2 + 12 * i + 8
        else:
            pos = struct.unpack_from("<I", buf, off + 2 + 12 * i + 8)[0]
            if pos + size > len(buf):
                raise TiffError(f"tag {tag}: value at {pos}+{size} beyond file end {len(buf)}")
        if typ == 2:
            val: object = bytes(buf[pos:pos + size])
        elif typ == 5:
            val = struct.unpack_from(f"<{2 * cnt}I", buf, pos)
        else:
            val = struct.unpack_from(f"<{cnt}{TYPE_FMT[typ]}", buf, pos)
        tags[tag] = (typ, cnt, val)
    nxt = struct.unpack_from("<I", buf, off + 2 + 12 * n)[0]
    if nxt != 0:
        raise TiffError(f"more than one IFD (next IFD at {nxt})")
    return tags


def parse_ini(raw: bytes) -> dict[tuple[str, str], str]:
    text = raw.rstrip(b"\x00").decode("latin-1")
    out: dict[tuple[str, str], str] = {}
    section = ""
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            out[(section, k.strip())] = v.strip()
    return out


def check_layout(buf: bytes, label: str) -> tuple[list[int], dict[tuple[str, str], str]]:
    """Validate the FEI TIFF layout and INI; return (strip offsets, ini)."""
    tags = parse_ifd(buf)

    def one(tag: int) -> int:
        if tag not in tags or tags[tag][1] != 1:
            raise TiffError(f"{label}: tag {tag} missing or not scalar")
        return tags[tag][2][0]  # type: ignore[index]

    want = {256: WIDTH, 257: TIFF_ROWS, 259: 1, 262: 2, 277: 3, 278: 1, 284: 1}
    for tag, val in want.items():
        got = one(tag)
        if got != val:
            raise TiffError(f"{label}: tag {tag} = {got}, expected {val}")
    if tags.get(258, (0, 0, ()))[2] != (8, 8, 8):
        raise TiffError(f"{label}: BitsPerSample {tags.get(258)}")
    if 339 in tags and tags[339][2] != (1, 1, 1):
        raise TiffError(f"{label}: SampleFormat {tags[339][2]} is not unsigned")
    offs = list(tags.get(273, (0, 0, ()))[2])  # type: ignore[arg-type]
    cnts = list(tags.get(279, (0, 0, ()))[2])  # type: ignore[arg-type]
    if len(offs) != TIFF_ROWS or len(cnts) != TIFF_ROWS:
        raise TiffError(f"{label}: {len(offs)} strip offsets / {len(cnts)} counts, expected {TIFF_ROWS}")
    if any(c != ROW_BYTES for c in cnts):
        raise TiffError(f"{label}: a strip byte count differs from {ROW_BYTES}")
    if any(o + ROW_BYTES > len(buf) for o in offs):
        raise TiffError(f"{label}: a strip runs beyond the file end")
    if FEI_TAG not in tags or tags[FEI_TAG][0] != 2:
        raise TiffError(f"{label}: FEI INI tag {FEI_TAG} missing")
    ini = parse_ini(tags[FEI_TAG][2])  # type: ignore[arg-type]
    for key, val in INI_REQUIRED.items():
        if ini.get(key) != val:
            raise TiffError(f"{label}: INI [{key[0]}] {key[1]}={ini.get(key)!r}, expected {val!r}")
    if TIFF_ROWS - IMG_ROWS != DATABAR_ROWS:
        raise TiffError("databar arithmetic")
    return offs, ini


def frame_info(ini: dict[tuple[str, str], str]) -> dict:
    """Per-frame acquisition parameters recorded in the index (not emitted as data)."""
    def f(sec: str, key: str) -> float:
        return float(ini[(sec, key)])
    return {
        "pixel_width_m": f("Scan", "PixelWidth"),
        "pixel_height_m": f("Scan", "PixelHeight"),
        "horizontal_field_width_m": f("EBeam", "HFW"),
        "dwell_time_s": f("Scan", "Dwelltime"),
        "etd_contrast": f("ETD", "Contrast"),
        "etd_brightness": f("ETD", "Brightness"),
        "spot": f("Beam", "Spot"),
        "working_distance_m": f("Stage", "WorkingDistance"),
        "scan_rotation_rad": f("Beam", "ScanRotation"),
        "acquired": f"{ini.get(('User', 'Date'))} {ini.get(('User', 'Time'))}",
    }


def stats(sample: bytes) -> dict:
    hist = [0] * 256
    for v, c in _counts(sample).items():
        hist[v] = c
    n = len(sample)
    distinct = sum(1 for c in hist if c)
    mean = sum(i * c for i, c in enumerate(hist)) / n
    return {"min": min(i for i, c in enumerate(hist) if c),
            "max": max(i for i, c in enumerate(hist) if c),
            "distinct_values": distinct,
            "mean": round(mean, 4),
            "modal_fraction": round(max(hist) / n, 6),
            "zero_fraction": round(hist[0] / n, 6),
            "saturated_fraction": round(hist[255] / n, 6)}


def _counts(b: bytes) -> dict[int, int]:
    return {v: b.count(bytes([v])) for v in set(b)}


def constant_row_count(sample: bytes) -> int:
    n = 0
    for r in range(IMG_ROWS):
        row = sample[r * WIDTH:(r + 1) * WIDTH]
        if row.count(row[:1]) == WIDTH:
            n += 1
    return n


# Degenerate-content policy (identical in build and verify).
MIN_DISTINCT = 32
MAX_MODAL_FRACTION = 0.5
MAX_CONSTANT_ROWS = 16        # xT green outline overlay makes ~3 rows read 0 in R
MIN_GREY_FRACTION = 0.95      # R==G==B pixel fraction; coloured overlays are rare


def check_policy(st: dict, grey_fraction: float, const_rows: int, label: str) -> None:
    if st["min"] == st["max"]:
        raise SystemExit(f"FATAL: {label}: constant frame")
    if st["distinct_values"] < MIN_DISTINCT:
        raise SystemExit(f"FATAL: {label}: only {st['distinct_values']} distinct values")
    if st["modal_fraction"] > MAX_MODAL_FRACTION:
        raise SystemExit(f"FATAL: {label}: modal value covers {st['modal_fraction']} of pixels")
    if const_rows > MAX_CONSTANT_ROWS:
        raise SystemExit(f"FATAL: {label}: {const_rows} constant rows")
    if grey_fraction < MIN_GREY_FRACTION:
        raise SystemExit(f"FATAL: {label}: R==G==B on only {grey_fraction:.4f} of image pixels")
