"""Map pinned subject ids to S3 keys using an anonymous ListObjectsV2 response.

The source file names embed patient metadata, so the recipe pins only the
subject id, S3 object version, size and SHA-256. This helper reads the bucket
listing fetched by download.sh, finds the single data .txt and the single
_params.txt under 33/files/primary/<subject>/, checks their sizes against the
pins, and prints a download plan (subject, kind, url, target, size) on stdout.
The plan is written under the downloads directory only, never into the recipe.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrm_common as C  # noqa: E402

NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
KEY_RE = re.compile(r"^33/files/primary/(sub-\d{2})/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+\.txt$")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--listing", required=True)
    parser.add_argument("--download-dir", required=True)
    args = parser.parse_args()
    root = ET.parse(args.listing).getroot()
    if root.findtext(f"{NS}IsTruncated") != "false":
        raise SystemExit("bucket listing is truncated")
    objects: dict[str, list[tuple[str, int]]] = {}
    for item in root.iter(f"{NS}Contents"):
        key = item.findtext(f"{NS}Key")
        size = int(item.findtext(f"{NS}Size"))
        m = KEY_RE.match(key)
        if m:
            objects.setdefault(m.group(1), []).append((key, size))
    inventory = C.read_inventory()
    lines = []
    for row in inventory:
        found = objects.get(row["subject"], [])
        params = [o for o in found if o[0].endswith("_params.txt")]
        data = [o for o in found if not o[0].endswith("_params.txt")]
        if len(params) != 1 or len(data) != 1:
            raise SystemExit(f"{row['subject']}: expected one data and one params .txt, found {len(data)}/{len(params)}")
        for kind, (key, size), version, pinned in (
            ("data", data[0], row["data_version"], row["data_size"]),
            ("params", params[0], row["params_version"], row["params_size"]),
        ):
            if size != pinned:
                raise SystemExit(f"{row['subject']} {kind}: listed size {size} != pinned {pinned}")
            target = C.data_path(args.download_dir, row["subject"]) if kind == "data" else C.params_path(args.download_dir, row["subject"])
            url = f"{C.BUCKET_HOST}/{key}?versionId={version}"
            lines.append("\t".join([row["subject"], kind, url, target, str(pinned)]))
    for excluded in C.EXCLUDED_THREE_DECIMAL + C.EXCLUDED_50HZ_STEP:
        if excluded not in objects:
            raise SystemExit(f"excluded subject {excluded} missing from listing: dataset layout changed")
    if len(objects) != len(inventory) + len(C.EXCLUDED_THREE_DECIMAL) + len(C.EXCLUDED_50HZ_STEP):
        raise SystemExit(f"listing has {len(objects)} subject folders, expected 34")
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
