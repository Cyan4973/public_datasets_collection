"""Resolve selection.tsv / skipped.tsv from fetched Poly Haven metadata.

Inputs (from discover.sh): assets.json, files/<id>.json, gltf/<id>.gltf.
Selection rule (deterministic):
  * every model in api.polyhaven.com/assets?t=models, sorted by id
  * glTF 1k export present, exactly one .bin in its include list
  * glTF passes gltf_attr.plan() eligibility (no extensions, float NORMAL /
    TEXCOORD_0, no sparse accessors, single external buffer)
  * vertex cap: total NORMAL vertices <= MAX_NORMAL_VERTICES (keeps out the
    multi-million-vertex terrain and vegetation scans; independent of the
    API polycount field, which can be missing or 0)
"""

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gltf_attr  # noqa: E402

MAX_NORMAL_VERTICES = int(os.environ.get("MAX_NORMAL_VERTICES", "1000000"))


def main(ddir, recipe):
    assets = json.load(open(os.path.join(ddir, "assets.json")))
    sel, skipped = [], []
    for aid in sorted(assets):
        polycount = assets[aid].get("polycount") or 0
        fpath = os.path.join(ddir, "files", aid + ".json")
        gpath = os.path.join(ddir, "gltf", aid + ".gltf")
        files = json.load(open(fpath))
        gl = files.get("gltf", {})
        if "1k" not in gl:
            skipped.append((aid, polycount, "no 1k gltf export"))
            continue
        ent = gl["1k"]["gltf"]
        gbytes = open(gpath, "rb").read()
        if len(gbytes) != int(ent["size"]) or hashlib.md5(gbytes).hexdigest() != ent["md5"]:
            skipped.append((aid, polycount, "gltf size/md5 mismatch vs /files"))
            continue
        bins = {k: v for k, v in ent.get("include", {}).items() if k.endswith(".bin")}
        if len(bins) != 1:
            skipped.append((aid, polycount, f"{len(bins)} .bin includes"))
            continue
        bin_name, bin_ent = next(iter(bins.items()))
        try:
            doc = json.loads(gbytes.decode("utf-8"))
            uri, buf_len, nv, tv, pv, info = gltf_attr.plan(doc)
        except gltf_attr.Skip as exc:
            skipped.append((aid, polycount, str(exc)))
            continue
        if uri != bin_name:
            skipped.append((aid, polycount, f"buffer uri {uri} != include {bin_name}"))
            continue
        if buf_len != int(bin_ent["size"]):
            skipped.append((aid, polycount, "buffer byteLength != .bin size"))
            continue
        n_norm = sum(v["count"] for v in nv)
        n_uv = sum(v["count"] for v in tv)
        if n_norm > MAX_NORMAL_VERTICES:
            skipped.append((aid, polycount, f"vertex cap: {n_norm} NORMAL vertices > {MAX_NORMAL_VERTICES}"))
            continue
        sel.append({
            "asset_id": aid,
            "polycount": polycount,
            "normal_vertices": n_norm,
            "texcoord0_vertices": n_uv,
            "gltf_url": ent["url"],
            "gltf_size": int(ent["size"]),
            "gltf_md5": ent["md5"],
            "bin_name": bin_name,
            "bin_url": bin_ent["url"],
            "bin_size": int(bin_ent["size"]),
            "bin_md5": bin_ent["md5"],
            "generator": info["generator"].replace("\t", " "),
        })
    cols = ["asset_id", "polycount", "normal_vertices", "texcoord0_vertices", "gltf_url", "gltf_size",
            "gltf_md5", "bin_name", "bin_url", "bin_size", "bin_md5", "generator"]
    with open(os.path.join(recipe, "selection.tsv"), "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in sel:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    with open(os.path.join(recipe, "skipped.tsv"), "w") as fh:
        fh.write("asset_id\tpolycount\treason\n")
        for r in skipped:
            fh.write("\t".join(str(x) for x in r) + "\n")
    print(f"selected={len(sel)} skipped={len(skipped)} "
          f"bin_bytes={sum(r['bin_size'] for r in sel)} gltf_bytes={sum(r['gltf_size'] for r in sel)} "
          f"normal_vertices={sum(r['normal_vertices'] for r in sel)} texcoord0_vertices={sum(r['texcoord0_vertices'] for r in sel)}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
