#!/usr/bin/env python3
"""Independent verifier for heasarc_xrism_resolve_cleaned_event_itype_grade_u8.

Usage: verify_cl.py <recipe_dir> <data_root>
Does not import xrism_cl.py: it re-walks every downloaded FITS file with its own
streaming gzip.GzipFile + regex card parser, re-slices ITYPE, and byte-compares
the result with the built samples, then checks the index, selection table,
floors, and manifest totals.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "heasarc_xrism_resolve_cleaned_event_itype_grade_u8"
SERIES_ID = "xrism_resolve_itype_u8"
CARD_RE = re.compile(r"^([A-Z0-9_-]{1,8}) *= *('(?:[^']|'')*'|[^/]*)")
SIZES = dict(L=1, B=1, I=2, J=4, K=8, A=1, E=4, D=8, C=8, M=16, P=8, Q=16)


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}")
    sys.exit(1)


def header(f) -> dict:
    h = {}
    while True:
        blk = f.read(2880)
        if len(blk) != 2880:
            raise EOFError("short header block")
        for k in range(36):
            card = blk[80 * k:80 * k + 80].decode("ascii")
            if card.rstrip() == "END":
                return h
            m = CARD_RE.match(card)
            if m:
                v = m.group(2).strip()
                h[m.group(1)] = v[1:-1].replace("''", "'").strip() if v.startswith("'") else v


def padded(n: int) -> int:
    return -(-n // 2880) * 2880


def itype_stream(path: Path, obsid: str) -> tuple[bytes, dict]:
    with gzip.GzipFile(path, "rb") as f:
        h0 = header(f)
        if h0.get("SIMPLE") != "T" or h0.get("TELESCOP") != "XRISM" or h0.get("INSTRUME") != "RESOLVE":
            fail(f"{obsid}: bad primary header")
        if h0.get("OBS_ID") != obsid:
            fail(f"{obsid}: OBS_ID {h0.get('OBS_ID')}")
        if int(h0.get("NAXIS", "0")) != 0:
            fail(f"{obsid}: primary has data")
        found = None
        while True:
            try:
                h = header(f)
            except EOFError:
                break
            n = 0
            if int(h.get("NAXIS", "0")) > 0:
                n = int(h["NAXIS1"]) * int(h["NAXIS2"]) + int(h.get("PCOUNT", "0"))
            if h.get("EXTNAME") == "EVENTS":
                if found is not None:
                    fail(f"{obsid}: two EVENTS HDUs")
                if h.get("XTENSION") != "BINTABLE" or h.get("DATAMODE") != "PX_NORMAL":
                    fail(f"{obsid}: EVENTS not a PX_NORMAL BINTABLE")
                w, off, col = 0, None, None
                for i in range(1, int(h["TFIELDS"]) + 1):
                    m = re.fullmatch(r"(\d*)([A-Z])", h[f"TFORM{i}"].strip())
                    r = int(m.group(1) or 1)
                    if h[f"TTYPE{i}"].strip() == "ITYPE":
                        off, col = w, i
                        if m.group(2) != "B" or r != 1:
                            fail(f"{obsid}: ITYPE TFORM {h[f'TFORM{i}']}")
                    w += (r + 7) // 8 if m.group(2) == "X" else r * SIZES[m.group(2)]
                if off is None or w != int(h["NAXIS1"]):
                    fail(f"{obsid}: ITYPE missing or row width {w} != NAXIS1 {h['NAXIS1']}")
                if f"TZERO{col}" in h or f"TSCAL{col}" in h:
                    fail(f"{obsid}: ITYPE scaled")
                naxis1, naxis2 = int(h["NAXIS1"]), int(h["NAXIS2"])
                table = f.read(naxis1 * naxis2)
                if len(table) != naxis1 * naxis2:
                    fail(f"{obsid}: EVENTS table truncated")
                found = (bytes(table[off::naxis1]), {"naxis1": naxis1, "naxis2": naxis2, "offset": off})
                rest = padded(n) - n
            else:
                rest = padded(n)
            if rest and len(f.read(rest)) != rest:
                fail(f"{obsid}: HDU {h.get('EXTNAME')} truncated")
        if found is None:
            fail(f"{obsid}: no EVENTS HDU")
    return found


def main() -> None:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    dl = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    sums = {}
    for line in (dl / "SHA256SUMS").read_text().splitlines():
        h, name = line.split("  ", 1)
        sums[name] = h
    sources = [l.split("\t") for l in (recipe / "sources.tsv").read_text().splitlines() if l.strip() and not l.startswith("obsid\t")]
    index = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    sel = [l.split("\t") for l in (root / "filtered" / DATASET_ID / "selection.tsv").read_text().splitlines()[1:]]
    if len(index) != len(sources) or len(sel) != len(sources):
        fail(f"index {len(index)} / selection {len(sel)} rows != {len(sources)} sources")
    on_disk = sorted(p.name for p in sdir.iterdir())
    if on_disk != sorted(f"{s[0]}.u8" for s in sources):
        fail("sample files on disk do not match sources.tsv")

    seen_hash = set()
    sizes, total_bytes, grand = [], 0, [0] * 8
    for (obsid, _op, file, size, _lm), row, srow in zip(sources, index, sel):
        p = dl / file
        if p.stat().st_size != int(size):
            fail(f"{obsid}: download size {p.stat().st_size} != pinned {size}")
        if hashlib.sha256(p.read_bytes()).hexdigest() != sums.get(file):
            fail(f"{obsid}: download sha256 mismatch vs SHA256SUMS")
        it, meta = itype_stream(p, obsid)
        if len(it) != meta["naxis2"] or len(it) < 1000:
            fail(f"{obsid}: {len(it)} values (NAXIS2 {meta['naxis2']})")
        counts = [it.count(bytes([v])) for v in range(256)]
        if sum(counts[8:]):
            fail(f"{obsid}: ITYPE > 7 present")
        counts = counts[:8]
        if sum(1 for c in counts if c) < 2:
            fail(f"{obsid}: constant ITYPE stream")
        sample = (sdir / f"{obsid}.u8").read_bytes()
        if sample != it:
            fail(f"{obsid}: sample bytes differ from independent re-derivation")
        hx = hashlib.sha256(it).hexdigest()
        if hx in seen_hash:
            fail(f"{obsid}: duplicate sample content")
        seen_hash.add(hx)
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{obsid}.u8",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
            "sample_size_bytes": len(it), "value_count": len(it), "obsid": obsid,
            "min": min(v for v in range(8) if counts[v]), "max": max(v for v in range(8) if counts[v]),
            "itype_counts": counts, "sha256": hx,
        }
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{obsid}: index field {k}={row.get(k)!r}, expected {v!r}")
        if srow[0] != obsid or srow[7] != str(meta["naxis2"]) or srow[8] != str(meta["offset"]) \
                or srow[10] != ",".join(map(str, counts)):
            fail(f"{obsid}: selection.tsv row mismatch {srow[:11]}")
        sizes.append(len(it))
        total_bytes += len(it)
        grand = [a + b for a, b in zip(grand, counts)]

    sizes.sort()
    n = len(sizes)
    median = sizes[n // 2] if n % 2 else (sizes[n // 2 - 1] + sizes[n // 2]) / 2
    if total_bytes < 100_000 and total_bytes < 10_000:
        fail("below aggregate floor")
    if median < 1000:
        fail(f"median sample {median} < 1000 values")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    if sum(1 for c in grand if c) < 3:
        fail(f"series degenerate: {grand}")
    if series["sample_count"] != n or series["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {n}/{total_bytes}")
    print(f"verify OK samples={n} values={total_bytes} median={median} min={sizes[0]} max={sizes[-1]} "
          f"itype_counts={grand} modal_share={max(grand) / total_bytes:.4f}")


if __name__ == "__main__":
    main()
