#!/usr/bin/env python3
"""Independent verifier for noaa_ncei_mcintosh_archive_synoptic_feature_map_u8.

Does not import mcintosh_fits.py: it inflates each downloaded .fits.gz with a
raw zlib.decompressobj stream, parses the primary header with its own card
reader, extracts the NAXIS1*NAXIS2 primary bytes and compares them byte for
byte with the emitted sample. Checks the index rows, the code set {0,2..13},
per-sample degeneracy, and the manifest's sample_count / total_size_bytes.
"""
import argparse
import collections
import hashlib
import json
import os
import sys
import tomllib
import zlib

ALLOWED = set([0] + list(range(2, 14)))
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    sys.exit(f"FATAL: {msg}")


def inflate(path):
    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    parts = []
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            parts.append(d.decompress(chunk))
    parts.append(d.flush())
    if not d.eof or d.unused_data:
        fail(f"{path}: gzip stream incomplete or trailing garbage")
    return b"".join(parts)


def primary(blob):
    cards = {}
    off = 0
    while True:
        card = blob[off:off + 80].decode("ascii")
        off += 80
        if card.startswith("END") and card[3:].strip() == "":
            break
        if off > 2880 * 50:
            fail("no END card")
        key = card[:8].strip()
        if card[8:10] == "= " and key not in cards:
            val = card[10:]
            if val.lstrip().startswith("'"):
                val = val.lstrip()[1:].split("'")[0].strip()
            else:
                val = val.split("/")[0].strip()
            cards[key] = val
    data_start = (off + 2879) // 2880 * 2880
    if cards.get("SIMPLE") != "T" or cards.get("BITPIX") != "8" or cards.get("NAXIS") != "2":
        fail(f"primary HDU is not SIMPLE/BITPIX 8/NAXIS 2: {cards.get('BITPIX')} {cards.get('NAXIS')}")
    for k in ("BZERO", "BSCALE", "BLANK"):
        if k in cards and not (k == "BZERO" and float(cards[k]) == 0) and not (k == "BSCALE" and float(cards[k]) == 1):
            fail(f"unexpected {k}={cards[k]}")
    n1, n2 = int(cards["NAXIS1"]), int(cards["NAXIS2"])
    data = blob[data_start:data_start + n1 * n2]
    if len(data) != n1 * n2:
        fail("primary data truncated")
    return cards, n1, n2, data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--dataset-id", required=True)
    a = ap.parse_args()

    manifest = tomllib.loads(open(os.path.join(a.recipe_dir, "manifest.toml"), encoding="utf-8").read())
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1:
        fail("expected exactly one primary series")
    s = series[0]
    sid = s["id"]
    with open(os.path.join(a.recipe_dir, "sources.tsv")) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        sources = [dict(zip(head, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]
    shas = {}
    for line in open(os.path.join(a.data_root, "downloads", a.dataset_id, "sha256.tsv")):
        sha, name = line.rstrip("\n").split("\t")
        shas[name] = sha

    rows = [json.loads(l) for l in open(os.path.join(a.data_root, "index", a.dataset_id, "samples.jsonl"))]
    by_cr = {r["car_rot"]: r for r in rows}
    if len(rows) != len(sources) or len(by_cr) != len(rows):
        fail(f"index has {len(rows)} rows, sources.tsv {len(sources)}")
    sample_dir = os.path.join(a.data_root, s["output_path"])
    on_disk = sorted(os.listdir(sample_dir))
    expect_names = sorted(f"cr{int(r['cr']):04d}.u8" for r in sources)
    if on_disk != expect_names:
        fail(f"sample directory content mismatch: {set(on_disk) ^ set(expect_names)}")

    total = 0
    sizes = []
    era_hist = collections.defaultdict(collections.Counter)
    era_n = collections.Counter()
    distinct_global = collections.Counter()
    for src in sources:
        cr = int(src["cr"])
        row = by_cr.get(cr) or fail(f"CR{cr} missing from index")
        for k in REQUIRED:
            if k not in row:
                fail(f"CR{cr}: index lacks {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"], row["element_size_bytes"]) != \
                (a.dataset_id, sid, "uint", 8, "little", 1):
            fail(f"CR{cr}: index type fields wrong")
        path = os.path.join(a.data_root, "downloads", a.dataset_id, "fits", src["filename"])
        raw = open(path, "rb").read()
        sha = hashlib.sha256(raw).hexdigest()
        if sha != shas.get(src["filename"]) or (src.get("sha256", "-") != "-" and sha != src["sha256"]):
            fail(f"CR{cr}: source sha256 mismatch")
        cards, n1, n2, data = primary(inflate(path))
        if cards.get("CAR_ROT", "").replace(" ", "") != f"CR{cr}":
            fail(f"CR{cr}: CAR_ROT {cards.get('CAR_ROT')}")
        if (n1, n2) != (int(src["naxis1"]), int(src["naxis2"])) or row["shape"] != [n2, n1]:
            fail(f"CR{cr}: shape mismatch")
        sample = open(os.path.join(a.data_root, row["sample_path"]), "rb").read()
        if sample != data:
            fail(f"CR{cr}: sample bytes differ from re-decoded primary HDU")
        if row["sample_size_bytes"] != len(sample) or row["value_count"] != n1 * n2 or row["sample_sha256"] != hashlib.sha256(sample).hexdigest():
            fail(f"CR{cr}: index size/count/sha wrong")
        hist = collections.Counter(sample)
        bad = set(hist) - ALLOWED
        if bad:
            fail(f"CR{cr}: codes outside {{0,2..13}}: {sorted(bad)}")
        if {str(k): v for k, v in sorted(hist.items())} != row["code_histogram"] or row["min"] != min(hist) or row["max"] != max(hist):
            fail(f"CR{cr}: index histogram/min/max wrong")
        if len(hist) < 4:
            fail(f"CR{cr}: degenerate map with codes {sorted(hist)}")
        mode = max(hist.values()) / len(sample)
        if mode > 0.9:
            fail(f"CR{cr}: one code covers {mode:.3f} of the map")
        if not (0.005 <= hist.get(12, 0) / len(sample) <= 0.02):
            fail(f"CR{cr}: border code 12 share {hist.get(12, 0) / len(sample):.4f} outside 0.5-2%")
        era = "mag_field_only" if "only" in cards.get("DATATYP", "").lower() else "mag_ch"
        if row["era"] != era:
            fail(f"CR{cr}: era mismatch")
        era_n[era] += 1
        era_hist[era].update(hist)
        distinct_global.update(hist)
        total += len(sample)
        sizes.append(len(sample))
        print(f"ok CR{cr} {n1}x{n2} codes={len(hist)} mode={mode:.3f}", flush=True)

    if len(set(hashlib.sha256(open(os.path.join(a.data_root, r["sample_path"]), "rb").read()).hexdigest() for r in rows)) != len(rows):
        fail("duplicate samples")
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total}")
    sizes.sort()
    median = sizes[len(sizes) // 2]
    if total < 100_000 or median < 1000:
        fail("below acceptance floor")
    if total > 1_000_000_000:
        fail("primary output above 1 GB")
    if len(distinct_global) < 8:
        fail("series uses fewer than 8 distinct codes overall")
    for era in sorted(era_n):
        tot = sum(era_hist[era].values())
        share = ", ".join(f"{c}:{era_hist[era][c] / tot:.4f}" for c in sorted(era_hist[era]))
        print(f"era {era}: maps={era_n[era]} code_share {{{share}}}")
    print(f"verify ok: samples={len(rows)} total_bytes={total} median={median} codes={sorted(distinct_global)}")


if __name__ == "__main__":
    main()
