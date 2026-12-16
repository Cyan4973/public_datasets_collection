#!/usr/bin/env python3
"""MER MIMOS II Moessbauer EDR helpers: source plan, PDS3 label parsing,
24-bit spectrum decoding, and the build step.

Pure standard library. Used by discover.sh (plan), download.sh (payload
validation) and build.sh (sample emission). verify.sh uses the independent
implementation in verify_mb.py.

Sub-commands:
  plan     <mer1_index.tab> <mer1.md5> <mer2_index.tab> <mer2.md5> <out.tsv>
  check    <sources.tsv> <download_dir>
  build    <sources.tsv> <data_dir>
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import sys
from array import array
from pathlib import Path

DATASET_ID = "nasa_pds_mer_mb_edr_moessbauer_spectra_i32"
HOST = "https://pds-geosciences.wustl.edu/mer"
ROVERS = ("mer1", "mer2")
RECORD_BYTES = 32768
FILE_RECORDS = 5
DAT_BYTES = RECORD_BYTES * FILE_RECORDS  # 163,840: full 5-block "EDR" product
CHANNELS = 512  # channel 0 = lifetime (drive cycles), 1..511 = counts
COUNTERS = 5  # 1-4 backscatter counters, 5 = reference channel
REFERENCE_COUNTER = 5
VALUE_LIMIT = 1 << 23  # 3-byte LSB_INTEGER: valid counts are 0..2^23-1
# Array name -> (expected AXIS_ITEMS, temperature-window numbers per the EDR SIS)
ARRAYS = (
    ("MOESSBAUER_SPECTRA_1", (6, 5, 512), tuple(range(8, 14))),
    ("MOESSBAUER_SPECTRA_2", (7, 5, 512), tuple(range(1, 8))),
)
SERIES_BACK = "mb_backscatter_counts_i32"
SERIES_REF = "mb_reference_counts_i32"
SERIES_LIFE = "mb_spectrum_lifetime_i32"
PLAN_FIELDS = ("ordinal", "rover", "sol", "product_id", "dat_name", "dat_url", "dat_md5",
               "lbl_name", "lbl_url", "lbl_md5", "dat_bytes")


# ----------------------------------------------------------------------------
# Source plan (metadata only)
# ----------------------------------------------------------------------------

def read_md5_manifest(path: Path) -> dict[str, str]:
    out = {}
    for line in path.read_text(encoding="latin-1").splitlines():
        m = re.fullmatch(r"([0-9A-Fa-f]{32})\s+(\S+)", line.strip())
        if m:
            out[m.group(2).replace("\\", "/").lower()] = m.group(1).lower()
    if not out:
        raise ValueError(f"{path}: no MD5 entries")
    return out


def read_index(path: Path) -> list[dict[str, str]]:
    rows = []
    raw = path.read_bytes()
    lines = raw.split(b"\r\n")
    if lines and lines[-1] == b"":
        lines.pop()
    for ln in lines:
        if len(ln) != 404:  # ROW_BYTES 406 including CR LF
            raise ValueError(f"{path}: unexpected index row length {len(ln)}")
        f = next(csv.reader([ln.decode("ascii")]))
        if len(f) != 20:
            raise ValueError(f"{path}: expected 20 columns, got {len(f)}")
        rows.append({"volume": f[0].strip(), "path": f[1].strip(), "file": f[2].strip(),
                     "product_id": f[3].strip(), "product_type": f[4].strip(),
                     "sol": int(f[9])})
    return rows


def make_plan(pairs: list[tuple[Path, Path]]) -> list[dict[str, str]]:
    plan = []
    for rover, (idx_path, md5_path) in zip(ROVERS, pairs):
        md5 = read_md5_manifest(md5_path)
        vol = f"{rover}mb_0xxx"
        for r in read_index(idx_path):
            if r["volume"].lower() != vol or r["product_type"] != "MB_EDR":
                raise ValueError(f"unexpected index row {r}")
            pid = r["product_id"]
            if not re.fullmatch(r"[12]B\d{9}[A-Z0-9]{3}[A-Z0-9_]{4}N\d{4}N0M1", pid):
                raise ValueError(f"unexpected product id {pid}")
            if pid[11:14] != "EDR":
                continue  # ED5 = block-5-only backup product (SIS: no new data)
            if r["file"] != pid + ".LBL":
                raise ValueError(f"label name mismatch {r}")
            m = re.fullmatch(r"DATA/SOL(\d{4})/", r["path"])
            if not m or int(m.group(1)) != r["sol"]:
                raise ValueError(f"bad path {r}")
            d = r["path"].lower()
            stem = pid.lower()
            dat_key, lbl_key = f"{vol}/{d}{stem}.dat", f"{vol}/{d}{stem}.lbl"
            if dat_key not in md5 or lbl_key not in md5:
                raise ValueError(f"{pid} missing from volume MD5 manifest")
            base = f"{HOST}/{rover}-m-mb-2-edr-ops-v1/{vol}/{d}"
            plan.append({"rover": rover, "sol": str(r["sol"]), "product_id": pid,
                         "dat_name": stem + ".dat", "dat_url": base + stem + ".dat",
                         "dat_md5": md5[dat_key], "lbl_name": stem + ".lbl",
                         "lbl_url": base + stem + ".lbl", "lbl_md5": md5[lbl_key],
                         "dat_bytes": str(DAT_BYTES)})
    for i, row in enumerate(plan, 1):
        row["ordinal"] = str(i)
    if len({r["product_id"] for r in plan}) != len(plan):
        raise ValueError("duplicate product ids")
    return plan


def read_plan(path: Path) -> list[dict[str, str]]:
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if not rows or tuple(rows[0].keys()) != PLAN_FIELDS:
        raise ValueError("sources.tsv header changed")
    return rows


# ----------------------------------------------------------------------------
# PDS3 ODL label parsing (statement tokenizer + OBJECT/GROUP tree)
# ----------------------------------------------------------------------------

def _statements(text: str):
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    i, n = 0, len(text)
    while i < n:
        while i < n and text[i] in " \t\r\n":
            i += 1
        if i >= n:
            return
        m = re.compile(r"(\^?[A-Za-z][A-Za-z0-9_:]*)").match(text, i)
        if not m:
            raise ValueError(f"ODL syntax error near {text[i:i + 40]!r}")
        key = m.group(1)
        i = m.end()
        if key == "END":
            return
        while i < n and text[i] in " \t":
            i += 1
        if i >= n or text[i] != "=":
            raise ValueError(f"ODL: missing '=' after {key}")
        i += 1
        while i < n and text[i] in " \t":
            i += 1
        if i < n and text[i] == '"':
            j = text.index('"', i + 1)
            yield key, text[i:j + 1]
            i = j + 1
        elif i < n and text[i] in "({":
            depth, j = 0, i
            while j < n:
                c = text[j]
                if c == '"':
                    j = text.index('"', j + 1)
                elif c in "({":
                    depth += 1
                elif c in ")}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            yield key, text[i:j + 1]
            i = j + 1
        else:
            j = i
            while j < n and text[j] not in "\r\n":
                j += 1
            yield key, text[i:j].strip()
            i = j


def parse_odl(text: str) -> dict:
    root: dict = {"_kind": "ROOT", "_children": []}
    stack = [root]
    for key, val in _statements(text):
        if key in ("OBJECT", "GROUP"):
            node = {"_kind": key, "_type": val, "_children": []}
            stack[-1]["_children"].append(node)
            stack.append(node)
        elif key in ("END_OBJECT", "END_GROUP"):
            if len(stack) == 1 or stack[-1]["_kind"] != key[4:]:
                raise ValueError(f"ODL: unbalanced {key}")
            stack.pop()
        else:
            if key in stack[-1]:
                raise ValueError(f"ODL: duplicate keyword {key}")
            stack[-1][key] = val
    if len(stack) != 1:
        raise ValueError("ODL: unterminated OBJECT/GROUP")
    return root


def _unq(v: str) -> str:
    v = v.strip()
    return v[1:-1].strip() if len(v) >= 2 and v[0] == '"' and v[-1] == '"' else v


def _int(v: str) -> int:
    return int(_unq(v).split("<")[0].strip())


def _tuple(v: str) -> tuple[int, ...]:
    v = v.strip()
    if not (v.startswith("(") and v.endswith(")")):
        return (int(v),)
    return tuple(int(x) for x in v[1:-1].replace("\n", " ").split(","))


def label_layout(label_text: str, row: dict[str, str]) -> dict:
    """Validate a full MB EDR label and return the file byte offsets of the
    two Moessbauer spectrum arrays (read from START_BYTE, not hardcoded)."""
    t = parse_odl(label_text)
    rover = row["rover"]
    expect = {
        "PDS_VERSION_ID": "PDS3", "RECORD_TYPE": "FIXED_LENGTH",
        "PRODUCT_TYPE": "MB_EDR", "INSTRUMENT_ID": "MB",
        "INSTRUMENT_HOST_ID": rover.upper(),
        "DATA_SET_ID": f"{rover.upper()}-M-MB-2-EDR-OPS-V1.0",
        "PRODUCT_ID": row["product_id"],
    }
    for k, v in expect.items():
        if _unq(t.get(k, "")) != v:
            raise ValueError(f"label {k}={t.get(k)!r}, expected {v!r}")
    if _int(t["RECORD_BYTES"]) != RECORD_BYTES or _int(t["FILE_RECORDS"]) != FILE_RECORDS:
        raise ValueError("label RECORD_BYTES/FILE_RECORDS mismatch")
    ptr = t.get("^COLLECTION", "").strip()
    base = 0
    m = re.fullmatch(r'"([^"]+)"', ptr)
    if not m:
        m = re.fullmatch(r'\(\s*"([^"]+)"\s*,\s*(\d+)\s*(<BYTES>)?\s*\)', ptr)
        if m:
            off = int(m.group(2)) - 1
            base = off if m.group(3) else off * RECORD_BYTES
    if not m or m.group(1).lower() != row["dat_name"]:
        raise ValueError(f"label ^COLLECTION {ptr!r} does not point at {row['dat_name']}")
    colls = [c for c in t["_children"] if c["_kind"] == "OBJECT" and c["_type"] == "COLLECTION"]
    if len(colls) != 1 or _unq(colls[0].get("NAME", "")) != "MOESSBAUER_DATA_FILE":
        raise ValueError("label has no unique MOESSBAUER_DATA_FILE collection")
    coll = colls[0]
    if base + _int(coll["BYTES"]) != DAT_BYTES:
        raise ValueError("collection does not span the 163,840-byte product")
    arrays = {}
    for c in coll["_children"]:
        if c["_kind"] == "OBJECT" and c["_type"] == "ARRAY":
            arrays.setdefault(_unq(c.get("NAME", "")), []).append(c)
    out = []
    spans = []
    for name, axes, windows in ARRAYS:
        found = arrays.get(name, [])
        if len(found) != 1:
            raise ValueError(f"label: expected one {name} array, found {len(found)}")
        a = found[0]
        if _tuple(a["AXIS_ITEMS"]) != axes or _int(a["AXES"]) != 3:
            raise ValueError(f"{name}: AXIS_ITEMS {a.get('AXIS_ITEMS')} != {axes}")
        els = [e for e in a["_children"] if e["_type"] == "ELEMENT"]
        if len(els) != 1 or _unq(els[0].get("DATA_TYPE", "")) != "LSB_INTEGER" or _int(els[0]["BYTES"]) != 3:
            raise ValueError(f"{name}: element is not a 3-byte LSB_INTEGER")
        nbytes = axes[0] * axes[1] * axes[2] * 3
        if "BYTES" in a and _int(a["BYTES"]) != nbytes:
            raise ValueError(f"{name}: BYTES {a['BYTES']} != {nbytes}")
        start = base + _int(a["START_BYTE"]) - 1
        if start < 0 or start + nbytes > DAT_BYTES:
            raise ValueError(f"{name}: span outside the product")
        spans.append((start, start + nbytes))
        out.append({"name": name, "offset": start, "bytes": nbytes, "windows": windows,
                    "n_windows": axes[0], "n_counters": axes[1], "n_channels": axes[2]})
    spans.sort()
    if spans[0][1] > spans[1][0]:
        raise ValueError("spectrum arrays overlap")
    return {"arrays": out}


# ----------------------------------------------------------------------------
# Decoding and retention
# ----------------------------------------------------------------------------

def decode_i24le(buf: bytes) -> list[int]:
    if len(buf) % 3:
        raise ValueError("24-bit buffer length not a multiple of 3")
    return [int.from_bytes(buf[i:i + 3], "little", signed=True) for i in range(0, len(buf), 3)]


def spectra(dat: bytes, layout: dict):
    """Yield (array_name, window_number, counter, lifetime, counts[511]) in file order."""
    if len(dat) != DAT_BYTES:
        raise ValueError(f"product size {len(dat)} != {DAT_BYTES}")
    for a in layout["arrays"]:
        vals = decode_i24le(dat[a["offset"]:a["offset"] + a["bytes"]])
        k = 0
        for wi in range(a["n_windows"]):
            for ci in range(a["n_counters"]):
                s = vals[k:k + CHANNELS]
                k += CHANNELS
                yield a["name"], a["windows"][wi], ci + 1, s[0], s[1:]


def classify(lifetime: int, counts: list[int]) -> str:
    """Retention rule shared with verify_mb.py."""
    if lifetime == 0 and not any(counts):
        return "empty"
    if lifetime <= 0:
        return "drop_nonpositive_lifetime"
    if min(counts) < 0:
        return "drop_negative_count"
    if not any(counts):
        return "drop_all_zero_counts"
    # Memory corruption (high-byte bit flips, e.g. 0x560000 on a ~100-count
    # baseline): no real Moessbauer channel exceeds 8 x median + 64 (clean
    # spectra peak at <= 0.32 of this bound over the whole archive).
    if max(counts) > 8 * sorted(counts)[len(counts) // 2] + 64:
        return "drop_count_spike"
    return "keep"


# ----------------------------------------------------------------------------
# Download-side payload validation
# ----------------------------------------------------------------------------

def cmd_check(plan_path: Path, ddir: Path) -> None:
    rows = read_plan(plan_path)
    recs = []
    for r in rows:
        dat = (ddir / r["rover"] / r["dat_name"]).read_bytes()
        lbl = (ddir / r["rover"] / r["lbl_name"]).read_bytes()
        try:
            if len(dat) != int(r["dat_bytes"]):
                raise ValueError(f"size {len(dat)}")
            if hashlib.md5(dat).hexdigest() != r["dat_md5"] or hashlib.md5(lbl).hexdigest() != r["lbl_md5"]:
                raise ValueError("MD5 mismatch")
            if lbl[:14] != b"PDS_VERSION_ID":
                raise ValueError("label is not a PDS3 label")
            lay = label_layout(lbl.decode("latin-1"), r)
            n_keep = sum(1 for *_x, life, c in spectra(dat, lay) if classify(life, c) == "keep")
        except ValueError as e:
            raise SystemExit(f"{r['rover']}/{r['dat_name']}: {e}")
        recs.append({"product_id": r["product_id"], "dat_sha256": hashlib.sha256(dat).hexdigest(),
                     "lbl_sha256": hashlib.sha256(lbl).hexdigest(), "kept_spectra": n_keep})
    inv = {"dataset_id": DATASET_ID, "products": len(recs),
           "sources_sha256": hashlib.sha256(plan_path.read_bytes()).hexdigest(), "records": recs}
    (ddir / "download_inventory.json").write_text(json.dumps(inv, indent=1) + "\n", encoding="utf-8")
    print(f"validated_products={len(recs)} products_with_kept_spectra={sum(1 for x in recs if x['kept_spectra'])}")


# ----------------------------------------------------------------------------
# Build
# ----------------------------------------------------------------------------

def _write_i32(path: Path, values: list[int]) -> bytes:
    a = array("i", values)
    if a.itemsize != 4:
        raise SystemExit("platform int is not 32-bit")
    if sys.byteorder != "little":
        a.byteswap()
    b = a.tobytes()
    path.write_bytes(b)
    return b


def cmd_build(plan_path: Path, data_dir: Path) -> None:
    rows = read_plan(plan_path)
    ddir = data_dir / "downloads" / DATASET_ID
    sdir = data_dir / "samples" / DATASET_ID
    idir = data_dir / "index" / DATASET_ID
    fdir = data_dir / "filtered" / DATASET_ID
    for s in (SERIES_BACK, SERIES_REF, SERIES_LIFE):
        (sdir / s).mkdir(parents=True, exist_ok=True)
        for old in (sdir / s).glob("*.bin"):
            old.unlink()
    idir.mkdir(parents=True, exist_ok=True)
    fdir.mkdir(parents=True, exist_ok=True)
    index_rows = []
    stats = {"products": 0, "products_without_kept_spectra": [], "status_counts": {},
             "dropped_spectra": [], "corrupted_readouts": [], "duplicate_readouts": []}
    seen = {}
    depth = {"backscatter": [], "reference": []}
    totals = {SERIES_BACK: [0, 0, 0], SERIES_REF: [0, 0, 0]}  # values, >65535, max
    for r in rows:
        stats["products"] += 1
        dat = (ddir / r["rover"] / r["dat_name"]).read_bytes()
        lbl = (ddir / r["rover"] / r["lbl_name"]).read_bytes().decode("latin-1")
        if hashlib.md5(dat).hexdigest() != r["dat_md5"]:
            raise SystemExit(f"{r['dat_name']}: MD5 mismatch (re-run download.sh)")
        lay = label_layout(lbl, r)
        back, ref, life_b, life_r, layout_b, layout_r = [], [], [], [], [], []
        specs = list(spectra(dat, lay))
        sts = [classify(life, counts) for _n, _w, _c, life, counts in specs]
        n_keep = sts.count("keep")
        n_drop = sum(1 for st in sts if st.startswith("drop"))
        # Readout-level corruption: if at least half of the non-empty spectra
        # of a readout are invalid, the remaining ones are not trusted either.
        readout_corrupt = n_keep > 0 and n_drop >= n_keep
        if readout_corrupt:
            stats["corrupted_readouts"].append({"product_id": r["product_id"], "kept_before": n_keep,
                                                "dropped": n_drop})
        for (name, win, ctr, life, counts), st in zip(specs, sts):
            if readout_corrupt and st == "keep":
                st = "drop_corrupted_readout"
            stats["status_counts"][st] = stats["status_counts"].get(st, 0) + 1
            if st.startswith("drop"):
                stats["dropped_spectra"].append({"product_id": r["product_id"], "array": name,
                                                 "window": win, "counter": ctr, "reason": st,
                                                 "lifetime": life})
            if st != "keep":
                continue
            srt = sorted(counts)
            med = srt[len(srt) // 2]
            if med >= 100:
                depth["reference" if ctr == REFERENCE_COUNTER else "backscatter"].append(1.0 - srt[0] / med)
            if ctr == REFERENCE_COUNTER:
                ref.extend(counts); life_r.append(life); layout_r.append([win, ctr])
            else:
                back.extend(counts); life_b.append(life); layout_b.append([win, ctr])
        if not back and not ref:
            stats["products_without_kept_spectra"].append(r["product_id"])
            continue
        key = hashlib.sha256(array("i", back + [-1] + ref).tobytes()).hexdigest()
        if key in seen:
            stats["duplicate_readouts"].append({"product_id": r["product_id"], "same_as": seen[key]})
            continue
        seen[key] = r["product_id"]
        stem = f"{r['rover']}_{r['product_id'].lower()}"
        for sid, vals, lay_list in ((SERIES_BACK, back, layout_b), (SERIES_REF, ref, layout_r),
                                    (SERIES_LIFE, life_b + life_r, layout_b + layout_r)):
            if not vals:
                continue
            p = sdir / sid / f"{stem}.bin"
            b = _write_i32(p, vals)
            n_spec = len(lay_list) if sid != SERIES_LIFE else len(vals)
            row = {"dataset_id": DATASET_ID, "series_id": sid,
                   "sample_path": str(p.relative_to(data_dir)),
                   "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                   "element_size_bytes": 4, "sample_size_bytes": len(b), "value_count": len(vals),
                   "role": "auxiliary" if sid == SERIES_LIFE else "primary",
                   "shape": [n_spec, 511] if sid != SERIES_LIFE else [len(vals)],
                   "spectra_window_counter": lay_list,
                   "source_product": f"{r['rover']}mb_0xxx/data/sol{int(r['sol']):04d}/{r['dat_name']}",
                   "rover": r["rover"], "sol": int(r["sol"]),
                   "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(b).hexdigest()}
            index_rows.append(row)
            if sid in totals:
                t = totals[sid]
                t[0] += len(vals); t[1] += sum(1 for v in vals if v > 65535); t[2] = max(t[2], max(vals))
    with open(idir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    series_summary = {}
    for sid in (SERIES_BACK, SERIES_REF, SERIES_LIFE):
        rs = [x for x in index_rows if x["series_id"] == sid]
        vc = sorted(x["value_count"] for x in rs)
        series_summary[sid] = {"samples": len(rs), "total_size_bytes": sum(x["sample_size_bytes"] for x in rs),
                               "values": sum(vc), "median_value_count": vc[len(vc) // 2] if vc else 0,
                               "min_value_count": vc[0] if vc else 0}
    for sid, t in totals.items():
        series_summary[sid].update({"values_above_65535": t[1], "max_value": t[2]})
    for k, v in depth.items():
        v.sort()
        stats[f"median_relative_depth_{k}"] = round(v[len(v) // 2], 4) if v else None
    stats["series"] = series_summary
    stats["sources_sha256"] = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    (fdir / "build_summary.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({"series": series_summary, "status_counts": stats["status_counts"],
                      "products_without_kept_spectra": len(stats["products_without_kept_spectra"]),
                      "duplicate_readouts": len(stats["duplicate_readouts"]),
                      "corrupted_readouts": stats["corrupted_readouts"],
                      "median_relative_depth_backscatter": stats["median_relative_depth_backscatter"],
                      "median_relative_depth_reference": stats["median_relative_depth_reference"]},
                     indent=1))


def main(argv: list[str]) -> None:
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "plan" and len(argv) == 7:
        plan = make_plan([(Path(argv[2]), Path(argv[3])), (Path(argv[4]), Path(argv[5]))])
        with open(argv[6], "w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=PLAN_FIELDS, delimiter="\t", lineterminator="\n")
            w.writeheader()
            for row in plan:
                w.writerow(row)
        print(f"plan_products={len(plan)} " + " ".join(
            f"{rv}={sum(1 for x in plan if x['rover'] == rv)}" for rv in ROVERS))
    elif cmd == "check" and len(argv) == 4:
        cmd_check(Path(argv[2]), Path(argv[3]))
    elif cmd == "build" and len(argv) == 4:
        cmd_build(Path(argv[2]), Path(argv[3]))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
