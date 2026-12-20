#!/usr/bin/env python3
"""Semantic check of the acquisition + per-package CC0 verification.

usage: check_download.py <recipe_dir> <download_dir>

For every pinned package:
  * the fetched .gltf re-derives exactly the pinned index view (index_plan)
  * scene.svx.json names the pinned EDAN record
  * the index span has the pinned length, count % 3 == 0, max < POSITION count
  * the EDAN record in metadata/edan/<metadata_unit>/<sha1[:2]>.txt has
    descriptiveNonRepeating.metadata_usage.access == "CC0" and an online_media
    entry id "3d_package:<uuid>" whose usage.access == "CC0"
Writes <download_dir>/license_check.tsv (uuid, record, status). Packages whose
license cannot be verified are excluded by build.sh; more than 5% fails.
"""
from __future__ import annotations

import array
import collections
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
import oa3d  # noqa: E402


def load_records(path: str, wanted: set[str]) -> dict[str, dict]:
    out = {}
    n = 0
    with open(path, "rb") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            n += 1
            rec = json.loads(line)  # a malformed line fails the download
            if rec.get("url") in wanted:
                out[rec["url"]] = rec
    if n == 0:
        raise SystemExit(f"{path}: empty EDAN bucket file")
    return out


def main() -> None:
    recipe, dl = sys.argv[1], sys.argv[2]
    rows = oa3d.read_selection(os.path.join(recipe, "selection.tsv"))
    by_bucket = collections.defaultdict(set)
    for r in rows:
        if oa3d.record_bucket(r["edan_record_id"]) != r["metadata_bucket"]:
            raise SystemExit(f"{r['uuid']}: bucket mismatch")
        by_bucket[(r["metadata_unit"], r["metadata_bucket"])].add(r["edan_record_id"])
    records = {}
    for (unit, b), wanted in sorted(by_bucket.items()):
        records.update(load_records(os.path.join(dl, "edan", unit, f"{b}.txt"), wanted))
    status = collections.Counter()
    span_bytes = 0
    with open(os.path.join(dl, "license_check.tsv"), "w", encoding="utf-8") as out:
        out.write("uuid\tedan_record_id\tstatus\n")
        for r in rows:
            pdir = os.path.join(dl, "packages", r["uuid"])
            plan = oa3d.index_plan(oa3d.load_json(os.path.join(pdir, r["gltf_name"])))
            for k in ("bin_name", "bin_size", "index_offset", "index_length", "index_count", "position_count"):
                if plan[k] != r[k]:
                    raise SystemExit(f"{r['uuid']}: gltf {k}={plan[k]} differs from pin {r[k]}")
            rid, title = oa3d.svx_record(oa3d.load_json(os.path.join(pdir, "scene.svx.json")))
            if rid != r["edan_record_id"]:
                raise SystemExit(f"{r['uuid']}: svx record {rid} differs from pin")
            raw = open(os.path.join(pdir, "index_span.bin"), "rb").read()
            if len(raw) != r["index_length"]:
                raise SystemExit(f"{r['uuid']}: span length {len(raw)}")
            a = array.array("I")
            if a.itemsize != 4:
                raise SystemExit("array('I') is not 4 bytes on this platform")
            a.frombytes(raw)
            if sys.byteorder != "little":
                a.byteswap()
            if max(a) >= r["position_count"] or len(a) % 3:
                raise SystemExit(f"{r['uuid']}: index out of range or not triangles")
            span_bytes += len(raw)
            rec = records.get(r["edan_record_id"])
            st = "ok"
            if rec is None:
                st = "record_not_found"
            else:
                dn = (rec.get("content") or {}).get("descriptiveNonRepeating") or {}
                if (dn.get("metadata_usage") or {}).get("access") != "CC0":
                    st = "record_not_cc0"
                else:
                    media = ((dn.get("online_media") or {}).get("media")) or []
                    m = [x for x in media if x.get("id") == f"3d_package:{r['uuid']}"]
                    if not m:
                        st = "package_not_in_record"
                    elif (m[0].get("usage") or {}).get("access") != "CC0":
                        st = "package_not_cc0"
            status[st] += 1
            out.write(f"{r['uuid']}\t{r['edan_record_id']}\t{st}\n")
    print("license status:", dict(status))
    print("index span bytes:", span_bytes)
    bad = len(rows) - status["ok"]
    if bad > 0.05 * len(rows):
        raise SystemExit(f"{bad} of {len(rows)} packages failed CC0 verification")


if __name__ == "__main__":
    main()
