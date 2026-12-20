"""Minimal pure-stdlib reader for Hinode EIS level-0 FITS files (eis_l0_*.fits.gz).

Layout (checked on every file): gzip member -> primary HDU (NAXIS 0) -> one
XTENSION 'BINTABLE' (EXTNAME 'DATA') whose rows are exposures; each line window
is a column 'nI' (big-endian int16) with TDIMn '(wavelength, slit_y)'. Nothing
follows the table except zero padding to the 2880-byte boundary.

Shared by discover.py, check_payload.py and build.py. verify.py deliberately
does NOT import this module (independent re-derivation).
"""
from __future__ import annotations

import re
import zlib

BLOCK = 2880
CARD = 80
TSIZE = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16, "P": 8, "Q": 16}

# Fe XII 195.12 A reference window. Upstream spells it 'FE XII 195.120' (2006-2014
# reformatter) or 'Fe XII 195.120' (later), with centre labels 195.000-195.160.
FE_XII_195 = re.compile(r"^FE XII 195\.\d{2,3}$", re.IGNORECASE)

# Pinned acquisition regime (Solar-B mission-wide keyword list SB_MW_Key13:
# image compression 3 = DPCM lossless, bit compression 7 = 14 bit unsigned -> 12 bit).
REGIME = {
    "TELESCOP": "Hinode",
    "INSTRUME": "EIS",
    "DATATYPE": "Science",
    "SLIT_ID": '2"',
    "COMPMOD": 3,
    "BITC_VER": 7,
    "XOCB": 1,
    "YOCB": 1,
}
WINDOW_WIDTH_RANGE = (16, 96)      # wavelength pixels (excludes full-CCD / wide engineering windows)
WINDOW_HEIGHT_RANGE = (64, 1024)   # slit pixels
ADC_MAX = 16383                    # 14-bit CCD ADC


def parse_value(card: str):
    body = card[10:]
    stripped = body.lstrip()
    if stripped.startswith("'"):
        s = stripped[1:]
        out = []
        k = 0
        while k < len(s):
            if s[k] == "'":
                if k + 1 < len(s) and s[k + 1] == "'":
                    out.append("'")
                    k += 2
                    continue
                break
            out.append(s[k])
            k += 1
        return "".join(out).rstrip()
    token = body.split("/", 1)[0].strip()
    if token in ("T", "F"):
        return token == "T"
    try:
        return int(token)
    except ValueError:
        try:
            return float(token)
        except ValueError:
            return token


def read_header(buf: bytes, offset: int):
    """Parse one FITS header starting at offset. Returns (dict, data_offset) or None if truncated."""
    header: dict = {}
    i = offset
    while True:
        if i + BLOCK > len(buf):
            return None
        block = buf[i:i + BLOCK]
        i += BLOCK
        for j in range(0, BLOCK, CARD):
            card = block[j:j + CARD].decode("latin-1")
            key = card[:8].rstrip()
            if key == "END":
                return header, i
            if card[8:10] == "= " and key and key not in header:
                header[key] = parse_value(card)


def table_columns(h: dict) -> tuple[list[dict], int]:
    cols = []
    off = 0
    for n in range(1, int(h["TFIELDS"]) + 1):
        tform = str(h[f"TFORM{n}"]).strip()
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])(\S*)", tform)
        if not m:
            raise ValueError(f"unsupported TFORM{n}={tform!r}")
        repeat = int(m.group(1)) if m.group(1) else 1
        code = m.group(2)
        nbytes = (repeat + 7) // 8 if code == "X" else repeat * TSIZE[code]
        cols.append({
            "n": n, "ttype": str(h.get(f"TTYPE{n}", "")), "tform": tform, "code": code,
            "repeat": repeat, "offset": off, "nbytes": nbytes, "tdim": h.get(f"TDIM{n}"),
            "tzero": h.get(f"TZERO{n}"), "tscal": h.get(f"TSCAL{n}"), "twave": h.get(f"TWAVE{n}"),
            "twmin": h.get(f"TWMIN{n}"), "twmax": h.get(f"TWMAX{n}"), "tdetx": h.get(f"TDETX{n}"),
            "twbnd": h.get(f"TWBND{n}"),
        })
        off += nbytes
    return cols, off


def parse_tdim(tdim) -> tuple[int, ...]:
    m = re.fullmatch(r"\s*\(\s*(\d+(?:\s*,\s*\d+)*)\s*\)\s*", str(tdim or ""))
    if not m:
        raise ValueError(f"bad TDIM {tdim!r}")
    return tuple(int(x) for x in m.group(1).split(","))


def describe(primary: dict, table: dict) -> dict:
    """Regime facts and the selected Fe XII 195 column. Raises ValueError on any violation."""
    problems = []
    for key, want in REGIME.items():
        got = primary.get(key)
        if isinstance(got, str):
            got = got.strip()
        if got != want:
            problems.append(f"{key}={got!r} (want {want!r})")
    if primary.get("NAXIS") != 0:
        problems.append(f"primary NAXIS={primary.get('NAXIS')!r}")
    if primary.get("RESCUED") is True:
        problems.append("RESCUED=T (missing or corrupted data)")
    if table.get("XTENSION") != "BINTABLE" or table.get("EXTNAME") != "DATA":
        problems.append(f"extension {table.get('XTENSION')!r}/{table.get('EXTNAME')!r}")
    if table.get("BITPIX") != 8 or table.get("NAXIS") != 2 or table.get("PCOUNT") != 0 or table.get("GCOUNT") != 1:
        problems.append("BINTABLE BITPIX/NAXIS/PCOUNT/GCOUNT")
    cols, width = table_columns(table)
    if width != table.get("NAXIS1"):
        problems.append(f"column widths {width} != NAXIS1 {table.get('NAXIS1')}")
    hits = [c for c in cols if FE_XII_195.match(c["ttype"].strip())]
    if len(hits) != 1:
        problems.append(f"{len(hits)} Fe XII 195 windows")
    col = hits[0] if len(hits) == 1 else None
    if col is not None:
        if col["code"] != "I":
            problems.append(f"window TFORM {col['tform']}")
        if col["tzero"] is not None or col["tscal"] is not None:
            problems.append("window TZERO/TSCAL present")
        try:
            dims = parse_tdim(col["tdim"])
        except ValueError as exc:
            problems.append(str(exc))
            dims = (0, 0)
        if len(dims) != 2 or dims[0] * dims[1] != col["repeat"]:
            problems.append(f"TDIM {col['tdim']} vs repeat {col['repeat']}")
        elif not (WINDOW_WIDTH_RANGE[0] <= dims[0] <= WINDOW_WIDTH_RANGE[1]
                  and WINDOW_HEIGHT_RANGE[0] <= dims[1] <= WINDOW_HEIGHT_RANGE[1]):
            problems.append(f"window shape {dims} outside regime")
        if str(table.get(f"TUNIT{col['n']}", "")).strip() != "ADC":
            problems.append("window TUNIT != ADC")
        if str(col["twbnd"] or "").strip() != "B":
            problems.append(f"window band {col['twbnd']!r} (want short-wave B)")
        try:
            lo, hi = float(col["twmin"]), float(col["twmax"])
            if not lo < 195.12 < hi:
                problems.append(f"window wavelength span {lo}-{hi} misses 195.12 A")
        except (TypeError, ValueError):
            problems.append("window TWMIN/TWMAX missing")
    if int(table.get("NAXIS2", 0)) < 1:
        problems.append("no exposure rows")
    if problems:
        raise ValueError("; ".join(problems))
    dims = parse_tdim(col["tdim"])
    return {
        "ttype": col["ttype"].strip(), "tdim": str(col["tdim"]).strip(), "tform": col["tform"],
        "col_offset": col["offset"], "col_bytes": col["nbytes"], "width_px": dims[0], "height_px": dims[1],
        "naxis1": int(table["NAXIS1"]), "naxis2": int(table["NAXIS2"]),
        "stud_acr": str(primary.get("STUD_ACR", "")).strip(), "study_id": primary.get("STUDY_ID"),
        "date_obs": str(primary.get("DATE_OBS", "")).strip(), "fmir_ss": primary.get("FMIR_SS"),
        "xcen": primary.get("XCEN"), "ycen": primary.get("YCEN"), "target": str(primary.get("TARGET", "")).strip(),
        "saa": str(primary.get("SAA", "")).strip(), "twave": col["twave"],
    }


def headers_from_prefix(decompressed: bytes):
    """Return (primary, table, table_data_offset) from a decompressed prefix, or None if truncated."""
    r1 = read_header(decompressed, 0)
    if r1 is None:
        return None
    r2 = read_header(decompressed, r1[1])
    if r2 is None:
        return None
    return r1[0], r2[0], r2[1]


def iter_window_rows(gz_path: str, chunk: int = 1 << 20):
    """Stream a .fits.gz file; yield (primary, table, info) once, then the raw big-endian
    window bytes of every row in order. Validates gzip CRC/length, single member, the exact
    data length and zero padding. Raises ValueError on any structural problem."""
    d = zlib.decompressobj(47)
    buf = bytearray()
    info = None
    pos = 0          # absolute decompressed offset of buf[0]
    row = 0
    data_off = None
    with open(gz_path, "rb") as fh:
        eof_seen = False
        while True:
            raw = fh.read(chunk)
            if raw:
                buf += d.decompress(raw)
                if d.unused_data:
                    raise ValueError("trailing bytes or a second gzip member after the first")
            else:
                buf += d.flush()
                if not d.eof:
                    raise ValueError("truncated gzip stream")
                eof_seen = True
            if info is None:
                parsed = headers_from_prefix(bytes(buf[: min(len(buf), 400 * BLOCK)]))
                if parsed is None:
                    if eof_seen:
                        raise ValueError("truncated FITS headers")
                    continue
                primary, table, data_off = parsed
                info = describe(primary, table)
                yield primary, table, info
            naxis1, naxis2 = info["naxis1"], info["naxis2"]
            while row < naxis2:
                start = data_off + row * naxis1 - pos
                if start + naxis1 > len(buf):
                    break
                s = start + info["col_offset"]
                yield bytes(buf[s:s + info["col_bytes"]])
                row += 1
                consumed = data_off + row * naxis1 - pos
                if consumed > (8 << 20):
                    del buf[:consumed]
                    pos += consumed
            if eof_seen:
                break
    if info is None or row != info["naxis2"]:
        raise ValueError(f"file ended after {row} of {info['naxis2'] if info else '?'} rows")
    end = data_off + info["naxis1"] * info["naxis2"]
    padded = end + (-end) % BLOCK
    total = pos + len(buf)
    if total != padded:
        raise ValueError(f"decompressed length {total} != padded table end {padded}")
    tail = bytes(buf[end - pos:])
    if tail.strip(b"\x00"):
        raise ValueError("non-zero bytes in table padding")
