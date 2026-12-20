#!/usr/bin/env python3
"""Fermi GBM trigger CSPEC NaI-n0 time-sequenced response (rsp2) FITS decoder.

Pure standard library. A trigger rsp2 file (glg_cspec_n0_bnYYMMDDFFF_vNN.rsp2)
written by the GBM Response Generator (GBM_RSP_Gen.pl) is a FITS file with:

  HDU 0  PRIMARY (NAXIS 0; FILETYPE 'GBM DRM', DRM_TYPE 'CSPEC', DRM_NUM N)
  HDU 1  EBOUNDS (128 rows, DETCHANS 128)
  HDU 2..N+1  'SPECRESP MATRIX' binary tables, one per spacecraft-pointing step
         (RSP_NUM 1..N), NAXIS2 = NUMEBINS = 140 incident-photon-energy rows,
         columns ENERG_LO 1E, ENERG_HI 1E, N_GRP 1I, F_CHAN PI(n), N_CHAN PI(n),
         MATRIX PE(128) (TUNIT cm**2).

MATRIX is the OGIP grouped-sparse response: for each energy row, the stored
float32 elements are the N_GRP channel runs (F_CHAN[g], N_CHAN[g]) concatenated.
The variable-length arrays live in the heap at data_start + THEAP (THEAP
defaults to NAXIS1*NAXIS2); descriptors are (count, byte offset) big-endian
int32 pairs. F_CHAN/N_CHAN can themselves be heap arrays (PI(128) in older
files), so the MATRIX elements are collected by walking every row's MATRIX
descriptor in row order, never by slicing the heap wholesale.

decode_file() returns the big-endian float32 MATRIX element bytes of every
matrix, in HDU (= RSP_NUM) order, plus per-file metadata.
"""
from __future__ import annotations

import re
import struct
from pathlib import Path

BLOCK = 2880
CHANNELS = 128
EBINS = 140
DATASET_ID = "heasarc_fermi_gbm_trigger_nai_rsp2_response_matrix_f32"
SERIES_ID = "gbm_cspec_n0_rsp2_matrix_f32"
TFORM_BYTES = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16}
KEY_RE = re.compile(
    r"fermi/data/gbm/triggers/(\d{4})/(bn\d{9})/current/glg_cspec_n0_(bn\d{9})_v(\d{2})\.rsp2"
)
MATRIX_COLUMNS = ["ENERG_LO", "ENERG_HI", "N_GRP", "F_CHAN", "N_CHAN", "MATRIX"]


class Truncated(Exception):
    """The buffer ends before the structure being parsed."""


class Invalid(Exception):
    """The file violates the expected rsp2 schema."""


def _value(raw: str):
    raw = raw.strip()
    if raw.startswith("'"):
        end = raw.find("'", 1)
        while end != -1 and raw[end + 1:end + 2] == "'":
            end = raw.find("'", end + 2)
        return raw[1:end].replace("''", "'").rstrip()
    raw = raw.split("/", 1)[0].strip()
    if raw == "T":
        return True
    if raw == "F":
        return False
    try:
        return int(raw)
    except ValueError:
        return float(raw.replace("D", "E"))


def parse_header(buf: bytes, pos: int) -> tuple[dict[str, object], int]:
    """Parse one FITS header starting at pos; return (cards, data_start)."""
    cards: dict[str, object] = {}
    while True:
        if pos + BLOCK > len(buf):
            raise Truncated(f"header block at {pos} beyond buffer of {len(buf)}")
        block = buf[pos:pos + BLOCK]
        pos += BLOCK
        for i in range(0, BLOCK, 80):
            card = block[i:i + 80].decode("ascii")
            key = card[:8].rstrip()
            if key == "END":
                return cards, pos
            if card[8:10] == "= " and key:
                cards[key] = _value(card[10:])


def data_bytes(cards: dict[str, object]) -> int:
    naxis = int(cards["NAXIS"])
    if naxis == 0:
        return 0
    size = abs(int(cards["BITPIX"])) // 8
    for i in range(1, naxis + 1):
        size *= int(cards[f"NAXIS{i}"])
    return int(cards.get("GCOUNT", 1)) * (size + int(cards.get("PCOUNT", 0)))


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def column_layout(cards: dict[str, object]) -> list[tuple[str, str, int, int]]:
    """Return [(TTYPE, TFORM, byte_offset, byte_width)]; P descriptors are 8 bytes."""
    out = []
    offset = 0
    for i in range(1, int(cards["TFIELDS"]) + 1):
        tform = str(cards[f"TFORM{i}"]).strip()
        match = re.fullmatch(r"(\d*)([LXBIJKAEDCM])", tform)
        pmatch = re.fullmatch(r"(1?)P([BIJEDK])\((\d+)\)", tform)
        if pmatch:
            width = 8
        elif match:
            repeat = int(match.group(1) or 1)
            width = (repeat + 7) // 8 if match.group(2) == "X" else repeat * TFORM_BYTES[match.group(2)]
        else:
            raise Invalid(f"unsupported TFORM{i}={tform!r}")
        out.append((str(cards[f"TTYPE{i}"]).strip(), tform, offset, width))
        offset += width
    if offset != int(cards["NAXIS1"]):
        raise Invalid(f"TFORM widths sum to {offset}, NAXIS1={cards['NAXIS1']}")
    return out


def _want(cards: dict[str, object], want: dict[str, object], what: str) -> None:
    for key, value in want.items():
        if cards.get(key) != value:
            raise Invalid(f"{what} {key}={cards.get(key)!r}, expected {value!r}")


def check_primary(cards: dict[str, object], filename: str | None) -> int:
    _want(cards, {"SIMPLE": True, "NAXIS": 0, "TELESCOP": "GLAST", "INSTRUME": "GBM",
                  "DETNAM": "NAI_00", "FILETYPE": "GBM DRM", "DRM_TYPE": "CSPEC"}, "PRIMARY")
    if filename is not None and cards.get("FILENAME") != filename:
        raise Invalid(f"PRIMARY FILENAME={cards.get('FILENAME')!r}, expected {filename!r}")
    n = cards.get("DRM_NUM")
    if not isinstance(n, int) or n < 1:
        raise Invalid(f"PRIMARY DRM_NUM={n!r}")
    return n


def check_ebounds(cards: dict[str, object]) -> None:
    _want(cards, {"XTENSION": "BINTABLE", "EXTNAME": "EBOUNDS", "NAXIS2": CHANNELS,
                  "DETCHANS": CHANNELS, "PCOUNT": 0}, "EBOUNDS")


def check_matrix_header(cards: dict[str, object], rsp_num: int) -> dict[str, int]:
    """Validate one SPECRESP MATRIX header; return column offsets and heap geometry."""
    _want(cards, {"XTENSION": "BINTABLE", "EXTNAME": "SPECRESP MATRIX", "BITPIX": 8, "NAXIS": 2,
                  "NAXIS2": EBINS, "GCOUNT": 1, "TFIELDS": 6, "NUMEBINS": EBINS,
                  "DETCHANS": CHANNELS, "DETNAM": "NAI_00", "HDUCLAS1": "RESPONSE",
                  "HDUCLAS2": "RSP_MATRIX", "TUNIT6": "cm**2", "RSP_NUM": rsp_num},
          f"MATRIX[{rsp_num}]")
    layout = column_layout(cards)
    names = [name for name, _, _, _ in layout]
    if names != MATRIX_COLUMNS:
        raise Invalid(f"MATRIX[{rsp_num}] columns {names}")
    forms = {name: tform for name, tform, _, _ in layout}
    if forms["ENERG_LO"] != "1E" or forms["ENERG_HI"] != "1E" or forms["N_GRP"] != "1I":
        raise Invalid(f"MATRIX[{rsp_num}] fixed column forms {forms}")
    if not re.fullmatch(r"1?PI\(\d+\)", forms["F_CHAN"]) or not re.fullmatch(r"1?PI\(\d+\)", forms["N_CHAN"]):
        raise Invalid(f"MATRIX[{rsp_num}] F_CHAN/N_CHAN forms {forms}")
    if not re.fullmatch(r"1?PE\(\d+\)", forms["MATRIX"]):
        raise Invalid(f"MATRIX[{rsp_num}] MATRIX form {forms['MATRIX']!r}")
    for key in ("TSCAL6", "TZERO6"):
        if key in cards and float(cards[key]) != (1.0 if key == "TSCAL6" else 0.0):
            raise Invalid(f"MATRIX[{rsp_num}] {key}={cards[key]!r}")
    offsets = {name: off for name, _, off, _ in layout}
    naxis1 = int(cards["NAXIS1"])
    theap = int(cards.get("THEAP", naxis1 * EBINS))
    pcount = int(cards["PCOUNT"])
    if theap < naxis1 * EBINS or theap > naxis1 * EBINS + pcount:
        raise Invalid(f"MATRIX[{rsp_num}] THEAP {theap} out of range")
    # OGIP CAL/GEN/92-002: without TLMIN4 the first channel number is 1.
    tlmin = int(cards.get("TLMIN4", 1))
    return {"naxis1": naxis1, "theap": theap, "pcount": pcount, "f_chan_min": tlmin,
            "ngrp": offsets["N_GRP"], "fchan": offsets["F_CHAN"], "nchan": offsets["N_CHAN"],
            "matrix": offsets["MATRIX"]}


def headers_from_prefix(buf: bytes, filename: str | None) -> dict[str, object]:
    """Validate PRIMARY, EBOUNDS and the first MATRIX header from a file prefix (discovery)."""
    primary, pos = parse_header(buf, 0)
    drm_num = check_primary(primary, filename)
    ebounds, pos = parse_header(buf, pos + padded(data_bytes(primary)))
    check_ebounds(ebounds)
    first, _ = parse_header(buf, pos + padded(data_bytes(ebounds)))
    check_matrix_header(first, 1)
    return {"drm_num": drm_num, "creator": primary.get("CREATOR"), "date": primary.get("DATE"),
            "date_obs": primary.get("DATE-OBS"), "object": primary.get("OBJECT")}


def _decode_matrix(buf: bytes, cards: dict[str, object], start: int, geo: dict[str, int],
                   rsp_num: int) -> tuple[bytes, dict[str, int]]:
    naxis1, heap, pcount = geo["naxis1"], start + geo["theap"], geo["pcount"]
    heap_end = start + naxis1 * EBINS + pcount
    pieces = []
    total = 0
    max_groups = 0
    for r in range(EBINS):
        row = start + r * naxis1
        ngrp = struct.unpack_from(">h", buf, row + geo["ngrp"])[0]
        fc_n, fc_o = struct.unpack_from(">ii", buf, row + geo["fchan"])
        nc_n, nc_o = struct.unpack_from(">ii", buf, row + geo["nchan"])
        m_n, m_o = struct.unpack_from(">ii", buf, row + geo["matrix"])
        if ngrp < 0 or ngrp > fc_n or ngrp > nc_n or m_n < 0 or m_n > CHANNELS:
            raise Invalid(f"MATRIX[{rsp_num}] row {r}: N_GRP {ngrp}, F_CHAN n {fc_n}, N_CHAN n {nc_n}, MATRIX n {m_n}")
        for n, o, w in ((fc_n, fc_o, 2), (nc_n, nc_o, 2), (m_n, m_o, 4)):
            if o < 0 or heap + o + n * w > heap_end:
                raise Invalid(f"MATRIX[{rsp_num}] row {r}: descriptor ({n},{o}) outside heap")
        fchan = struct.unpack_from(f">{fc_n}h", buf, heap + fc_o)[:ngrp]
        nchan = struct.unpack_from(f">{nc_n}h", buf, heap + nc_o)[:ngrp]
        lo = geo["f_chan_min"]
        prev_end = lo
        for f, n in zip(fchan, nchan):
            if n < 1 or f < prev_end or f + n > lo + CHANNELS:
                raise Invalid(f"MATRIX[{rsp_num}] row {r}: channel group ({f},{n}) invalid")
            prev_end = f + n
        if sum(nchan) != m_n:
            raise Invalid(f"MATRIX[{rsp_num}] row {r}: sum(N_CHAN)={sum(nchan)} != MATRIX count {m_n}")
        pieces.append(buf[heap + m_o:heap + m_o + 4 * m_n])
        total += m_n
        max_groups = max(max_groups, ngrp)
    return b"".join(pieces), {"values": total, "max_groups": max_groups}


def decode_file(buf: bytes, filename: str | None) -> tuple[bytes, dict[str, object]]:
    """Walk the complete file; return (big-endian float32 MATRIX bytes, metadata)."""
    primary, pos = parse_header(buf, 0)
    drm_num = check_primary(primary, filename)
    pos += padded(data_bytes(primary))
    ebounds, pos = parse_header(buf, pos)
    check_ebounds(ebounds)
    pos += padded(data_bytes(ebounds))
    out = []
    per_matrix = []
    max_groups = 0
    rsp_num = 0
    while pos < len(buf):
        try:
            cards, start = parse_header(buf, pos)
        except Truncated as exc:
            raise Invalid(f"HDU at {pos} truncated: {exc}") from None
        rsp_num += 1
        if rsp_num > drm_num:
            raise Invalid(f"more SPECRESP MATRIX HDUs than DRM_NUM={drm_num}")
        geo = check_matrix_header(cards, rsp_num)
        end = start + data_bytes(cards)
        if padded(end) > len(buf):
            raise Invalid(f"MATRIX[{rsp_num}] data truncated")
        values, stats = _decode_matrix(buf, cards, start, geo, rsp_num)
        out.append(values)
        per_matrix.append(stats["values"])
        max_groups = max(max_groups, stats["max_groups"])
        pos = padded(end)
    if rsp_num != drm_num:
        raise Invalid(f"found {rsp_num} SPECRESP MATRIX HDUs, DRM_NUM={drm_num}")
    if pos != len(buf):
        raise Invalid(f"file length {len(buf)} != HDU walk end {pos}")
    meta = {"drm_num": drm_num, "matrix_values": per_matrix, "max_groups": max_groups,
            "creator": primary.get("CREATOR"), "date": primary.get("DATE"),
            "date_obs": primary.get("DATE-OBS"), "object": primary.get("OBJECT")}
    return b"".join(out), meta


def load_sources(path: Path) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    return [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
