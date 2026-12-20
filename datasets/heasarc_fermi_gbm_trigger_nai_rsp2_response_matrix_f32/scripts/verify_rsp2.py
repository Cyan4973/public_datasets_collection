#!/usr/bin/env python3
"""Independent verification of the GBM trigger n0 CSPEC rsp2 float32 samples.

Separate implementation (does not import gbm_rsp2): its own FITS header scanner
(regex over 80-byte cards), its own HDU walk and its own MATRIX heap walk
(memoryview + struct.iter_unpack for descriptors, F_CHAN/N_CHAN read from their
own descriptors). For every pinned rsp2 file it re-derives the little-endian
float32 stream and requires byte equality with the emitted sample, then checks
every index field, the sample inventory, the manifest totals, and degeneracy:
no NaN/Inf, no constant sample, exact-zero fraction < 80 % per sample, at least
1,000 values and 100 distinct values per sample, positive maximum, no
duplicate samples, and aggregate floors.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "heasarc_fermi_gbm_trigger_nai_rsp2_response_matrix_f32"
SERIES_ID = "gbm_cspec_n0_rsp2_matrix_f32"
CARD_RE = re.compile(r"^([A-Z0-9_-]{1,8})\s*= (.*)$")


def cards_at(buf: bytes, pos: int) -> tuple[dict[str, str], int]:
    out: dict[str, str] = {}
    while True:
        block = buf[pos:pos + 2880]
        if len(block) != 2880:
            raise SystemExit(f"short header block at {pos}")
        pos += 2880
        for i in range(36):
            text = block[80 * i:80 * i + 80].decode("ascii")
            if text.startswith("END") and text[3:].strip() == "":
                return out, pos
            m = CARD_RE.match(text)
            if m:
                raw = m.group(2).strip()
                if raw.startswith("'"):
                    val = raw[1:].split("'", 1)[0].rstrip()
                else:
                    val = raw.split("/", 1)[0].strip()
                out[m.group(1)] = val


def hdu_end(c: dict[str, str], start: int) -> int:
    n = 0
    if int(c["NAXIS"]) > 0:
        n = int(c["NAXIS1"]) * int(c["NAXIS2"]) + int(c.get("PCOUNT", "0"))
    return start + -(-n // 2880) * 2880


def rederive(buf: bytes, fname: str) -> tuple[bytes, int]:
    prim, pos = cards_at(buf, 0)
    if (prim.get("DETNAM"), prim.get("DRM_TYPE"), prim.get("FILENAME"), prim.get("INSTRUME")) != \
            ("NAI_00", "CSPEC", fname, "GBM"):
        raise SystemExit(f"{fname}: primary identity mismatch")
    drm = int(prim["DRM_NUM"])
    pos = hdu_end(prim, pos)
    eb, start = cards_at(buf, pos)
    if eb.get("EXTNAME") != "EBOUNDS" or eb.get("DETCHANS") != "128" or eb.get("NAXIS2") != "128":
        raise SystemExit(f"{fname}: EBOUNDS mismatch")
    pos = hdu_end(eb, start)
    mv = memoryview(buf)
    chunks: list[bytes] = []
    k = 0
    while pos < len(buf):
        c, start = cards_at(buf, pos)
        k += 1
        if (c.get("EXTNAME"), c.get("NAXIS2"), c.get("NUMEBINS"), c.get("DETCHANS"), c.get("RSP_NUM")) != \
                ("SPECRESP MATRIX", "140", "140", "128", str(k)):
            raise SystemExit(f"{fname}: HDU {k + 1} is not the expected 140x128 SPECRESP MATRIX")
        forms = [c[f"TFORM{i}"].strip() for i in range(1, int(c["TFIELDS"]) + 1)]
        names = [c[f"TTYPE{i}"].strip() for i in range(1, int(c["TFIELDS"]) + 1)]
        width = {"E": 4, "I": 2}
        offs: dict[str, int] = {}
        o = 0
        for nm, tf in zip(names, forms):
            offs[nm] = o
            o += 8 if "P" in tf else width[tf[-1]] * int(tf[:-1] or 1)
        naxis1 = int(c["NAXIS1"])
        if o != naxis1 or not forms[names.index("MATRIX")].lstrip("1").startswith("PE("):
            raise SystemExit(f"{fname}: unexpected MATRIX row layout")
        heap = start + int(c.get("THEAP", str(naxis1 * 140)))
        table = mv[start:start + naxis1 * 140]
        for r in range(140):
            row = table[r * naxis1:(r + 1) * naxis1]
            (ngrp,) = struct.unpack(">h", row[offs["N_GRP"]:offs["N_GRP"] + 2])
            (nn, no), = struct.iter_unpack(">ii", row[offs["N_CHAN"]:offs["N_CHAN"] + 8])
            (cnt, off), = struct.iter_unpack(">ii", row[offs["MATRIX"]:offs["MATRIX"] + 8])
            nchan = [v for (v,) in struct.iter_unpack(">h", mv[heap + no:heap + no + 2 * nn])][:ngrp]
            if sum(nchan) != cnt:
                raise SystemExit(f"{fname}: matrix {k} row {r} N_CHAN sum {sum(nchan)} != {cnt}")
            raw = mv[heap + off:heap + off + 4 * cnt]
            if len(raw) != 4 * cnt:
                raise SystemExit(f"{fname}: matrix {k} row {r} heap overrun")
            chunks.append(bytes(raw))
        pos = hdu_end(c, start)
    if k != drm or pos != len(buf):
        raise SystemExit(f"{fname}: {k} matrices vs DRM_NUM {drm}, walk end {pos} vs size {len(buf)}")
    be = b"".join(chunks)
    # Big-endian -> little-endian by reversing every 4-byte word.
    le = bytearray(len(be))
    le[0::4], le[1::4], le[2::4], le[3::4] = be[3::4], be[2::4], be[1::4], be[0::4]
    return bytes(le), drm


def f32(x: float) -> float:
    return struct.unpack("<f", struct.pack("<f", x))[0]


def main() -> None:
    ap = argparse.ArgumentParser()
    for name in ("manifest", "sources", "download-dir", "samples-dir", "index", "stats", "data-root"):
        ap.add_argument(f"--{name}", type=Path, required=True)
    a = ap.parse_args()
    manifest = tomllib.loads(a.manifest.read_text(encoding="utf-8"))
    lines = a.sources.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    sources = {r["trigger"]: r for r in (dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip())}
    index = [json.loads(ln) for ln in a.index.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if len(index) != len(sources) or {r["trigger"] for r in index} != set(sources):
        raise SystemExit("index does not cover exactly the pinned triggers")
    if sorted(p.name for p in a.samples_dir.iterdir()) != sorted(Path(r["sample_path"]).name for r in index):
        raise SystemExit("sample directory inventory differs from index")
    seen_hash = set()
    total_values = total_bytes = 0
    all_distinct: set[int] = set()
    for rec in index:
        src = sources[rec["trigger"]]
        fname = src["key"].rsplit("/", 1)[1]
        buf = (a.download_dir / fname).read_bytes()
        if hashlib.md5(buf).hexdigest() != src["s3_etag"] or len(buf) != int(src["bytes"]):
            raise SystemExit(f"{fname}: source differs from pin")
        le, drm = rederive(buf, fname)
        sample = (a.data_root / rec["sample_path"]).read_bytes()
        if sample != le:
            raise SystemExit(f"{rec['sample_path']}: bytes differ from independent re-derivation")
        n = len(le) // 4
        vals = struct.unpack(f"<{n}f", le)
        if any(not math.isfinite(v) for v in vals):
            raise SystemExit(f"{fname}: non-finite value")
        zeros = sum(1 for v in vals if v == 0.0)
        words = set(struct.unpack(f"<{n}I", le))
        lo, hi = min(vals), max(vals)
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
                "endianness": "little", "float_format": "ieee754", "element_size_bytes": 4,
                "sample_size_bytes": len(le), "value_count": n, "drm_num": drm, "zero_count": zeros,
                "min": f32(lo), "max": f32(hi), "sha256": hashlib.sha256(le).hexdigest(),
                "source_md5": src["s3_etag"], "source_key": src["key"],
                "negative_count": sum(1 for v in vals if v < 0.0),
                "distinct_values": len({v for v in vals})}
        for key, val in want.items():
            if rec.get(key) != val:
                raise SystemExit(f"{rec['sample_path']}: index {key}={rec.get(key)!r} != {val!r}")
        if n < 1000 or len(words) < 100 or hi <= 0.0 or lo == hi:
            raise SystemExit(f"{fname}: degenerate sample (n={n}, distinct={len(words)}, range {lo}..{hi})")
        if zeros / n >= 0.8:
            raise SystemExit(f"{fname}: zero fraction {zeros / n:.3f} >= 0.8")
        if rec["sha256"] in seen_hash:
            raise SystemExit(f"{fname}: duplicate sample content")
        seen_hash.add(rec["sha256"])
        all_distinct |= words
        total_values += n
        total_bytes += len(le)
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    s = series[0]
    if s["sample_count"] != len(index) or s["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized "
                         f"{len(index)}/{total_bytes}")
    counts = sorted(r["value_count"] for r in index)
    median = counts[len(counts) // 2]
    if total_values < 10_000 or median < 1000 or total_bytes > 1_000_000_000:
        raise SystemExit("floor/cap violated")
    stats = json.loads(a.stats.read_text(encoding="utf-8"))
    if stats["total_values"] != total_values or stats["samples"] != len(index):
        raise SystemExit("ingest_stats.json disagrees with verified totals")
    print(f"verify=ok samples={len(index)} values={total_values} bytes={total_bytes} median_values={median} "
          f"distinct_words={len(all_distinct)}")


if __name__ == "__main__":
    main()
