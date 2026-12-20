"""Shared helpers for the Smithsonian OA3D MeshSmith glTF triangle-index recipe.

Pure standard library. Network I/O is done by curl in the shell scripts; these
helpers only parse files curl fetched.
"""
from __future__ import annotations

import hashlib
import json
import re

DATASET_ID = "smithsonian_oa3d_meshsmith_gltf_triangle_index_u32"
SERIES_ID = "triangle_index_u32"
BUCKET_URL = "https://smithsonian-open-access.s3-us-west-2.amazonaws.com"
GENERATOR = "MeshSmith mesh conversion tool"
# EDAN records are bucketed in metadata/edan/<unit>/<hh>.txt by the first two
# hex digits of sha1(record url, e.g. "edanmdm:nmnhvz_7254993"). The recipe
# keeps the packages whose record hash starts with one of these hex digits
# (1/8 of the records), so per-package CC0 can be verified from 32 bucket files.
RECORD_HASH_FIRST_DIGITS = ("0", "1")
METADATA_UNIT = "nmnhmammals"
# Records not catalogued under nmnhmammals (checked by hand at authoring time,
# 2026-12-20: the record and both 3d_package entries are CC0 in
# metadata/edan/nmnhherps/03.txt).
UNIT_OVERRIDES = {"edanmdm:nmnhvz_6074558": "nmnhherps"}  # Varanus komodoensis
SAFE_NAME = re.compile(r"^[A-Za-z0-9_.()+-]+$")

SELECTION_COLUMNS = [
    "uuid", "edan_record_id", "metadata_bucket", "title", "genus", "element",
    "gltf_name", "gltf_etag", "gltf_size", "svx_etag", "svx_size",
    "bin_name", "bin_etag", "bin_size", "index_offset", "index_length",
    "index_count", "position_count", "metadata_unit",
]


def record_bucket(edan_record_id: str) -> str:
    return hashlib.sha1(edan_record_id.encode("utf-8")).hexdigest()[:2]


def svx_record(svx: dict) -> tuple[str, str]:
    """(edanRecordId, title) from a Voyager scene.svx.json document."""
    for meta in svx.get("metas", []) or []:
        coll = meta.get("collection", {}) or {}
        rid = coll.get("edanRecordId", "")
        if rid:
            return rid, (coll.get("title", "") or "").strip()
    return "", ""


def genus_element(title: str) -> tuple[str, str]:
    """'Pongo abelii: Calcaneus Left' -> ('Pongo', 'calcaneus')."""
    taxon, _, part = title.partition(":")
    genus = taxon.strip().split(" ")[0] if taxon.strip() else ""
    part = part.strip().lower()
    element = part.split(" ")[0] if part else ""
    return genus, element


class Ineligible(Exception):
    pass


def index_plan(doc: dict) -> dict:
    """Validate a MeshSmith .gltf document and locate its uint32 index view.

    Returns dict(bin_name, bin_size, index_offset, index_length, index_count,
    position_count). Raises Ineligible with a short reason otherwise.
    """
    gen = (doc.get("asset") or {}).get("generator")
    if gen != GENERATOR:
        raise Ineligible(f"generator:{gen}")
    if (doc.get("asset") or {}).get("version") != "2.0":
        raise Ineligible("gltf_version")
    if doc.get("extensionsUsed") or doc.get("extensionsRequired"):
        raise Ineligible("extensions")
    meshes = doc.get("meshes") or []
    prims = [p for m in meshes for p in (m.get("primitives") or [])]
    if len(meshes) != 1 or len(prims) != 1:
        raise Ineligible("not_single_primitive")
    prim = prims[0]
    if prim.get("extensions"):
        raise Ineligible("primitive_extensions")
    if prim.get("mode", 4) != 4:
        raise Ineligible("not_triangles")
    if "indices" not in prim:
        raise Ineligible("no_indices")
    acc = doc["accessors"][prim["indices"]]
    if acc.get("componentType") != 5125:
        raise Ineligible(f"componentType:{acc.get('componentType')}")
    if acc.get("type") != "SCALAR" or "sparse" in acc or acc.get("normalized"):
        raise Ineligible("accessor_shape")
    if "bufferView" not in acc:
        raise Ineligible("no_bufferview")
    bv = doc["bufferViews"][acc["bufferView"]]
    if bv.get("target") != 34963 or bv.get("byteStride"):
        raise Ineligible("bufferview_target")
    count = int(acc["count"])
    if count <= 0 or count % 3 != 0:
        raise Ineligible("count_not_triangles")
    acc_off = int(acc.get("byteOffset", 0))
    if acc_off != 0 or count * 4 != int(bv["byteLength"]):
        raise Ineligible("count_vs_bytelength")
    buf = doc["buffers"][bv["buffer"]]
    uri = buf.get("uri", "")
    if not uri or not SAFE_NAME.match(uri):
        raise Ineligible("buffer_uri")
    off = int(bv.get("byteOffset", 0))
    blen = int(buf["byteLength"])
    if off % 4 != 0 or off + count * 4 > blen:
        raise Ineligible("view_out_of_buffer")
    pos_acc = doc["accessors"][prim["attributes"]["POSITION"]]
    pos = int(pos_acc["count"])
    if pos <= 65535:
        raise Ineligible("fits_u16")  # MeshSmith writes 5123 for these; never expected here
    return dict(bin_name=uri, bin_size=blen, index_offset=off, index_length=count * 4,
                index_count=count, position_count=pos)


def read_selection(path: str) -> list[dict]:
    lines = open(path, encoding="utf-8").read().splitlines()
    header = lines[0].split("\t")
    if header != SELECTION_COLUMNS:
        raise SystemExit(f"{path}: unexpected header")
    rows = []
    for line in lines[1:]:
        f = line.split("\t")
        if len(f) != len(header):
            raise SystemExit(f"{path}: bad row {line[:80]}")
        r = dict(zip(header, f))
        for k in ("gltf_size", "svx_size", "bin_size", "index_offset", "index_length",
                  "index_count", "position_count"):
            r[k] = int(r[k])
        rows.append(r)
    return rows


def load_json(path: str) -> dict:
    with open(path, "rb") as fh:
        return json.loads(fh.read().decode("utf-8"))
