#!/usr/bin/env python3
"""ZIP64 helpers for discover.sh: locate the central directory, list candidate
AddBiomechanics No_Arm members, scan each member's B3D header (from a small
prefix range) and pin the exact byte range of every member that holds at least
one trial passing the recipe's trial policy (see build_b3d.trial_policy)."""
from __future__ import annotations

import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_b3d  # noqa: E402

# Candidate studies: every No_Arm study of the core release whose complete
# No_Arm member set fits the driver byte budget. Falisse2017 and Tiziana2019
# are scanned but yield no trial with GRF on every frame, so none of their
# members is downloaded.
STUDIES = (
    "Falisse2017_Formatted_No_Arm",
    "Fregly2012_Formatted_No_Arm",
    "Hamner2013_Formatted_No_Arm",
    "Han2023_Formatted_No_Arm",
    "Tiziana2019_Formatted_No_Arm",
    "Uhlrich2023_Formatted_No_Arm",
)


def eocd(tail_path: str, archive_size: int) -> None:
    tail = open(tail_path, "rb").read()
    base = archive_size - len(tail)
    i = tail.rfind(b"PK\x06\x07")
    if i < 0:
        raise SystemExit("zip64 EOCD locator not found")
    z64 = struct.unpack_from("<Q", tail, i + 8)[0] - base
    if tail[z64 : z64 + 4] != b"PK\x06\x06":
        raise SystemExit("zip64 EOCD record not found")
    cdsize, cdoff = struct.unpack_from("<QQ", tail, z64 + 40)
    print(cdoff, cdsize)


def central_directory(cd_path: str):
    d = open(cd_path, "rb").read()
    p = 0
    while p < len(d):
        if d[p : p + 4] != b"PK\x01\x02":
            raise SystemExit(f"bad central directory entry at {p}")
        (_, _, _, flags, method, _, _, crc, cs, us, nl, el, cl, _, _, _, off) = struct.unpack_from(
            "<4s6H3I5H2I", d, p
        )
        name = d[p + 46 : p + 46 + nl].decode("utf-8")
        ex = d[p + 46 + nl : p + 46 + nl + el]
        q = 0
        while q + 4 <= len(ex):
            hid, hl = struct.unpack_from("<HH", ex, q)
            body = ex[q + 4 : q + 4 + hl]
            if hid == 1:
                r = 0
                if us == 0xFFFFFFFF:
                    us = struct.unpack_from("<Q", body, r)[0]; r += 8
                if cs == 0xFFFFFFFF:
                    cs = struct.unpack_from("<Q", body, r)[0]; r += 8
                if off == 0xFFFFFFFF:
                    off = struct.unpack_from("<Q", body, r)[0]; r += 8
            q += 4 + hl
        yield name, flags, method, crc, cs, us, off
        p += 46 + nl + el + cl


def select(cd_path: str) -> None:
    print("member\tmethod\tcrc32\tcompressed_size\tuncompressed_size\tlocal_header_offset")
    for name, flags, method, crc, cs, us, off in central_directory(cd_path):
        parts = name.split("/")
        if not name.endswith(".b3d") or len(parts) != 5 or parts[1] != "No_Arm" or parts[2] not in STUDIES:
            continue
        if us == 0:
            continue  # empty placeholder members (stored, 0 bytes) carry no frames
        if flags & 0x0009 or method != 8:
            raise SystemExit(f"unexpected flags/method for {name}: {flags} {method}")
        print(f"{name}\t{method}\t{crc:08x}\t{cs}\t{us}\t{off}")


def scan(sel_path: str, prefix_dir: str) -> None:
    """Read <prefix_dir>/<key> (member prefix: local header + start of the
    DEFLATE stream), inflate just the B3D header and apply the trial policy.
    Prints members.tsv; writes expected_trials.tsv and scan_trials.tsv next to
    the prefix directory."""
    rows = [line.rstrip("\n").split("\t") for line in open(sel_path)][1:]
    out_dir = os.path.dirname(os.path.abspath(prefix_dir))
    exp = open(os.path.join(out_dir, "expected_trials.tsv"), "w")
    allt = open(os.path.join(out_dir, "scan_trials.tsv"), "w")
    exp.write("member\ttrial_index\ttrial_name\tframes\ttimestep_s\n")
    allt.write("member\ttrial_index\ttrial_name\tframes\thas_dynamics_pass\tgrf_valid_frames\tdecision\n")
    print("member\tcrc32\tcompressed_size\tuncompressed_size\trange_start\trange_end\tdata_offset")
    for name, method, crc, cs, us, off in rows:
        lh = open(os.path.join(prefix_dir, name.replace("/", "__")), "rb").read()
        if lh[:4] != b"PK\x03\x04":
            raise SystemExit(f"bad local header for {name}")
        nl, el = struct.unpack_from("<HH", lh, 26)
        if lh[30 : 30 + nl].decode("utf-8") != name:
            raise SystemExit(f"local header name mismatch for {name}")
        data_offset = 30 + nl + el
        head = zlib.decompressobj(-15).decompress(lh[data_offset:])
        hlen = struct.unpack_from("<q", head, 0)[0]
        if len(head) < 8 + hlen:
            raise SystemExit(f"prefix too short for {name}: need header of {hlen} bytes")
        hdr = build_b3d.parse_header(head, hlen)
        if hdr.get("num_dofs") != build_b3d.NUM_DOFS:
            raise SystemExit(f"{name}: num_dofs {hdr.get('num_dofs')}")
        kept = 0
        for ti, t in enumerate(hdr["trials"]):
            decision = build_b3d.trial_policy(t)
            valid = sum(1 for r in t["mgr"] if r == 0)
            allt.write(f"{name}\t{ti}\t{t['name']}\t{t['length']}\t{int(1 in t['pass_types'])}\t{valid}\t{decision}\n")
            if decision == "keep":
                kept += 1
                exp.write(f"{name}\t{ti}\t{t['name']}\t{t['length']}\t{t['timestep']!r}\n")
        if kept:
            start = int(off)
            end = start + data_offset + int(cs) - 1
            print(f"{name}\t{crc}\t{cs}\t{us}\t{start}\t{end}\t{data_offset}")


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "eocd":
        eocd(sys.argv[2], int(sys.argv[3]))
    elif cmd == "cd":
        select(sys.argv[2])
    elif cmd == "scan":
        scan(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(f"unknown command {cmd}")
