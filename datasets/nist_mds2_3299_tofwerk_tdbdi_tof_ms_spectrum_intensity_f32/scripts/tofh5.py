#!/usr/bin/env python3
"""Shared helpers for the NIST mds2-3299 TOFWERK TofDaq HDF5 recipe.

Pure standard library. The HDF5 walking itself is delegated to the repository
reader datasets/isis_sans2d_neutron_event_pixel_id_u32/scripts/isis_h5.py
(superblock v0, v1 object headers, symbol-table groups, chunked v1 B-tree,
deflate), imported in place rather than copied. This module only adds what a
TofDaq file needs on top of it:

  * the 512-byte Tofwerk userblock: TofDaq writes HDF5 with base address 512
    (all object addresses are relative to it) and an end-of-file address equal
    to the absolute file length. ``TofH5`` slices the userblock off and
    rewrites the two superblock fields (base 0, eof relative) in its private
    copy so the unmodified reader can walk the file.
  * version-1 attribute messages (scalar fixed-point, float and string), used
    to read the acquisition settings (ADC full scale, preamp gain, threshold,
    NbrWrites, ...).
  * zip-member inflation with CRC-32 / size checks, chunk enumeration that
    tolerates missing trailing chunks, the deterministic spectrum selection
    rule, and per-spectrum statistics (zero count, LSB lattice).
"""
from __future__ import annotations

import math
import struct
import sys
import zlib
from array import array
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
_ISIS = REPO_ROOT / "datasets" / "isis_sans2d_neutron_event_pixel_id_u32" / "scripts"
sys.path.insert(0, str(_ISIS))
from isis_h5 import H5Error, H5File, SIG, _dataspace  # noqa: E402

USERBLOCK = 512
NBINS = 181440
NBUFS = 10
SPECTRUM_BYTES = NBINS * 4
ADC_CODES = 16384  # SP Devices ADQ14: 14-bit ADC
SPECTRA_PER_RUN = 40
MIN_NONZERO = 50
MIN_DISTINCT = 20
MIN_ZERO_FRACTION = 0.50  # a non-thresholded (dense baseline) spectrum has ~0 exact zeros
EXPECTED_THRESHOLD = -99
MAX_LATTICE_ULP = 1


class TofH5(H5File):
    """H5File over an inflated TofDaq file that still carries its userblock."""

    def __init__(self, buf: bytes):
        if b"Tofwerk AG" not in buf[:USERBLOCK]:
            raise H5Error("Tofwerk userblock signature missing")
        if buf[USERBLOCK:USERBLOCK + 8] != SIG:
            raise H5Error("HDF5 superblock not found at offset 512")
        if buf[USERBLOCK + 8] != 0:
            raise H5Error(f"unexpected superblock version {buf[USERBLOCK + 8]}")
        base, _fs, eof, _drv = struct.unpack_from("<4Q", buf, USERBLOCK + 24)
        if base != USERBLOCK:
            raise H5Error(f"base address {base} != {USERBLOCK}")
        if eof != len(buf):
            raise H5Error(f"end-of-file address {eof} != file length {len(buf)}")
        body = bytearray(buf[USERBLOCK:])
        struct.pack_into("<Q", body, 24, 0)
        struct.pack_into("<Q", body, 40, len(body))
        super().__init__(bytes(body))


def attrs(h5: H5File, addr: int) -> dict:
    """Scalar version-1 attributes of the object at addr (other kinds raise)."""
    out: dict = {}
    for mtype, b in h5.messages(addr):
        if mtype != 0x0C:
            continue
        if b[0] != 1:
            raise H5Error(f"attribute message version {b[0]} at {addr} is out of scope")
        nlen, dlen, slen = struct.unpack_from("<HHH", b, 2)
        p = 8
        name = bytes(b[p:p + nlen]).split(b"\0", 1)[0].decode("latin-1")
        p += (nlen + 7) & ~7
        dt = b[p:p + dlen]
        p += (dlen + 7) & ~7
        dims = _dataspace(bytes(b[p:p + slen]))
        p += (slen + 7) & ~7
        count = 1
        for d in dims:
            count *= d
        cls = dt[0] & 0x0F
        size = struct.unpack_from("<I", dt, 4)[0]
        val = bytes(b[p:p + size * max(count, 1)])
        if cls == 3:
            out[name] = val.split(b"\0", 1)[0].decode("latin-1")
            continue
        if count != 1:
            out[name] = ("non-scalar", cls, dims)
            continue
        if dt[1] & 1:
            raise H5Error(f"attribute {name}: big-endian numeric attribute out of scope")
        if cls == 1 and size in (4, 8):
            out[name] = struct.unpack("<f" if size == 4 else "<d", val[:size])[0]
        elif cls == 0:
            out[name] = int.from_bytes(val[:size], "little", signed=bool(dt[1] & 8))
        else:
            out[name] = ("unsupported", cls, size)
    return out


def inflate_member(path: Path, uncomp_size: int, crc32: int) -> bytes:
    """Inflate one raw-deflate zip member payload and check size and CRC-32."""
    d = zlib.decompressobj(-15)
    out = bytearray()
    crc = 0
    with open(path, "rb") as fh:
        while True:
            block = fh.read(1 << 24)
            if not block:
                break
            part = d.decompress(block)
            crc = zlib.crc32(part, crc)
            out += part
            if len(out) > uncomp_size:
                raise ValueError(f"{path.name}: inflates past {uncomp_size} bytes")
    tail = d.flush()
    crc = zlib.crc32(tail, crc)
    out += tail
    if not d.eof or d.unused_data:
        raise ValueError(f"{path.name}: deflate stream not cleanly terminated")
    if len(out) != uncomp_size:
        raise ValueError(f"{path.name}: inflated {len(out)} bytes, expected {uncomp_size}")
    if crc != crc32:
        raise ValueError(f"{path.name}: CRC-32 {crc:08x} != {crc32:08x}")
    return bytes(out)


def read_pins(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if not line.strip():
                continue
            row = dict(zip(header, line.rstrip("\n").split("\t")))
            for k in ("local_header_offset", "data_offset", "compressed_size", "uncompressed_size"):
                row[k] = int(row[k])
            row["crc32"] = int(row["crc32"], 16)
            rows.append(row)
    return rows


def lsb_mv(fullscale_v: float, preamp_gain: float) -> float:
    """Input-referred ADC step in mV: FullScale[V] * 1000 / 2^14 / PreampGain."""
    return fullscale_v * 1000.0 / ADC_CODES / preamp_gain


def open_run(buf: bytes) -> dict:
    """Validate one TofDaq run and return its layout; raises on any deviation."""
    h5 = TofH5(buf)
    root = attrs(h5, h5.root)
    for key, want in (("NbrSamples", NBINS), ("NbrBufs", NBUFS), ("NbrSegments", 1)):
        if root.get(key) != want:
            raise H5Error(f"root attribute {key}={root.get(key)!r}, expected {want}")
    n_writes = root.get("NbrWrites")
    if not isinstance(n_writes, int) or n_writes < 1:
        raise H5Error(f"root attribute NbrWrites={n_writes!r}")
    ch = []
    for name in ("Ch1", "Ch2"):
        a = attrs(h5, h5.resolve(f"/RawData/Tuatara/{name}"))
        if a.get("ThresholdingEnabled") != 1:
            raise H5Error(f"{name}: ThresholdingEnabled={a.get('ThresholdingEnabled')!r}; run is not zero-suppressed")
        if a.get("Threshold") != EXPECTED_THRESHOLD:
            raise H5Error(f"{name}: Threshold={a.get('Threshold')!r}, expected {EXPECTED_THRESHOLD}")
        ch.append((a["FullScale"], a["PreampGain"]))
    if ch[0] != ch[1]:
        raise H5Error(f"Ch1/Ch2 full scale or gain differ: {ch}")
    lsb = lsb_mv(*ch[0])

    info = h5.info("/FullSpectra/TofData")
    dims = info["dims"]
    dt = info["dtype"]
    if len(dims) != 4 or dims[1] != NBUFS or dims[2] != 1 or dims[3] != NBINS:
        raise H5Error(f"TofData dims {dims}")
    if dims[0] < n_writes:
        raise H5Error(f"TofData has {dims[0]} writes < NbrWrites {n_writes}")
    if dt["class"] != 1 or dt["size"] != 4 or dt["big_endian"]:
        raise H5Error(f"TofData dtype {dt} is not little-endian float32")
    lay = info["layout"]
    if lay["class"] != 2 or lay["chunk"] != [1, 1, 1, NBINS, 4]:
        raise H5Error(f"TofData layout {lay}")
    if [f[0] for f in info["filters"]] != [1]:
        raise H5Error(f"TofData filters {info['filters']}")
    ma_info, ma_raw = h5.read_raw("/FullSpectra/MassAxis")
    if ma_info["dims"] != [NBINS] or ma_info["dtype"]["class"] != 1 or ma_info["dtype"]["size"] != 4 \
            or ma_info["dtype"]["big_endian"]:
        raise H5Error(f"MassAxis {ma_info['dims']} {ma_info['dtype']}")
    mass = array("f", ma_raw)

    chunks: dict[tuple[int, int], tuple[int, bytes]] = {}
    for offs, mask, raw in h5._chunks(lay["address"], 4, 0):
        if offs[2] != 0 or offs[3] != 0 or offs[0] >= dims[0] or offs[1] >= NBUFS:
            raise H5Error(f"TofData chunk offset {offs}")
        key = (offs[0], offs[1])
        if key in chunks:
            raise H5Error(f"duplicate TofData chunk {key}")
        if mask & ~1:
            raise H5Error(f"TofData chunk {key} filter mask {mask}")
        chunks[key] = (mask, raw)
    complete = [(w, b) for w in range(n_writes) for b in range(NBUFS)]
    missing = [k for k in complete if k not in chunks]
    if missing:
        raise H5Error(f"{len(missing)} chunks missing inside the first NbrWrites={n_writes} writes, e.g. {missing[:3]}")
    return {
        "h5": h5,
        "root": root,
        "n_writes": n_writes,
        "dims": dims,
        "lsb_mv": lsb,
        "fullscale_v": ch[0][0],
        "preamp_gain": ch[0][1],
        "ion_mode": root.get("IonMode"),
        "nbr_waveforms": root.get("NbrWaveforms"),
        "mass_first": float(mass[0]),
        "mass_last": float(mass[-1]),
        "chunks": chunks,
        "complete_keys": complete,
        "chunks_present": len(chunks),
        "chunks_allocatable": dims[0] * NBUFS,
    }


def chunk_bytes(run: dict, key: tuple[int, int]) -> bytes:
    mask, raw = run["chunks"][key]
    data = raw if mask & 1 else zlib.decompress(raw)
    if len(data) != SPECTRUM_BYTES:
        raise H5Error(f"TofData chunk {key} holds {len(data)} bytes")
    return data


def spectrum_stats(data: bytes, lsb: float) -> dict:
    """Zero count, distinct non-zeros, lattice multipliers and stored-f32 min/max."""
    if len(data) != SPECTRUM_BYTES:
        raise ValueError(f"spectrum has {len(data)} bytes")
    vals = array("f", data)
    if sys.byteorder != "little":
        vals.byteswap()
    nz = [x for x in vals if x != 0.0]
    for x in nz:
        if not math.isfinite(x):
            raise ValueError("non-finite value in spectrum")
    distinct = set(nz)
    worst_ulp = 0
    kmin = kmax = 0
    neg = 0
    for x in distinct:
        if x < 0:
            neg += 1
        k = round(x / lsb)
        if k == 0:
            worst_ulp = max(worst_ulp, 1 << 30)
            continue
        ref = struct.unpack("<f", struct.pack("<f", k * lsb))[0]
        ux = struct.unpack("<i", struct.pack("<f", x))[0]
        ur = struct.unpack("<i", struct.pack("<f", ref))[0]
        worst_ulp = max(worst_ulp, abs(ux - ur))
        ak = abs(k)
        kmin = ak if kmin == 0 else min(kmin, ak)
        kmax = max(kmax, ak)
    return {
        "nonzero_count": len(nz),
        "zero_fraction": 1.0 - len(nz) / NBINS,
        "distinct_nonzero": len(distinct),
        "negative_distinct": neg,
        "lattice_worst_ulp": worst_ulp,
        "k_min": kmin,
        "k_max": kmax,
        "min": float(min(vals)),
        "max": float(max(vals)),
    }


def eligible(st: dict) -> bool:
    return st["nonzero_count"] >= MIN_NONZERO and st["distinct_nonzero"] >= MIN_DISTINCT


def lattice_ok(st: dict) -> bool:
    return st["lattice_worst_ulp"] <= MAX_LATTICE_ULP and st["negative_distinct"] == 0 \
        and st["zero_fraction"] >= MIN_ZERO_FRACTION


def select(run: dict, n: int = SPECTRA_PER_RUN):
    """Deterministic selection over the complete writes (write < NbrWrites).

    Every complete spectrum is first scanned for its non-zero bin count
    (scan_run); spectra below MIN_NONZERO (blank buffers between desorption
    events) are dropped. Target positions are floor(i * (N - 1) / (n - 1)),
    i = 0..n-1, over the (write, buf)-sorted list of the N remaining
    spectra, so a long blank stretch does not pile picks up behind it. From
    each target the
    first not-yet-taken spectrum with >= MIN_NONZERO non-zero bins and
    >= MIN_DISTINCT distinct non-zero values is taken. Yields
    (key, data, stats, skipped_before). A spectrum off the run's LSB lattice,
    with negative values or with a dense baseline fails the whole run.
    """
    scan = scan_run(run)
    keys = scan["signal_keys"]
    total = len(keys)
    if total < n:
        raise H5Error(f"only {total} complete spectra with >= {MIN_NONZERO} non-zero bins, need {n}")
    taken: set[int] = set()
    for i in range(n):
        j = i * (total - 1) // (n - 1)
        skipped = 0
        while True:
            while j < total and j in taken:
                j += 1
            if j >= total:
                raise H5Error(f"selection ran past the last spectrum for target {i}")
            data = chunk_bytes(run, keys[j])
            st = spectrum_stats(data, run["lsb_mv"])
            if not lattice_ok(st):
                raise H5Error(f"spectrum {keys[j]} breaks the zero-suppressed lattice regime: {st}")
            if eligible(st):
                taken.add(j)
                yield keys[j], data, st, skipped
                break
            skipped += 1
            j += 1


def scan_run(run: dict) -> dict:
    """Count non-zero bins of every complete spectrum (cached on the run).

    The count is taken on the raw 32-bit words (array('I').count(0)), so any
    non +0.0 word counts as non-zero; the full value checks run on selected
    spectra. Returns the (write, buf) keys with >= MIN_NONZERO non-zero
    bins in order, plus counts of below-floor and all-zero spectra.
    """
    if "scan" in run:
        return run["scan"]
    signal = []
    below = 0
    empty = 0
    for key in run["complete_keys"]:
        nz = NBINS - array("I", chunk_bytes(run, key)).count(0)
        if nz >= MIN_NONZERO:
            signal.append(key)
        else:
            below += 1
            if nz == 0:
                empty += 1
    run["scan"] = {"signal_keys": signal, "below_floor": below, "all_zero": empty}
    return run["scan"]
