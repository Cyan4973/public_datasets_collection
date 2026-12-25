#!/usr/bin/env python3
"""Independent verifier for usaspending_usda_assistance_federal_action_obligation_cents_i64.

Re-derives every sample without the build code path: own ZIP end-of-central-
directory / ZIP64 / local-header parse, raw zlib inflate with CRC-32 and length
checks, latin-1 text decoding (the build uses UTF-8), header located by column
name, and a string-arithmetic cents parser (no Decimal). Then compares bytes,
index fields, missing/malformed/filter counts, degeneracy and manifest totals.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import re
import struct
import sys
import tempfile
import tomllib
import zlib
from multiprocessing import Pool

DATASET_ID = "usaspending_usda_assistance_federal_action_obligation_cents_i64"
SERIES_ID = "assistance_federal_action_obligation_cents_i64"
KEEP = {"02", "03", "04", "05", "06", "10", "11", "F001", "F002", "F006", "F007", "F010"}
DROP = {"07", "08", "09", "F003", "F004", "F009", "-1"}
# description published alongside each non-legacy code (checked per row)
CODE_DESC = {"F001": "GRANT", "F002": "COOPERATIVE AGREEMENT", "F003": "DIRECT LOAN",
             "F004": "LOAN GUARANTEE", "F006": "DIRECT PAYMENT FOR SPECIFIED USE",
             "F007": "DIRECT PAYMENT WITH UNRESTRICTED USE",
             "F009": "SALE, EXCHANGE, OR DONATION OF PROPERTY AND GOODS",
             "F010": "OTHER FINANCIAL ASSISTANCE", "-1": "NOT SPECIFIED"}
INT64_MIN, INT64_MAX = -(1 << 63), (1 << 63) - 1
TWO31 = 1 << 31


def fail(msg):
    raise SystemExit("FATAL: " + msg)


# ------------------------------------------------------------------ ZIP reader

def zip_entries(path):
    """Yield (name, method, crc, csize, usize, data_offset) from the central dir."""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        tail_len = min(size, 65536 + 22)
        fh.seek(size - tail_len)
        tail = fh.read(tail_len)
        pos = tail.rfind(b"PK\x05\x06")
        if pos < 0:
            fail("%s: no end-of-central-directory record" % path)
        (_, _, _, _, n_total, cd_size, cd_off, _) = struct.unpack("<4sHHHHIIH", tail[pos:pos + 22])
        loc = tail.rfind(b"PK\x06\x07", 0, pos)
        if loc >= 0 and (n_total == 0xFFFF or cd_off == 0xFFFFFFFF or cd_size == 0xFFFFFFFF):
            _, _, eocd64_off, _ = struct.unpack("<4sIQI", tail[loc:loc + 20])
            fh.seek(eocd64_off)
            rec = fh.read(56)
            if rec[:4] != b"PK\x06\x06":
                fail("%s: bad ZIP64 EOCD" % path)
            n_total, cd_size, cd_off = struct.unpack("<QQQ", rec[32:56])
        fh.seek(cd_off)
        cd = fh.read(cd_size)
        entries = []
        p = 0
        for _ in range(n_total):
            if cd[p:p + 4] != b"PK\x01\x02":
                fail("%s: bad central directory entry" % path)
            (method, crc, csize, usize, nlen, xlen, clen, lho) = (
                struct.unpack("<H", cd[p + 10:p + 12])[0],
                *struct.unpack("<III", cd[p + 16:p + 28]),
                *struct.unpack("<HHH", cd[p + 28:p + 34]),
                struct.unpack("<I", cd[p + 42:p + 46])[0])
            name = cd[p + 46:p + 46 + nlen].decode("utf-8")
            extra = cd[p + 46 + nlen:p + 46 + nlen + xlen]
            q = 0
            while q + 4 <= len(extra):
                hid, hlen = struct.unpack("<HH", extra[q:q + 4])
                body = extra[q + 4:q + 4 + hlen]
                if hid == 1:
                    b = 0
                    if usize == 0xFFFFFFFF:
                        usize = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                    if csize == 0xFFFFFFFF:
                        csize = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                    if lho == 0xFFFFFFFF:
                        lho = struct.unpack("<Q", body[b:b + 8])[0]; b += 8
                q += 4 + hlen
            p += 46 + nlen + xlen + clen
            fh.seek(lho)
            lh = fh.read(30)
            if lh[:4] != b"PK\x03\x04":
                fail("%s: bad local header for %s" % (path, name))
            ln, lx = struct.unpack("<HH", lh[26:30])
            entries.append((name, method, crc, csize, usize, lho + 30 + ln + lx))
    return entries


class InflateReader(io.RawIOBase):
    def __init__(self, path, method, crc, csize, usize, offset):
        self.fh = open(path, "rb")
        self.fh.seek(offset)
        self.left = csize
        self.method = method
        self.d = zlib.decompressobj(-15) if method == 8 else None
        if method not in (0, 8):
            fail("unsupported compression method %d" % method)
        self.buf = b""
        self.crc = 0
        self.n = 0
        self.want_crc, self.want_n = crc, usize
        self.eof = False

    def readable(self):
        return True

    def _fill(self):
        while not self.buf and not self.eof:
            chunk = self.fh.read(min(self.left, 1 << 20)) if self.left else b""
            self.left -= len(chunk)
            if self.method == 8:
                out = self.d.decompress(chunk) if chunk else self.d.flush()
            else:
                out = chunk
            if not chunk and not out:
                self.eof = True
                if self.n != self.want_n or (self.crc & 0xFFFFFFFF) != self.want_crc:
                    fail("member inflate length/CRC mismatch (%d/%d)" % (self.n, self.want_n))
                break
            self.crc = zlib.crc32(out, self.crc)
            self.n += len(out)
            self.buf = out

    def readinto(self, b):
        self._fill()
        k = min(len(b), len(self.buf))
        b[:k] = self.buf[:k]
        self.buf = self.buf[k:]
        return k

    def close(self):
        self.fh.close()
        super().close()


# ------------------------------------------------------------------ parsing

def cents(tok):
    """Plain decimal text -> int cents by string arithmetic; None if invalid."""
    neg = tok.startswith("-")
    body = tok[1:] if neg else tok
    if "." in body:
        ip, fp = body.split(".", 1)
        if not fp:
            return None
    else:
        ip, fp = body, ""
    if not ip or not ip.isdigit() or not ip.isascii() or (fp and not (fp.isdigit() and fp.isascii())):
        return None
    fp = fp.rstrip("0")
    if len(fp) > 2:
        return None
    v = int(ip) * 100 + (int(fp.ljust(2, "0")) if fp else 0)
    v = -v if neg else v
    if v < INT64_MIN or v > INT64_MAX:
        return None
    return v


def rederive(path, fy):
    pat = re.compile(r"FY%d_012_Assistance_Full_[0-9]{8}_([0-9]+)\.csv\Z" % fy)
    ents = []
    for e in zip_entries(path):
        m = pat.match(e[0])
        if not m:
            fail("FY%d: unexpected member %s" % (fy, e[0]))
        ents.append((int(m.group(1)), e))
    ents.sort()
    if [k for k, _ in ents] != list(range(1, len(ents) + 1)):
        fail("FY%d: part numbers not 1..n" % fy)
    vals = []
    c = {"data_rows": 0, "malformed": 0, "blank": 0, "normalized": 0, "missing": 0, "codes": {}}
    for _, e in ents:
        raw = io.BufferedReader(InflateReader(path, *e[1:]), 1 << 20)
        txt = io.TextIOWrapper(raw, encoding="latin-1", newline="")
        rd = csv.reader(txt)
        hdr = next(rd)
        if len(hdr) != 116:
            fail("FY%d %s: header has %d columns" % (fy, e[0], len(hdr)))
        ia, it = hdr.index("federal_action_obligation"), hdr.index("assistance_type_code")
        idesc = hdr.index("assistance_type_description")
        for row in rd:
            c["data_rows"] += 1
            if len(row) != 116:
                c["malformed"] += 1
                continue
            code = row[it].strip()
            if not code:
                c["blank"] += 1
                continue
            if len(code) == 1 and code.isdigit():
                code = "0" + code
                c["normalized"] += 1
            if code not in KEEP and code not in DROP:
                fail("FY%d: unknown assistance_type_code %r" % (fy, code))
            if code in CODE_DESC and row[idesc].strip().upper() != CODE_DESC[code]:
                fail("FY%d: code %r has description %r" % (fy, code, row[idesc]))
            c["codes"][code] = c["codes"].get(code, 0) + 1
            if code in DROP:
                continue
            tok = row[ia].strip()
            if not tok:
                c["missing"] += 1
                continue
            v = cents(tok)
            if v is None:
                fail("FY%d: invalid amount token %r" % (fy, tok))
            vals.append(v)
        raw.close()
    return vals, c


def verify_one(job):
    row, downloads, data_root = job
    fy = row["fiscal_year"]
    prov = json.load(open(os.path.join(downloads, "provenance", "FY%d.json" % fy)))
    zpath = os.path.join(downloads, prov["file_name"])
    h = hashlib.sha256()
    with open(zpath, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 22), b""):
            h.update(b)
    if h.hexdigest() != prov["sha256"] or row["source_sha256"] != prov["sha256"]:
        fail("FY%d: archive sha256 mismatch" % fy)
    if row["source_zip"] != prov["file_name"]:
        fail("FY%d: index source_zip differs from provenance" % fy)
    vals, c = rederive(zpath, fy)
    sample = os.path.join(data_root, row["sample_path"])
    data = open(sample, "rb").read()
    n = len(vals)
    if len(data) != 8 * n or row["value_count"] != n or row["sample_size_bytes"] != 8 * n:
        fail("FY%d: value count mismatch file=%d rederived=%d index=%d"
             % (fy, len(data) // 8, n, row["value_count"]))
    stored = struct.unpack("<%dq" % n, data)
    if list(stored) != vals:
        k = next(i for i in range(n) if stored[i] != vals[i])
        fail("FY%d: value mismatch at %d stored=%d rederived=%d" % (fy, k, stored[k], vals[k]))
    kept_type = sum(c["codes"].get(k, 0) for k in KEEP)
    checks = {
        "data_rows": c["data_rows"], "malformed_rows": c["malformed"],
        "blank_code_rows": c["blank"], "normalized_code_rows": c["normalized"],
        "missing_amount_rows": c["missing"], "code_counts": dict(sorted(c["codes"].items())),
        "min": min(vals), "max": max(vals),
        "negative_count": sum(1 for v in vals if v < 0),
        "zero_count": sum(1 for v in vals if v == 0),
        "abs_ge_2p31_count": sum(1 for v in vals if v >= TWO31 or v < -TWO31),
    }
    for k, v in checks.items():
        if row.get(k) != v:
            fail("FY%d: index %s=%r but rederived %r" % (fy, k, row.get(k), v))
    if c["malformed"] > 1e-4 * c["data_rows"]:
        fail("FY%d: malformed rows above 0.01%%" % fy)
    if c["missing"] > 0.01 * max(kept_type, 1):
        fail("FY%d: missing amounts above 1%%" % fy)
    distinct = len(set(vals))
    top = max(_counts(vals).values())
    if n < 1000 or distinct < 500 or top > 0.5 * n:
        fail("FY%d: degenerate sample n=%d distinct=%d top_fill=%d" % (fy, n, distinct, top))
    print("FY%d ok values=%d distinct=%d neg=%.2f%% zero=%.2f%% abs>=2^31=%d top_fill=%.2f%% "
          "dropped(07/08/09/F003/F004/F009/-1)=%d blank_code=%d"
          % (fy, n, distinct, 100.0 * checks["negative_count"] / n,
             100.0 * checks["zero_count"] / n, checks["abs_ge_2p31_count"], 100.0 * top / n,
             sum(c["codes"].get(k, 0) for k in DROP), c["blank"]), flush=True)
    assert len(KEEP & DROP) == 0
    return fy, n, checks["negative_count"], checks["abs_ge_2p31_count"]


def _counts(vals):
    d = {}
    for v in vals:
        d[v] = d.get(v, 0) + 1
    return d


def selftest():
    for tok, want in (("1", 100), ("-0.58", -58), ("12.5", 1250), ("1.000", 100),
                      ("102000000.00", 10200000000), ("0.00", 0), ("-7.70", -770)):
        assert cents(tok) == want, (tok, cents(tok))
    for tok in ("1.001", "1e5", "", "-", "1.", ".5", "+1", "1,0", "١"):
        assert cents(tok) is None, tok
    import zipfile
    with tempfile.TemporaryDirectory() as td:
        zp = os.path.join(td, "t.zip")
        payload = {"a.csv": b"x" * 100000 + b"\r\nend", "b.csv": b"hello"}
        with zipfile.ZipFile(zp, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for k, v in payload.items():
                zf.writestr(k, v)
        for e in zip_entries(zp):
            r = io.BufferedReader(InflateReader(zp, *e[1:]))
            assert r.read() == payload[e[0]], e[0]
            r.close()
    print("verify selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--resources")
    ap.add_argument("--downloads")
    ap.add_argument("--samples-dir")
    ap.add_argument("--index")
    ap.add_argument("--manifest")
    ap.add_argument("--data-root")
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()
    selftest()
    if a.selftest:
        return
    fys = []
    for line in open(a.resources):
        col = line.split("\t")[0].strip()
        if col and col != "fiscal_year":
            fys.append(int(col))
    rows = [json.loads(l) for l in open(a.index) if l.strip()]
    if sorted(r["fiscal_year"] for r in rows) != sorted(fys) or len(rows) != len(fys):
        fail("index fiscal years %r != resources %r" % ([r["fiscal_year"] for r in rows], fys))
    for r in rows:
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                "bit_width": 64, "endianness": "little", "element_size_bytes": 8,
                "sample_path": "samples/%s/%s/fy%d.bin" % (DATASET_ID, SERIES_ID, r["fiscal_year"])}
        for k, v in want.items():
            if r.get(k) != v:
                fail("FY%d: index %s=%r expected %r" % (r["fiscal_year"], k, r.get(k), v))
    on_disk = sorted(os.listdir(os.path.join(a.samples_dir, SERIES_ID)))
    if on_disk != sorted("fy%d.bin" % fy for fy in fys):
        fail("unexpected sample files %r" % on_disk)
    jobs = [(r, a.downloads, a.data_root) for r in rows]
    with Pool(max(1, min(a.jobs, len(jobs)))) as pool:
        res = pool.map(verify_one, jobs, chunksize=1)
    tot_n = sum(r[1] for r in res)
    tot_neg = sum(r[2] for r in res)
    tot_big = sum(r[3] for r in res)
    no_neg = [r[0] for r in res if r[2] == 0]
    no_big = [r[0] for r in res if r[3] == 0]
    print("years_without_negatives=%s years_without_abs_ge_2p31=%s" % (no_neg, no_big))
    if tot_neg == 0 or tot_big == 0:
        fail("series lacks negatives (%d) or |value|>=2^31 (%d)" % (tot_neg, tot_big))
    m = tomllib.load(open(a.manifest, "rb"))
    ser = [s for s in m["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series entry missing")
    tot_bytes = 8 * tot_n
    if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != tot_bytes:
        fail("manifest sample_count/total_size_bytes %d/%d != realized %d/%d"
             % (ser[0]["sample_count"], ser[0]["total_size_bytes"], len(rows), tot_bytes))
    print("verify ok samples=%d values=%d bytes=%d negatives=%d abs_ge_2p31=%d"
          % (len(rows), tot_n, tot_bytes, tot_neg, tot_big))


if __name__ == "__main__":
    main()
