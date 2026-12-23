#!/usr/bin/env python3
"""Extract the VRADDH (dealiased radial velocity) moment of every sweep of one
AURA AU63 Darwin-Berrimah ODIM_H5 PVOL file as raw little-endian uint16
codes: sweeps concatenated in dataset1..13 order (32.0 deg first, 0.5 deg
last), each sweep nrays x nbins row-major exactly as stored (native ray order,
row 0 = first stored ray).

Errors are split in two classes:
- H5Error / ValueError: the file is structurally invalid or not a VRADDH
  AU63 volume (fatal in download, build and verify);
- RegimeMismatch: a valid AU63 VRADDH volume, but with a sweep signature, a
  VRADDH coding or an ODIM writer variant other than the pinned regime (build
  drops and logs it).

Writer variant: in Dec 2023 the archive's ODIM writer changed while
sw_version (20.31) and all coding attributes stayed the same. From
63_20231213_063000 the root how group carries monitoring_az_error /
monitoring_calibration / monitoring_el_error, and VRADDH re-encodes the
160-level rapic velocity (VRADH code c -> 0.334306*c - 26.744502 m/s in the
NI 26.6 m/s sweeps) on the 0.1 m/s grid with round() instead of floor(). The
pinned variant is the round era: root how/monitoring_calibration must exist and
every VRADDH code of dataset1..9 within 2734..3266 (the un-unfolded interval)
must lie in ROUND_LATTICE.
"""
from __future__ import annotations

import array
import collections
import sys

from odim_h5 import BytesSource, H5Error, H5File

# (elangle deg rounded to 0.01, nrays, nbins, rscale m) of dataset1..dataset13
# of the AU63 13-tilt task as archived Dec 2022 - Mar 2024 (rapic sw 20.31).
EXPECTED_SIG = (
    (32.0, 360, 596, 250.0), (23.0, 360, 596, 250.0), (17.0, 360, 596, 250.0),
    (13.0, 360, 596, 250.0), (10.0, 360, 596, 250.0), (7.8, 360, 596, 250.0),
    (6.0, 360, 596, 250.0), (4.7, 360, 596, 250.0), (3.5, 360, 596, 250.0),
    (2.4, 360, 796, 250.0), (1.4, 360, 996, 250.0), (0.8, 360, 1284, 250.0),
    (0.5, 360, 1284, 250.0),
)
VALUES_PER_VOLUME = sum(n * b for _e, n, b, _r in EXPECTED_SIG)
QUANTITY = "VRADDH"
GAIN = 0.1          # stored as float32 0.1 widened to double (0.10000000149011612)
GAIN_TOL = 1e-6
OFFSET = -300.0
NODATA = 0.0
UNDETECT = 1.0
SOURCE_TOKEN = "RAD:AU63"
UNDETECT_CODE = 1
NODATA_CODE = 0
# Writer-variant pin (round era, see module docstring).
REQUIRED_ROOT_HOW = "monitoring_calibration"
VRADH_GAIN = 0.334306
VRADH_OFFSET = -26.744502
LATTICE_SWEEPS = 9                # dataset1..9 (NI 26.6 m/s, 596 gates)
LATTICE_LO, LATTICE_HI = 2734, 3266
ROUND_LATTICE = frozenset(round(10 * (VRADH_GAIN * c + VRADH_OFFSET)) + 3000 for c in range(1, 256))


class RegimeMismatch(Exception):
    pass


def _sweep_moments(f: H5File, ds: dict) -> list[tuple[str, dict]]:
    out = []
    for k in ds:
        if k.startswith("data") and k[4:].isdigit():
            mw = f.attrs(f.group_links(ds[k])["what"])
            if mw.get("quantity") == QUANTITY:
                out.append((k, mw))
    return out


def extract_volume(raw, expected_sig=EXPECTED_SIG, source_token=SOURCE_TOKEN, check_regime=True):
    """Return (payload bytes, meta dict). With check_regime=False only the
    structure (AU63 PVOL, one uint16 VRADDH per sweep) is enforced."""
    f = H5File(BytesSource(raw))
    root = f.group_links(f.root_header)
    what = f.attrs(root["what"])
    if what.get("object") != "PVOL":
        raise H5Error(f"root what/object {what.get('object')!r} is not PVOL")
    if source_token not in str(what.get("source", "")).split(","):
        raise H5Error(f"root what/source {what.get('source')!r} lacks {source_token}")
    if not str(what.get("version", "")).startswith("H5rad 2."):
        raise H5Error(f"unexpected ODIM version {what.get('version')!r}")
    how = f.attrs(root["how"]) if "how" in root else {}
    names = sorted((k for k in root if k.startswith("dataset")), key=lambda k: int(k[7:]))
    if names != [f"dataset{i}" for i in range(1, len(names) + 1)] or not names:
        raise H5Error(f"dataset groups {names} are not dataset1..N")
    sig = []
    coding = []
    payload = bytearray()
    moments = []
    for name in names:
        ds = f.group_links(root[name])
        w = f.attrs(ds["where"])
        sig.append((round(float(w["elangle"]), 2), int(w["nrays"]), int(w["nbins"]), float(w["rscale"])))
        hits = _sweep_moments(f, ds)
        if len(hits) != 1:
            raise H5Error(f"{name}: {len(hits)} {QUANTITY} moments")
        k, mw = hits[0]
        coding.append((mw.get("gain"), mw.get("offset"), mw.get("nodata"), mw.get("undetect")))
        moments.append(k)
    meta = {"date": what.get("date"), "time": what.get("time"), "source": what.get("source"),
            "sw_version": how.get("sw_version"), "system": how.get("system"),
            "signature": sig, "moments": moments, "coding": coding[0]}
    if check_regime:
        if tuple(sig) != tuple(expected_sig):
            raise RegimeMismatch(f"sweep signature {sig} != pinned")
        for i, (g, o, nd, ud) in enumerate(coding, start=1):
            if g is None or abs(g - GAIN) > GAIN_TOL or (o, nd, ud) != (OFFSET, NODATA, UNDETECT):
                raise RegimeMismatch(f"dataset{i}: VRADDH coding {(g, o, nd, ud)} != pinned "
                                     f"{(GAIN, OFFSET, NODATA, UNDETECT)}")
        if REQUIRED_ROOT_HOW not in how:
            raise RegimeMismatch(f"root how lacks {REQUIRED_ROOT_HOW} (pre-2023-12 writer variant)")
    for i, name in enumerate(names):
        nrays, nbins = sig[i][1], sig[i][2]
        shape, data = f.read_u16_2d(f"{name}/{moments[i]}/data")
        if shape != (nrays, nbins):
            raise H5Error(f"{name}/{moments[i]}: shape {shape} != where {(nrays, nbins)}")
        if check_regime and i < LATTICE_SWEEPS:
            off = off_lattice(data)
            if off:
                raise RegimeMismatch(f"{name}: {off} VRADDH codes in {LATTICE_LO}..{LATTICE_HI} "
                                     f"outside the round-era lattice (floor-era writer variant)")
        payload += data
    return bytes(payload), meta


def off_lattice(data: bytes) -> int:
    vals = array.array("H")
    vals.frombytes(data)
    if sys.byteorder != "little":
        vals.byteswap()
    c = collections.Counter(vals)
    return sum(n for v, n in c.items() if LATTICE_LO <= v <= LATTICE_HI and v not in ROUND_LATTICE)


def code_stats(payload: bytes) -> dict:
    vals = array.array("H")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        vals.byteswap()
    n = len(vals)
    c = collections.Counter(vals)
    return {
        "value_count": n,
        "undetect_count": c.get(UNDETECT_CODE, 0),
        "nodata_count": c.get(NODATA_CODE, 0),
        "undetect_share": c.get(UNDETECT_CODE, 0) / n,
        "mode_share": c.most_common(1)[0][1] / n,
        "distinct_codes": len(c),
        "min": min(vals),
        "max": max(vals),
        "min_valid": min((v for v in c if v > 1), default=None),
    }
