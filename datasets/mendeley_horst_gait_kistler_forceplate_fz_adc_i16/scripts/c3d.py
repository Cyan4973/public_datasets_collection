"""Minimal pure-stdlib C3D reader for Intel float-storage Qualisys files.

Only what this recipe needs: header, parameter section, and the float32
analog block that follows the point records in each frame.
"""
from __future__ import annotations

from array import array
import math
import struct
import sys


class C3DError(ValueError):
    pass


def _decode_value(field_type: int, dims: list[int], raw: bytes) -> object:
    count = math.prod(dims) if dims else 1
    if field_type == -1:
        if not dims:
            return raw.decode("ascii", "replace")
        width = dims[0]
        if width == 0:
            return ()
        return tuple(
            raw[i * width:(i + 1) * width].decode("ascii", "replace").rstrip(" \x00")
            for i in range(count // width)
        )
    formats = {1: "b", 2: "h", 4: "f"}
    if field_type not in formats:
        raise C3DError(f"unsupported parameter type {field_type}")
    return tuple(struct.unpack("<" + f"{count}{formats[field_type]}", raw))


def parse_parameters(raw: bytes, start: int, end: int) -> dict[tuple[str, str], dict]:
    """Return {(GROUP, NAME): {"type", "dims", "value"}}."""
    groups: dict[int, str] = {}
    pending = []
    pos = start + 4
    while pos + 4 <= end:
        name_len = struct.unpack_from("b", raw, pos)[0]
        group_id = struct.unpack_from("b", raw, pos + 1)[0]
        if name_len == 0 or group_id == 0:
            break
        n = abs(name_len)
        name = raw[pos + 2:pos + 2 + n].decode("ascii", "replace").upper()
        off_pos = pos + 2 + n
        jump = struct.unpack_from("<H", raw, off_pos)[0]
        nxt = end if jump == 0 else off_pos + jump
        if nxt <= pos or nxt > end:
            raise C3DError(f"bad parameter offset for {name}")
        cur = off_pos + 2
        if group_id < 0:
            groups[-group_id] = name
        else:
            ftype = struct.unpack_from("b", raw, cur)[0]
            ndim = raw[cur + 1]
            dims = list(raw[cur + 2:cur + 2 + ndim])
            cur += 2 + ndim
            size = abs(ftype) * (math.prod(dims) if dims else 1)
            vraw = raw[cur:cur + size]
            if len(vraw) != size:
                raise C3DError(f"truncated parameter {name}")
            pending.append((group_id, name, ftype, dims, vraw))
        if jump == 0:
            break
        pos = nxt
    out = {}
    for gid, name, ftype, dims, vraw in pending:
        if gid not in groups:
            raise C3DError(f"unknown parameter group {gid}")
        out[(groups[gid], name)] = {"type": ftype, "dims": dims, "value": _decode_value(ftype, dims, vraw)}
    return out


def p_scalar(params, group, name):
    entry = params.get((group, name))
    if entry is None:
        raise C3DError(f"missing parameter {group}:{name}")
    value = entry["value"]
    if isinstance(value, tuple):
        if len(value) != 1:
            raise C3DError(f"{group}:{name} is not scalar")
        return value[0]
    return value


def p_list(params, group, name):
    entry = params.get((group, name))
    if entry is None:
        raise C3DError(f"missing parameter {group}:{name}")
    value = entry["value"]
    return list(value) if isinstance(value, tuple) else [value]


def parse(raw: bytes) -> dict:
    """Parse header + parameters; return geometry and decoded parameters."""
    if len(raw) < 1024 or raw[1] != 0x50 or raw[0] < 2:
        raise C3DError("invalid C3D header")
    pstart = (raw[0] - 1) * 512
    phdr = raw[pstart:pstart + 4]
    if len(phdr) != 4:
        raise C3DError("parameter block beyond file")
    processor = phdr[3]
    if processor != 84:
        raise C3DError(f"processor byte {processor} is not 84 (Intel)")
    point_count, analog_per_frame, first, last, _gap = struct.unpack_from("<5H", raw, 2)
    point_scale = struct.unpack_from("<f", raw, 12)[0]
    data_block, spf = struct.unpack_from("<2H", raw, 16)
    point_rate = struct.unpack_from("<f", raw, 20)[0]
    if not (math.isfinite(point_scale) and point_scale < 0):
        raise C3DError(f"POINT:SCALE {point_scale} does not select float32 storage")
    if last < first or spf == 0 or analog_per_frame == 0 or analog_per_frame % spf:
        raise C3DError("degenerate frame/analog geometry")
    frames = last - first + 1
    analog_used = analog_per_frame // spf
    data_offset = (data_block - 1) * 512
    params = parse_parameters(raw, pstart, data_offset)
    if int(p_scalar(params, "POINT", "USED")) != point_count:
        raise C3DError("POINT:USED contradicts header")
    if int(p_scalar(params, "ANALOG", "USED")) != analog_used:
        raise C3DError("ANALOG:USED contradicts header")
    if int(p_scalar(params, "POINT", "DATA_START")) != data_block:
        raise C3DError("POINT:DATA_START contradicts header")
    frame_bytes = point_count * 16 + analog_per_frame * 4
    end = data_offset + frames * frame_bytes
    if end > len(raw):
        raise C3DError("float32 data records extend past file")
    return {
        "processor": processor, "point_count": point_count, "point_scale": point_scale,
        "point_rate": point_rate, "first_frame": first, "last_frame": last,
        "frames": frames, "samples_per_frame": spf, "analog_used": analog_used,
        "data_offset": data_offset, "frame_bytes": frame_bytes, "data_end": end,
        "params": params,
    }


def analog_channels(raw: bytes, info: dict, channels: list[int]) -> list[array]:
    """Return float32 arrays, one per requested 0-based analog channel, in time order."""
    spf = info["samples_per_frame"]
    used = info["analog_used"]
    pc = info["point_count"]
    frames = info["frames"]
    out = [array("f") for _ in channels]
    off = info["data_offset"]
    fb = info["frame_bytes"]
    block = array("f")
    for f in range(frames):
        start = off + f * fb + pc * 16
        block = array("f")
        block.frombytes(raw[start:start + used * spf * 4])
        if sys.byteorder != "little":
            block.byteswap()
        # analog block is sample-major: for each subsample, all channels
        for k, ch in enumerate(channels):
            out[k].extend(block[ch::used])
    return out
