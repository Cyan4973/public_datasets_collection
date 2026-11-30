#!/usr/bin/env python3
"""Decode one EOT20 ocean-tide constituent NetCDF4 file (pure standard library).

The EOT20 files (netcdf 4.7.4 / hdf5 1.10.6) use an HDF5 superblock v0, a
version-2 root object header with compact links to ``lat``, ``lon``,
``amplitude``, ``phase``, ``imag`` and ``real``, and dense global attributes.
Every 2-D variable is ``float64`` little-endian with dimensions
``(lat=1441, lon=2881)``; in the probed file the layout is contiguous and
unfiltered.  Chunked layouts with a deflate (+ optional shuffle) pipeline are
also handled so that a re-packed upstream file decodes the same way.

``h5lite.py`` (shared with the NOAA sea-ice CDR recipe) walks the HDF5
metadata and verifies every checksummed block; this module adds the
EOT20-specific schema checks and raw-data assembly.
"""
from __future__ import annotations

import math
import struct
import zlib

import h5lite
from h5lite import H5Error

NLAT = 1441
NLON = 2881
LAT0 = -90.0
LON0 = 0.0
STEP = 0.125
VARIABLES = ("lat", "lon", "amplitude", "phase", "imag", "real")
F64_LE_CLASS = 1


def _check_f64_le(datatype: bytes, what: str) -> None:
    klass = datatype[0] & 0x0F
    bits0 = datatype[1]
    size = struct.unpack_from("<I", datatype, 4)[0]
    if klass != F64_LE_CLASS or size != 8:
        raise H5Error(f"{what}: datatype class {klass} size {size} is not float64")
    if bits0 & 0x01:
        raise H5Error(f"{what}: big-endian float is out of scope")
    # IEEE binary64 field layout: sign bit 63, exponent at 52 (11 bits), mantissa 52 bits, bias 1023.
    props = datatype[8:20]
    if len(props) < 12:
        raise H5Error(f"{what}: truncated float properties")
    bit_offset, precision, exp_loc, exp_size, man_loc, man_size, bias = struct.unpack("<HHBBBBI", props)
    if (bit_offset, precision, exp_loc, exp_size, man_loc, man_size, bias) != (0, 64, 52, 11, 0, 52, 1023):
        raise H5Error(f"{what}: float layout is not IEEE binary64")


def _read_variable(f: h5lite.H5File, addr: int, what: str) -> tuple[tuple[int, ...], bytes, dict]:
    info = f.dataset(addr)
    _check_f64_le(info["datatype"], what)
    shape = info["shape"]
    count = 1
    for dim in shape:
        count *= dim
    nbytes = count * 8
    layout = info["layout_raw"]
    if info["layout_class"] == 1:
        if info["filters"]:
            raise H5Error(f"{what}: contiguous layout with a filter pipeline")
        data_addr, size = struct.unpack_from("<QQ", layout, 2)
        if size != nbytes:
            raise H5Error(f"{what}: contiguous size {size} != {nbytes}")
        if data_addr == h5lite.UNDEF or data_addr + size > len(f.raw):
            raise H5Error(f"{what}: contiguous data outside the file")
        data = bytes(f.raw[data_addr:data_addr + size])
    elif info["layout_class"] == 2:
        data = _read_chunked(f, info, shape, what)
    else:
        raise H5Error(f"{what}: layout class {info['layout_class']} is out of scope")
    attrs = f.attributes(addr)
    return shape, data, attrs


def _read_chunked(f: h5lite.H5File, info: dict, shape: tuple[int, ...], what: str) -> bytes:
    rank = len(shape)
    chunk_dims = tuple(info["chunk_dims"])
    if len(chunk_dims) != rank + 1 or chunk_dims[-1] != 8:
        raise H5Error(f"{what}: unexpected chunk dimensions {chunk_dims}")
    chunk_dims = chunk_dims[:rank]
    pipeline = info["filters"]
    shuffle = False
    for position, (filter_id, _flags, values) in enumerate(pipeline):
        if filter_id == 2 and position == 0 and values in ((), (8,)):
            shuffle = True
        elif filter_id == 1 and position == len(pipeline) - 1:
            pass
        else:
            raise H5Error(f"{what}: filter {filter_id} at {position} is out of scope")
    if pipeline and pipeline[-1][0] != 1:
        raise H5Error(f"{what}: pipeline does not end with deflate")
    entries, _final = f.chunk_index(info["chunk_btree"], rank + 1)
    out = bytearray(8 * math.prod(shape))
    chunk_elems = math.prod(chunk_dims)
    seen = set()
    for stored_size, mask, offsets, chunk_addr in entries:
        if mask:
            raise H5Error(f"{what}: chunk filter mask {mask} (skipped filters) is out of scope")
        if offsets[-1] != 0:
            raise H5Error(f"{what}: chunk offset in element dimension")
        origin = tuple(offsets[:rank])
        if origin in seen:
            raise H5Error(f"{what}: duplicate chunk {origin}")
        seen.add(origin)
        stored = bytes(f.raw[chunk_addr:chunk_addr + stored_size])
        raw = zlib.decompress(stored) if pipeline else stored
        if len(raw) != chunk_elems * 8:
            raise H5Error(f"{what}: chunk {origin} inflates to {len(raw)} bytes")
        if shuffle:
            raw = bytes(raw[lane * chunk_elems + i] for i in range(chunk_elems) for lane in range(8))
        if rank != 2:
            raise H5Error(f"{what}: chunked rank {rank} is out of scope")
        r0, c0 = origin
        rows = min(chunk_dims[0], shape[0] - r0)
        cols = min(chunk_dims[1], shape[1] - c0)
        if rows <= 0 or cols <= 0:
            raise H5Error(f"{what}: chunk {origin} outside the dataspace")
        for r in range(rows):
            src = r * chunk_dims[1] * 8
            dst = ((r0 + r) * shape[1] + c0) * 8
            out[dst:dst + cols * 8] = raw[src:src + cols * 8]
    expected = math.ceil(shape[0] / chunk_dims[0]) * math.ceil(shape[1] / chunk_dims[1])
    if len(seen) != expected:
        raise H5Error(f"{what}: {len(seen)} chunks present, {expected} expected")
    return bytes(out)


def _attr_scalar(attrs: dict, key: str, what: str) -> float:
    value = attrs.get(key)
    if not isinstance(value, list) or len(value) != 1:
        raise H5Error(f"{what}: attribute {key} missing or not scalar ({value!r})")
    return value[0]


def decode_file(raw: bytes, constituent: str, variables: tuple[str, ...] = ("amplitude",),
                nlat: int = NLAT, nlon: int = NLON) -> dict:
    """Return lat/lon axes and the requested 2-D float64 grids (raw LE bytes)."""
    f = h5lite.H5File(raw)
    links = f.links(f.root_addr)
    if set(links) != set(VARIABLES):
        raise H5Error(f"unexpected root variables {sorted(links)}")
    gattrs = f.attributes(f.root_addr)
    title = str(gattrs.get("title", ""))
    if "EOT20" not in title or "ocean tide component" not in title:
        raise H5Error(f"unexpected title {title!r}")
    out: dict = {"title": title, "product_version": gattrs.get("product_version")}
    for axis, n, start in (("lat", nlat, LAT0), ("lon", nlon, LON0)):
        shape, data, attrs = _read_variable(f, links[axis], axis)
        if shape != (n,):
            raise H5Error(f"{axis}: shape {shape} != ({n},)")
        values = struct.unpack(f"<{n}d", data)
        for i, v in enumerate(values):
            if v != start + STEP * i:
                raise H5Error(f"{axis}[{i}] = {v!r} is off the {STEP}-degree lattice")
        out[axis] = values
    for name in variables:
        shape, data, attrs = _read_variable(f, links[name], name)
        if shape != (nlat, nlon):
            raise H5Error(f"{name}: shape {shape} != ({nlat}, {nlon})")
        if attrs.get("units") != "cm":
            raise H5Error(f"{name}: units {attrs.get('units')!r} != 'cm'")
        if _attr_scalar(attrs, "_FillValue", name) != 0.0:
            raise H5Error(f"{name}: _FillValue is not 0.0")
        long_name = str(attrs.get("long_name", ""))
        if f"at {constituent.lower()} frequency" not in long_name.lower() or "ocean tide" not in long_name.lower():
            raise H5Error(f"{name}: long_name {long_name!r} does not name constituent {constituent}")
        if attrs.get("_Netcdf4Coordinates") not in ([0, 1], None):
            raise H5Error(f"{name}: unexpected dimension order {attrs.get('_Netcdf4Coordinates')!r}")
        out[name] = data
        out[name + "_long_name"] = long_name
    out["checked_metadata_blocks"] = f.checked_blocks
    return out


def lat_window_rows(lat: tuple[float, ...], limit: float) -> tuple[int, int]:
    """First and one-past-last row index with |lat| <= limit (rows must be contiguous)."""
    rows = [i for i, v in enumerate(lat) if abs(v) <= limit]
    if not rows or rows != list(range(rows[0], rows[-1] + 1)):
        raise H5Error("latitude window is empty or not contiguous")
    return rows[0], rows[-1] + 1
