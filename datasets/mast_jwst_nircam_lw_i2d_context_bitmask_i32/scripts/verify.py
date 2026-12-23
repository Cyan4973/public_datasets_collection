#!/usr/bin/env python3
"""Independent verification of the NIRCam LW i2d CON samples (does NOT import i2d_fits/build).

For every row of sources.tsv:
  - re-walk the HDU chain from the local header pieces with its own card reader: start at
    offset 0, next header = offset + header length + |BITPIX|/8 * prod(NAXISi) padded to 2,880,
    until EXTNAME CON and EXTNAME HDRTAB; require CON BITPIX 32, NAXIS 3, NAXIS3 1, no
    BZERO/BSCALE/BLANK, HDRTAB NAXIS2 in [17, 32] equal to the pinned input count
  - re-decode con.bin by byte slicing (b3 b2 b1 b0) and byte-compare with the sample
  - recompute min/max (signed int32), distinct-word count, zero fraction, top-word fraction and
    the OR of all words; require max word > 0xFFFF, no bit at or above the input count, >= 8
    distinct words, not constant, top word < 95% (>= 80% only warns)
  - compare with the index row
CON content pin: the con_sha256 column of sources.tsv when set; for rows left empty there
(refill rows added after the first download) the SHA-256 that download.sh recorded in
download_plan.tsv after its HTTP 206 / Content-Range / ETag / versionId validation. A row with
neither pin is fatal.
Then scope checks: one sample per program, no duplicate samples, no two samples with the same
dither-template key (n_inputs, PATTTYPE, PRIDTPTS, NUMDTHPT, SUBPXPAT, SUBPXPTS, SMGRDPAT,
EXPRIPAR; re-read from the local primary header and compared with sources.tsv), no
near-duplicate CON planes (aligned equal-word fraction over covered pixels >= 0.95 between two
samples with the same input count), manifest totals.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
import tomllib
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "mast_jwst_nircam_lw_i2d_context_bitmask_i32"
SERIES_ID = "nircam_lw_i2d_con_context_bitmask_i32"
BLK = 2880
TEMPLATE_CARDS = ("PATTTYPE", "PRIDTPTS", "NUMDTHPT", "SUBPXPAT", "SUBPXPTS", "SMGRDPAT", "EXPRIPAR")
NEAR_DUP_MAX = 0.95


class VerifyError(Exception):
    pass


def cards_of(buf: bytes) -> tuple[dict, int]:
    out = {}
    for i in range(0, len(buf), 80):
        c = buf[i:i + 80].decode("ascii")
        k = c[:8].strip()
        if k == "END":
            return out, ((i + 80 + BLK - 1) // BLK) * BLK
        if c[8:10] == "= " and k not in out:
            v = c[10:]
            if v.lstrip().startswith("'"):
                v = v.lstrip()[1:].split("'", 1)[0].strip()
            else:
                v = v.split("/", 1)[0].strip()
            out[k] = v
    raise VerifyError("END card not found")


def nbytes(c: dict) -> int:
    n = int(c["NAXIS"])
    if n == 0:
        return 0
    p = 1
    for i in range(1, n + 1):
        p *= int(c[f"NAXIS{i}"])
    return abs(int(c["BITPIX"])) // 8 * (int(c.get("PCOUNT", "0")) + p) * int(c.get("GCOUNT", "1"))


def template_key(prim: dict, n_inputs: str) -> tuple:
    return (n_inputs,) + tuple(prim.get(c, "") for c in TEMPLATE_CARDS)


def rederive(piece_dir: Path, src: dict, plan_sha: str = "") -> tuple[bytes, dict, int]:
    prim, plen = cards_of((piece_dir / "h_0.bin").read_bytes())
    key = template_key(prim, src["n_inputs"])
    if key != (src["n_inputs"],) + tuple(src.get(c.lower()) for c in TEMPLATE_CARDS):
        raise VerifyError(f"{src['filename']}: template cards {key} differ from sources.tsv")
    if prim.get("INSTRUME") != "NIRCAM" or prim.get("CHANNEL") != "LONG" or prim.get("FILENAME") != src["filename"]:
        raise VerifyError(f"{src['filename']}: primary regime mismatch")
    off = plen
    con = hdrtab = None
    for _ in range(12):
        f = piece_dir / f"h_{off}.bin"
        if not f.exists():
            raise VerifyError(f"{src['filename']}: no header piece at computed offset {off}")
        c, hl = cards_of(f.read_bytes())
        name = c.get("EXTNAME")
        if name == "CON":
            con = (off, hl, c)
        elif name == "HDRTAB":
            hdrtab = c
            break
        off += hl + ((nbytes(c) + BLK - 1) // BLK) * BLK
    if con is None or hdrtab is None:
        raise VerifyError(f"{src['filename']}: CON/HDRTAB not reached")
    coff, chl, cc = con
    if (cc.get("BITPIX"), cc.get("NAXIS"), cc.get("NAXIS3")) != ("32", "3", "1"):
        raise VerifyError(f"{src['filename']}: CON cards {cc.get('BITPIX')}/{cc.get('NAXIS')}/{cc.get('NAXIS3')}")
    if any(k in cc for k in ("BZERO", "BSCALE", "BLANK")):
        raise VerifyError(f"{src['filename']}: CON scaling/BLANK card present")
    n_in = int(hdrtab["NAXIS2"])
    if not 17 <= n_in <= 32 or str(n_in) != src["n_inputs"]:
        raise VerifyError(f"{src['filename']}: HDRTAB rows {n_in} (pinned {src['n_inputs']})")
    if str(coff + chl) != src["con_data_offset"]:
        raise VerifyError(f"{src['filename']}: CON data offset {coff + chl} != pinned {src['con_data_offset']}")
    n1, n2 = int(cc["NAXIS1"]), int(cc["NAXIS2"])
    raw = (piece_dir / "con.bin").read_bytes()
    if len(raw) != n1 * n2 * 4:
        raise VerifyError(f"{src['filename']}: con.bin {len(raw)} != {n1}*{n2}*4")
    pin = src.get("con_sha256") or plan_sha
    if not pin:
        raise VerifyError(f"{src['filename']}: no con_sha256 in sources.tsv and none recorded by download.sh")
    if hashlib.sha256(raw).hexdigest() != pin:
        raise VerifyError(f"{src['filename']}: con.bin SHA-256 != pinned con_sha256")
    le = bytearray(len(raw))
    le[0::4], le[1::4], le[2::4], le[3::4] = raw[3::4], raw[2::4], raw[1::4], raw[0::4]
    return bytes(le), {"naxis1": n1, "naxis2": n2, "template": key}, n_in


def register_template(templates: dict, key: tuple, filename: str) -> None:
    if key in templates:
        raise VerifyError(f"{filename}: same dither-template key as {templates[key]}: {key}")
    templates[key] = filename


def _score(a, ha: int, wa: int, b, hb: int, wb: int, dy: int, dx: int, ystep: int, xstep: int) -> float:
    """Fraction of equal words among positions where a[y][x] or b[y+dy][x+dx] is nonzero."""
    y0, y1 = max(0, -dy), min(ha, hb - dy)
    x0, x1 = max(0, -dx), min(wa, wb - dx)
    if y1 - y0 < 100 or x1 - x0 < 100:
        return 0.0
    eq = n = 0
    for y in range(y0, y1, ystep):
        ra = a[y * wa + x0:y * wa + x1:xstep]
        rb = b[(y + dy) * wb + x0 + dx:(y + dy) * wb + x1 + dx:xstep]
        n += sum(1 for u, v in zip(ra, rb) if u or v)
        eq += sum(1 for u, v in zip(ra, rb) if u == v and u)
    return eq / n if n else 0.0


def similarity(a, sa: tuple, b, sb: tuple) -> tuple[float, int, int]:
    """Best aligned equal-word fraction of two planes (a, b: int32 sequences, s*: (H, W)).

    Centre-aligned start offset; coarse search dy, dx within +-16 px in 2-px steps on every
    40th row and 7th column; refine +-2 px; final score on every 5th row, every column."""
    (ha, wa), (hb, wb) = sa, sb
    cy, cx = (hb - ha) // 2, (wb - wa) // 2
    best = (-1.0, cy, cx)
    for dy in range(cy - 16, cy + 17, 2):
        for dx in range(cx - 16, cx + 17, 2):
            s = _score(a, ha, wa, b, hb, wb, dy, dx, 40, 7)
            if s > best[0]:
                best = (s, dy, dx)
    _, by, bx = best
    for dy in range(by - 2, by + 3):
        for dx in range(bx - 2, bx + 3):
            s = _score(a, ha, wa, b, hb, wb, dy, dx, 40, 7)
            if s > best[0]:
                best = (s, dy, dx)
    _, by, bx = best
    return _score(a, ha, wa, b, hb, wb, by, bx, 5, 1), by, bx


def near_duplicate_guard(planes: dict) -> None:
    """planes: name -> (n_inputs, (H, W), path). Fatal when a same-input-count pair is >= NEAR_DUP_MAX."""
    groups: dict[int, list[str]] = {}
    for name, (n_in, _, _) in sorted(planes.items()):
        groups.setdefault(n_in, []).append(name)
    worst = (0.0, "", "")
    pairs = 0
    for n_in, names in sorted(groups.items()):
        if len(names) < 2:
            continue
        loaded = {}
        for name in names:
            words = array("i")
            words.frombytes(Path(planes[name][2]).read_bytes())
            if sys.byteorder == "big":
                words.byteswap()
            loaded[name] = words
        for i, p in enumerate(names):
            for q in names[i + 1:]:
                s, dy, dx = similarity(loaded[p], planes[p][1], loaded[q], planes[q][1])
                pairs += 1
                print(f"near_dup inputs={n_in} {p[:12]} {q[:12]} offset=({dy},{dx}) equal_covered={s:.4f}", flush=True)
                if s > worst[0]:
                    worst = (s, p, q)
        loaded.clear()
    print(f"near_dup pairs={pairs} max={worst[0]:.4f} {worst[1]} {worst[2]} threshold={NEAR_DUP_MAX}")
    if worst[0] >= NEAR_DUP_MAX:
        raise VerifyError(f"near-duplicate CON planes {worst[1]} / {worst[2]}: aligned equal-word fraction "
                          f"{worst[0]:.4f} >= {NEAR_DUP_MAX}")


def stats(le: bytes, n_in: int) -> dict:
    n = len(le) // 4
    words = array("i")
    words.frombytes(le)
    if sys.byteorder == "big":
        words.byteswap()
    cnt = Counter(words)
    union = 0
    for v in cnt:
        union |= v & 0xFFFFFFFF
    top_v, top_c = max(cnt.items(), key=lambda kv: (kv[1], -kv[0]))
    return {"min": min(cnt), "max": max(cnt), "max_unsigned": max(v & 0xFFFFFFFF for v in cnt),
            "distinct": len(cnt), "zero_fraction": cnt.get(0, 0) / n, "top_value": top_v,
            "top_fraction": top_c / n, "union": union, "n": n}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    data, recipe = Path(a.data_dir), Path(a.recipe_dir)
    with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        sources = list(csv.DictReader(fh, delimiter="\t"))
    index = [json.loads(line) for line in (data / "index" / DATASET_ID / "samples.jsonl").open(encoding="utf-8")]
    by_file = {r["source_file"]: r for r in index}
    if len(index) != len(sources) or set(by_file) != {s["filename"] for s in sources}:
        raise VerifyError("index rows do not match sources.tsv")
    sample_dir = data / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.glob("*"))
    if len(on_disk) != len(sources):
        raise VerifyError(f"{len(on_disk)} files in {sample_dir}, expected {len(sources)}")
    plan_path = data / "downloads" / DATASET_ID / "download_plan.tsv"
    plan = {}
    if plan_path.exists():
        with plan_path.open(encoding="utf-8", newline="") as fh:
            plan = {r["filename"]: r for r in csv.DictReader(fh, delimiter="\t")}
    hashes, programs, templates, warnings = set(), set(), {}, 0
    planes: dict[str, tuple] = {}
    pinned_rows = plan_rows = 0
    total_bytes = total_values = 0
    for src in sources:
        row = by_file[src["filename"]]
        stem = src["filename"][:-5]
        plan_sha = ""
        if not src.get("con_sha256"):
            prow = plan.get(src["filename"])
            if prow is None or prow["version_id"] != src["version_id"] or prow["con_bytes"] != src["con_bytes"]:
                raise VerifyError(f"{src['filename']}: no con_sha256 pin and no matching download_plan.tsv row")
            plan_sha = prow["con_sha256"]
            plan_rows += 1
        else:
            pinned_rows += 1
        le, geo, n_in = rederive(data / "downloads" / DATASET_ID / "pieces" / stem, src, plan_sha)
        register_template(templates, geo["template"], src["filename"])
        sample = (data / row["sample_path"]).read_bytes()
        if sample != le:
            raise VerifyError(f"{row['sample_path']}: bytes differ from the re-derived CON plane")
        h = hashlib.sha256(sample).hexdigest()
        if h in hashes:
            raise VerifyError(f"{row['sample_path']}: duplicate sample")
        hashes.add(h)
        if src["program"] in programs:
            raise VerifyError(f"program {src['program']} twice")
        programs.add(src["program"])
        st = stats(sample, n_in)
        allowed = (1 << n_in) - 1
        if st["min"] == st["max"]:
            raise VerifyError(f"{row['sample_path']}: constant")
        if st["max_unsigned"] <= 0xFFFF:
            raise VerifyError(f"{row['sample_path']}: max word {st['max_unsigned']:#x} <= 0xFFFF")
        if st["union"] & ~allowed & 0xFFFFFFFF:
            raise VerifyError(f"{row['sample_path']}: bits beyond the {n_in} inputs")
        if st["distinct"] < 8:
            raise VerifyError(f"{row['sample_path']}: only {st['distinct']} distinct words")
        if st["top_fraction"] >= 0.95:
            raise VerifyError(f"{row['sample_path']}: one word covers {st['top_fraction']:.4f}")
        if st["top_fraction"] >= 0.80:
            warnings += 1
            print(f"WARNING fill {row['sample_path']} top={st['top_value']:#x}:{st['top_fraction']:.4f}")
        expect = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                  "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(sample),
                  "value_count": geo["naxis1"] * geo["naxis2"], "min": st["min"], "max": st["max"],
                  "max_unsigned": st["max_unsigned"], "distinct_words": st["distinct"],
                  "top_value": st["top_value"], "n_inputs": n_in, "bits_used": bin(st["union"]).count("1"),
                  "shape": [geo["naxis2"], geo["naxis1"]]}
        for k, v in expect.items():
            if row.get(k) != v:
                raise VerifyError(f"{row['sample_path']}: index {k}={row.get(k)!r}, recomputed {v!r}")
        for k in ("zero_fraction", "top_fraction"):
            if abs(row[k] - st[k]) > 1e-6:
                raise VerifyError(f"{row['sample_path']}: index {k}={row[k]}, recomputed {st[k]}")
        if not row["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            raise VerifyError(f"bad sample_path {row['sample_path']}")
        planes[src["filename"]] = (n_in, (geo["naxis2"], geo["naxis1"]), data / row["sample_path"])
        total_bytes += len(sample)
        total_values += st["n"]
        print(f"ok {row['sample_path']} inputs={n_in} min={st['min']} max={st['max']} distinct={st['distinct']} "
              f"zero={st['zero_fraction']:.4f} top={st['top_value']:#x}:{st['top_fraction']:.4f}", flush=True)
    near_duplicate_guard(planes)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise VerifyError("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(sources) or s["total_size_bytes"] != total_bytes:
        raise VerifyError(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                          f"!= realized {len(sources)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        raise VerifyError("primary output exceeds 1 GB")
    values = sorted(r["value_count"] for r in index)
    print(f"verify ok samples={len(sources)} programs={len(programs)} values={total_values} bytes={total_bytes} "
          f"median_values={values[len(values) // 2]} fill_warnings={warnings} templates={len(templates)} "
          f"con_pins_sources_tsv={pinned_rows} con_pins_download_plan={plan_rows}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (VerifyError, KeyError, ValueError, OSError) as exc:
        print(f"verify failed: {exc}", file=sys.stderr)
        sys.exit(3)
