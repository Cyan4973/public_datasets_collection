#!/usr/bin/env python3
"""Independent verification for darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8.

Does not import sxt_gif.py or sxt_sfd.py: it has its own GIF block walker and
a prefix/suffix-table (giflib-style) LZW decoder, re-derives the keep rule
(2x2 replication, dominant value, duplicates) for every pinned file, and
byte-compares every sample. Also checks SHA256SUMS, index rows, manifest
totals, acceptance floors and global degeneracy guards.
"""
import argparse
import hashlib
import json
import os
import sys
import tomllib

DATASET_ID = "darts_yohkoh_sxt_sfd_daily_fullsun_log_dn_u8"
SERIES_ID = "sxt_sfd_log_dn_u8"
PALETTE_MD5 = "b103f36a4a1615b2c7fc1d4514bc34e7"
NPIX = 512 * 512


def fail(msg):
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def gif_indices(raw):
    if raw[:6] != b"GIF87a" and raw[:6] != b"GIF89a":
        raise ValueError("signature")
    if int.from_bytes(raw[6:8], "little") != 512 or int.from_bytes(raw[8:10], "little") != 512:
        raise ValueError("screen size")
    if raw[10] & 0x80 == 0 or raw[10] & 7 != 7:
        raise ValueError("global table")
    if hashlib.md5(raw[13:781]).hexdigest() != PALETTE_MD5:
        raise ValueError("palette md5")
    i = 781
    frames = []
    while True:
        tag = raw[i]
        if tag == 0x3B:
            if i + 1 != len(raw):
                raise ValueError("bytes after trailer")
            break
        if tag == 0x21:
            i += 2
            while raw[i]:
                i += raw[i] + 1
            i += 1
            continue
        if tag != 0x2C:
            raise ValueError(f"block {tag:#x}")
        desc = raw[i + 1:i + 10]
        if desc[:8] != b"\x00\x00\x00\x00\x00\x02\x00\x02":
            raise ValueError("descriptor geometry")
        if desc[8] & 0xC0:
            raise ValueError("local table or interlace")
        mcs = raw[i + 10]
        if mcs != 8:
            raise ValueError("min code size")
        i += 11
        data = bytearray()
        while raw[i]:
            n = raw[i]
            data += raw[i + 1:i + 1 + n]
            i += n + 1
        i += 1
        frames.append(lzw(bytes(data)))
    if len(frames) != 1:
        raise ValueError(f"{len(frames)} frames")
    return frames[0]


def lzw(data):
    prefix = [0] * 4096
    suffix = list(range(256)) + [0] * (4096 - 256)
    first = list(range(256)) + [0] * (4096 - 256)
    out = bytearray()
    width = 9
    nxt = 258
    old = -1
    bitpos = 0
    total = len(data) * 8
    stack = bytearray()
    while bitpos + width <= total:
        byte = bitpos >> 3
        chunk = data[byte] | (data[byte + 1] << 8 if byte + 1 < len(data) else 0) \
            | (data[byte + 2] << 16 if byte + 2 < len(data) else 0)
        code = (chunk >> (bitpos & 7)) & ((1 << width) - 1)
        bitpos += width
        if code == 256:
            width = 9
            nxt = 258
            old = -1
            continue
        if code == 257:
            break
        if old < 0:
            out.append(code)
            old = code
            continue
        cur = code
        if code >= nxt:
            if code != nxt:
                raise ValueError("bad code")
            stack.append(first[old])
            cur = old
        while cur >= 256:
            stack.append(suffix[cur])
            cur = prefix[cur]
        stack.append(cur)
        stack.reverse()
        out += stack
        stack.clear()
        if nxt < 4096:
            prefix[nxt] = old
            suffix[nxt] = cur
            first[nxt] = first[old]
            nxt += 1
            if nxt == (1 << width) and width < 12:
                width += 1
        old = code
    if len(out) != NPIX:
        raise ValueError(f"{len(out)} pixels")
    return bytes(out)


def rep2x2(a):
    eq = tot = 0
    for y in range(0, 480, 2):
        for x in range(0, 512, 2):
            k = y * 512 + x
            blk = (a[k], a[k + 1], a[k + 512], a[k + 513])
            if blk == (0, 0, 0, 0):
                continue
            tot += 1
            eq += blk[0] == blk[1] == blk[2] == blk[3]
    return eq / tot if tot else 1.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    repo = os.path.abspath(args.repo_root)
    data = args.data_dir if os.path.isabs(args.data_dir) else os.path.join(repo, args.data_dir)
    dl = os.path.join(data, "downloads", DATASET_ID)

    src = [line.rstrip("\n").split("\t") for line in open(args.sources)][1:]
    if len(src) != 520:
        fail(f"sources.tsv rows {len(src)} != 520")
    sums = dict(reversed(line.split()) for line in open(os.path.join(dl, "SHA256SUMS")))
    if len(sums) != 520:
        fail("SHA256SUMS does not list 520 files")

    idx_path = os.path.join(data, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(line) for line in open(idx_path) if line.strip()]
    by_date = {r["date"]: r for r in rows}
    if len(by_date) != len(rows):
        fail("duplicate dates in index")

    expect_keep = []
    seen = set()
    drops = {}
    glob_hist = [0] * 256
    for date, ym, fname, size, _lm in src:
        raw = open(os.path.join(dl, fname), "rb").read()
        if len(raw) != int(size):
            fail(f"{fname}: size {len(raw)} != {size}")
        h = hashlib.sha256(raw).hexdigest()
        if sums.get(fname) != h:
            fail(f"{fname}: sha256 differs from SHA256SUMS")
        try:
            a = gif_indices(raw)
        except (ValueError, IndexError) as e:
            fail(f"{fname}: GIF decode failed: {e}")
        r = rep2x2(a)
        counts = [0] * 256
        for v in a:
            counts[v] += 1
        modal_frac = max(counts) / NPIX
        if 0.30 < r < 0.90:
            fail(f"{fname}: ambiguous replication {r:.3f}")
        if r >= 0.90:
            reason = "half_res"
        elif modal_frac >= 0.80:
            reason = "dominant"
        else:
            ch = hashlib.sha256(a).digest()
            reason = "duplicate" if ch in seen else None
            seen.add(ch)
        if reason:
            drops[reason] = drops.get(reason, 0) + 1
            if date in by_date:
                fail(f"{fname}: should be dropped ({reason}) but is indexed")
            continue
        expect_keep.append(date)
        row = by_date.get(date)
        if row is None:
            fail(f"{fname}: kept by rule but missing from index")
        sp = os.path.join(data, row["sample_path"])
        sample = open(sp, "rb").read()
        if sample != a:
            fail(f"{fname}: sample bytes differ from independent decode")
        if row["source_sha256"] != h or row["sample_sha256"] != hashlib.sha256(a).hexdigest():
            fail(f"{fname}: index hashes wrong")
        exp = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
               "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
               "sample_size_bytes": NPIX, "value_count": NPIX,
               "min": min(i for i in range(256) if counts[i]),
               "max": max(i for i in range(256) if counts[i]),
               "zero_fraction": round(counts[0] / NPIX, 6)}
        for k, v in exp.items():
            if row.get(k) != v:
                fail(f"{fname}: index {k}={row.get(k)!r} expected {v!r}")
        if not sp.endswith(f"/{SERIES_ID}/sfd{date}.u8"):
            fail(f"{fname}: unexpected sample path {row['sample_path']}")
        if sum(1 for c in counts if c) < 32:
            fail(f"{fname}: fewer than 32 distinct codes")
        for i in range(256):
            glob_hist[i] += counts[i]
    if sorted(expect_keep) != sorted(by_date):
        fail("index dates differ from re-derived keep set")

    n = len(rows)
    total = n * NPIX
    on_disk = sorted(os.listdir(os.path.join(data, "samples", DATASET_ID, SERIES_ID)))
    if len(on_disk) != n:
        fail(f"{len(on_disk)} files in samples dir, {n} indexed")
    man = tomllib.load(open(args.manifest, "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != n or ser[0]["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
             f"!= realized {n}/{total}")
    if total < 100_000 or n < 20:
        fail("below floor")
    distinct = sum(1 for c in glob_hist if c)
    modal = max(range(256), key=lambda i: glob_hist[i])
    share = glob_hist[modal] / total
    if distinct < 64 or share >= 0.80:
        fail(f"degenerate global distribution: distinct {distinct}, modal share {share:.3f}")
    radii = sorted(r["limb_r_px"] for r in rows)
    years = {}
    for r in rows:
        years[r["date"][:4]] = years.get(r["date"][:4], 0) + 1
    label = sorted(r["label_band_255_pixels"] for r in rows)
    print(f"verify: {n} samples x {NPIX} = {total} bytes; drops {json.dumps(drops, sort_keys=True)}")
    print(f"verify: per-year kept {json.dumps(years, sort_keys=True)}")
    print(f"verify: global distinct codes {distinct}, modal code {modal} share {share:.4f}, "
          f"code-0 share {glob_hist[0] / total:.4f}, code-255 share {glob_hist[255] / total:.5f}")
    print(f"verify: limb radius px median {radii[n // 2]} p5 {radii[n // 20]} p95 {radii[(19 * n) // 20]}; "
          f"label-band 255 px median {label[n // 2]} (of {32 * 512} band px)")
    print("VERIFY OK")


if __name__ == "__main__":
    main()
