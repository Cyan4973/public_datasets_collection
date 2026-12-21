#!/usr/bin/env python3
"""LROC NAC DTM confidence-map (NAC_DTM_<SITE>_CONF.IMG) validator / builder / verifier.

Pure standard library. Subcommands:
  selftest                         synthetic PDS3 round trip for both label parsers
  check-download --data-root D --recipe-dir R
                                   semantic validation of downloaded files; writes download_plan.tsv
  build  --data-root D --recipe-dir R
  verify --data-root D --recipe-dir R

PDS3 layout (attached label): RECORD_TYPE = FIXED_LENGTH, RECORD_BYTES = LINE_SAMPLES,
LABEL_RECORDS = 2, ^IMAGE = 3, IMAGE object SAMPLE_TYPE = MSB_UNSIGNED_INTEGER,
SAMPLE_BITS = 8, BANDS = 1, CORE_NULL = 0; file size = (LABEL_RECORDS + LINES) * RECORD_BYTES.
The image is bytes [(^IMAGE - 1) * RECORD_BYTES, + LINES * LINE_SAMPLES) and is emitted unchanged.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_pds_lroc_nac_dtm_socet_confidence_codes_u8"
SERIES_ID = "socet_confidence_code_u8"
ALLOWED = frozenset({0, 1, 2, 3, 4, 10, 11, 12, 13, 14, 15})
MAX_ZERO_SHARE = 0.65      # site screen: native code-0 (NoDATA) share must stay below this
MAX_DOMINANT_SHARE = 0.80  # no single code may cover >= 80% of a raster
MIN_DISTINCT = 4
EXPECTED_PRODUCT_VERSION = "v1.9"
REF_TABLE = [
    "Value Description",
    "0 NoDATA, outside boundary (e.g. out of stereo pair overlap)",
    "1 Shadowed",
    "2 Saturated",
    "3 Suspicious (edge, corner, did not correlate, etc.)",
    "4 Interpolated / Extrapolated (e.g. from neighbor pixels)",
    "10-14 Value range of successful correlations",
    "15 Manually edited",
]
CHUNK = 1 << 22


# ---------------------------------------------------------------- label parsing (primary)
def parse_label(head: bytes) -> dict:
    """Object-aware PDS3 keyword parser over the attached label text."""
    m = re.search(rb"\r?\nEND\r?\n", head)
    if not m:
        raise ValueError("PDS3 label END statement not found")
    kv: dict[str, str] = {}
    stack: list[str] = []
    for line in head[: m.end()].decode("latin-1").splitlines():
        mm = re.match(r"\s*([A-Z_^0-9]+)\s*=\s*(.*?)\s*$", line)
        if not mm:
            continue
        key, val = mm.group(1), mm.group(2).strip('"')
        if key == "OBJECT":
            stack.append(val)
        elif key == "END_OBJECT":
            if not stack:
                raise ValueError("unbalanced END_OBJECT")
            stack.pop()
        else:
            kv[(stack[-1] if stack else "") + ":" + key] = val
    if stack:
        raise ValueError("unterminated OBJECT")
    return kv


def layout(head: bytes, file_size: int) -> dict:
    kv = parse_label(head)
    try:
        lay = {
            "record_type": kv[":RECORD_TYPE"],
            "record_bytes": int(kv[":RECORD_BYTES"]),
            "file_records": int(kv[":FILE_RECORDS"]),
            "label_records": int(kv[":LABEL_RECORDS"]),
            "image_record": int(kv[":^IMAGE"]),
            "product_id": kv[":PRODUCT_ID"],
            "product_version_id": kv[":PRODUCT_VERSION_ID"],
            "lines": int(kv["IMAGE:LINES"]),
            "line_samples": int(kv["IMAGE:LINE_SAMPLES"]),
            "sample_type": kv["IMAGE:SAMPLE_TYPE"],
            "sample_bits": int(kv["IMAGE:SAMPLE_BITS"]),
            "bands": int(kv["IMAGE:BANDS"]),
            "core_null": int(kv["IMAGE:CORE_NULL"]),
            "projection": kv.get("IMAGE_MAP_PROJECTION:MAP_PROJECTION_TYPE", ""),
        }
    except KeyError as exc:
        raise ValueError(f"label keyword missing: {exc}") from None
    problems = []
    if lay["record_type"] != "FIXED_LENGTH":
        problems.append("RECORD_TYPE")
    if lay["sample_type"] != "MSB_UNSIGNED_INTEGER" or lay["sample_bits"] != 8 or lay["bands"] != 1:
        problems.append("not single-band 8-bit unsigned")
    if lay["core_null"] != 0:
        problems.append("CORE_NULL != 0")
    if lay["record_bytes"] != lay["line_samples"]:
        problems.append("RECORD_BYTES != LINE_SAMPLES")
    if lay["image_record"] != lay["label_records"] + 1:
        problems.append("^IMAGE != LABEL_RECORDS + 1")
    if lay["file_records"] != lay["label_records"] + lay["lines"]:
        problems.append("FILE_RECORDS != LABEL_RECORDS + LINES")
    if file_size != (lay["label_records"] + lay["lines"]) * lay["record_bytes"]:
        problems.append(f"file size {file_size} != (LABEL_RECORDS + LINES) * RECORD_BYTES")
    if lay["lines"] < 100 or lay["line_samples"] < 100:
        problems.append("raster too small")
    if problems:
        raise ValueError("; ".join(problems))
    lay["image_offset"] = (lay["image_record"] - 1) * lay["record_bytes"]
    lay["image_bytes"] = lay["lines"] * lay["line_samples"]
    return lay


# ---------------------------------------------------------------- label parsing (independent, verify)
def layout_independent(raw_head: bytes, file_size: int) -> tuple[int, int, int, int]:
    """Second parser: plain regexes on the label text, no object tracking."""
    m = re.search(rb"\nEND\r?\n", raw_head)
    if not m:
        raise ValueError("independent parser: END not found")
    text = raw_head[: m.start()].decode("latin-1")

    def num(key: str) -> int:
        vals = re.findall(rf"^\s*{re.escape(key)}\s*=\s*(\d+)\s*$", text, re.M)
        if len(vals) != 1:
            raise ValueError(f"independent parser: {key} found {len(vals)} times")
        return int(vals[0])

    rb, lr, im = num("RECORD_BYTES"), num("LABEL_RECORDS"), num("^IMAGE")
    lines, ls, bits, bands = num("LINES"), num("LINE_SAMPLES"), num("SAMPLE_BITS"), num("BANDS")
    if bits != 8 or bands != 1 or rb != ls or file_size != (lr + lines) * rb:
        raise ValueError("independent parser: layout mismatch")
    return (im - 1) * rb, lines, ls, rb


def readme_table(text: str) -> list[str]:
    lines = text.replace("\r", "").split("\n")
    idx = [k for k, l in enumerate(lines) if l.strip() == "CONFIDENCE MAP TABLE LOOKUP"]
    if len(idx) != 1:
        return []
    out = []
    for l in lines[idx[0] + 1:]:
        if not l.strip():
            if out:
                break
            continue
        out.append(" ".join(l.split()))
    return out


# ---------------------------------------------------------------- helpers
def read_sources(recipe_dir: Path) -> list[dict]:
    rows = []
    lines = (recipe_dir / "sources.tsv").read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    for line in lines[1:]:
        if line.strip():
            rows.append(dict(zip(head, line.split("\t"))))
    return rows


def file_digests(path: Path) -> tuple[str, str]:
    md5, sha = hashlib.md5(), hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            b = fh.read(CHUNK)
            if not b:
                break
            md5.update(b)
            sha.update(b)
    return md5.hexdigest(), sha.hexdigest()


def _diff_count(blk: bytes) -> int:
    """Number of adjacent (row-major) byte pairs whose values differ."""
    return sum(map(int.__ne__, blk, blk[1:]))


def histogram_and_transitions(data: bytes) -> tuple[list[int], int]:
    return [data.count(bytes([v])) for v in range(256)], _diff_count(data)


def screen(site: str, data: bytes) -> dict:
    hist, trans = histogram_and_transitions(data)
    n = len(data)
    bad = [v for v in range(256) if hist[v] and v not in ALLOWED]
    if bad:
        raise ValueError(f"{site}: values outside documented code table: {bad[:10]}")
    zero = hist[0] / n
    dom_code = max(range(256), key=lambda v: hist[v])
    dom = hist[dom_code] / n
    distinct = sum(1 for v in range(256) if hist[v])
    if zero >= MAX_ZERO_SHARE:
        raise ValueError(f"{site}: code-0 share {zero:.4f} >= {MAX_ZERO_SHARE}")
    if dom >= MAX_DOMINANT_SHARE:
        raise ValueError(f"{site}: dominant code {dom_code} share {dom:.4f} >= {MAX_DOMINANT_SHARE}")
    if distinct < MIN_DISTINCT:
        raise ValueError(f"{site}: only {distinct} distinct codes")
    return {
        "histogram": {str(v): hist[v] for v in range(256) if hist[v]},
        "zero_share": round(zero, 6),
        "dominant_code": dom_code,
        "dominant_share": round(dom, 6),
        "distinct_codes": distinct,
        "transitions_per_byte": round(trans / n, 6),
    }


def manifest_series(recipe_dir: Path) -> dict:
    doc = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    return next(s for s in doc["series"] if s["id"] == SERIES_ID)


def paths(data_root: Path) -> dict:
    return {
        "dl": data_root / "downloads" / DATASET_ID,
        "samples": data_root / "samples" / DATASET_ID / SERIES_ID,
        "index": data_root / "index" / DATASET_ID / "samples.jsonl",
        "stats": data_root / "filtered" / DATASET_ID / "ingest_stats.json",
    }


def check_sidecars(dl: Path, site: str, md5: str) -> None:
    readme = (dl / "readme" / f"NAC_DTM_{site}_README.TXT").read_text(encoding="latin-1")
    if readme_table(readme) != REF_TABLE:
        raise ValueError(f"{site}: README confidence table differs from the reference table")
    xml = (dl / "pds4_labels" / f"NAC_DTM_{site}_CONF.xml").read_text(encoding="utf-8", errors="replace")
    m = re.findall(r"<md5_checksum>([0-9a-f]{32})</md5_checksum>", xml)
    if m != [md5]:
        raise ValueError(f"{site}: PDS4 label md5 {m} != pinned {md5}")


def load_source(dl: Path, row: dict, check_md5: bool = True) -> tuple[bytes, dict]:
    site = row["site"]
    path = dl / "conf" / f"NAC_DTM_{site}_CONF.IMG"
    size = path.stat().st_size
    if size != int(row["size"]):
        raise ValueError(f"{site}: size {size} != pinned {row['size']}")
    raw = path.read_bytes()
    if check_md5 and hashlib.md5(raw).hexdigest() != row["md5"]:
        raise ValueError(f"{site}: md5 mismatch")
    lay = layout(raw[:16384], size)
    if lay["product_id"] != f"NAC_DTM_{site}_CONF":
        raise ValueError(f"{site}: PRODUCT_ID {lay['product_id']}")
    if lay["product_version_id"] != EXPECTED_PRODUCT_VERSION:
        raise ValueError(f"{site}: PRODUCT_VERSION_ID {lay['product_version_id']}")
    for k in ("lines", "line_samples", "record_bytes", "label_records"):
        if lay[k] != int(row[k]):
            raise ValueError(f"{site}: {k} {lay[k]} != pinned {row[k]}")
    img = raw[lay["image_offset"]: lay["image_offset"] + lay["image_bytes"]]
    if len(img) != lay["image_bytes"]:
        raise ValueError(f"{site}: truncated image")
    return img, lay


# ---------------------------------------------------------------- commands
def cmd_selftest(_args) -> int:
    lines, ls = 120, 260
    label = (
        "PDS_VERSION_ID = PDS3\r\nRECORD_TYPE   = FIXED_LENGTH\r\n"
        f"RECORD_BYTES  = {ls}\r\nFILE_RECORDS  = {lines + 2}\r\nLABEL_RECORDS = 2\r\n^IMAGE        = 3\r\n"
        'PRODUCT_ID = NAC_DTM_SYN_CONF\r\nPRODUCT_VERSION_ID = "v1.9"\r\n'
        "OBJECT = IMAGE_MAP_PROJECTION\r\n MAP_PROJECTION_TYPE = EQUIRECTANGULAR\r\n"
        "END_OBJECT = IMAGE_MAP_PROJECTION\r\nOBJECT = IMAGE\r\n"
        f" LINES = {lines}\r\n LINE_SAMPLES = {ls}\r\n SAMPLE_TYPE = MSB_UNSIGNED_INTEGER\r\n"
        " SAMPLE_BITS = 8\r\n CORE_NULL = 0\r\n BANDS = 1\r\nEND_OBJECT = IMAGE\r\n\r\nEND\r\n"
    ).encode()
    assert len(label) <= 2 * ls, len(label)
    label = label + b" " * (2 * ls - len(label))
    codes = [0, 3, 10, 11, 12, 13, 14, 1, 4, 15]
    img = bytes(codes[(i * 7 + (i // ls) * 3) % len(codes)] for i in range(lines * ls))
    blob = label + img
    lay = layout(blob[:16384], len(blob))
    assert blob[lay["image_offset"]: lay["image_offset"] + lay["image_bytes"]] == img
    off, l2, s2, rb = layout_independent(blob[:16384], len(blob))
    assert (off, l2, s2) == (lay["image_offset"], lines, ls) and blob[off: off + l2 * s2] == img
    st = screen("SYN", img)
    assert st["distinct_codes"] == 10 and sum(st["histogram"].values()) == len(img)
    assert _diff_count(b"\x00\x00\x03\x03\x0e") == 2
    for bad in (blob[:-1], blob + b"\x00"):
        try:
            layout(bad[:16384], len(bad))
        except ValueError:
            pass
        else:
            raise AssertionError("size mismatch not rejected")
    try:
        screen("SYN", img[:-1] + b"\x07")
    except ValueError:
        pass
    else:
        raise AssertionError("undocumented code not rejected")
    syn_readme = "x\r\nCONFIDENCE MAP TABLE LOOKUP\r\n  Value\t Description\r\n" + "".join(
        "  " + l.split(" ", 1)[0] + "\t " + l.split(" ", 1)[1] + "\r\n" for l in REF_TABLE[1:]) + "\r\n\r\nz"
    assert readme_table(syn_readme) == REF_TABLE
    print("selftest ok")
    return 0


def cmd_check_download(args) -> int:
    data_root, recipe_dir = Path(args.data_root), Path(args.recipe_dir)
    p = paths(data_root)
    rows = read_sources(recipe_dir)
    plan = ["site\tsize\tmd5\tsha256\tlines\tline_samples\tzero_share\tdominant_code\tdominant_share"]
    for row in rows:
        site = row["site"]
        path = p["dl"] / "conf" / f"NAC_DTM_{site}_CONF.IMG"
        md5, sha = file_digests(path)
        if md5 != row["md5"]:
            raise SystemExit(f"{site}: md5 {md5} != pinned {row['md5']}")
        check_sidecars(p["dl"], site, row["md5"])
        img, lay = load_source(p["dl"], row, check_md5=False)
        bad = sorted({v for v in set(img) if v not in ALLOWED})
        if bad:
            raise SystemExit(f"{site}: values outside the documented code table: {bad[:10]}")
        n = len(img)
        z = img.count(0) / n
        counts = {v: img.count(bytes([v])) for v in ALLOWED}
        dom = max(counts, key=counts.get)
        plan.append(f"{site}\t{path.stat().st_size}\t{md5}\t{sha}\t{lay['lines']}\t{lay['line_samples']}"
                    f"\t{z:.6f}\t{dom}\t{counts[dom] / n:.6f}")
        print(f"ok {site} {lay['lines']}x{lay['line_samples']} zero={z:.4f} dom={dom}:{counts[dom] / n:.4f}")
    (p["dl"] / "download_plan.tsv").write_text("\n".join(plan) + "\n", encoding="utf-8")
    print(f"semantic_validation=ok files={len(rows)}")
    return 0


def cmd_build(args) -> int:
    data_root, recipe_dir = Path(args.data_root), Path(args.recipe_dir)
    p = paths(data_root)
    rows = read_sources(recipe_dir)
    p["samples"].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.bin"):
        old.unlink()
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["stats"].parent.mkdir(parents=True, exist_ok=True)
    index, stats, seen = [], [], {}
    for row in rows:
        site = row["site"]
        check_sidecars(p["dl"], site, row["md5"])
        img, lay = load_source(p["dl"], row)
        st = screen(site, img)
        digest = hashlib.sha256(img).hexdigest()
        if digest in seen:
            raise SystemExit(f"{site}: raster identical to {seen[digest]}")
        seen[digest] = site
        out = p["samples"] / f"NAC_DTM_{site}_CONF.bin"
        out.write_bytes(img)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(img),
            "value_count": len(img),
            "height": lay["lines"],
            "width": lay["line_samples"],
            "site": site,
            "projection": lay["projection"],
            "product_version_id": lay["product_version_id"],
            "source_md5": row["md5"],
            "sample_sha256": digest,
            "min": min(int(k) for k in st["histogram"]),
            "max": max(int(k) for k in st["histogram"]),
        })
        stats.append({"site": site, "lines": lay["lines"], "line_samples": lay["line_samples"],
                      "projection": lay["projection"], **st})
        print(f"built {site} {lay['lines']}x{lay['line_samples']} zero={st['zero_share']:.4f} "
              f"dom={st['dominant_code']}:{st['dominant_share']:.4f} trans={st['transitions_per_byte']:.4f}")
    with p["index"].open("w", encoding="utf-8") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index)
    p["stats"].write_text(json.dumps({"dataset_id": DATASET_ID, "sample_count": len(index),
                                      "total_size_bytes": total, "sites": stats}, indent=1) + "\n")
    ser = manifest_series(recipe_dir)
    if (ser["sample_count"], ser["total_size_bytes"]) != (len(index), total):
        raise SystemExit(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized "
                         f"{len(index)}/{total}")
    print(f"build ok samples={len(index)} bytes={total}")
    return 0


def cmd_verify(args) -> int:
    data_root, recipe_dir = Path(args.data_root), Path(args.recipe_dir)
    p = paths(data_root)
    rows = read_sources(recipe_dir)
    index = [json.loads(l) for l in p["index"].read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(index) != len(rows):
        raise SystemExit(f"index rows {len(index)} != sources {len(rows)}")
    on_disk = sorted(x.name for x in p["samples"].glob("*"))
    expected = sorted(f"NAC_DTM_{r['site']}_CONF.bin" for r in rows)
    if on_disk != expected:
        raise SystemExit("sample directory contents differ from sources.tsv")
    seen = set()
    total = 0
    for row, rec in zip(rows, index):
        site = row["site"]
        src = p["dl"] / "conf" / f"NAC_DTM_{site}_CONF.IMG"
        raw = src.read_bytes()
        if len(raw) != int(row["size"]) or hashlib.md5(raw).hexdigest() != row["md5"]:
            raise SystemExit(f"{site}: source size/md5 mismatch")
        off, lines, ls, _ = layout_independent(raw[:16384], len(raw))
        ref = raw[off: off + lines * ls]
        sample_path = data_root / rec["sample_path"]
        data = sample_path.read_bytes()
        if data != ref:
            raise SystemExit(f"{site}: sample differs from independently sliced source image")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(data),
                "value_count": len(data), "height": lines, "width": ls, "site": site,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/NAC_DTM_{site}_CONF.bin"}
        for k, v in want.items():
            if rec.get(k) != v:
                raise SystemExit(f"{site}: index field {k}={rec.get(k)!r} expected {v!r}")
        st = screen(site, data)  # same code-table / fill / distinct policy as build
        if rec["min"] != min(int(k) for k in st["histogram"]) or rec["max"] != max(int(k) for k in st["histogram"]):
            raise SystemExit(f"{site}: index min/max mismatch")
        if len(set(data[:1 << 20])) == 1 and len(set(data)) == 1:
            raise SystemExit(f"{site}: constant raster")
        d = hashlib.sha256(data).hexdigest()
        if d in seen or d != rec["sample_sha256"]:
            raise SystemExit(f"{site}: duplicate raster or sha256 mismatch")
        seen.add(d)
        total += len(data)
        print(f"verified {site} {lines}x{ls} zero={st['zero_share']:.4f} dom={st['dominant_code']}:"
              f"{st['dominant_share']:.4f} distinct={st['distinct_codes']}")
    ser = manifest_series(recipe_dir)
    if (ser["sample_count"], ser["total_size_bytes"]) != (len(index), total):
        raise SystemExit(f"manifest totals {ser['sample_count']}/{ser['total_size_bytes']} != realized "
                         f"{len(index)}/{total}")
    if total > 1_000_000_000:
        raise SystemExit("primary bytes exceed 1 GB cap")
    print(f"verify ok samples={len(index)} bytes={total}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    for name in ("check-download", "build", "verify"):
        sp = sub.add_parser(name)
        sp.add_argument("--data-root", required=True)
        sp.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "check-download": cmd_check_download,
            "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
