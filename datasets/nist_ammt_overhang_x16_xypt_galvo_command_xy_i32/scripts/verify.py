#!/usr/bin/env python3
"""Independent re-derivation and checks for the commanded galvo X/Y samples.

Usage: verify.py DATA_ROOT RECIPE_DIR

Does not import build.py or xypt_member.py.  It re-implements the selection
rule from members.tsv (and compares it with the hard-coded expected layer
list), re-reads every trimmed member (own local-header parse, one-shot zlib
inflate, CRC-32 and size check), re-parses each line with plain byte-string
operations (split on ', ', partition on '.', digit and length checks: exactly
6 fraction digits, int32 range), and requires every sample file to be
byte-identical to the re-derived little-endian int32 column.  It also checks
the index (fields, sizes, sha256, min/max), the exact sample set, the manifest
sample_count/total_size_bytes per series, and rejects constant, degenerate or
duplicate samples.
"""

import array
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "nist_ammt_overhang_x16_xypt_galvo_command_xy_i32"
SERIES = {"galvo_command_x_nm_i32": 0, "galvo_command_y_nm_i32": 1}
K = 50
EXPECTED_LAYERS = [1, 6, 11, 16, 23, 31, 36, 41, 46, 51, 56, 61, 66, 71, 76, 81, 86, 91, 96, 101,
                   106, 111, 116, 121, 126, 130, 135, 140, 145, 150, 155, 160, 165, 170, 175, 180,
                   185, 190, 195, 200, 205, 210, 215, 220, 225, 230, 235, 240, 245, 250]
DIGITS = frozenset(b"0123456789")
INT32_MIN, INT32_MAX = -2 ** 31, 2 ** 31 - 1


def fail(msg):
    raise SystemExit("VERIFY FAILED: " + msg)


def load_selection(recipe_dir):
    with open(os.path.join(recipe_dir, "members.tsv")) as f:
        head = f.readline().rstrip("\n").split("\t")
        rows = [dict(zip(head, ln.rstrip("\n").split("\t"))) for ln in f if ln.strip()]
    rows.sort(key=lambda r: int(r["layer"]))
    if [int(r["layer"]) for r in rows] != list(range(1, 251)):
        fail("members.tsv layers are not 1..250")
    uniq, crcs = [], set()
    for r in rows:
        if r["crc32"] not in crcs:
            crcs.add(r["crc32"])
            uniq.append(r)
    dropped = sorted({int(r["layer"]) for r in rows} - {int(r["layer"]) for r in uniq})
    if dropped != [20, 22, 24, 25, 26]:
        fail("unexpected CRC duplicate set %r" % dropped)
    n = len(uniq)
    sel = [uniq[(2 * i * (n - 1) + K - 1) // (2 * (K - 1))] for i in range(K)]
    if [int(r["layer"]) for r in sel] != EXPECTED_LAYERS:
        fail("re-derived selection differs from the expected layer list")
    return sel


def token_nm(tok):
    neg = tok[:1] == b"-"
    body = tok[1:] if neg else tok
    ip, dot, fp = body.partition(b".")
    if dot != b"." or len(fp) != 6 or not ip or not set(ip) <= DIGITS or not set(fp) <= DIGITS:
        fail("token %r is not -?DIGITS.DDDDDD" % tok[:40])
    v = int(ip) * 1000000 + int(fp)
    v = -v if neg else v
    if v < INT32_MIN or v > INT32_MAX:
        fail("value %d overflows int32" % v)
    return v


def inflate_member(path, row):
    with open(path, "rb") as f:
        buf = f.read()
    sig, _v, flags, method, _t, _d, crc, cs, us, nl, el = struct.unpack_from("<IHHHHHIIIHH", buf, 0)
    if sig != 0x04034B50 or method != 8 or flags & 9:
        fail("%s: bad local header" % path)
    if buf[30:30 + nl].decode() != row["member_name"]:
        fail("%s: member name mismatch" % path)
    if cs != int(row["compressed_size"]) or len(buf) != 30 + nl + el + cs:
        fail("%s: compressed size mismatch" % path)
    text = zlib.decompress(buf[30 + nl + el:], -15)
    if len(text) != int(row["uncompressed_size"]) or len(text) != us:
        fail("%s: uncompressed size mismatch" % path)
    c = zlib.crc32(text)
    if "%08x" % c != row["crc32"] or c != crc:
        fail("%s: CRC-32 mismatch" % path)
    return text


def derive_columns(text):
    if not text.endswith(b"\r\n"):
        fail("text does not end with CRLF")
    xs, ys = [], []
    for line in text[:-2].split(b"\r\n"):
        parts = line.split(b", ")
        if len(parts) != 4:
            fail("line %r does not have 4 fields" % line[:80])
        xs.append(token_nm(parts[0]))
        ys.append(token_nm(parts[1]))
        token_nm(parts[2])
        token_nm(parts[3])
    return xs, ys


def main(argv):
    data_root, recipe_dir = argv[1], argv[2]
    sel = load_selection(recipe_dir)
    member_dir = os.path.join(data_root, "downloads", DATASET_ID, "members")
    with open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")) as f:
        index = [json.loads(ln) for ln in f if ln.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")
    expected = {}
    for sid in SERIES:
        for r in sel:
            expected["samples/%s/%s/L%04d.bin" % (DATASET_ID, sid, int(r["layer"]))] = (sid, r)
    if set(by_path) != set(expected):
        fail("index sample set differs from the pinned selection")
    on_disk = set()
    for sid in SERIES:
        d = os.path.join(data_root, "samples", DATASET_ID, sid)
        on_disk |= {"samples/%s/%s/%s" % (DATASET_ID, sid, n) for n in os.listdir(d)}
    if on_disk != set(expected):
        fail("sample directories hold %d files, expected exactly %d" % (len(on_disk), len(expected)))

    totals = {sid: [0, 0] for sid in SERIES}
    digests = set()
    for r in sel:
        layer = int(r["layer"])
        text = inflate_member(os.path.join(member_dir, "XYPT_L%04d.member" % layer), r)
        cols = derive_columns(text)
        del text
        for sid, col in SERIES.items():
            vals = cols[col]
            rel = "samples/%s/%s/L%04d.bin" % (DATASET_ID, sid, layer)
            raw = struct.pack("<%di" % len(vals), *vals)
            with open(os.path.join(data_root, rel), "rb") as f:
                if f.read() != raw:
                    fail("%s differs from the re-derived column" % rel)
            ir = by_path[rel]
            checks = {
                "dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "int", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(raw),
                "value_count": len(vals), "layer": layer, "source_crc32": r["crc32"],
                "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(raw).hexdigest(),
            }
            for k, v in checks.items():
                if ir.get(k) != v:
                    fail("%s: index %s=%r, expected %r" % (rel, k, ir.get(k), v))
            # stored-dtype round trip for min/max
            back = array.array("i", raw)
            if sys.byteorder != "little":
                back.byteswap()
            if min(back) != ir["min"] or max(back) != ir["max"]:
                fail("%s: stored min/max mismatch" % rel)
            distinct = len(set(vals))
            if min(vals) == max(vals) or distinct < 100 or len(vals) < 1000:
                fail("%s is constant or degenerate" % rel)
            if ir["sha256"] in digests:
                fail("%s duplicates another sample" % rel)
            digests.add(ir["sha256"])
            totals[sid][0] += 1
            totals[sid][1] += len(raw)
            print("ok %s layer=%d values=%d distinct=%d range=[%d,%d]"
                  % (sid, layer, len(vals), distinct, min(vals), max(vals)), flush=True)

    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as f:
        man = tomllib.load(f)
    prim = {s["id"]: s for s in man["series"] if s.get("role") == "primary"}
    if set(prim) != set(SERIES):
        fail("manifest primary series %r != %r" % (sorted(prim), sorted(SERIES)))
    for sid, (count, size) in totals.items():
        if prim[sid]["sample_count"] != count or prim[sid]["total_size_bytes"] != size:
            fail("manifest %s sample_count/total_size_bytes (%s/%s) != realized (%d/%d)"
                 % (sid, prim[sid]["sample_count"], prim[sid]["total_size_bytes"], count, size))
        print("verify ok: %s samples=%d bytes=%d" % (sid, count, size))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
