#!/usr/bin/env python3
"""Discovery helper (author time only): seeded draw + header filter -> entries.tsv.

Usage:
  select_entries.py draw   IDS_JSON SEED N_DRAW            -> prints drawn ids
  select_entries.py filter HEADERS_DIR DRAWN_TXT N_KEEP MAX_VOXELS OUT_TSV
"""
from __future__ import annotations

import json
import random
import sys
from pathlib import Path

COLUMNS = [
    "pdb_id", "spacegroup", "cell_a", "cell_b", "cell_c", "alpha", "beta", "gamma",
    "axis_order", "sample_count", "voxels",
    "fofc2_min", "fofc2_max", "fofc2_mean", "fofc2_sigma",
    "fofc_min", "fofc_max", "fofc_mean", "fofc_sigma",
    "fofc2_codes_sha256", "fofc_codes_sha256",
]


def draw(ids_json: str, seed: int, n: int) -> None:
    doc = json.loads(Path(ids_json).read_text())
    ids = sorted(str(x).lower() for x in doc["result_set"])
    if len(ids) != doc["total_count"]:
        raise SystemExit("search result_set length != total_count")
    print(f"# population={len(ids)} seed={seed} n_draw={n}", file=sys.stderr)
    for pid in random.Random(seed).sample(ids, n):
        print(pid)


def header_ok(h: dict, max_voxels: int) -> tuple[bool, str, dict | None]:
    if not h.get("isAvailable"):
        return False, "not_available", None
    if "sampling" not in h:
        return False, "no_sampling", None
    if h.get("valueType") != "float32":
        return False, "value_type", None
    if h.get("channels") != ["2Fo-Fc", "Fo-Fc"]:
        return False, "channels", None
    if h.get("origin") != [0, 0, 0] or h.get("dimensions") != [1, 1, 1]:
        return False, "not_unit_cell", None
    rate1 = [s for s in h["sampling"] if s.get("rate") == 1]
    if len(rate1) != 1:
        return False, "no_rate1", None
    s = rate1[0]
    sc = [int(v) for v in s["sampleCount"]]
    vox = sc[0] * sc[1] * sc[2]
    if vox > max_voxels:
        return False, "too_many_voxels", None
    vi = s["valuesInfo"]
    if len(vi) != 2:
        return False, "values_info", None
    for v in vi:
        if not (v["max"] > v["min"]) or not (v["sigma"] > 0):
            return False, "degenerate_stats", None
    sg = h["spacegroup"]
    row = {
        "spacegroup": int(sg["number"]),
        "cell_a": repr(float(sg["size"][0])), "cell_b": repr(float(sg["size"][1])), "cell_c": repr(float(sg["size"][2])),
        "alpha": repr(float(sg["angles"][0])), "beta": repr(float(sg["angles"][1])), "gamma": repr(float(sg["angles"][2])),
        "axis_order": ",".join(str(int(a)) for a in h["axisOrder"]),
        "sample_count": ",".join(str(v) for v in sc),
        "voxels": vox,
        "fofc2_min": repr(float(vi[0]["min"])), "fofc2_max": repr(float(vi[0]["max"])),
        "fofc2_mean": repr(float(vi[0]["mean"])), "fofc2_sigma": repr(float(vi[0]["sigma"])),
        "fofc_min": repr(float(vi[1]["min"])), "fofc_max": repr(float(vi[1]["max"])),
        "fofc_mean": repr(float(vi[1]["mean"])), "fofc_sigma": repr(float(vi[1]["sigma"])),
        "fofc2_codes_sha256": "-", "fofc_codes_sha256": "-",
    }
    return True, "ok", row


def filt(headers_dir: str, drawn_txt: str, n_keep: int, max_voxels: int, out_tsv: str) -> None:
    drawn = [l.strip() for l in Path(drawn_txt).read_text().splitlines() if l.strip()]
    kept = []
    reasons: dict[str, int] = {}
    for pid in drawn:
        p = Path(headers_dir) / f"{pid}.json"
        try:
            h = json.loads(p.read_text())
        except Exception:
            reasons["bad_header"] = reasons.get("bad_header", 0) + 1
            continue
        ok, why, row = header_ok(h, max_voxels)
        reasons[why] = reasons.get(why, 0) + 1
        if ok:
            row["pdb_id"] = pid
            kept.append(row)
            if len(kept) == n_keep:
                break
    if len(kept) < n_keep:
        raise SystemExit(f"only {len(kept)} entries passed (wanted {n_keep}); reasons={reasons}")
    with open(out_tsv, "w") as fh:
        fh.write("\t".join(COLUMNS) + "\n")
        for r in kept:
            fh.write("\t".join(str(r[c]) for c in COLUMNS) + "\n")
    vox = sorted(r["voxels"] for r in kept)
    print(f"kept={len(kept)} reasons={reasons} voxels_total={sum(vox)} median={vox[len(vox)//2]} min={vox[0]} max={vox[-1]}")


if __name__ == "__main__":
    if sys.argv[1] == "draw":
        draw(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]))
    elif sys.argv[1] == "filter":
        filt(sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5]), sys.argv[6])
    else:
        raise SystemExit(__doc__)
