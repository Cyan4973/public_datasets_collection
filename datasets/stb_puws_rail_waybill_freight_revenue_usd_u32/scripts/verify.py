#!/usr/bin/env python3
"""Independent re-derivation and checks for stb_puws_rail_waybill_freight_revenue_usd_u32.

Does not import puws.py. Re-reads each pinned record member with a
fixed-stride reader (249-byte CRLF records; any trailing remainder may only
contain 0x1A/CR/LF), slices cols 55-63, applies the same missing-value policy
(blank or malformed revenue dropped and counted, at most max(10, 0.01%) per year),
re-encodes with struct '<I', and compares byte-for-byte with each sample.
Also checks the index rows, the download sha256 ledger, the manifest totals,
and rejects degenerate samples.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
import zipfile

DATASET_ID = "stb_puws_rail_waybill_freight_revenue_usd_u32"
SERIES_ID = "freight_revenue_usd_u32"
STRIDE = 249
CHUNK = STRIDE * 8192
errors = []


def err(msg):
    errors.append(msg)
    print("verify: ERROR " + msg, file=sys.stderr, flush=True)


def resources(recipe_dir):
    with open(os.path.join(recipe_dir, "resources.tsv"), encoding="utf-8") as fh:
        lines = [ln.rstrip("\n").split("\t") for ln in fh if ln.strip()]
    head = lines[0]
    return [dict(zip(head, r)) for r in lines[1:]]


def derive(zpath, member, crc_hex, size):
    with zipfile.ZipFile(zpath) as zf:
        info = zf.getinfo(member)
        if info.file_size != size or "%08x" % info.CRC != crc_hex:
            raise ValueError("member pin mismatch in %s" % zpath)
        vals = []
        blank = 0
        malformed = 0
        stcc_ok = 0
        nrec = 0
        buf = b""
        with zf.open(info) as fh:
            while True:
                chunk = fh.read(CHUNK)
                if not chunk:
                    break
                buf += chunk
                usable = len(buf) - len(buf) % STRIDE
                for off in range(0, usable, STRIDE):
                    if buf[off + 247:off + 249] != b"\r\n":
                        raise ValueError("record %d not CRLF-terminated at 247 in %s" % (nrec, zpath))
                    st5 = buf[off + 35:off + 40]
                    if st5.isdigit() and st5[:1] in (b"0", b"1", b"2", b"3", b"4"):
                        stcc_ok += 1
                    f = buf[off + 54:off + 63]
                    s = f.lstrip(b" ")
                    nrec += 1
                    if not s:
                        blank += 1
                        continue
                    if not s.isdigit():
                        malformed += 1
                        continue
                    vals.append(int(s))
                buf = buf[usable:]
        if stcc_ok < 0.99 * nrec:
            raise ValueError("STCC alignment check failed (%d of %d) in %s" % (stcc_ok, nrec, zpath))
        if buf.strip(b"\x1a\r\n"):
            raise ValueError("unexpected trailing bytes %r in %s" % (buf[:40], zpath))
    return vals, nrec, blank, malformed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    root = args.data_root
    recipe_dir = os.path.dirname(os.path.abspath(args.manifest))
    dl = os.path.join(root, "downloads", DATASET_ID)
    res = resources(recipe_dir)
    if len(res) != 29:
        err("resources.tsv has %d rows, expected 29" % len(res))
    ledger = {}
    with open(os.path.join(dl, "zip_sha256.tsv"), encoding="utf-8") as fh:
        next(fh)
        for ln in fh:
            f = ln.rstrip("\n").split("\t")
            ledger[f[0]] = f
    with open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"), encoding="utf-8") as fh:
        index = [json.loads(ln) for ln in fh if ln.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(index) != len(res) or len(by_path) != len(res):
        err("index has %d rows, expected %d" % (len(index), len(res)))
    sample_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    want_files = sorted("%s.bin" % r["year"] for r in res)
    if sorted(os.listdir(sample_dir)) != want_files:
        err("sample directory content differs from the 29 expected year files")
    total_bytes = total_vals = 0
    all_big = 0
    counts = []
    for r in res:
        y = r["year"]
        zpath = os.path.join(dl, r["zip_name"])
        rel = "samples/%s/%s/%s.bin" % (DATASET_ID, SERIES_ID, y)
        row = by_path.get(rel)
        if row is None:
            err("no index row for %s" % rel)
            continue
        with open(zpath, "rb") as fh:
            zsha = hashlib.file_digest(fh, "sha256").hexdigest()
        if y not in ledger or ledger[y][3] != zsha:
            err("%s zip sha256 %s disagrees with download ledger" % (y, zsha))
        try:
            vals, nrec, blank, malformed = derive(zpath, r["member"], r["member_crc32"], int(r["member_bytes"]))
        except Exception as exc:  # noqa: BLE001
            err("%s: %s" % (y, exc))
            continue
        if nrec != int(r["expected_records"]):
            err("%s: %d records != pin %s" % (y, nrec, r["expected_records"]))
        exp = struct.pack("<%dI" % len(vals), *vals)
        with open(os.path.join(root, rel), "rb") as fh:
            got = fh.read()
        if got != exp:
            err("%s bytes differ from independent re-derivation" % rel)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(exp), "value_count": len(vals), "data_year": int(y),
                "source_records": nrec, "blank_revenue_dropped": blank,
                "malformed_revenue_dropped": malformed, "zero_revenue_kept": vals.count(0),
                "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(exp).hexdigest()}
        for k, v in want.items():
            if row.get(k) != v:
                err("%s index %s=%r expected %r" % (rel, k, row.get(k), v))
        n = len(vals)
        freq = {}
        for v in vals:
            freq[v] = freq.get(v, 0) + 1
        top = max(freq.values())
        big = sum(1 for v in vals if v > 0xFFFF)
        if n < 100000:
            err("%s has only %d values" % (rel, n))
        if len(freq) < 5000:
            err("%s has only %d distinct values" % (rel, len(freq)))
        if top / n >= 0.05:
            err("%s dominated by one value (%.2f%%)" % (rel, 100.0 * top / n))
        if big / n < 0.005:
            err("%s only %.3f%% values above 65535 (width honesty)" % (rel, 100.0 * big / n))
        if blank + malformed > max(10, nrec // 10000):
            err("%s: %d blank + %d malformed revenue fields exceed the trace tolerance" % (rel, blank, malformed))
        print("ok %s records=%d values=%d blank=%d zero=%d distinct=%d top_share=%.4f gt65535=%.4f max=%d"
              % (rel, nrec, n, blank, freq.get(0, 0), len(freq), top / n, big / n, max(vals)), flush=True)
        total_bytes += len(exp)
        total_vals += n
        all_big += big
        counts.append(n)
    with open(args.manifest, "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        err("manifest must declare exactly one primary series %s" % SERIES_ID)
    else:
        s = prim[0]
        if s["sample_count"] != len(counts) or s["total_size_bytes"] != total_bytes:
            err("manifest sample_count/total_size_bytes %r/%r != realized %d/%d"
                % (s["sample_count"], s["total_size_bytes"], len(counts), total_bytes))
    if total_bytes > 1_000_000_000:
        err("primary output %d exceeds 1 GB" % total_bytes)
    counts.sort()
    if counts and counts[len(counts) // 2] < 1000:
        err("median sample below 1000 values")
    print("samples=%d total_values=%d total_size_bytes=%d gt65535_overall=%.4f"
          % (len(counts), total_vals, total_bytes, all_big / max(1, total_vals)))
    if errors:
        print("verify: FAILED with %d error(s)" % len(errors), file=sys.stderr)
        sys.exit(1)
    print("verify: OK")


if __name__ == "__main__":
    main()
