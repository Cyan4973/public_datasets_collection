"""Minimal pure-stdlib reader for NumPy .npy files holding packed structured arrays.

Only what the Imspector MINFLUX exports need: npy format 1.0/2.0/3.0 headers,
C order, 1-D shape, and a (possibly nested) structured `descr` whose leaf types
are fixed-size scalars ('<f8', '<i4', '<u4', '<u8', '|b1', '|V<n>' padding...).
Field offsets are computed from the descr itself (NumPy packs list-form descrs
without alignment padding), never hard-coded, so the 2021 (718 B) and 2022
(830 B) Imspector schemas are handled by the same code.
"""
from __future__ import annotations

import ast
import re
import struct

MAGIC = b"\x93NUMPY"
_SCALAR = re.compile(r"^([<>|=])([a-zA-Z])(\d+)$")


def scalar_size(code: str) -> int:
    m = _SCALAR.match(code)
    if not m:
        raise ValueError(f"unsupported scalar dtype code {code!r}")
    order, kind, size = m.group(1), m.group(2), int(m.group(3))
    if kind not in "fiubV":
        raise ValueError(f"unsupported dtype kind in {code!r}")
    if kind == "b" and size != 1:
        raise ValueError(f"bool must be 1 byte: {code!r}")
    if kind in "fiu" and order == ">" and size > 1:
        raise ValueError(f"big-endian field not supported: {code!r}")
    return size


def _shape_count(shape) -> int:
    if isinstance(shape, int):
        shape = (shape,)
    n = 1
    for s in shape:
        n *= int(s)
    return n


def layout(descr, base: int = 0, prefix: str = "") -> tuple[dict, int]:
    """Return ({dotted_name: (offset, code, shape, elem_size)}, itemsize).

    For sub-array fields of structured type (e.g. itr (4,)), the struct members
    are registered once with the element offset of index 0 and the element size
    recorded under the sub-array's own name, so callers address element k as
    offset + k * elem_size.
    """
    if isinstance(descr, str):
        size = scalar_size(descr)
        return {prefix.rstrip(".") or "": (base, descr, (), size)}, size
    if not isinstance(descr, list):
        raise ValueError(f"unsupported descr {descr!r}")
    fields: dict = {}
    off = 0
    for entry in descr:
        if not isinstance(entry, tuple) or len(entry) not in (2, 3):
            raise ValueError(f"bad descr entry {entry!r}")
        name, sub = entry[0], entry[1]
        shape = entry[2] if len(entry) == 3 else ()
        if isinstance(shape, int):
            shape = (shape,)
        if isinstance(name, tuple):  # (title, name)
            name = name[1]
        count = _shape_count(shape) if shape else 1
        if isinstance(sub, list):
            subfields, subsize = layout(sub, base + off, prefix + name + ".")
            fields.update(subfields)
            fields[prefix + name] = (base + off, "struct", tuple(shape), subsize)
            off += subsize * count
        else:
            size = scalar_size(sub)
            if name:
                fields[prefix + name] = (base + off, sub, tuple(shape), size)
            off += size * count
    return fields, off


def read_header(stream) -> dict:
    """Read the npy preamble from a binary stream; return header info."""
    magic = stream.read(8)
    if len(magic) != 8 or magic[:6] != MAGIC:
        raise ValueError("not an npy stream (bad magic)")
    major = magic[6]
    if major == 1:
        (hlen,) = struct.unpack("<H", stream.read(2))
        pre = 10
    elif major in (2, 3):
        (hlen,) = struct.unpack("<I", stream.read(4))
        pre = 12
    else:
        raise ValueError(f"unsupported npy version {major}.{magic[7]}")
    raw = stream.read(hlen)
    if len(raw) != hlen:
        raise ValueError("truncated npy header")
    hdr = ast.literal_eval(raw.decode("utf-8" if major == 3 else "latin1"))
    if not isinstance(hdr, dict) or set(hdr) != {"descr", "fortran_order", "shape"}:
        raise ValueError(f"unexpected npy header {hdr!r}")
    if hdr["fortran_order"] is not False:
        raise ValueError("fortran_order must be False")
    shape = hdr["shape"]
    if not (isinstance(shape, tuple) and len(shape) == 1):
        raise ValueError(f"expected 1-D structured array, got shape {shape!r}")
    fields, itemsize = layout(hdr["descr"])
    return {
        "version": f"{major}.{magic[7]}",
        "header_bytes": pre + hlen,
        "descr": hdr["descr"],
        "n_records": int(shape[0]),
        "fields": fields,
        "itemsize": itemsize,
    }
