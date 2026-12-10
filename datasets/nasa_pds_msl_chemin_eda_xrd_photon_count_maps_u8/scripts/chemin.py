#!/usr/bin/env python3
"""MSL CheMin EDA (ChmnDiffractionAll) photon-count maps: discovery, payload
validation and build. Pure standard library.

Subcommands
  candidates  index.tab + volume MD5 manifest -> candidates.tsv (all CHEMIN_EDA)
  probes      candidates.tsv -> TSV of label URLs still to probe
  finalize    candidates.tsv + probed labels -> sources.tsv (selection rule)
  check       validate downloaded .lbl/.img pairs against sources.tsv
  build       decode images into samples + samples.jsonl + build_summary.json
"""
import argparse
import csv
import hashlib
import json
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8"
SERIES_ID = "chemin_eda_coka_photon_count_map_u8"
BASE = "https://pds-geosciences.wustl.edu/msl/msl-m-chemin-2-edr-v1/mslcmn_0xxx/"
RECORD_BYTES = 349500
HK_BYTES = 300
LINES = 582
LINE_SAMPLES = 600
IMAGE_BYTES = LINES * LINE_SAMPLES  # 349,200
PER_SOL = 4
# Quality rule (build and verify): a frame with fewer than MIN_NONZERO
# non-zero pixels (no diffraction signal: tube off / empty readout) or with
# fewer than MIN_DISTINCT distinct values is dropped and logged.
MIN_NONZERO = 1000
MIN_DISTINCT = 3
# Content duplicate rule: a frame whose non-zero-pixel set is contained at
# >= CONTAINMENT_MAX (|A & B| / min(|A|, |B|)) in an earlier kept frame is a
# re-processing of the same minor-frame accumulation. Independent frames of one
# analysis night measure 0.1-0.35; re-processed copies 0.99-1.0.
CONTAINMENT_MAX = 0.6
_NZ_TABLE = bytes([48] + [49] * 255)  # byte -> b"0" if zero else b"1"

NAME_RE = re.compile(r"cm[ab]_\d{9}eda\d{11}ch\d{5}m\d")
SOURCE_FIELDS = ["ordinal", "sol", "sclk", "product_id", "sequence_id", "release_id",
                 "sol_eligible", "sol_position", "img_url", "img_bytes", "img_md5",
                 "lbl_url", "lbl_bytes", "lbl_md5"]


# --------------------------------------------------------------------------
# ODL label parsing (top-level keywords + OBJECT blocks)
# --------------------------------------------------------------------------
def parse_label(text):
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    stmts = []
    for line in text.splitlines():
        if not line.strip():
            continue
        if re.match(r"^\s*(\^?[A-Za-z][A-Za-z0-9_:]*)\s*=", line) or line.strip() == "END":
            stmts.append(line.strip())
        elif stmts:
            stmts[-1] += " " + line.strip()
        else:
            raise ValueError("label starts with a continuation line")
    top, objects, stack, group_depth = {}, [], [], 0
    for s in stmts:
        if s == "END":
            break
        k, v = s.split("=", 1)
        k, v = k.strip(), " ".join(v.split())
        if k == "OBJECT":
            stack.append((v, {}))
        elif k == "END_OBJECT":
            if not stack:
                raise ValueError("unbalanced END_OBJECT")
            objects.append(stack.pop())
        elif k == "GROUP":
            group_depth += 1
        elif k == "END_GROUP":
            group_depth -= 1
        elif stack:
            stack[-1][1][k] = v
        elif group_depth == 0:
            if k in top:
                raise ValueError(f"duplicate keyword {k}")
            top[k] = v
    if stack or group_depth:
        raise ValueError("unbalanced OBJECT/GROUP")
    return top, objects


def unq(v):
    v = v.strip()
    if len(v) >= 2 and v[0] == v[-1] == '"':
        v = v[1:-1]
    return v.strip()


def check_label(text, product_id):
    """Return a dict of label facts or raise ValueError."""
    top, objects = parse_label(text)

    def want(key, value):
        got = unq(top.get(key, ""))
        if got != value:
            raise ValueError(f"{key}={got!r} expected {value!r}")

    want("PDS_VERSION_ID", "PDS3")
    want("RECORD_TYPE", "FIXED_LENGTH")
    want("RECORD_BYTES", str(RECORD_BYTES))
    want("FILE_RECORDS", "1")
    want("DATA_SET_ID", "MSL-M-CHEMIN-2-EDR-V1.0")
    want("INSTRUMENT_ID", "CHEMIN")
    want("PRODUCT_TYPE", "CHEMIN_EDA")
    want("PRODUCT_ID", product_id.upper())
    want("APPLICATION_PROCESS_ID", "151")
    want("APPLICATION_PROCESS_NAME", "ChmnDiffractionAll")
    want("MSL:PRODUCT_COMPLETION_STATUS", "COMPLETE_CHECKSUM_PASS")
    want("MSL:TELEMETRY_SOURCE_SIZE", str(RECORD_BYTES))
    img_file = product_id.upper() + ".IMG"
    hk = top.get("^HOUSEKEEPING_TABLE", "").replace(" ", "")
    im = top.get("^IMAGE", "").replace(" ", "")
    if hk != f'("{img_file}",1)':
        raise ValueError(f"^HOUSEKEEPING_TABLE={hk!r}")
    if im != f'("{img_file}",{HK_BYTES + 1}<BYTES>)':
        raise ValueError(f"^IMAGE={im!r}")
    names = sorted(n for n, _ in objects)
    if names != ["HOUSEKEEPING_TABLE", "IMAGE"]:
        raise ValueError(f"objects {names}")
    obj = dict(objects)
    h = obj["HOUSEKEEPING_TABLE"]
    if (unq(h.get("ROWS", "")), unq(h.get("ROW_BYTES", "")), unq(h.get("INTERCHANGE_FORMAT", ""))) != ("1", str(HK_BYTES), "BINARY"):
        raise ValueError("housekeeping table layout")
    i = obj["IMAGE"]
    got = tuple(unq(i.get(k, "")) for k in ("LINES", "LINE_SAMPLES", "SAMPLE_TYPE", "SAMPLE_BITS"))
    if got != (str(LINES), str(LINE_SAMPLES), "MSB_UNSIGNED_INTEGER", "8"):
        raise ValueError(f"image layout {got}")
    extra = set(i) - {"LINES", "LINE_SAMPLES", "SAMPLE_TYPE", "SAMPLE_BITS"}
    if extra:
        raise ValueError(f"unexpected IMAGE keywords {sorted(extra)}")
    return {
        "sol": int(unq(top["PLANET_DAY_NUMBER"])),
        "sclk": unq(top["SPACECRAFT_CLOCK_START_COUNT"]),
        "sequence_id": unq(top["SEQUENCE_ID"]),
        "release_id": unq(top["RELEASE_ID"]),
        "start_time": unq(top["START_TIME"]),
    }


# --------------------------------------------------------------------------
# Image decode
# --------------------------------------------------------------------------
def decode(raw):
    if len(raw) != RECORD_BYTES:
        raise ValueError(f"product size {len(raw)} != {RECORD_BYTES}")
    if raw[:64].lstrip().lower().startswith((b"<html", b"<!doctype")):
        raise ValueError("HTML error page")
    hk = raw[:HK_BYTES]
    image = raw[HK_BYTES:HK_BYTES + IMAGE_BYTES]
    meta = {
        "hk_time": struct.unpack(">I", hk[192:196])[0],
        "hk_sample_wheel_position": struct.unpack(">H", hk[208:210])[0],
        "hk_raw_frame_number": struct.unpack(">H", hk[218:220])[0],
        "hk_frames_per_major_frame": struct.unpack(">H", hk[68:70])[0],
    }
    return image, meta


def image_stats(image):
    hist = [0] * 256
    for v, c in enumerate(_counts(image)):
        hist[v] = c
    nonzero = len(image) - hist[0]
    distinct = sum(1 for c in hist if c)
    total = sum(v * c for v, c in enumerate(hist))
    vmax = max(v for v, c in enumerate(hist) if c)
    return {"zero_fraction": round(hist[0] / len(image), 6), "nonzero_pixels": nonzero,
            "distinct_values": distinct, "photon_sum": total, "max": vmax,
            "min": min(v for v, c in enumerate(hist) if c)}


def _counts(image):
    return [image.count(bytes([v])) for v in range(256)]


def quality_reason(st):
    if st["nonzero_pixels"] < MIN_NONZERO:
        return f"nonzero_pixels {st['nonzero_pixels']} < {MIN_NONZERO}"
    if st["distinct_values"] < MIN_DISTINCT:
        return f"distinct_values {st['distinct_values']} < {MIN_DISTINCT}"
    return None


# --------------------------------------------------------------------------
# Discovery helpers
# --------------------------------------------------------------------------
def read_index(path):
    rows = []
    with open(path, encoding="ascii", newline="") as f:
        for line in f:
            rows.append([x.strip() for x in next(csv.reader([line]))])
    return rows


def read_md5(path):
    md = {}
    with open(path, encoding="ascii") as f:
        for line in f:
            if not line.strip():
                continue
            h, p = line.split(None, 1)
            md[p.strip().replace("\\", "/").lower()] = h.lower()
    return md


def cmd_candidates(a):
    rows = read_index(a.index)
    md = read_md5(a.md5)
    out = []
    for r in rows:
        if r[7] != "CHEMIN_EDA":
            continue
        if r[1] != "MSL-M-CHEMIN-2-EDR-V1.0" or r[3] != "CHEMIN":
            raise SystemExit(f"unexpected index row {r[:8]}")
        rel = (r[4] + r[5]).lower()
        name = Path(rel).stem
        if not NAME_RE.fullmatch(name) or name != r[8].lower():
            raise SystemExit(f"unexpected product name {rel}")
        sol = int(r[12])
        if rel != f"data/sol{sol:05d}/{name}.lbl":
            raise SystemExit(f"path/sol mismatch {rel}")
        img, lbl = rel[:-4] + ".img", rel
        try:
            img_md5, lbl_md5 = md["mslcmn_0xxx/" + img], md["mslcmn_0xxx/" + lbl]
        except KeyError as e:
            raise SystemExit(f"missing from MD5 manifest: {e}")
        out.append({"sol": sol, "sclk": r[16], "product_id": name, "sequence_id": r[18],
                    "release_id": r[6], "img_url": BASE + img, "img_md5": img_md5,
                    "lbl_url": BASE + lbl, "lbl_md5": lbl_md5})
    out.sort(key=lambda x: (x["sol"], float(x["sclk"]), x["product_id"]))
    if len({x["product_id"] for x in out}) != len(out):
        raise SystemExit("duplicate products")
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out[0]), delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(out)
    print(f"candidates={len(out)} sols={len({x['sol'] for x in out})}", file=sys.stderr)


def load_tsv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def cmd_probes(a):
    pdir = Path(a.probe_dir)
    for c in load_tsv(a.candidates):
        if not (pdir / (c["product_id"] + ".lbl")).exists():
            print(f"{c['product_id']}\t{c['lbl_url']}")


def select_evenly(n, k):
    if n <= k:
        return list(range(n))
    return [((2 * j + 1) * n) // (2 * k) for j in range(k)]


def cmd_finalize(a):
    pdir = Path(a.probe_dir)
    cands = load_tsv(a.candidates)
    by_sol, rejected = {}, []
    for c in cands:
        p = pdir / (c["product_id"] + ".lbl")
        raw = p.read_bytes()
        if hashlib.md5(raw).hexdigest() != c["lbl_md5"]:
            rejected.append((c["product_id"], "label md5 mismatch with volume manifest"))
            continue
        try:
            facts = check_label(raw.decode("ascii"), c["product_id"])
        except (ValueError, UnicodeDecodeError, KeyError) as e:
            rejected.append((c["product_id"], str(e)))
            continue
        if facts["sol"] != int(c["sol"]) or facts["sequence_id"] != c["sequence_id"]:
            rejected.append((c["product_id"], "label/index disagreement"))
            continue
        c = dict(c, lbl_bytes=len(raw), sclk=facts["sclk"])
        by_sol.setdefault(int(c["sol"]), []).append(c)
    out = []
    for sol in sorted(by_sol):
        elig = sorted(by_sol[sol], key=lambda x: (float(x["sclk"]), x["product_id"]))
        for pos in select_evenly(len(elig), PER_SOL):
            c = elig[pos]
            out.append(dict(c, sol_eligible=len(elig), sol_position=pos, img_bytes=RECORD_BYTES))
    for i, c in enumerate(out, 1):
        c["ordinal"] = i
    with open(a.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SOURCE_FIELDS, delimiter="\t", lineterminator="\n",
                           extrasaction="ignore")
        w.writeheader()
        w.writerows(out)
    for pid, why in rejected:
        print(f"label_rejected {pid}: {why}", file=sys.stderr)
    print(f"candidates={len(cands)} label_rejected={len(rejected)} sols={len(by_sol)} "
          f"selected={len(out)} img_bytes={len(out) * RECORD_BYTES} "
          f"lbl_bytes={sum(int(c['lbl_bytes']) for c in out)}", file=sys.stderr)


# --------------------------------------------------------------------------
# Download validation and build
# --------------------------------------------------------------------------
def local_name(url):
    return url.rsplit("/", 1)[1]


def check_pair(ddir, r):
    lraw = (ddir / local_name(r["lbl_url"])).read_bytes()
    iraw = (ddir / local_name(r["img_url"])).read_bytes()
    if len(lraw) != int(r["lbl_bytes"]) or hashlib.md5(lraw).hexdigest() != r["lbl_md5"]:
        raise ValueError("label size/md5")
    if len(iraw) != int(r["img_bytes"]) or hashlib.md5(iraw).hexdigest() != r["img_md5"]:
        raise ValueError("image size/md5")
    facts = check_label(lraw.decode("ascii"), r["product_id"])
    if facts["sol"] != int(r["sol"]) or facts["sclk"] != r["sclk"]:
        raise ValueError("label sol/sclk disagree with sources.tsv")
    image, meta = decode(iraw)
    return facts, image, meta, iraw


def cmd_check(a):
    ddir = Path(a.download_dir)
    rows = load_tsv(a.sources)
    for r in rows:
        try:
            check_pair(ddir, r)
        except (ValueError, OSError, UnicodeDecodeError, KeyError) as e:
            raise SystemExit(f"{r['product_id']}: {e}")
    print(f"validated_products={len(rows)} img_bytes={sum(int(r['img_bytes']) for r in rows)}")


def cmd_build(a):
    ddir = Path(a.download_dir)
    sdir = Path(a.samples_dir)
    root = Path(a.data_root).resolve()
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.u8"):
        old.unlink()
    Path(a.index).parent.mkdir(parents=True, exist_ok=True)
    Path(a.stats).parent.mkdir(parents=True, exist_ok=True)
    rows = load_tsv(a.sources)
    index, records, dropped, seen, seen_key = [], [], [], {}, {}
    kept_masks = []  # (mask, popcount, product_id, acq_key) of kept frames
    for r in rows:
        try:
            facts, image, meta, _ = check_pair(ddir, r)
        except (ValueError, OSError, UnicodeDecodeError, KeyError) as e:
            raise SystemExit(f"{r['product_id']}: {e}")
        st = image_stats(image)
        why = quality_reason(st)
        digest = hashlib.sha256(image).hexdigest()
        # Housekeeping acquisition key (CHMN_EDR_HOUSEKEEPING.FMT): TIME (BE
        # uint32, bytes 192:196) and RAW_FRAME_NUMBER (BE uint16, bytes 218:220).
        acq_key = (meta["hk_time"], meta["hk_raw_frame_number"])
        if not why and digest in seen:
            # Same minor frame downlinked again on a later sol (identical IMAGE,
            # only housekeeping bytes differ): keep the first occurrence.
            why = f"duplicate image payload of {seen[digest]} (re-downlink)"
        if not why and acq_key in seen_key:
            # Stored minor frame re-processed (possibly with another energy
            # window) or re-downlinked on a later sol: keep the first occurrence.
            why = ("re-processed/re-downlinked minor frame: same housekeeping TIME and "
                   f"RAW_FRAME_NUMBER {acq_key} as {seen_key[acq_key]}")
        mask = int(image.translate(_NZ_TABLE), 2)
        npix = mask.bit_count()
        if not why:
            for km, kn, kpid, kkey in kept_masks:
                cont = (mask & km).bit_count() / min(npix, kn)
                if cont >= CONTAINMENT_MAX:
                    # Same accumulation re-processed with shifted CCD-frame
                    # boundaries, so TIME/RAW_FRAME_NUMBER differ slightly.
                    why = (f"re-processed minor frame: non-zero-pixel containment {cont:.3f} "
                           f"with {kpid} (housekeeping TIME/RAW_FRAME_NUMBER differ: "
                           f"{kkey} vs {acq_key})")
                    break
        if why:
            dropped.append({"product_id": r["product_id"], "sol": int(r["sol"]), "reason": why})
            print(f"dropped {r['product_id']}: {why}")
            continue
        out = sdir / f"{int(r['ordinal']):04d}_sol{int(r['sol']):05d}_{r['product_id']}.u8"
        out.write_bytes(image)
        seen[digest] = r["product_id"].upper()
        seen_key[acq_key] = r["product_id"].upper()
        kept_masks.append((mask, npix, r["product_id"].upper(), acq_key))
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.resolve().relative_to(root)),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": IMAGE_BYTES, "value_count": IMAGE_BYTES,
            "shape": [LINES, LINE_SAMPLES], "axes": ["ccd_line", "ccd_sample"],
            "product_id": r["product_id"].upper(), "sol": int(r["sol"]), "sclk": r["sclk"],
            "sequence_id": r["sequence_id"], "min": st["min"], "max": st["max"],
            "sha256": digest,
        })
        records.append(dict(product_id=r["product_id"].upper(), sol=int(r["sol"]), sclk=r["sclk"],
                            start_time=facts["start_time"], sequence_id=r["sequence_id"],
                            release_id=facts["release_id"], **meta, **st))
    with open(a.index, "w", encoding="utf-8") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    zf = sorted(x["zero_fraction"] for x in records)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "pinned": len(rows),
        "emitted": len(index), "dropped": dropped,
        "total_bytes": len(index) * IMAGE_BYTES,
        "sols": len({x["sol"] for x in records}),
        "sol_range": [min(x["sol"] for x in records), max(x["sol"] for x in records)] if records else None,
        "zero_fraction_min_median_max": [zf[0], zf[len(zf) // 2], zf[-1]] if zf else None,
        "max_value": max(x["max"] for x in records) if records else None,
        "records": records,
    }
    Path(a.stats).write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"emitted={len(index)} dropped={len(dropped)} bytes={len(index) * IMAGE_BYTES} "
          f"sols={summary['sols']} sol_range={summary['sol_range']} "
          f"zero_fraction={summary['zero_fraction_min_median_max']} max={summary['max_value']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("candidates"); p.add_argument("--index", required=True); p.add_argument("--md5", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("probes"); p.add_argument("--candidates", required=True); p.add_argument("--probe-dir", required=True)
    p = sub.add_parser("finalize"); p.add_argument("--candidates", required=True); p.add_argument("--probe-dir", required=True); p.add_argument("--out", required=True)
    p = sub.add_parser("check"); p.add_argument("--sources", required=True); p.add_argument("--download-dir", required=True)
    p = sub.add_parser("build")
    for k in ("--sources", "--download-dir", "--samples-dir", "--index", "--stats", "--data-root"):
        p.add_argument(k, required=True)
    a = ap.parse_args()
    {"candidates": cmd_candidates, "probes": cmd_probes, "finalize": cmd_finalize,
     "check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
