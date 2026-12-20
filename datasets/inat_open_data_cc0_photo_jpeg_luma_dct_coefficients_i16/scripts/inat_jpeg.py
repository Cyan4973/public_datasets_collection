#!/usr/bin/env python3
"""Build / verify / check-downloads for the iNaturalist CC0 luma DCT coefficient recipe.

  check   validate downloaded original.jpg files against sources.tsv (size, MD5,
          pinned encoder regime, complete entropy decode) and write download_plan.tsv
  build   decode every photo with the fast LUT decoder, write int16 LE samples
          and samples.jsonl
  verify  re-decode every photo with the independent bit-serial reference decoder
          and check samples, index, manifest totals and non-degeneracy
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tomllib
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jpegcoef  # noqa: E402
import inat_regime  # noqa: E402

DATASET_ID = "inat_open_data_cc0_photo_jpeg_luma_dct_coefficients_i16"
SERIES_ID = "inat_q95_luma_dct_coefficients_i16"
EXPECTED_ROWS = 96


def read_sources(path: Path) -> list[dict]:
    lines = path.read_text().splitlines()
    cols = lines[0].split("\t")
    rows = [dict(zip(cols, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    if len(rows) != EXPECTED_ROWS:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_ROWS}")
    if len({r["photo_id"] for r in rows}) != len(rows):
        raise SystemExit("duplicate photo_id in sources.tsv")
    return rows


def paths(args):
    data = Path(args.data_dir)
    if not data.is_absolute():
        data = Path(args.repo_root) / data
    return {
        "data": data,
        "downloads": data / "downloads" / DATASET_ID / "photos",
        "plan": data / "downloads" / DATASET_ID / "download_plan.tsv",
        "samples": data / "samples" / DATASET_ID / SERIES_ID,
        "index": data / "index" / DATASET_ID / "samples.jsonl",
        "filtered": data / "filtered" / DATASET_ID,
    }


def jpg_path(p, row) -> Path:
    return p["downloads"] / f"{row['photo_id']}.jpg"


def to_le_bytes(a: array) -> bytes:
    if sys.byteorder != "little":
        a = array("h", a)
        a.byteswap()
    return a.tobytes()


def check_regime(data: bytes, row: dict) -> dict:
    info = jpegcoef.parse_headers(data)
    inat_regime.check_regime(info, jpegcoef)
    sof = info["sof"]
    if (sof["width"], sof["height"]) != (int(row["width"]), int(row["height"])):
        raise jpegcoef.JpegError("frame size differs from pinned API dimensions")
    return info


# ------------------------------------------------------------------ check

def _check_one(job):
    path, row = job
    data = Path(path).read_bytes()
    if len(data) != int(row["size_bytes"]):
        return row["photo_id"], f"size {len(data)} != {row['size_bytes']}", None
    if hashlib.md5(data).hexdigest() != row["md5"]:
        return row["photo_id"], "md5 mismatch", None
    try:
        info = check_regime(data, row)
        coefs = jpegcoef.decode_luma_lut(data, info)
    except (jpegcoef.JpegError, IndexError) as exc:
        return row["photo_id"], f"invalid JPEG: {exc}", None
    if len(coefs) != inat_regime.Y_VALUES_PER_PHOTO:
        return row["photo_id"], "unexpected coefficient count", None
    return row["photo_id"], None, hashlib.sha256(data).hexdigest()


def cmd_check(args) -> int:
    p = paths(args)
    rows = read_sources(Path(args.sources))
    jobs = [(str(jpg_path(p, r)), r) for r in rows]
    for path, r in jobs:
        if not Path(path).is_file():
            raise SystemExit(f"missing download {path}")
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_check_one, jobs))
    bad = [(pid, err) for pid, err, _ in results if err]
    for pid, err in bad:
        print(f"REJECT photo={pid}: {err}")
    if bad:
        return 1
    sha = {pid: s for pid, _, s in results}
    tmp = p["plan"].with_suffix(".tmp")
    with open(tmp, "w") as fh:
        fh.write("photo_id\tsize_bytes\tmd5\tsha256\tlocal_path\n")
        for r in rows:
            fh.write(f"{r['photo_id']}\t{r['size_bytes']}\t{r['md5']}\t{sha[r['photo_id']]}\t"
                     f"downloads/{DATASET_ID}/photos/{r['photo_id']}.jpg\n")
    os.replace(tmp, p["plan"])
    total = sum(int(r["size_bytes"]) for r in rows)
    print(f"check ok photos={len(rows)} bytes={total} plan={p['plan']}")
    return 0


def workers() -> int:
    return max(1, min(32, (os.cpu_count() or 2) - 1))


def read_plan(p) -> dict:
    lines = p["plan"].read_text().splitlines()
    cols = lines[0].split("\t")
    return {d["photo_id"]: d for d in (dict(zip(cols, ln.split("\t"))) for ln in lines[1:] if ln)}


# ------------------------------------------------------------------ build

def stats_of(a: array) -> dict:
    zeros = a.count(0)
    big = sum(1 for v in a if v > 127 or v < -128)
    return {"min": min(a), "max": max(a), "zero_fraction": zeros / len(a),
            "outside_int8_fraction": big / len(a), "distinct": len(set(a))}


def _build_one(job):
    src, dst, row = job
    data = Path(src).read_bytes()
    info = check_regime(data, row)
    coefs = jpegcoef.decode_luma_lut(data, info)
    if len(coefs) != inat_regime.Y_VALUES_PER_PHOTO:
        raise SystemExit(f"photo {row['photo_id']}: coefficient count {len(coefs)}")
    raw = to_le_bytes(coefs)
    tmp = Path(dst + ".tmp")
    tmp.write_bytes(raw)
    os.replace(tmp, dst)
    st = stats_of(coefs)
    st.update(sha256=hashlib.sha256(raw).hexdigest(), photo_id=row["photo_id"],
              dc_min=min(coefs[0::64]), dc_max=max(coefs[0::64]))
    return st


def cmd_build(args) -> int:
    p = paths(args)
    rows = read_sources(Path(args.sources))
    plan = read_plan(p)
    for r in rows:
        src = jpg_path(p, r)
        if r["photo_id"] not in plan or not src.is_file():
            raise SystemExit(f"photo {r['photo_id']} not downloaded/checked; run download.sh")
        if src.stat().st_size != int(r["size_bytes"]):
            raise SystemExit(f"photo {r['photo_id']} size changed since download check")
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    keep = {f"{r['photo_id']}.bin" for r in rows}
    for f in p["samples"].iterdir():
        if f.name not in keep:
            f.unlink()
    jobs = [(str(jpg_path(p, r)), str(p["samples"] / f"{r['photo_id']}.bin"), r) for r in rows]
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_build_one, jobs))
    tmp = p["index"].with_suffix(".tmp")
    nbytes = 2 * inat_regime.Y_VALUES_PER_PHOTO
    with open(tmp, "w") as fh:
        for r, st in zip(rows, results):
            rec = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{r['photo_id']}.bin",
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": nbytes,
                "value_count": inat_regime.Y_VALUES_PER_PHOTO,
                "photo_id": int(r["photo_id"]),
                "observation_id": int(r["observation_id"]),
                "width": int(r["width"]),
                "height": int(r["height"]),
                "mcus": [int(r["width"]) // 16, int(r["height"]) // 16],
                "y_blocks": inat_regime.Y_VALUES_PER_PHOTO // 64,
                "taxon_name": r["taxon_name"],
                "min": st["min"],
                "max": st["max"],
                "zero_fraction": round(st["zero_fraction"], 6),
                "sha256": st["sha256"],
                "source_sha256": plan[r["photo_id"]]["sha256"],
            }
            fh.write(json.dumps(rec, sort_keys=True) + "\n")
    os.replace(tmp, p["index"])
    agg = {
        "samples": len(results),
        "values": len(results) * inat_regime.Y_VALUES_PER_PHOTO,
        "bytes": len(results) * nbytes,
        "min": min(s["min"] for s in results),
        "max": max(s["max"] for s in results),
        "zero_fraction_mean": sum(s["zero_fraction"] for s in results) / len(results),
        "outside_int8_fraction_mean": sum(s["outside_int8_fraction"] for s in results) / len(results),
        "dc_min": min(s["dc_min"] for s in results),
        "dc_max": max(s["dc_max"] for s in results),
        "per_photo": results,
    }
    (p["filtered"] / "build_stats.json").write_text(json.dumps(agg, indent=1, sort_keys=True))
    print(f"build ok samples={agg['samples']} values={agg['values']} bytes={agg['bytes']} "
          f"range=[{agg['min']},{agg['max']}] zero_mean={agg['zero_fraction_mean']:.4f} "
          f"outside_int8_mean={agg['outside_int8_fraction_mean']:.4f}")
    return 0


# ------------------------------------------------------------------ verify

def _verify_one(job):
    src, dst, row, plan_sha = job
    data = Path(src).read_bytes()
    errs = []
    if hashlib.sha256(data).hexdigest() != plan_sha:
        errs.append("source sha256 differs from download_plan.tsv")
    if hashlib.md5(data).hexdigest() != row["md5"]:
        errs.append("source md5 differs from sources.tsv")
    info = check_regime(data, row)
    ref = jpegcoef.decode_luma_ref(data, info)
    expected = (int(row["width"]) // 8) * (int(row["height"]) // 8) * 64
    if len(ref) != expected:
        errs.append(f"reference decode has {len(ref)} values, expected {expected}")
    raw = Path(dst).read_bytes()
    if raw != to_le_bytes(ref):
        errs.append("sample bytes differ from reference decode")
    got = array("h")
    got.frombytes(raw)
    if sys.byteorder != "little":
        got.byteswap()
    st = stats_of(got)
    if st["distinct"] < 64:
        errs.append(f"degenerate: {st['distinct']} distinct values")
    if not 0.05 < st["zero_fraction"] < 0.97:
        errs.append(f"implausible zero fraction {st['zero_fraction']:.3f}")
    dcs = got[0::64]
    if len(set(dcs)) < 16:
        errs.append("degenerate DC plane")
    if max(dcs) > 1024 or min(dcs) < -1024:
        errs.append("DC outside the 8-bit q95 range")
    return row["photo_id"], errs, hashlib.sha256(raw).hexdigest(), st


def cmd_verify(args) -> int:
    p = paths(args)
    rows = read_sources(Path(args.sources))
    plan = read_plan(p)
    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly one series")
    s = series[0]
    index = [json.loads(ln) for ln in p["index"].read_text().splitlines() if ln.strip()]
    errors = []
    if len(index) != len(rows):
        errors.append(f"index rows {len(index)} != sources {len(rows)}")
    by_pid = {str(rec["photo_id"]): rec for rec in index}
    on_disk = sorted(f.name for f in p["samples"].iterdir())
    if on_disk != sorted(f"{r['photo_id']}.bin" for r in rows):
        errors.append("sample directory does not match sources.tsv")
    nbytes = 2 * inat_regime.Y_VALUES_PER_PHOTO
    for r in rows:
        rec = by_pid.get(r["photo_id"])
        if rec is None:
            errors.append(f"photo {r['photo_id']} missing from index")
            continue
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": nbytes, "value_count": inat_regime.Y_VALUES_PER_PHOTO,
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{r['photo_id']}.bin"}
        for k, v in want.items():
            if rec.get(k) != v:
                errors.append(f"photo {r['photo_id']}: index {k}={rec.get(k)!r} != {v!r}")
        f = p["data"] / rec["sample_path"]
        if f.stat().st_size != nbytes:
            errors.append(f"photo {r['photo_id']}: file size {f.stat().st_size}")
    jobs = [(str(jpg_path(p, r)), str(p["samples"] / f"{r['photo_id']}.bin"), r,
             plan[r["photo_id"]]["sha256"]) for r in rows]
    with ProcessPoolExecutor(max_workers=workers()) as ex:
        results = list(ex.map(_verify_one, jobs))
    hashes = {}
    for pid, errs, h, st in results:
        errors += [f"photo {pid}: {e}" for e in errs]
        if by_pid.get(pid, {}).get("sha256") != h:
            errors.append(f"photo {pid}: index sha256 mismatch")
        if by_pid.get(pid, {}).get("min") != st["min"] or by_pid.get(pid, {}).get("max") != st["max"]:
            errors.append(f"photo {pid}: index min/max mismatch")
        if h in hashes:
            errors.append(f"photo {pid}: duplicate sample of photo {hashes[h]}")
        hashes[h] = pid
    total_bytes = nbytes * len(rows)
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        errors.append(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                      f"!= realized {len(rows)}/{total_bytes}")
    if s["numeric_kind"] != "int" or s["bit_width"] != 16 or s["endianness"] != "little":
        errors.append("manifest type declaration mismatch")
    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        print(f"verify FAILED errors={len(errors)}")
        return 1
    zmean = sum(st["zero_fraction"] for _, _, _, st in results) / len(results)
    print(f"verify ok samples={len(rows)} bytes={total_bytes} "
          f"range=[{min(st['min'] for *_, st in results)},{max(st['max'] for *_, st in results)}] "
          f"zero_mean={zmean:.4f} reference_decoder=bit-serial T.81 F.2.2.3")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["check", "build", "verify"])
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest")
    args = ap.parse_args()
    return {"check": cmd_check, "build": cmd_build, "verify": cmd_verify}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
