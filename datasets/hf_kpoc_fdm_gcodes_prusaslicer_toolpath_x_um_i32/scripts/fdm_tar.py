"""Minimal pure-stdlib ustar/pax/GNU tar header parsing for byte-range walks.

Only what the FDM-gcodes WebDataset shards need: 512-byte ustar headers,
pax extended headers ('x' per-member, 'g' global) and GNU long names ('L').
"""

BLOCK = 512


class TarError(ValueError):
    pass


def _octal(field: bytes) -> int:
    s = field.rstrip(b"\0 ").lstrip(b" ")
    if not s:
        return 0
    if field[0] & 0x80:  # GNU base-256
        v = int.from_bytes(field[1:], "big")
        return v
    try:
        return int(s, 8)
    except ValueError as exc:
        raise TarError(f"bad octal field {field!r}") from exc


def is_zero_block(block: bytes) -> bool:
    return block == b"\0" * BLOCK


def parse_header(block: bytes) -> dict:
    """Parse one 512-byte header; verify the checksum."""
    if len(block) != BLOCK:
        raise TarError("short header block")
    chk = _octal(block[148:156])
    calc = sum(block[:148]) + 8 * 32 + sum(block[156:])
    if chk != calc:
        raise TarError(f"header checksum mismatch stored={chk} calc={calc}")
    name = block[0:100].split(b"\0", 1)[0]
    magic = block[257:263]
    prefix = b""
    if magic.startswith(b"ustar"):
        prefix = block[345:500].split(b"\0", 1)[0]
    full = (prefix + b"/" + name) if prefix else name
    return {
        "name": full.decode("utf-8", "replace"),
        "size": _octal(block[124:136]),
        "type": chr(block[156]) if block[156] else "0",
    }


def parse_pax(data: bytes) -> dict:
    out = {}
    pos = 0
    while pos < len(data):
        if data[pos:pos + 1] == b"\0":
            break
        sp = data.index(b" ", pos)
        length = int(data[pos:sp])
        rec = data[sp + 1:pos + length - 1]  # drop trailing newline
        key, _, val = rec.partition(b"=")
        out[key.decode()] = val.decode("utf-8", "replace")
        pos += length
    return out


def padded(size: int) -> int:
    return (size + BLOCK - 1) // BLOCK * BLOCK


def walk(read, total_size: int, start: int = 0):
    """Yield (name, data_offset, size, header_offset) for regular members.

    read(offset, length) -> bytes; start must be a header boundary (0 for a
    whole archive, a pinned member header offset for a fetched range).
    header_offset is the offset of the first
    header block belonging to the member (pax/GNU prefix headers included).
    """
    off = start
    pending = {}
    first = None
    while off + BLOCK <= total_size:
        block = read(off, BLOCK)
        if is_zero_block(block):
            return
        h = parse_header(block)
        if first is None:
            first = off
        data_off = off + BLOCK
        if h["type"] in ("x", "L", "g"):
            payload = read(data_off, h["size"]) if h["size"] else b""
            if h["type"] == "x":
                pending.update(parse_pax(payload))
            elif h["type"] == "L":
                pending["path"] = payload.split(b"\0", 1)[0].decode("utf-8", "replace")
            else:  # global header: ignored for naming, but must parse
                parse_pax(payload)
                first = None
            off = data_off + padded(h["size"])
            continue
        name = pending.get("path", h["name"])
        size = int(pending["size"]) if "size" in pending else h["size"]
        if h["type"] in ("0", "7"):
            yield name, data_off, size, first
        off = data_off + padded(size)
        pending = {}
        first = None
    raise TarError("tar ended without end-of-archive blocks")
