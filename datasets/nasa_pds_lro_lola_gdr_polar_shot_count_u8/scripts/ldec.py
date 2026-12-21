#!/usr/bin/env python3
"""LRO LOLA GDR polar LDEC (per-pixel return count) helper: PDS3 label parser,
download validation and build. Pure standard library.

Subcommands:
  selftest                         parser/validator checks on synthetic inputs
  validate-downloads --data-dir D  size/md5/label checks, writes download_inventory.json
  build --data-dir D               emit samples + index + ingest stats
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

DATASET_ID = "nasa_pds_lro_lola_gdr_polar_shot_count_u8"
SERIES_ID = "lola_ldec_polar_count_u8"
RECIPE_DIR = Path(__file__).resolve().parent.parent
SOURCES_TSV = RECIPE_DIR / "sources.tsv"
MAX_SINGLE_VALUE_FRACTION = 0.80
MIN_DISTINCT = 6
CHUNK = 16 * 1024 * 1024


# ---------------------------------------------------------------- label parse
def parse_pds3_label(text: str) -> dict:
    """Parse a PDS3 label into {"top": {...}, "objects": {path: {...}}}.

    Handles OBJECT/END_OBJECT nesting, quoted multi-line strings, {...} sets
    spanning lines and `<unit>` suffixes. Keys are upper-cased; values are raw
    strings with surrounding quotes removed and units split off into
    "<KEY>__UNIT".
    """
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    stack: list[str] = []
    out: dict = {"top": {}, "objects": {}}
    i = 0
    n = len(lines)
    while i < n:
        raw = lines[i]
        i += 1
        s = raw.strip()
        if not s or s.startswith("/*"):
            continue
        if s == "END":
            break
        if "=" not in s:
            continue
        key, val = s.split("=", 1)
        key = key.strip().upper()
        val = val.strip()
        # continuation for quoted strings and {} sets
        if val.startswith('"') and (val.count('"') % 2 == 1):
            while i < n and val.count('"') % 2 == 1:
                val += " " + lines[i].strip()
                i += 1
        if val.startswith("{") and "}" not in val:
            while i < n and "}" not in val:
                val += " " + lines[i].strip()
                i += 1
        if key == "OBJECT":
            stack.append(val.upper())
            out["objects"].setdefault("/".join(stack), {})
            continue
        if key == "END_OBJECT":
            if not stack or stack[-1] != val.upper():
                raise ValueError(f"unbalanced END_OBJECT {val!r} (stack={stack})")
            stack.pop()
            continue
        target = out["objects"]["/".join(stack)] if stack else out["top"]
        unit = None
        m = re.fullmatch(r"(.*?)\s*<([^>]*)>", val)
        if m and not val.startswith('"'):
            val, unit = m.group(1).strip(), m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        target[key] = val
        if unit is not None:
            target[key + "__UNIT"] = unit
    if stack:
        raise ValueError(f"unterminated OBJECT(s): {stack}")
    return out


def _int(d: dict, key: str) -> int:
    v = d.get(key)
    if v is None or not re.fullmatch(r"[+-]?\d+", v):
        raise ValueError(f"label field {key} missing or not an integer: {v!r}")
    return int(v)


def check_ldec_label(text: str, row: dict | None = None) -> dict:
    """Require the u8 LDEC count-image declarations; return key facts."""
    lab = parse_pds3_label(text)
    top = lab["top"]
    objs = lab["objects"]
    img_key = "UNCOMPRESSED_FILE/IMAGE"
    if img_key not in objs:
        raise ValueError("label has no UNCOMPRESSED_FILE/IMAGE object")
    uf = objs["UNCOMPRESSED_FILE"]
    img = objs[img_key]
    proj = objs.get("IMAGE_MAP_PROJECTION", {})
    errs = []
    if top.get("DATA_SET_ID") != "LRO-L-LOLA-4-GDR-V1.0":
        errs.append(f"DATA_SET_ID={top.get('DATA_SET_ID')!r}")
    if top.get("PRODUCT_VERSION_ID") != "V2.1":
        errs.append(f"PRODUCT_VERSION_ID={top.get('PRODUCT_VERSION_ID')!r}")
    if top.get("INSTRUMENT_ID") != "LOLA":
        errs.append(f"INSTRUMENT_ID={top.get('INSTRUMENT_ID')!r}")
    if img.get("NAME") != "COUNT":
        errs.append(f"IMAGE NAME={img.get('NAME')!r}")
    if img.get("SAMPLE_TYPE") != "LSB_INTEGER":
        errs.append(f"SAMPLE_TYPE={img.get('SAMPLE_TYPE')!r}")
    if img.get("SAMPLE_BITS") != "8":
        errs.append(f"SAMPLE_BITS={img.get('SAMPLE_BITS')!r}")
    if img.get("SCALING_FACTOR") != "1":
        errs.append(f"SCALING_FACTOR={img.get('SCALING_FACTOR')!r}")
    if img.get("OFFSET") != "0":
        errs.append(f"OFFSET={img.get('OFFSET')!r}")
    if uf.get("RECORD_TYPE") != "FIXED_LENGTH":
        errs.append(f"RECORD_TYPE={uf.get('RECORD_TYPE')!r}")
    if errs:
        raise ValueError("label declarations differ: " + "; ".join(errs))
    lines = _int(img, "LINES")
    samples = _int(img, "LINE_SAMPLES")
    recs = _int(uf, "FILE_RECORDS")
    rbytes = _int(uf, "RECORD_BYTES")
    if not (lines == samples == recs == rbytes):
        raise ValueError(
            f"LINES={lines} LINE_SAMPLES={samples} FILE_RECORDS={recs} RECORD_BYTES={rbytes} not all equal")
    lmin = _int(img, "MINIMUM")
    lmax = _int(img, "MAXIMUM")
    if lmin != 0 or not (0 < lmax <= 255):
        raise ValueError(f"label MINIMUM/MAXIMUM out of uint8 count range: {lmin}/{lmax}")
    scale = proj.get("MAP_SCALE")
    if proj.get("MAP_PROJECTION_TYPE") != "POLAR STEREOGRAPHIC" or scale is None:
        raise ValueError("not a polar stereographic map product")
    phase = re.search(r"through mission phase\s+(LRO_[A-Z]+_\d+)", top.get("DESCRIPTION", ""))
    facts = {
        "product_id": top.get("PRODUCT_ID"),
        "file_name": uf.get("FILE_NAME"),
        "lines": lines,
        "line_samples": samples,
        "label_minimum": lmin,
        "label_maximum": lmax,
        "map_scale_m": int(float(scale)),
        "center_latitude": int(float(proj.get("CENTER_LATITUDE", "nan"))),
        "minimum_latitude": float(proj.get("MINIMUM_LATITUDE", "nan")),
        "maximum_latitude": float(proj.get("MAXIMUM_LATITUDE", "nan")),
        "product_creation_time": top.get("PRODUCT_CREATION_TIME"),
        "start_time": top.get("START_TIME"),
        "stop_time": top.get("STOP_TIME"),
        "mission_phase_through": phase.group(1) if phase else None,
    }
    if row is not None:
        exp = {
            "product_id": row["product"].upper() + "_IMG",
            "file_name": row["product"].upper() + ".IMG",
            "lines": int(row["lines"]),
            "label_maximum": int(row["label_maximum"]),
            "map_scale_m": int(row["map_scale_m"]),
            "center_latitude": 90 if row["pole"] == "N" else -90,
            "product_creation_time": row["product_creation"],
            "mission_phase_through": row["mission_phase_through"],
        }
        bad = {k: (facts[k], v) for k, v in exp.items() if facts[k] != v}
        if bad:
            raise ValueError(f"label facts differ from sources.tsv: {bad}")
        if lines * samples != int(row["img_bytes"]):
            raise ValueError("sources.tsv img_bytes != LINES*LINE_SAMPLES")
    return facts


# ---------------------------------------------------------------- stats
def u8_stats(data: bytes) -> dict:
    present = set()
    mv = memoryview(data)
    for off in range(0, len(data), CHUNK):
        present.update(mv[off:off + CHUNK].tobytes())
    hist = [0] * 256
    for v in present:
        hist[v] = data.count(bytes((v,)))
    total = len(data)
    if sum(hist) != total:
        raise ValueError("histogram does not sum to value count")
    top_v = max(range(256), key=lambda v: hist[v])
    return {
        "min": min(present),
        "max": max(present),
        "distinct_values": len(present),
        "zero_fraction": hist[0] / total,
        "mode_value": top_v,
        "mode_fraction": hist[top_v] / total,
        "mean": sum(v * c for v, c in enumerate(hist)) / total,
        "histogram": hist,
    }


def check_stats(name: str, st: dict, facts: dict) -> None:
    if st["min"] != facts["label_minimum"] or st["max"] != facts["label_maximum"]:
        raise ValueError(
            f"{name}: recomputed min/max {st['min']}/{st['max']} != label "
            f"{facts['label_minimum']}/{facts['label_maximum']}")
    if st["mode_fraction"] >= MAX_SINGLE_VALUE_FRACTION:
        raise ValueError(f"{name}: value {st['mode_value']} fills {st['mode_fraction']:.3f} >= 0.80")
    if st["distinct_values"] < MIN_DISTINCT:
        raise ValueError(f"{name}: only {st['distinct_values']} distinct values")


# ---------------------------------------------------------------- io helpers
def load_sources(path: Path = SOURCES_TSV) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    seen = set()
    for r in rows:
        key = (r["pole"], r["map_scale_m"])
        if key in seen:
            # Same pole + same pixel size means one map is a byte-exact crop
            # of the other (e.g. ldec_85s_40m inside ldec_80s_40m).
            raise ValueError(f"duplicate pole/pixel-size pair in sources: {key}")
        seen.add(key)
    return rows


def file_digests(path: Path) -> tuple[str, str]:
    md5 = hashlib.md5()
    sha = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            md5.update(chunk)
            sha.update(chunk)
    return md5.hexdigest(), sha.hexdigest()


def resolve_data_dir(arg: str, repo_root: Path) -> Path:
    p = Path(arg)
    return p if p.is_absolute() else (repo_root / p)


# ---------------------------------------------------------------- commands
def cmd_validate_downloads(data_dir: Path) -> None:
    dl = data_dir / "downloads" / DATASET_ID
    rows = load_sources()
    records = []
    for r in rows:
        lbl = dl / f"{r['product']}.lbl"
        img = dl / f"{r['product']}.img"
        for p in (lbl, img):
            if not p.is_file():
                raise SystemExit(f"missing {p}")
        if lbl.stat().st_size != int(r["lbl_bytes"]):
            raise SystemExit(f"{lbl.name}: size {lbl.stat().st_size} != {r['lbl_bytes']}")
        if hashlib.md5(lbl.read_bytes()).hexdigest() != r["lbl_md5"]:
            raise SystemExit(f"{lbl.name}: md5 differs from the PDS volume MD5 list")
        facts = check_ldec_label(lbl.read_text(encoding="ascii"), r)
        size = img.stat().st_size
        if size != int(r["img_bytes"]) or size != facts["lines"] * facts["line_samples"]:
            raise SystemExit(f"{img.name}: size {size} != LINES*LINE_SAMPLES / pinned {r['img_bytes']}")
        md5, sha = file_digests(img)
        if md5 != r["img_md5"]:
            raise SystemExit(f"{img.name}: md5 {md5} != pinned {r['img_md5']}")
        records.append({"product": r["product"], "img_bytes": size, "img_md5": md5,
                        "img_sha256": sha, "lbl_md5": r["lbl_md5"], **facts})
        print(f"ok {r['product']} bytes={size} md5={md5} sha256={sha}")
    inv = {"dataset_id": DATASET_ID, "total_img_bytes": sum(x["img_bytes"] for x in records),
           "records": records}
    (dl / "download_inventory.json").write_text(json.dumps(inv, indent=2) + "\n", encoding="utf-8")
    print(f"semantic_validation=ok files={len(records)} total_img_bytes={inv['total_img_bytes']}")


def cmd_build(data_dir: Path) -> None:
    dl = data_dir / "downloads" / DATASET_ID
    out_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_dir / "index" / DATASET_ID
    flt_dir = data_dir / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    inv_path = dl / "download_inventory.json"
    inv = {x["product"]: x for x in json.loads(inv_path.read_text())["records"]} if inv_path.is_file() else {}
    rows = load_sources()
    index_rows = []
    stats_out = []
    for r in rows:
        name = r["product"]
        lbl = dl / f"{name}.lbl"
        img = dl / f"{name}.img"
        if hashlib.md5(lbl.read_bytes()).hexdigest() != r["lbl_md5"]:
            raise SystemExit(f"{name}: label md5 mismatch")
        facts = check_ldec_label(lbl.read_text(encoding="ascii"), r)
        data = img.read_bytes()
        n = facts["lines"] * facts["line_samples"]
        if len(data) != n:
            raise SystemExit(f"{name}: IMG size {len(data)} != {n}")
        md5 = hashlib.md5(data).hexdigest()
        if md5 != r["img_md5"]:
            raise SystemExit(f"{name}: IMG md5 mismatch")
        sha = hashlib.sha256(data).hexdigest()
        if name in inv and inv[name]["img_sha256"] != sha:
            raise SystemExit(f"{name}: IMG sha256 differs from download inventory")
        st = u8_stats(data)
        check_stats(name, st, facts)
        rel = Path("samples") / DATASET_ID / SERIES_ID / f"{name}.bin"
        tmp = data_dir / (str(rel) + ".tmp")
        tmp.write_bytes(data)  # uint8: raw bytes as stored, row-major
        tmp.replace(data_dir / rel)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": name,
            "sample_path": str(rel),
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": n,
            "value_count": n,
            "shape": [facts["lines"], facts["line_samples"]],
            "min": st["min"],
            "max": st["max"],
            "zero_fraction": round(st["zero_fraction"], 6),
            "distinct_values": st["distinct_values"],
            "mode_value": st["mode_value"],
            "mode_fraction": round(st["mode_fraction"], 6),
            "mean": round(st["mean"], 6),
            "sha256": sha,
            "source_product": facts["product_id"],
            "source_img_md5": md5,
            "pole": r["pole"],
            "map_scale_m": facts["map_scale_m"],
            "latitude_range_deg": [facts["minimum_latitude"], facts["maximum_latitude"]],
            "label_minimum": facts["label_minimum"],
            "label_maximum": facts["label_maximum"],
            "product_creation_time": facts["product_creation_time"],
            "mission_phase_through": facts["mission_phase_through"],
        }
        index_rows.append(row)
        stats_out.append({**{k: row[k] for k in ("sample_id", "shape", "min", "max", "zero_fraction",
                                                  "distinct_values", "mode_fraction", "mean")},
                          "histogram": st["histogram"]})
        print(f"sample {name} shape={row['shape']} max={st['max']} zero_frac={st['zero_fraction']:.4f} "
              f"distinct={st['distinct_values']} top_frac={st['mode_fraction']:.4f}")
        del data
    with (idx_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in index_rows)
    (flt_dir / "ingest_stats.json").write_text(json.dumps(
        {"dataset_id": DATASET_ID, "sample_count": len(index_rows), "total_size_bytes": total,
         "samples": stats_out}, indent=1) + "\n", encoding="utf-8")
    print(f"build ok samples={len(index_rows)} total_bytes={total}")


# ---------------------------------------------------------------- self-test
SYN_LABEL = """PDS_VERSION_ID            = "PDS3"
PRODUCT_VERSION_ID        = "V2.1"
DATA_SET_ID               = "LRO-L-LOLA-4-GDR-V1.0"
PRODUCT_ID                = "LDEC_99N_7M_IMG"
INSTRUMENT_ID             = "LOLA"
MISSION_PHASE_NAME        = {{"COMMISSIONING","NOMINAL MISSION","SCIENCE
                              MISSION"}}
PRODUCT_CREATION_TIME     = 2016-09-15
DESCRIPTION               = "Counts map. The product is made using data
   acquired by the LOLA instrument through mission phase LRO_ES_45.
   Second paragraph."

OBJECT                    = UNCOMPRESSED_FILE
FILE_NAME                 = "LDEC_99N_7M.IMG"
RECORD_TYPE               = FIXED_LENGTH
FILE_RECORDS              = {n}
RECORD_BYTES              = {n}
^IMAGE                    = "LDEC_99N_7M.IMG"
  OBJECT                  = IMAGE
    NAME                  = COUNT
    DESCRIPTION           = "Each sample represents a number corresponding
      to the number of data points. "
    LINES                 = {n}
    LINE_SAMPLES          = {n}
    MINIMUM               = 0
    MAXIMUM               = {mx}
    SAMPLE_TYPE           = LSB_INTEGER
    SAMPLE_BITS           = {bits}
    UNIT                  = "N/A"
    SCALING_FACTOR        = 1
    OFFSET                = 0
  END_OBJECT              = IMAGE
END_OBJECT                = UNCOMPRESSED_FILE
OBJECT                    = IMAGE_MAP_PROJECTION
 MAP_PROJECTION_TYPE          = "POLAR STEREOGRAPHIC"
 CENTER_LATITUDE              = 90 <deg>
 MAP_SCALE                    = 7 <m/pix>
 MAXIMUM_LATITUDE             = 90 <deg>
 MINIMUM_LATITUDE             = 87.5 <deg>
END_OBJECT                    = IMAGE_MAP_PROJECTION
END
"""


def cmd_selftest() -> None:
    def expect_fail(text, why):
        try:
            check_ldec_label(text)
        except ValueError:
            return
        raise SystemExit(f"selftest: label accepted but should fail ({why})")

    good = SYN_LABEL.format(n=64, mx=200, bits=8)
    f = check_ldec_label(good)
    assert f["lines"] == 64 and f["label_maximum"] == 200 and f["map_scale_m"] == 7, f
    assert f["mission_phase_through"] == "LRO_ES_45", f
    assert f["center_latitude"] == 90 and f["minimum_latitude"] == 87.5, f
    expect_fail(SYN_LABEL.format(n=64, mx=200, bits=16), "16-bit")
    expect_fail(good.replace("SCALING_FACTOR        = 1", "SCALING_FACTOR        = 0.5"), "scaled")
    expect_fail(good.replace("OFFSET                = 0", "OFFSET                = 3"), "offset")
    expect_fail(good.replace("RECORD_BYTES              = 64", "RECORD_BYTES              = 128"), "record bytes")
    expect_fail(good.replace("LSB_INTEGER", "MSB_INTEGER"), "sample type")
    expect_fail(good.replace("NAME                  = COUNT", "NAME                  = ELEVATION"), "name")
    expect_fail(SYN_LABEL.format(n=64, mx=300, bits=8), "max > 255")
    expect_fail(good.replace("  END_OBJECT              = IMAGE\n", ""), "unbalanced")
    # stats on a synthetic raster with values >127 (unsigned read)
    data = bytes([0] * 1000 + [1] * 500 + [2] * 200 + [3, 4, 5, 6, 200] * 20)
    st = u8_stats(data)
    assert st["min"] == 0 and st["max"] == 200 and st["distinct_values"] == 8, st
    assert st["histogram"][200] == 20 and abs(st["zero_fraction"] - 1000 / 1800) < 1e-12, st
    check_stats("syn", st, {"label_minimum": 0, "label_maximum": 200})
    try:
        check_stats("syn", u8_stats(bytes([0] * 900 + list(range(1, 101)))),
                    {"label_minimum": 0, "label_maximum": 100})
    except ValueError:
        pass
    else:
        raise SystemExit("selftest: 90% zero raster accepted")
    # pole/pixel-size duplicate rule
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "s.tsv"
        p.write_text("product\tpole\tmap_scale_m\na\tS\t40\nb\tS\t40\n")
        try:
            load_sources(p)
        except ValueError:
            pass
        else:
            raise SystemExit("selftest: duplicate pole/pixel pair accepted")
    load_sources()
    print("selftest ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["selftest", "validate-downloads", "build"])
    ap.add_argument("--data-dir", default=os.environ.get("DATA_DIR", ".data"))
    ap.add_argument("--repo-root", default=str(RECIPE_DIR.parent.parent))
    a = ap.parse_args()
    if a.command == "selftest":
        cmd_selftest()
        return
    data_dir = resolve_data_dir(a.data_dir, Path(a.repo_root))
    if a.command == "validate-downloads":
        cmd_validate_downloads(data_dir)
    else:
        cmd_build(data_dir)


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        sys.exit(f"error: {exc}")
