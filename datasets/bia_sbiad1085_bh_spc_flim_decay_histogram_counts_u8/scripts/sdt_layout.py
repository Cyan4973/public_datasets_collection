#!/usr/bin/env python3
"""Minimal Becker & Hickl .sdt ("SPC FCS Data File") layout parser, pure stdlib.

Used by discover.py, the download validator and build_samples.py. verify has
its own independent parser (verify_samples.py) on purpose.

Layout (bhfile.h, packed little-endian):
  file header  '<hiHiHiHIiHHHIHH' (42 bytes): revision, info_offs, info_length,
               setup_offs, setup_length, data_block_offs, no_of_data_blocks,
               data_block_length, meas_desc_block_offs, no_of_meas_desc_blocks,
               meas_desc_block_length, header_valid, reserved1, reserved2, chksum
  block header '<hiiHhII' (22 bytes): block_no, data_offs, next_block_offs,
               block_type, meas_desc_block_no, lblock_no, block_length
  block_type bit 0x1000 = block data is a one-member PKZIP archive.
  measurement description block: char time[9], date[11], mod_ser_no[16],
               short meas_mode, ... char mod_type[16] at offset 117 (empirical) ...
"""
from __future__ import annotations

import re
import struct

FILE_HDR = struct.Struct("<hiHiHiHIiHHHIHH")
BLOCK_HDR = struct.Struct("<hiiHhII")
PK_LOCAL = struct.Struct("<IHHHHHIIIHH")  # sig..extra_len (30 bytes)
PK_SIG = 0x04034B50

# The acquisition regime every selected file must share. discover.py checked
# all 166 low-magnification in-vivo NADH headers (every other #SP key is
# identical across the conforming files); download/build re-check it per file.
EXPECTED_SETUP = {
    "SP_MODE": "13",
    "SP_ADC_RE": "256",
    "SP_IMG_X": "512",
    "SP_IMG_Y": "512",
    "SP_TAC_R": "5.0033574e-08",
    "SP_TAC_G": "4",
    "SP_COL_T": "2",  # 8 of the 162 otherwise-conforming files use 15 s: excluded
}
EXPECTED_N_BLOCKS = 2
EXPECTED_BLOCK_LENGTH = 512 * 512 * 256 * 2  # uint16 counts
EXPECTED_BLOCK_TYPE = 0x1069
EXPECTED_MODULE_TYPE = "SPC-160"


def parse_header(buf: bytes) -> dict:
    """Parse the file header, info, setup, measurement descriptions and the
    block-0 header + PK local header from a prefix of the file."""
    if len(buf) < FILE_HDR.size:
        raise ValueError("prefix shorter than file header")
    (rev, info_offs, info_len, setup_offs, setup_len, data_offs0, n_blocks,
     block_len, md_offs, n_md, md_len, hdr_valid, _r1, _r2, _ck) = FILE_HDR.unpack_from(buf, 0)
    info = buf[info_offs:info_offs + info_len].decode("latin-1")
    if "SPC FCS Data File" not in info:
        raise ValueError("info block does not identify an SPC FCS Data File")
    setup_raw = buf[setup_offs:setup_offs + setup_len]
    if len(setup_raw) != setup_len:
        raise ValueError("prefix does not cover the setup block")
    setup_txt = setup_raw.split(b"*END")[0].decode("latin-1")
    setup = dict(re.findall(r"#SP \[(\w+),\w,([^\]]*)\]", setup_txt))
    mds = []
    for i in range(n_md):
        m = buf[md_offs + i * md_len: md_offs + (i + 1) * md_len]
        if len(m) != md_len:
            raise ValueError("prefix does not cover measurement descriptions")
        mds.append({
            "date": m[9:20].split(b"\0")[0].decode("latin-1"),
            "time": m[0:9].split(b"\0")[0].decode("latin-1"),
            "mod_ser_no": m[20:36].split(b"\0")[0].decode("latin-1"),
            "meas_mode": struct.unpack_from("<h", m, 36)[0],
            "mod_type": m[117:133].split(b"\0")[0].decode("latin-1"),
        })
    bh = BLOCK_HDR.unpack_from(buf, data_offs0)
    block0 = dict(zip(("block_no", "data_offs", "next_block_offs", "block_type",
                       "meas_desc_block_no", "lblock_no", "block_length"), bh))
    pk_off = block0["data_offs"]
    sig, _ver, flag, method, _mt, _md, crc, csize, usize, nlen, elen = PK_LOCAL.unpack_from(buf, pk_off)
    name = buf[pk_off + 30: pk_off + 30 + nlen].decode("latin-1")
    return {
        "revision": rev,
        "info": info,
        "n_blocks": n_blocks,
        "data_block_length": block_len,
        "header_valid": hdr_valid,
        "setup": setup,
        "meas_desc": mds,
        "block0": block0,
        "pk": {"sig": sig, "flag": flag, "method": method, "crc32": crc,
               "compressed_size": csize, "uncompressed_size": usize, "name": name,
               "payload_offset": pk_off + 30 + nlen + elen},
    }


def regime_errors(h: dict) -> list[str]:
    """Return the list of regime violations (empty when the file conforms)."""
    errs = []
    for k, v in EXPECTED_SETUP.items():
        if h["setup"].get(k) != v:
            errs.append(f"setup {k}={h['setup'].get(k)!r} != {v!r}")
    if h["n_blocks"] != EXPECTED_N_BLOCKS:
        errs.append(f"n_blocks={h['n_blocks']}")
    if h["data_block_length"] != EXPECTED_BLOCK_LENGTH:
        errs.append(f"data_block_length={h['data_block_length']}")
    b0 = h["block0"]
    if b0["block_no"] != 0 or b0["meas_desc_block_no"] != 0:
        errs.append(f"block0 numbering {b0['block_no']}/{b0['meas_desc_block_no']}")
    if b0["block_type"] != EXPECTED_BLOCK_TYPE:
        errs.append(f"block_type=0x{b0['block_type']:x}")
    if b0["block_length"] != EXPECTED_BLOCK_LENGTH:
        errs.append(f"block_length={b0['block_length']}")
    if len(h["meas_desc"]) < 1 or h["meas_desc"][0]["mod_type"] != EXPECTED_MODULE_TYPE \
            or h["meas_desc"][0]["meas_mode"] != 13:
        errs.append(f"meas_desc0={h['meas_desc'][:1]}")
    pk = h["pk"]
    if pk["sig"] != PK_SIG or pk["method"] != 8 or pk["flag"] & 0x8 or pk["name"] != "data_block":
        errs.append(f"pk local header {pk}")
    if pk["uncompressed_size"] != EXPECTED_BLOCK_LENGTH:
        errs.append(f"pk uncompressed_size={pk['uncompressed_size']}")
    if pk["payload_offset"] + pk["compressed_size"] > b0["next_block_offs"]:
        errs.append("pk payload runs past block 1")
    return errs
