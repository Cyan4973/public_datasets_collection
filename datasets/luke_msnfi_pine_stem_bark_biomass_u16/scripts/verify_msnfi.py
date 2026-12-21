#!/usr/bin/env python3
"""Independent verification of the luke_msnfi_pine_stem_bark_biomass_u16 output.

Uses its own TIFF IFD reader (B), its own LZW decoder (B: prefix/suffix code
table with chain walking, random-access 24-bit window bit reader, code width
derived from the table size) and its own TM35 geometry (B: quadrant offset
table), re-decodes every covering tile from the downloaded byte ranges,
re-assembles each sheet row by row and byte-compares it with the sample file,
then recounts the value policy and checks the index and the manifest totals.
"""

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib
from array import array
from multiprocessing import Pool

DATASET_ID = "luke_msnfi_pine_stem_bark_biomass_u16"
SERIES_ID = "msnfi2023_pine_stem_bark_biomass_10kg_per_ha_u16"
HEADER_SHA256 = "854f734a29f4528e82af15bab795453e4e62c235c2974511216f403831bc3832"
TS = 512
NO_IMAGERY, NOT_FORESTRY_LAND, VALID_MAX = 32766, 32767, 30000

HERE = os.path.dirname(os.path.abspath(__file__))


# ------------------------------------------------------------ LZW decoder B

def lzw_decode_b(data, expect=None):
    prefix = [0] * 4096
    suffix = [0] * 4096
    first = [0] * 4096
    for i in range(256):
        suffix[i] = i
        first[i] = i
    out = bytearray()
    nbits = len(data) * 8
    padded = bytes(data) + b"\x00\x00\x00"
    pos = 0
    next_code = 258
    old = -1
    while True:
        width = (next_code + 1).bit_length()
        if width > 12:
            width = 12
        if pos + width > nbits:
            raise ValueError("LZW-B: no EOI before end of data")
        byte = pos >> 3
        win = (padded[byte] << 16) | (padded[byte + 1] << 8) | padded[byte + 2]
        code = (win >> (24 - (pos & 7) - width)) & ((1 << width) - 1)
        pos += width
        if code == 256:
            next_code = 258
            old = -1
            continue
        if code == 257:
            break
        if old < 0:
            if code > 255:
                raise ValueError("LZW-B: non-literal after Clear")
            out.append(code)
            old = code
            continue
        if code < next_code:
            cur = code
            tail = b""
        elif code == next_code:
            cur = old
            tail = bytes((first[old],))
        else:
            raise ValueError("LZW-B: code beyond table")
        stack = []
        k = cur
        while k >= 258:
            stack.append(suffix[k])
            k = prefix[k]
        stack.append(k)
        stack.reverse()
        out += bytes(stack)
        out += tail
        if next_code < 4096:
            prefix[next_code] = old
            suffix[next_code] = first[cur] if code < next_code else first[old]
            first[next_code] = first[old]
            next_code += 1
        old = code
    if expect is not None and len(out) != expect:
        raise ValueError("LZW-B: %d bytes, want %d" % (len(out), expect))
    return bytes(out)


# ------------------------------------------------------------ TM35 geometry B

_QUAD = {"1": (0, 0), "2": (0, 1), "3": (1, 0), "4": (1, 1)}  # (east, north)


def sheet_corner_b(code):
    row = "KLMNPQRSTUVWX".find(code[0])
    if row < 0:
        raise ValueError(code)
    e = -76000 + 192000 * (int(code[1]) - 2)
    n = 6570000 + 96000 * row
    w, h = 192000, 96000
    for ch in code[2:]:
        de, dn = _QUAD[ch]
        w, h = w // 2, h // 2
        e, n = e + de * w, n + dn * h
    return e, n, w, h


# ------------------------------------------------------------ TIFF reader B

def read_ifd_b(path):
    with open(path, "rb") as fh:
        head = fh.read()
    if hashlib.sha256(head).hexdigest() != HEADER_SHA256:
        raise SystemExit("header SHA-256 mismatch")
    bo, magic, ifd = struct.unpack_from("<2sHI", head, 0)
    if bo != b"II" or magic != 42:
        raise SystemExit("not a little-endian classic TIFF")
    (n,) = struct.unpack_from("<H", head, ifd)
    ent = {}
    for k in range(n):
        tag, typ, cnt = struct.unpack_from("<HHI", head, ifd + 2 + 12 * k)
        ent[tag] = (typ, cnt, ifd + 2 + 12 * k + 8)

    def get(tag):
        typ, cnt, p = ent[tag]
        fmt, size = {3: ("H", 2), 4: ("I", 4), 12: ("d", 8)}[typ]
        if cnt * size > 4:
            (p,) = struct.unpack_from("<I", head, p)
        return list(struct.unpack_from("<%d%s" % (cnt, fmt), head, p))

    g = {"W": get(256)[0], "H": get(257)[0], "bps": get(258)[0], "comp": get(259)[0],
         "pred": get(317)[0], "tw": get(322)[0], "th": get(323)[0],
         "fmt": get(339)[0], "scale": get(33550), "tie": get(33922),
         "offs": get(324), "cnts": get(325)}
    if (g["bps"], g["comp"], g["pred"], g["tw"], g["th"], g["fmt"]) != (16, 5, 1, TS, TS, 1):
        raise SystemExit("unexpected TIFF layout")
    if g["scale"][:2] != [16.0, 16.0]:
        raise SystemExit("unexpected pixel size")
    return g


# ------------------------------------------------------------ verification

def load_runs(dl):
    runs = []
    with open(os.path.join(dl, "plan.tsv")) as fh:
        for ln in fh:
            name, start, end = ln.split()
            runs.append((name, int(start), int(end)))
    return runs


def raw_tile(dl, g, runs, idx):
    off, cnt = g["offs"][idx], g["cnts"][idx]
    for name, start, end in runs:
        if start <= off and off + cnt - 1 <= end:
            with open(os.path.join(dl, "runs", name), "rb") as fh:
                fh.seek(off - start)
                data = fh.read(cnt)
            if len(data) == cnt:
                return data
    raise SystemExit("tile %d not covered by any downloaded run" % idx)


def verify_sheet(args):
    dl, root, g, runs, row = args
    code = row["tm35_sheet_1_50000"]
    e, n, w, h = sheet_corner_b(code)
    nx, ny = w // 16, h // 16
    x0 = int((e - g["tie"][3]) // 16)
    y0 = int((g["tie"][4] - (n + h)) // 16)
    errs = []
    if [row["e_min"], row["n_min"]] != [e, n] or row["pixel_window_x0_y0"] != [x0, y0]:
        errs.append("%s: geometry mismatch" % code)
    if row["sample_shape"] != [ny, nx]:
        errs.append("%s: shape mismatch" % code)
    tpr = (g["W"] + TS - 1) // TS
    c0, c1 = x0 // TS, (x0 + nx - 1) // TS
    path = os.path.join(root, row["sample_path"])
    hist = collections.Counter()
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        for tr in range(y0 // TS, (y0 + ny - 1) // TS + 1):
            tiles = [lzw_decode_b(raw_tile(dl, g, runs, tr * tpr + c), TS * TS * 2)
                     for c in range(c0, c1 + 1)]
            lo = (x0 - c0 * TS) * 2
            for y in range(max(y0, tr * TS), min(y0 + ny, (tr + 1) * TS)):
                yy = (y - tr * TS) * TS * 2
                line = b"".join(t[yy: yy + TS * 2] for t in tiles)[lo: lo + nx * 2]
                got = fh.read(nx * 2)
                if got != line:
                    errs.append("%s: row %d differs from re-decoded source" % (code, y - y0))
                    return code, errs, hist, None
                sha.update(got)
                a = array("H")
                a.frombytes(got)
                if sys.byteorder != "little":
                    a.byteswap()
                hist.update(a)
        if fh.read(1):
            errs.append("%s: trailing bytes" % code)
    return code, errs, hist, sha.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    dl, root = a.downloads, a.data_root
    g = read_ifd_b(os.path.join(dl, "header_0_131071.bin"))
    runs = load_runs(dl)
    with open(os.path.join(HERE, "sheets.tsv")) as fh:
        pinned = [ln.split("\t")[0] for ln in fh.read().splitlines()[1:] if ln]
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        rows = [json.loads(ln) for ln in fh if ln.strip()]
    errs = []
    if sorted(r["tm35_sheet_1_50000"] for r in rows) != sorted(pinned):
        errs.append("index sheets differ from sheets.tsv")
    if len(set(r["sha256"] for r in rows)) != len(rows):
        errs.append("duplicate samples")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(out_dir) if f.endswith(".bin"))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in rows):
        errs.append("sample files on disk differ from index")
    for r in rows:
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2}
        for k, v in want.items():
            if r.get(k) != v:
                errs.append("%s: index %s=%r" % (r["tm35_sheet_1_50000"], k, r.get(k)))
        if r["sample_size_bytes"] != os.path.getsize(os.path.join(root, r["sample_path"])) \
                or r["sample_size_bytes"] != 2 * r["value_count"]:
            errs.append("%s: size fields wrong" % r["tm35_sheet_1_50000"])
    by_code = {r["tm35_sheet_1_50000"]: r for r in rows}
    total = collections.Counter()
    with Pool(min(48, os.cpu_count() or 1)) as pool:
        for code, e, hist, sha in pool.imap_unordered(
                verify_sheet, [(dl, root, g, runs, r) for r in rows]):
            errs += e
            if sha is None:
                continue
            r = by_code[code]
            nv = r["value_count"]
            if sha != r["sha256"]:
                errs.append("%s: sha256 mismatch" % code)
            if sum(hist.values()) != nv:
                errs.append("%s: value count mismatch" % code)
            if hist.get(NOT_FORESTRY_LAND, 0) != r["count_not_forestry_land_32767"] or \
                    hist.get(NO_IMAGERY, 0) != r["count_no_imagery_32766"] or \
                    hist.get(0, 0) != r["count_zero"] or len(hist) != r["distinct_values"]:
                errs.append("%s: recounted sentinel/zero/distinct counts differ from index" % code)
            valid = [v for v in hist if v < NO_IMAGERY]
            if not valid or max(valid) != r["valid_max"]:
                errs.append("%s: valid_max mismatch" % code)
            stray = [v for v in hist if VALID_MAX < v < NO_IMAGERY]
            if stray:
                errs.append("%s: values above %d that are not sentinels: %s" % (code, VALID_MAX, stray[:5]))
            top_v, top_n = hist.most_common(1)[0]
            if top_n >= 0.80 * nv:
                errs.append("%s: value %d covers %.1f%% (>= 80%%)" % (code, top_v, 100.0 * top_n / nv))
            if len(hist) < 1000:
                errs.append("%s: degenerate (%d distinct values)" % (code, len(hist)))
            if sum(hist[v] for v in valid) < 0.25 * nv:
                errs.append("%s: fewer than 25%% valid forestry-land pixels" % code)
            total.update(hist)
            print("verified %s sha=%s 32767=%.3f 32766=%d zero=%.3f max_valid=%d distinct=%d" % (
                code, sha[:12], hist.get(NOT_FORESTRY_LAND, 0) / nv, hist.get(NO_IMAGERY, 0),
                hist.get(0, 0) / nv, max(valid), len(hist)), flush=True)
    with open(a.manifest, "rb") as fh:
        man = tomllib.load(fh)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        errs.append("manifest series missing")
    else:
        tot = sum(r["sample_size_bytes"] for r in rows)
        if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != tot:
            errs.append("manifest totals %d/%d != realized %d/%d" % (
                ser[0]["sample_count"], ser[0]["total_size_bytes"], len(rows), tot))
    if errs:
        for e in errs:
            print("ERROR", e)
        raise SystemExit("verify FAILED (%d errors)" % len(errs))
    nv = sum(total.values())
    print("verify ok samples=%d values=%d 32767_share=%.4f 32766=%d zero_share=%.4f distinct=%d" % (
        len(rows), nv, total.get(NOT_FORESTRY_LAND, 0) / nv, total.get(NO_IMAGERY, 0),
        total.get(0, 0) / nv, len(total)))


if __name__ == "__main__":
    main()
