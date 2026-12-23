#!/usr/bin/env python3
"""Independently re-derive and check the ENC_POS|1 int32 nm samples.

Independent of build.py: own local-header walk, a streaming inflate file
object read through io.TextIOWrapper + csv.reader, CRC-32 and size of the
whole inflated CSV against members.tsv, and decimal.Decimal conversion
(scaleb(6), must be integral) instead of regex/int digit arithmetic.  Same
missing-value policy as build: an empty or NaN ENC_POS|1 cell skips the row
(counted), more than 0.1% missing per experiment is fatal; any other
non-numeric, non-finite, sub-nanometre or out-of-int32 value is fatal.  CYCLE
must be strictly increasing.  The re-derived bytes must equal the sample file
byte for byte; index rows and manifest totals must match.

Usage: verify.py DATA_ROOT RECIPE_DIR
"""
import csv
import decimal
import hashlib
import io
import json
import os
import struct
import sys
import tomllib
import zlib

DATASET_ID = "kit_radar_dmc60h_sinumerik_edge_enc_pos_x_nm_i32"
SERIES_ID = "enc_pos_x_nm_i32"
COLUMN = "ENC_POS|1"
EXPECTED_KEEP = 31
EXPECTED_EXCLUDE = {"IM-01R-A03", "IM-01R-A04"}


class InflateReader(io.RawIOBase):
    """Read-only stream of the inflated member data; tracks CRC-32 and length."""

    def __init__(self, path, csize):
        self.f = open(path, "rb")
        hdr = self.f.read(30)
        sig, = struct.unpack_from("<I", hdr, 0)
        if sig != 0x04034B50:
            raise SystemExit("FATAL: %s: bad local header" % path)
        method, = struct.unpack_from("<H", hdr, 8)
        nlen, xlen = struct.unpack_from("<HH", hdr, 26)
        if method != 8:
            raise SystemExit("FATAL: %s: method %d" % (path, method))
        self.name = self.f.read(nlen).decode("utf-8", "replace")
        self.f.read(xlen)
        self.left = csize
        self.z = zlib.decompressobj(wbits=-zlib.MAX_WBITS)
        self.pending = b""
        self.crc = 0
        self.size = 0
        self.done = False

    def readable(self):
        return True

    def readinto(self, b):
        while not self.pending and not self.done:
            if self.left > 0:
                raw = self.f.read(min(1 << 21, self.left))
                if not raw:
                    raise SystemExit("FATAL: truncated member %s" % self.name)
                self.left -= len(raw)
                self.pending = self.z.decompress(raw)
            else:
                self.pending = self.z.flush()
                self.done = True
                if not self.z.eof:
                    raise SystemExit("FATAL: deflate stream incomplete in %s" % self.name)
                if self.f.read(1):
                    raise SystemExit("FATAL: trailing bytes after member data in %s" % self.name)
            self.crc = zlib.crc32(self.pending, self.crc)
            self.size += len(self.pending)
        n = min(len(b), len(self.pending))
        b[:n] = self.pending[:n]
        self.pending = self.pending[n:]
        return n

    def close(self):
        self.f.close()
        super().close()


def to_nm(tok):
    try:
        d = decimal.Decimal(tok)
    except decimal.InvalidOperation:
        raise SystemExit("FATAL: non-numeric ENC_POS|1 token %r" % tok)
    if not d.is_finite():
        raise SystemExit("FATAL: non-finite ENC_POS|1 token %r" % tok)
    if any(c not in "0123456789.-eE+" for c in tok) or tok.startswith("+"):
        raise SystemExit("FATAL: unexpected characters in token %r" % tok)
    nm = d.scaleb(6)
    if nm != nm.to_integral_value():
        raise SystemExit("FATAL: sub-nanometre ENC_POS|1 token %r" % tok)
    v = int(nm)
    if v < -2147483648 or v > 2147483647:
        raise SystemExit("FATAL: ENC_POS|1 token %r outside int32" % tok)
    return v


def rederive(path, pin):
    rd = InflateReader(path, pin["csize"])
    if rd.name != pin["name"]:
        raise SystemExit("FATAL: member name %r != pinned %r" % (rd.name, pin["name"]))
    text = io.TextIOWrapper(io.BufferedReader(rd, 1 << 20), encoding="ascii", newline="")
    reader = csv.reader(text)
    header = next(reader)
    if header.count(COLUMN) != 1 or header[0] != "CYCLE":
        raise SystemExit("FATAL: %s header lacks CYCLE/%s" % (pin["exp"], COLUMN))
    col = header.index(COLUMN)
    out = bytearray()
    pack = struct.Struct("<i").pack
    rows = missing = 0
    last = None
    gaps = 0
    distinct = set()
    for row in reader:
        if len(row) != len(header):
            raise SystemExit("FATAL: %s row %d has %d fields, header %d" % (pin["exp"], rows + 1, len(row), len(header)))
        rows += 1
        c = int(row[0])
        if last is not None and c <= last:
            raise SystemExit("FATAL: %s CYCLE not increasing at row %d" % (pin["exp"], rows))
        if last is not None and c > last + 1:
            gaps += 1
        last = c
        tok = row[col]
        if tok == "" or tok.lower() == "nan":
            missing += 1
            continue
        v = to_nm(tok)
        if len(distinct) < 100:
            distinct.add(v)
        out += pack(v)
    text.close()
    if rd.size != pin["usize"] or (rd.crc & 0xFFFFFFFF) != pin["crc"]:
        raise SystemExit("FATAL: %s inflated size/CRC mismatch" % pin["exp"])
    if missing * 1000 > rows:
        raise SystemExit("FATAL: %s has %d missing of %d rows (> 0.1%%)" % (pin["exp"], missing, rows))
    if len(out) // 4 < 1000 or len(distinct) < 100:
        raise SystemExit("FATAL: %s degenerate (%d values, >=%d distinct)" % (pin["exp"], len(out) // 4, len(distinct)))
    return bytes(out), rows, missing, gaps


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    pins = []
    with open(os.path.join(recipe_dir, "members.tsv"), encoding="utf-8") as f:
        head = f.readline().rstrip("\n").split("\t")
        for line in f:
            r = dict(zip(head, line.rstrip("\n").split("\t")))
            pins.append({"exp": r["experiment"], "name": r["member_name"], "crc": int(r["crc32"]),
                         "csize": int(r["compressed_size"]), "usize": int(r["uncompressed_size"]),
                         "status": r["status"]})
    keep = [p for p in pins if p["status"] == "keep"]
    excl = {p["exp"] for p in pins if p["status"] == "exclude"}
    if len(keep) != EXPECTED_KEEP or excl != EXPECTED_EXCLUDE or len(pins) != 33:
        raise SystemExit("FATAL: members.tsv selection changed")

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    with open(idx_path) as f:
        for line in f:
            row = json.loads(line)
            index[row["sample_path"]] = row
    sample_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(n for n in os.listdir(sample_dir))
    want = sorted(p["exp"] + ".bin" for p in keep)
    if on_disk != want:
        raise SystemExit("FATAL: sample files %s != expected %s" % (on_disk, want))
    if len(index) != len(want):
        raise SystemExit("FATAL: index has %d rows, expected %d" % (len(index), len(want)))

    total_bytes = total_values = 0
    counts = []
    hashes = set()
    for p in keep:
        rel = "samples/%s/%s/%s.bin" % (DATASET_ID, SERIES_ID, p["exp"])
        blob, rows, missing, gaps = rederive(
            os.path.join(data_root, "downloads", DATASET_ID, "members", p["exp"] + ".member"), p)
        with open(os.path.join(data_root, rel), "rb") as f:
            disk = f.read()
        if disk != blob:
            raise SystemExit("FATAL: %s differs from independent re-derivation" % rel)
        sha = hashlib.sha256(blob).hexdigest()
        if sha in hashes:
            raise SystemExit("FATAL: duplicate sample content %s" % rel)
        hashes.add(sha)
        row = index.get(rel)
        if row is None:
            raise SystemExit("FATAL: %s missing from index" % rel)
        n = len(blob) // 4
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(blob),
                  "value_count": n, "rows": rows, "skipped_missing_rows": missing, "cycle_gaps": gaps,
                  "sha256": sha, "source_field": COLUMN}
        vals = struct.unpack("<%di" % n, blob)
        expect["min"], expect["max"] = min(vals), max(vals)
        for k, v in expect.items():
            if row.get(k) != v:
                raise SystemExit("FATAL: index %s field %s=%r, expected %r" % (rel, k, row.get(k), v))
        total_bytes += len(blob)
        total_values += n
        counts.append(n)
        print("ok %-12s values=%d missing=%d gaps=%d" % (p["exp"], n, missing, gaps), flush=True)

    counts.sort()
    median = counts[len(counts) // 2]
    if total_values < 10000 or median < 1000:
        raise SystemExit("FATAL: below floor (values=%d median=%d)" % (total_values, median))
    if total_bytes > 1_000_000_000:
        raise SystemExit("FATAL: primary output above 1 GB")
    man = tomllib.load(open(os.path.join(recipe_dir, "manifest.toml"), "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1 or ser[0]["sample_count"] != len(keep) or ser[0]["total_size_bytes"] != total_bytes:
        raise SystemExit("FATAL: manifest sample_count/total_size_bytes (%s/%s) != realized (%d/%d)"
                         % (ser[0].get("sample_count") if ser else None,
                            ser[0].get("total_size_bytes") if ser else None, len(keep), total_bytes))
    print("verify ok: samples=%d values=%d bytes=%d median=%d" % (len(keep), total_values, total_bytes, median))


if __name__ == "__main__":
    main()
