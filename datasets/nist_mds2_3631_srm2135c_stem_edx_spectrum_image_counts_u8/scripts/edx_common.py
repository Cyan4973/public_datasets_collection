#!/usr/bin/env python3
"""Shared constants and per-cube decode/checks for
nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8.

Selection: the upstream zip holds 37 spectrum images EDX_SI_<k>.hdf5 for
k = 0, 5, ..., 180, where k is the tilt index and the specimen tilt is
k - 90 degrees (member EDX_SI_0 carries the EDAX source name '-90Tilt.spd').
The recipe keeps every fourth one, k = 0, 20, ..., 180 (tilts -90, -70, ...,
+90 deg, 10 cubes), because one cube is 82,944,000 bytes as uint8 and the
primary output is capped at 1 GB (12 cubes would be 995 MB).
"""
from __future__ import annotations

import hashlib
import re

import edx_h5

DATASET_ID = "nist_mds2_3631_srm2135c_stem_edx_spectrum_image_counts_u8"
SERIES_ID = "edx_counts_u8"
H5_PATH = "Experiments/EDS Spectrum Image/data"
SHAPE = (162, 128, 4000)
CHUNK = (11, 11, 4000)
VALUES = SHAPE[0] * SHAPE[1] * SHAPE[2]
ZIP_NAME = "NIST_SRM_2135c_EDX_Tomography.zip"
ZIP_SIZE = 133237554
ZIP_SHA256 = "cb82fdd62c52b40065d1709e0218b0b8720b2a6899fba017068b336b1709b9f9"
ALL_TILT_INDICES = list(range(0, 181, 5))  # 37 members upstream
SELECTED_TILT_INDICES = list(range(0, 181, 20))  # 10 members kept
CHANNEL_EV = 10.0
# Characteristic X-ray line windows (channel = energy / 10 eV) used as a
# semantic check that the last axis is the energy axis of an EDX spectrum of
# the Ni/Cr multilayer: Cr K-alpha 5.415 keV, Ni K-alpha 7.478 keV.
CR_KA = (530, 553)
NI_KA = (738, 758)
MIN_LINE_FRACTION = 0.01
MAX_ZERO_FRACTION = 0.995
MIN_DISTINCT = 20


class CubeError(ValueError):
    pass


def member_name(k: int) -> str:
    return f"EDX_SI_{k}.hdf5"


def tilt_deg(k: int) -> int:
    return k - 90


def sample_name(k: int) -> str:
    t = tilt_deg(k)
    sign = "m" if t < 0 else "p"
    return f"EDX_SI_{k:03d}_tilt_{sign}{abs(t):02d}deg.u8"


# Upstream naming is '<t>Tilt.spd' for every tilt except +10 deg, whose source
# file is named 'Tilt10.spd' (probed 2026-12-20 on all 10 selected members).
TILT_RE = re.compile(rb"(?<![0-9A-Za-z+\-])(?:(-?[0-9]{1,3})Tilt|Tilt(-?[0-9]{1,3}))\.spd")


def check_tilt_label(buf: bytes, k: int) -> str:
    """The EDAX source file name stored in the HyperSpy metadata must name the tilt."""
    hits = {(int(m.group(1) or m.group(2)), m.group(0).decode()) for m in TILT_RE.finditer(buf)}
    found = {t for t, _ in hits}
    if found != {tilt_deg(k)}:
        raise CubeError(f"{member_name(k)}: source-name tilt labels {sorted(found)} != [{tilt_deg(k)}]")
    return sorted(lab for _, lab in hits)[0]


def histogram(u8: bytes) -> list[int]:
    top = max(u8)
    hist = [u8.count(v) for v in range(top + 1)]
    if sum(hist) != len(u8):
        raise CubeError("histogram does not cover every value")
    return hist


def line_fractions(u8: bytes) -> tuple[float, float, int]:
    """Fraction of all counts falling in the Cr K-alpha and Ni K-alpha windows."""
    c = SHAPE[2]
    spec = [sum(u8[ch::c]) for ch in range(c)]
    total = sum(spec)
    cr = sum(spec[CR_KA[0]:CR_KA[1]]) / total
    ni = sum(spec[NI_KA[0]:NI_KA[1]]) / total
    return cr, ni, total


def stats(u8: bytes) -> dict:
    hist = histogram(u8)
    total = sum(v * n for v, n in enumerate(hist))
    distinct = sum(1 for n in hist if n)
    zero_frac = hist[0] / len(u8)
    cr, ni, total2 = line_fractions(u8)
    if total2 != total:
        raise CubeError("spectrum sum disagrees with histogram sum")
    return {
        "min": min(v for v, n in enumerate(hist) if n),
        "max": len(hist) - 1,
        "count_sum": total,
        "distinct_values": distinct,
        "zero_fraction": round(zero_frac, 6),
        "mode_value": max(range(len(hist)), key=lambda v: hist[v]),
        "cr_ka_count_fraction": round(cr, 6),
        "ni_ka_count_fraction": round(ni, 6),
        "histogram_head": hist[:16],
    }


def check_stats(st: dict, label: str) -> None:
    if st["max"] > 255:
        raise CubeError(f"{label}: max {st['max']} > 255")
    if st["distinct_values"] < MIN_DISTINCT:
        raise CubeError(f"{label}: only {st['distinct_values']} distinct values (degenerate)")
    if st["zero_fraction"] > MAX_ZERO_FRACTION:
        raise CubeError(f"{label}: zero fraction {st['zero_fraction']} > {MAX_ZERO_FRACTION} (degenerate)")
    if st["cr_ka_count_fraction"] < MIN_LINE_FRACTION or st["ni_ka_count_fraction"] < MIN_LINE_FRACTION:
        raise CubeError(f"{label}: Cr/Ni K-alpha count fractions {st['cr_ka_count_fraction']}/"
                        f"{st['ni_ka_count_fraction']} below {MIN_LINE_FRACTION}: not the expected EDX energy axis")


def narrow_u16_le(raw: bytes, label: str) -> bytes:
    """Lossless uint16 -> uint8 narrowing; fails loudly on any count > 255."""
    hi = raw[1::2]
    nz = len(hi) - hi.count(0)
    if nz:
        raise CubeError(f"{label}: {nz} counts exceed 255 (high byte non-zero); uint8 narrowing would be lossy")
    return raw[0::2]


def decode_cube(buf: bytes, k: int) -> tuple[bytes, dict]:
    label = member_name(k)
    if buf[:8] != edx_h5.SIGNATURE:
        raise CubeError(f"{label}: not an HDF5 file")
    tilt_label = check_tilt_label(buf, k)
    dec = edx_h5.decode_path(buf, H5_PATH)
    ds = dec.dataset
    if ds.shape != SHAPE:
        raise CubeError(f"{label}: shape {ds.shape} != {SHAPE}")
    if ds.element_size != 2 or ds.signed:
        raise CubeError(f"{label}: datatype size={ds.element_size} signed={ds.signed}, expected uint16")
    if ds.layout_class != 2 or ds.chunk_shape is None or tuple(ds.chunk_shape[:3]) != CHUNK:
        raise CubeError(f"{label}: layout class {ds.layout_class} chunk {ds.chunk_shape}, expected chunked {CHUNK}")
    if [f[0] for f in ds.filters] != [edx_h5.FILTER_SHUFFLE, edx_h5.FILTER_DEFLATE]:
        raise CubeError(f"{label}: filter pipeline {ds.filters} != shuffle+deflate")
    u8 = narrow_u16_le(dec.raw, label)
    st = stats(u8)
    if st["count_sum"] != dec.kept_sum:
        raise CubeError(f"{label}: assembled sum {st['count_sum']} != per-chunk cropped sum {dec.kept_sum}")
    check_stats(st, label)
    st.update({
        "tilt_index": k,
        "tilt_deg": tilt_deg(k),
        "source_member": label,
        "source_tilt_label": tilt_label,
        "h5_path": H5_PATH,
        "shape": list(SHAPE),
        "chunk_shape": list(CHUNK),
        "chunk_count": dec.chunk_count,
        "edge_padding_elements": dec.pad_elements,
        "edge_padding_sum": dec.pad_sum,
        "sha256": hashlib.sha256(u8).hexdigest(),
    })
    return u8, st
