#!/usr/bin/env python3
"""Resolve the pinned package selection from a cached S3 listing + metadata.

usage: discover.py <work_dir> <out_selection.tsv>

<work_dir>/lst/list_<c>_<NNN>.xml   ListObjectsV2 pages of prefix 3d/<c>
<work_dir>/meta/3d/<uuid>/<name>    fetched *-high.gltf and scene.svx.json

Selection rules (all decided from JSON, never from filenames alone):
  * the package has exactly one top-level '*-high.gltf' (the 150k-face,
    4096-texture web derivative; low/medium share the identical .bin)
  * index_plan(): MeshSmith generator, no extensions, one triangle primitive,
    UNSIGNED_INT (5125) SCALAR indices in an ELEMENT_ARRAY_BUFFER view,
    count == byteLength/4, POSITION count > 65535; the .bin key exists in the
    listing with the declared byteLength
  * scene.svx.json names an EDAN record; record hash first digit in
    RECORD_HASH_FIRST_DIGITS (per-package CC0 is checked at download time)
  * dedupe: one package per .bin ETag and per (EDAN record, element title)
"""
from __future__ import annotations

import collections
import glob
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import oa3d  # noqa: E402

KEY_RE = re.compile(r"<Contents><Key>([^<]*)</Key>.*?<ETag>([^<]*)</ETag>.*?<Size>(\d+)</Size>", re.S)


def main() -> None:
    work, out = sys.argv[1], sys.argv[2]
    keys: dict[str, tuple[str, int]] = {}
    for f in sorted(glob.glob(os.path.join(work, "lst", "list_*.xml"))):
        x = open(f, encoding="utf-8").read()
        for m in KEY_RE.finditer(x):
            etag = m.group(2).replace("&quot;", "").strip('"')
            keys[m.group(1).replace("&amp;", "&")] = (etag, int(m.group(3)))
    pk: dict[str, list[str]] = collections.defaultdict(list)
    for k in keys:
        parts = k.split("/")
        if len(parts) == 3 and parts[0] == "3d":
            pk[parts[1]].append(parts[2])
    stats = collections.Counter()
    stats["listed_keys"] = len(keys)
    stats["packages"] = len(pk)
    rows = []
    for uuid in sorted(pk):
        highs = [n for n in pk[uuid] if n.endswith("-high.gltf")]
        if len(highs) != 1:
            stats[f"high_gltf_count_{min(len(highs), 2)}"] += 1
            continue
        gname = highs[0]
        gpath = os.path.join(work, "meta", "3d", uuid, gname)
        spath = os.path.join(work, "meta", "3d", uuid, "scene.svx.json")
        if not os.path.isfile(gpath):
            raise SystemExit(f"missing cached {gpath}")
        try:
            plan = oa3d.index_plan(oa3d.load_json(gpath))
        except oa3d.Ineligible as e:
            stats[f"ineligible_{str(e).split(':')[0]}"] += 1
            continue
        if not oa3d.SAFE_NAME.match(gname):
            stats["unsafe_name"] += 1
            continue
        bkey = f"3d/{uuid}/{plan['bin_name']}"
        if bkey not in keys or keys[bkey][1] != plan["bin_size"]:
            stats["bin_missing_or_size"] += 1
            continue
        if "scene.svx.json" not in pk[uuid] or not os.path.isfile(spath):
            stats["no_svx"] += 1
            continue
        rid, title = oa3d.svx_record(oa3d.load_json(spath))
        if not rid or not title:
            stats["no_edan_record"] += 1
            continue
        stats["eligible_u32_meshsmith"] += 1
        bucket = oa3d.record_bucket(rid)
        if bucket[0] not in oa3d.RECORD_HASH_FIRST_DIGITS:
            stats["outside_record_hash_subset"] += 1
            continue
        genus, element = oa3d.genus_element(title)
        gk, sk = keys[f"3d/{uuid}/{gname}"], keys[f"3d/{uuid}/scene.svx.json"]
        rows.append(dict(
            uuid=uuid, edan_record_id=rid, metadata_bucket=bucket, title=title.replace("\t", " "),
            genus=genus, element=element, gltf_name=gname, gltf_etag=gk[0], gltf_size=gk[1],
            svx_etag=sk[0], svx_size=sk[1], bin_name=plan["bin_name"], bin_etag=keys[bkey][0],
            bin_size=plan["bin_size"], index_offset=plan["index_offset"],
            index_length=plan["index_length"], index_count=plan["index_count"],
            position_count=plan["position_count"],
            metadata_unit=oa3d.UNIT_OVERRIDES.get(rid, oa3d.METADATA_UNIT)))
    seen_etag, seen_part, kept = set(), set(), []
    for r in rows:  # sorted by uuid
        part = (r["edan_record_id"], r["title"].lower())
        if r["bin_etag"] in seen_etag or part in seen_part:
            stats["dedupe_dropped"] += 1
            continue
        seen_etag.add(r["bin_etag"])
        seen_part.add(part)
        kept.append(r)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(oa3d.SELECTION_COLUMNS) + "\n")
        for r in kept:
            fh.write("\t".join(str(r[c]) for c in oa3d.SELECTION_COLUMNS) + "\n")
    stats["selected"] = len(kept)
    for k, v in sorted(stats.items()):
        print(f"{k}\t{v}")
    print("genera", len({r['genus'] for r in kept}), "records", len({r['edan_record_id'] for r in kept}),
          "buckets", len({r['metadata_bucket'] for r in kept}))
    print("elements", collections.Counter(r["element"] for r in kept).most_common())
    print("index_bytes", sum(r["index_length"] for r in kept))


if __name__ == "__main__":
    main()
