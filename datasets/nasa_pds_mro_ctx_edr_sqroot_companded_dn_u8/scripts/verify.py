#!/usr/bin/env python3
"""Independently re-derive and check every CTX sample (does not import ctx.py)."""
import argparse
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_mro_ctx_edr_sqroot_companded_dn_u8"
SERIES_ID = "ctx_edr_sqroot_dn_u8"
WIDTH = 5056
# same exclusion thresholds as build (documented in manifest/README)
MODE_LIMIT, DISTINCT_MIN, ZERO_LINE_LIMIT = 0.80, 16, 0.02

errors = []


def fail(msg):
    errors.append(msg)
    print("FAIL", msg)


def kw(text, key, block=None):
    """Value of `key` in the label text, optionally restricted to OBJECT = block."""
    if block:
        m = re.search(r"(?ms)^\s*OBJECT\s*=\s*%s\s*$(.*?)^\s*END_OBJECT\s*=\s*%s\s*$" % (block, block), text)
        if not m:
            return None
        text = m.group(1)
    else:
        text = re.sub(r"(?ms)^\s*OBJECT\s*=.*?^\s*END_OBJECT\s*=[^\n]*$", "", text)
    m = re.search(r"(?m)^\s*%s\s*=\s*\"?([^\"\r\n]*?)\"?\s*$" % re.escape(key), text)
    return m.group(1) if m else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root, recipe = Path(a.data_dir), Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]

    srcs = []
    lines_txt = (recipe / "sources.tsv").read_text().splitlines()
    hdr = lines_txt[0].split("\t")
    for ln in lines_txt[1:]:
        srcs.append(dict(zip(hdr, ln.split("\t"))))
    if len(srcs) != 24 or len({s["volume"] for s in srcs}) != 24:
        fail("sources.tsv must list 24 files from 24 distinct volumes")

    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(x) for x in idx_path.read_text().splitlines() if x.strip()]
    by_pid = {r["product_id"]: r for r in index}
    if len(by_pid) != len(index):
        fail("duplicate product_id in index")

    expected_emit, digests, agg = [], set(), [0] * 256
    for s in srcs:
        pid = s["product_id"]
        f = root / "downloads" / DATASET_ID / "edr" / s["volume"] / f"{pid}.IMG"
        blob = f.read_bytes()
        end = blob.find(b"\nEND\r\n")
        if end < 0:
            end = blob.find(b"\nEND\n")
        text = blob[:end + 1].decode("latin-1")
        rb = int(kw(text, "RECORD_BYTES"))
        ptr = int(kw(text, "^IMAGE"))
        nl = int(kw(text, "LINES", "IMAGE"))
        ns = int(kw(text, "LINE_SAMPLES", "IMAGE"))
        checks = {
            "rb": rb == WIDTH, "ns": ns == WIDTH,
            "sqroot": kw(text, "SAMPLE_BIT_MODE_ID") == "SQROOT",
            "summing": kw(text, "SAMPLING_FACTOR") == "1",
            "first_pixel": kw(text, "SAMPLE_FIRST_PIXEL") == "0",
            "mars": kw(text, "TARGET_NAME") == "MARS",
            "quality": kw(text, "DATA_QUALITY_DESC") == "OK",
            "ctx": kw(text, "INSTRUMENT_ID") == "CTX",
            "prefix": kw(text, "LINE_PREFIX_BYTES", "IMAGE") == "0",
            "suffix": kw(text, "LINE_SUFFIX_BYTES", "IMAGE") == "0",
            "bits": kw(text, "SAMPLE_BITS", "IMAGE") == "8",
            "unsigned": kw(text, "SAMPLE_TYPE", "IMAGE") == "UNSIGNED_INTEGER",
            "pid": kw(text, "PRODUCT_ID") == pid,
            "size": len(blob) == (ptr - 1 + nl) * rb,
            "label_sha": hashlib.sha256(blob[:rb]).hexdigest() == s["label_sha256"],
        }
        bad = [k for k, ok in checks.items() if not ok]
        if bad:
            fail(f"{pid}: label/layout checks failed {bad}")
            continue
        img = blob[(ptr - 1) * rb:]
        ck = int(re.fullmatch(r"16#([0-9A-F]+)#", kw(text, "CHECKSUM", "IMAGE")).group(1), 16)
        if sum(img) % (1 << 32) != ck:
            fail(f"{pid}: IMAGE checksum mismatch")
        hist = [img.count(bytes([v])) for v in range(256)]
        zero = bytes(ns)
        zl = sum(img[i * ns:(i + 1) * ns] == zero for i in range(nl))
        drop = (max(hist) >= MODE_LIMIT * len(img) or sum(h > 0 for h in hist) < DISTINCT_MIN
                or zl > ZERO_LINE_LIMIT * nl)
        if drop:
            if pid in by_pid:
                fail(f"{pid}: should have been excluded but is in index")
            continue
        expected_emit.append(pid)
        r = by_pid.get(pid)
        if r is None:
            fail(f"{pid}: missing from index")
            continue
        sp = root / r["sample_path"]
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{pid}.u8"
        if r["sample_path"] != want_path:
            fail(f"{pid}: sample_path {r['sample_path']} != {want_path}")
        data = sp.read_bytes()
        if data != img:
            fail(f"{pid}: sample bytes differ from re-derived IMAGE object")
        dg = hashlib.sha256(data).hexdigest()
        if dg in digests:
            fail(f"{pid}: duplicate sample content")
        digests.add(dg)
        nz = [v for v in range(256) if hist[v]]
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                "sample_size_bytes": len(img), "value_count": len(img), "shape": [nl, ns],
                "min": nz[0], "max": nz[-1], "distinct_values": len(nz), "zero_lines": zl}
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{pid}: index {k}={r.get(k)!r} != {v!r}")
        if len(nz) < 2:
            fail(f"{pid}: constant sample")
        for v in range(256):
            agg[v] += hist[v]
        print(f"ok {pid} lines={nl} distinct={len(nz)} mode_share={max(hist) / len(img):.3f} zero_lines={zl}")

    if sorted(expected_emit) != sorted(by_pid):
        fail("index product set differs from the re-derived emitted set")
    on_disk = sorted(p.name for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != sorted(f"{p}.u8" for p in expected_emit):
        fail("sample directory holds files other than the expected samples")
    total = sum(r["sample_size_bytes"] for r in index)
    if series["sample_count"] != len(index) or series["total_size_bytes"] != total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(index)}/{total}")
    n = sum(agg)
    if n and (sum(h > 0 for h in agg) < 32 or max(agg) > 0.5 * n):
        fail("aggregate histogram degenerate (< 32 DN levels or one DN > 50%)")
    if len(index) < 20:
        fail(f"only {len(index)} samples emitted (< 20)")
    if errors:
        sys.exit(f"verify FAILED with {len(errors)} errors")
    print(f"verify ok: {len(index)} samples, {total} bytes, {sum(h > 0 for h in agg)} DN levels overall")


if __name__ == "__main__":
    main()
