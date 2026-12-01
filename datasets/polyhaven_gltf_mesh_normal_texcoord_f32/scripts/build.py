"""Build NORMAL and TEXCOORD_0 float32 samples from pinned Poly Haven glTF exports.

Usage: python3 -I build.py <repo_root> <data_dir>
Local files only. One sample per model per series; raw source float32 words
are copied unchanged (no float conversion), so output is bit-identical to the
.bin accessor contents.
"""

import hashlib
import json
import math
import os
import re
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gltf_attr  # noqa: E402

DATASET_ID = "polyhaven_gltf_mesh_normal_texcoord_f32"
MIN_DISTINCT_WORDS = 8
# NORMAL samples are partitioned by exporter regime (pinned selection.tsv generator):
#   < v3.5.0   raw float normals                       -> vertex_normal_f32
#   v3.5.30    every component rounded to 4 decimals    -> vertex_normal_round4_f32
#   >= v3.6.0  rounded to 4 decimals, then renormalized -> vertex_normal_renorm4_f32
GEN_RE = re.compile(r"^Khronos glTF Blender I/O v(\d+)\.(\d+)\.(\d+)$")
ROUND4_NORMAL_SERIES = "vertex_normal_round4_f32"
RENORM4_NORMAL_SERIES = "vertex_normal_renorm4_f32"
LEGACY_NORMAL_SERIES = "vertex_normal_f32"
UV_SERIES = "vertex_texcoord0_f32"
ALL_SERIES = (LEGACY_NORMAL_SERIES, ROUND4_NORMAL_SERIES, RENORM4_NORMAL_SERIES, UV_SERIES)
# minority-lattice exclusion rules (values are never remapped, whole samples are dropped)
LEGACY_INT16_MAX_SHARE = 0.02   # legacy normal samples with int16_share >= 0.02 excluded
UV_DEC6_MAX_SHARE = 0.20        # TEXCOORD_0 samples with uv_dec6_share >= 0.20 excluded


def normal_series_for(generator):
    m = GEN_RE.match(generator)
    if not m:
        raise SystemExit(f"unparseable generator {generator!r}")
    v = tuple(int(x) for x in m.groups())
    if v[:2] == (3, 5):
        if v != (3, 5, 30):
            raise SystemExit(f"unexpected v3.5.x generator {generator!r}")
        return ROUND4_NORMAL_SERIES
    if v >= (3, 6, 0):
        return RENORM4_NORMAL_SERIES
    return LEGACY_NORMAL_SERIES


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_selection(recipe):
    rows = []
    with open(os.path.join(recipe, "selection.tsv")) as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(cols, line.rstrip("\n").split("\t"))))
    return rows


def f32_round(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


TRIVIAL = (0.0, 0.5, -0.5, 1.0, -1.0)  # -0.0 == 0.0


def renorm4_share(nvals):
    hits = n = 0
    for i in range(0, len(nvals), 3):
        x, y, z = nvals[i], nvals[i + 1], nvals[i + 2]
        a, b, c = round(x, 4), round(y, 4), round(z, 4)
        if (f32_round(a), f32_round(b), f32_round(c)) == (x, y, z):
            continue
        ln = math.sqrt(a * a + b * b + c * c)
        if ln == 0:
            continue
        n += 1
        if (abs(f32_round(a / ln) - x) <= 2.5e-7 and abs(f32_round(b / ln) - y) <= 2.5e-7
                and abs(f32_round(c / ln) - z) <= 2.5e-7):
            hits += 1
    return hits / n if n else 0.0


def int16_share(nvals):
    nt = [x for x in nvals if x not in TRIVIAL]
    return sum(1 for x in nt if f32_round(round(x * 32767) / 32767) == x) / len(nt) if nt else 0.0


def uv_dec6_share(tvals):
    nt = [x for x in tvals if x not in TRIVIAL]
    return sum(1 for x in nt if f32_round(round(x, 6)) == x) / len(nt) if nt else 0.0


def main(repo, data_dir):
    recipe = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base = os.path.join(repo, data_dir)
    dl = os.path.join(base, "downloads", DATASET_ID)
    samples_root = os.path.join(base, "samples", DATASET_ID)
    index_dir = os.path.join(base, "index", DATASET_ID)
    filt_dir = os.path.join(base, "filtered", DATASET_ID)
    for d in (samples_root, index_dir, filt_dir):
        if os.path.isdir(d):
            shutil.rmtree(d)
    for s in ALL_SERIES:
        os.makedirs(os.path.join(samples_root, s))
    os.makedirs(index_dir)
    os.makedirs(filt_dir)

    rows = read_selection(recipe)
    index_rows = []
    per_asset = []
    build_skips = []
    agg = {"vertices": 0, "position_repeats": 0, "zero_normals": 0, "nonunit_normals_1e3": 0,
           "nonunit_normals_1e2": 0, "uv_values": 0, "uv_outside_0_1": 0, "texcoord0_missing": 0}
    for r in rows:
        aid = r["asset_id"]
        gpath = os.path.join(dl, "gltf", aid + ".gltf")
        bpath = os.path.join(dl, "bin", aid + ".bin")
        for path, size, md5 in ((gpath, r["gltf_size"], r["gltf_md5"]), (bpath, r["bin_size"], r["bin_md5"])):
            if os.path.getsize(path) != int(size) or md5_file(path) != md5:
                raise SystemExit(f"pinned file mismatch: {path}")
        doc = gltf_attr.load_gltf(gpath)
        uri, buf_len, nv, tv, pv, info = gltf_attr.plan(doc)  # discovery already proved eligibility
        if uri != r["bin_name"] or buf_len != int(r["bin_size"]):
            raise SystemExit(f"{aid}: buffer identity changed")
        if info["generator"] != r["generator"]:
            raise SystemExit(f"{aid}: glTF asset.generator differs from pinned selection.tsv generator")
        normal_series = normal_series_for(r["generator"])
        with open(bpath, "rb") as fh:
            blob = fh.read()
        ndata = gltf_attr.gather(blob, nv)
        tdata = gltf_attr.gather(blob, tv) if tv else b""
        if len(ndata) // 12 != int(r["normal_vertices"]) or len(tdata) // 8 != int(r["texcoord0_vertices"]):
            raise SystemExit(f"{aid}: vertex counts differ from selection.tsv")
        nvals = struct.unpack(f"<{len(ndata) // 4}f", ndata)
        tvals = struct.unpack(f"<{len(tdata) // 4}f", tdata) if tdata else ()
        if not all(math.isfinite(x) for x in nvals) or not all(math.isfinite(x) for x in tvals):
            build_skips.append({"asset_id": aid, "reason": "non-finite NORMAL or TEXCOORD_0 value"})
            continue
        # statistics only: seam repeats via POSITION bytes, normal length, UV range
        nverts = len(nvals) // 3
        pos_repeats = None
        if pv and sum(v["count"] for v in pv) == nverts:
            pdata = gltf_attr.gather(blob, pv)
            seen = set()
            pos_repeats = 0
            for i in range(0, len(pdata), 12):
                k = pdata[i:i + 12]
                if k in seen:
                    pos_repeats += 1
                else:
                    seen.add(k)
        zero = non3 = non2 = 0
        for i in range(0, len(nvals), 3):
            x, y, z = nvals[i], nvals[i + 1], nvals[i + 2]
            ln = math.sqrt(x * x + y * y + z * z)
            if ln == 0.0:
                zero += 1
            if abs(ln - 1.0) > 1e-3:
                non3 += 1
            if abs(ln - 1.0) > 1e-2:
                non2 += 1
        uv_out = sum(1 for x in tvals if x < 0.0 or x > 1.0)
        # statistics only: share of non-trivial normal components on the 4-decimal lattice
        nontriv = [x for x in nvals if x not in TRIVIAL]
        on_lat = sum(1 for x in nontriv if f32_round(round(x, 4)) == x)
        asset_stat = {"asset_id": aid, "generator": info["generator"], "primitives": info["primitives"],
                      "primitives_without_texcoord0": info["primitives_without_texcoord0"],
                      "primitives_with_texcoord1": info["primitives_with_texcoord1"], "modes": info["modes"],
                      "normal_vertices": nverts, "texcoord0_vertices": len(tvals) // 2,
                      "position_repeats": pos_repeats, "zero_normals": zero,
                      "nonunit_normals_1e3": non3, "nonunit_normals_1e2": non2, "uv_outside_0_1": uv_out,
                      "normal_nontrivial_values": len(nontriv), "normal_round4_lattice_values": on_lat,
                      "normal_series": normal_series}
        shares = {"renorm4_share": renorm4_share(nvals), "int16_share": int16_share(nvals),
                  "uv_dec6_share": uv_dec6_share(tvals)}
        asset_stat.update(shares)
        emitted = []
        for attr, data, vals in (("NORMAL", ndata, nvals), ("TEXCOORD_0", tdata, tvals)):
            series = normal_series if attr == "NORMAL" else UV_SERIES
            if not data:
                continue
            ndistinct = len(set(data[i:i + 4] for i in range(0, len(data), 4)))
            if ndistinct < MIN_DISTINCT_WORDS:
                build_skips.append({"asset_id": aid, "series": series,
                                    "reason": f"degenerate sample ({ndistinct} distinct 32-bit words < {MIN_DISTINCT_WORDS})"})
                continue
            if series == LEGACY_NORMAL_SERIES and shares["int16_share"] >= LEGACY_INT16_MAX_SHARE:
                build_skips.append({"asset_id": aid, "series": series, **shares,
                                    "reason": f"int16 k/32767 lattice sample (int16_share {shares['int16_share']:.4f} >= {LEGACY_INT16_MAX_SHARE})"})
                continue
            if series == UV_SERIES and shares["uv_dec6_share"] >= UV_DEC6_MAX_SHARE:
                build_skips.append({"asset_id": aid, "series": series, **shares,
                                    "reason": f"decimal UV lattice sample (uv_dec6_share {shares['uv_dec6_share']:.4f} >= {UV_DEC6_MAX_SHARE})"})
                continue
            rel = os.path.join("samples", DATASET_ID, series, aid + ".bin")
            with open(os.path.join(base, rel), "wb") as fh:
                fh.write(data)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(vals),
                "components_per_vertex": 3 if attr == "NORMAL" else 2, "vertex_count": len(vals) // (3 if attr == "NORMAL" else 2),
                "min": f32_round(min(vals)), "max": f32_round(max(vals)),
                "sha256": hashlib.sha256(data).hexdigest(),
                "source_asset": aid, "source_bin_md5": r["bin_md5"],
            })
            emitted.append(series)
        if not tdata:
            agg["texcoord0_missing"] += 1
        asset_stat["emitted"] = emitted
        per_asset.append(asset_stat)
        agg["vertices"] += nverts
        agg["position_repeats"] += pos_repeats or 0
        agg["zero_normals"] += zero
        agg["nonunit_normals_1e3"] += non3
        agg["nonunit_normals_1e2"] += non2
        agg["uv_values"] += len(tvals)
        agg["uv_outside_0_1"] += uv_out
        print(f"{aid}: normals={nverts} texcoord0={len(tvals) // 2} pos_repeats={pos_repeats} "
              f"zero={zero} nonunit1e-3={non3} uv_out={uv_out}")

    index_rows.sort(key=lambda x: (x["series_id"], x["sample_path"]))
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    series_totals = {}
    for row in index_rows:
        t = series_totals.setdefault(row["series_id"], {"sample_count": 0, "total_size_bytes": 0, "value_count": 0})
        t["sample_count"] += 1
        t["total_size_bytes"] += row["sample_size_bytes"]
        t["value_count"] += row["value_count"]
    for sid, t in series_totals.items():
        vc = sorted(r["value_count"] for r in index_rows if r["series_id"] == sid)
        t["median_value_count"] = vc[len(vc) // 2]
    stats = {"dataset_id": DATASET_ID, "selected_assets": len(rows), "build_skips": build_skips,
             "series_totals": series_totals, "aggregate": agg, "per_asset": per_asset}
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps({"series_totals": series_totals, "aggregate": agg, "build_skips": len(build_skips)}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
