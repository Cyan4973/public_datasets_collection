"""Build the Unvanquished q3map2 BSP drawvert x / z float32 samples from local dpks.

usage: python3 -I build_unv.py <recipe_dir> <data_root>

For each pinned map package: open the dpk (zip), read maps/<name>.bsp (CRC32-checked),
validate the IBSP v46 header, take lump 10 (drawverts, 44-byte drawVert_t records) and
copy xyz[0] (record offset 0) and xyz[2] (record offset 8) bit-exactly, in stored vertex
order, into one little-endian float32 sample per map per series. NaN/Inf is fatal.
"""
import array
import collections
import hashlib
import json
import math
import os
import re
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import unv_common as U  # noqa: E402

SERIES = (("drawvert_x_f32", 0, "xyz[0]"), ("drawvert_z_f32", 2, "xyz[2]"))


def misc_model_inventory(map_text):
    """Count (classname, model) of misc_model entities in the NetRadiant .map source."""
    depth = 0
    cur = None
    counts = collections.Counter()
    kv = re.compile(r'"([^"]*)"\s+"([^"]*)"')
    for line in map_text.splitlines():
        s = line.strip()
        if s == "{":
            depth += 1
            if depth == 1:
                cur = {}
            continue
        if s == "}":
            if depth == 1 and cur.get("classname") == "misc_model":
                counts[cur.get("model", "?")] += 1
            depth -= 1
            continue
        if depth == 1:
            m = kv.match(s)
            if m:
                cur[m.group(1)] = m.group(2)
    return dict(sorted(counts.items()))


def surface_stats(bsp, lumps, nverts):
    """Vertex counts by surface type and by shader prefix (metadata only)."""
    sofs, slen = lumps[U.LUMP_SHADERS]
    shaders = []
    for k in range(slen // U.SHADER_STRIDE):
        raw = bsp[sofs + k * U.SHADER_STRIDE: sofs + k * U.SHADER_STRIDE + 64]
        shaders.append(raw.split(b"\0", 1)[0].decode("latin-1"))
    fofs, flen = lumps[U.LUMP_SURFACES]
    by_type = collections.Counter()
    model_shader_verts = 0
    covered = 0
    for k in range(flen // U.SURFACE_STRIDE):
        shader, _fog, stype, first, num = struct.unpack_from("<5i", bsp, fofs + k * U.SURFACE_STRIDE)
        if first < 0 or num < 0 or first + num > nverts:
            raise ValueError(f"surface {k} vertex range {first}+{num} outside {nverts}")
        by_type[{1: "planar", 2: "patch", 3: "triangle_soup", 4: "flare"}.get(stype, f"type{stype}")] += num
        covered += num
        if 0 <= shader < len(shaders) and shaders[shader].lower().startswith("models/"):
            model_shader_verts += num
    return dict(sorted(by_type.items())), model_shader_verts, covered


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    if sys.byteorder != "little":
        raise SystemExit("FATAL: build assumes a little-endian host for array('I') copies")
    rows = U.read_files_tsv(os.path.join(recipe_dir, "files.tsv"))
    did = U.DATASET_ID
    dl = os.path.join(data_root, "downloads", did)
    samples_root = os.path.join(data_root, "samples", did)
    index_dir = os.path.join(data_root, "index", did)
    filtered = os.path.join(data_root, "filtered", did)
    for d in [index_dir, filtered] + [os.path.join(samples_root, s[0]) for s in SERIES]:
        os.makedirs(d, exist_ok=True)
    for s in SERIES:  # remove stale outputs
        d = os.path.join(samples_root, s[0])
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))

    index_rows = []
    attribution = []
    totals = collections.Counter()
    for r in sorted(rows, key=lambda r: r["map"]):
        path = os.path.join(dl, r["dpk_file"])
        if not os.path.isfile(path) or os.path.getsize(path) != r["size_bytes"]:
            raise SystemExit(f"FATAL: missing or wrong-size local file {path}; run download.sh")
        with U.open_dpk(path) as zf:
            bsp = U.read_member(zf, r["bsp_member"], r["bsp_crc32"], r["bsp_size"])
            about_txt = zf.read(f"about/map-{r['map']}.txt").decode("utf-8", "replace")
            readme = zf.read("README.md").decode("utf-8")
            map_member = f"maps/{r['map']}.map"
            models = misc_model_inventory(zf.read(map_member).decode("latin-1")) if map_member in zf.namelist() else None
        if U.LICENSE_PHRASE[r["license_spdx"]] not in readme:
            raise SystemExit(f"FATAL: {r['dpk_file']} README licence phrase mismatch")
        lumps = U.parse_ibsp_header(bsp)
        vofs, vlen = lumps[U.LUMP_DRAWVERTS]
        nverts = vlen // U.DRAWVERT_STRIDE
        words = memoryview(bsp)[vofs:vofs + vlen].cast("I")  # 11 uint32 words per drawVert_t
        by_type, model_verts, covered = surface_stats(bsp, lumps, nverts)
        sample_name = f"{r['map']}_{r['version']}.f32le.bin"
        for sid, comp, field in SERIES:
            bits = array.array("I", words[comp::11])
            if len(bits) != nverts:
                raise SystemExit("FATAL: component extraction length mismatch")
            if any((b & 0x7F800000) == 0x7F800000 for b in bits):
                raise SystemExit(f"FATAL: NaN/Inf in {r['map']} {field}")
            payload = bits.tobytes()
            vals = array.array("f", payload)
            vmin, vmax = min(vals), max(vals)
            if vmin == vmax:
                raise SystemExit(f"FATAL: constant {field} in {r['map']}")
            cnt = collections.Counter(bits)
            top_bits, top_n = cnt.most_common(1)[0]
            integral = sum(1 for v in vals if v == math.floor(v))
            rel = f"samples/{did}/{sid}/{sample_name}"
            with open(os.path.join(data_root, rel), "wb") as fh:
                fh.write(payload)
            index_rows.append({
                "dataset_id": did, "series_id": sid, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 4,
                "sample_size_bytes": len(payload), "value_count": nverts,
                "sha256": hashlib.sha256(payload).hexdigest(),
                "min": vmin, "max": vmax,
                "distinct_values": len(cnt),
                "integer_fraction": round(integral / nverts, 6),
                "max_value_share": round(top_n / nverts, 6),
                "most_common_value": struct.unpack("<f", struct.pack("<I", top_bits))[0],
                "map": r["map"], "map_version": r["version"], "source_dpk": r["dpk_file"],
                "source_member": r["bsp_member"], "source_field": f"drawVert_t.{field}",
                "license_spdx": r["license_spdx"], "authors": r["authors"],
            })
            totals[sid + "_values"] += nverts
            totals[sid + "_bytes"] += len(payload)
        attribution.append({
            "map": r["map"], "version": r["version"], "dpk": r["dpk_file"],
            "license_spdx": r["license_spdx"], "authors": r["authors"],
            "readme_license_phrase": U.LICENSE_PHRASE[r["license_spdx"]],
            "about_file": f"about/map-{r['map']}.txt", "about_sha256": hashlib.sha256(about_txt.encode()).hexdigest(),
            "baked_misc_models": models,
            "drawverts": nverts, "surface_vertex_counts_by_type": by_type,
            "vertices_on_models_shader_surfaces": model_verts,
            "vertices_covered_by_surfaces": covered,
        })
        print(f"built {r['map']} {r['version']} drawverts={nverts} model_shader_verts={model_verts} "
              f"misc_models={sum(models.values()) if models else 0}")

    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
    with open(os.path.join(filtered, "attribution.json"), "w") as fh:
        json.dump(attribution, fh, ensure_ascii=False, indent=1)
    stats = dict(totals, maps=len(rows), samples=len(index_rows))
    with open(os.path.join(filtered, "ingest_stats.json"), "w") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
    print(json.dumps(stats, sort_keys=True))


if __name__ == "__main__":
    main()
