#!/usr/bin/env python3
"""Helpers for discover.sh (metadata only; network I/O stays in curl).

    select_scenes.py prefixes <listing.json>...      print product ids (L1TP, T1, C1)
    select_scenes.py candidates <months> <ids.txt>   ids acquired in the months (e.g. 06,07)
    select_scenes.py pick <site_id> <mtl_dir> <ids.txt>
        apply the selection rule to the candidates' MTLs and print one TSV row:
        product_id, n_candidates, cloud_cover, sun_elevation, date, lines, samples
    select_scenes.py objmeta <object.json> <expected_name>
        print size, md5Hash (base64), generation of a GCS object resource
"""
from __future__ import annotations

import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mtl  # noqa: E402

PRODUCT = re.compile(r"LT05_L1TP_\d{6}_\d{8}_\d{8}_01_T1")
MAX_CLOUD = 10.0


def cmd_prefixes(paths: list[str]) -> int:
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        for prefix in doc.get("prefixes", []):
            name = prefix.rstrip("/").rsplit("/", 1)[-1]
            if PRODUCT.fullmatch(name):
                print(name)
    return 0


def cmd_candidates(months: str, ids_path: str) -> int:
    wanted = {m for m in months.split(",")}
    if not wanted or any(not re.fullmatch(r"(0[1-9]|1[0-2])", m) for m in wanted):
        raise SystemExit(f"bad month list {months}")
    with open(ids_path, encoding="utf-8") as fh:
        for line in fh:
            pid = line.strip()
            if pid and pid[21:23] in wanted:
                print(pid)
    return 0


def cmd_pick(site: str, mtl_dir: str, ids_path: str) -> int:
    with open(ids_path, encoding="utf-8") as fh:
        ids = [line.strip() for line in fh if line.strip()]
    if not ids:
        raise SystemExit(f"{site}: no candidates")
    rows = []
    for pid in ids:
        path = os.path.join(mtl_dir, f"{pid}_MTL.txt")
        with open(path, encoding="latin-1") as fh:
            info = mtl.check(mtl.parse(fh.read()), pid)
        rows.append(info)
    # Rule: lowest CLOUD_COVER, then highest SUN_ELEVATION, then product id.
    rows.sort(key=lambda r: (r["cloud_cover"], -r["sun_elevation"], r["product_id"]))
    best = rows[0]
    if best["cloud_cover"] > MAX_CLOUD:
        raise SystemExit(f"{site}: best CLOUD_COVER {best['cloud_cover']} > {MAX_CLOUD}")
    print("\t".join(str(v) for v in (best["product_id"], len(rows), best["cloud_cover"], best["sun_elevation"],
                                     best["date_acquired"], best["thermal_lines"], best["thermal_samples"])))
    return 0


def cmd_objmeta(path: str, name: str) -> int:
    with open(path, encoding="utf-8") as fh:
        doc = json.load(fh)
    if doc.get("name") != name or doc.get("bucket") != "gcp-public-data-landsat":
        raise SystemExit(f"object resource mismatch: {doc.get('bucket')}/{doc.get('name')} != {name}")
    md5 = doc.get("md5Hash", "")
    if not re.fullmatch(r"[A-Za-z0-9+/]{22}==", md5):
        raise SystemExit(f"{name}: missing md5Hash")
    print(f"{int(doc['size'])}\t{md5}\t{doc['generation']}")
    return 0


def main(argv: list[str]) -> int:
    if len(argv) >= 3 and argv[1] == "prefixes":
        return cmd_prefixes(argv[2:])
    if len(argv) == 4 and argv[1] == "candidates":
        return cmd_candidates(argv[2], argv[3])
    if len(argv) == 5 and argv[1] == "pick":
        return cmd_pick(argv[2], argv[3], argv[4])
    if len(argv) == 4 and argv[1] == "objmeta":
        return cmd_objmeta(argv[2], argv[3])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
