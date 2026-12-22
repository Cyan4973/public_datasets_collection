#!/usr/bin/env python3
"""Parse an anonymous S3 ListObjectsV2 page of ds004230 into selection.tsv.

Input: the XML listing fetched by discover.sh with curl
(https://s3.amazonaws.com/openneuro.org?list-type=2&prefix=ds004230/).
Output: one row per PET scan session with the dynamic NIfTI key, byte size and
single-part ETag (= MD5), plus the JSON sidecar key, size and MD5.
Every sub-*/ses-*/pet/*_pet.nii.gz object is selected (the whole population:
16 subjects x baseline/rescan = 32 sessions); no sampling is applied.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

PREFIX = "ds004230/"
KEY_RE = re.compile(r"^ds004230/(sub-PS\d+)/(ses-(?:baseline|rescan))/pet/\1_\2_pet\.(nii\.gz|json)$")
CONTENT_RE = re.compile(
    r"<Contents><Key>(.*?)</Key><LastModified>(.*?)</LastModified><ETag>(.*?)</ETag><Size>(\d+)</Size>"
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--listing", required=True)
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    xml = Path(args.listing).read_text(encoding="utf-8")
    if "<IsTruncated>false</IsTruncated>" not in xml:
        raise SystemExit("FATAL: listing is truncated; paginate before pinning")
    sessions: dict[tuple[str, str], dict[str, tuple[str, int, str]]] = {}
    for m in CONTENT_RE.finditer(xml):
        key, _modified, etag, size = m.group(1), m.group(2), m.group(3), int(m.group(4))
        km = KEY_RE.match(key)
        if not km:
            continue
        etag = etag.replace("&quot;", "").replace('"', "")
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise SystemExit(f"FATAL: {key} has a multipart ETag {etag!r}; MD5 pinning impossible")
        sessions.setdefault((km.group(1), km.group(2)), {})[km.group(3)] = (key, size, etag)

    rows = []
    for (subject, session), files in sorted(sessions.items()):
        if set(files) != {"nii.gz", "json"}:
            raise SystemExit(f"FATAL: {subject}/{session} lacks nii.gz or json: {sorted(files)}")
        nk, ns, ne = files["nii.gz"]
        jk, js, je = files["json"]
        rows.append(f"{subject}_{session}\t{nk}\t{ns}\t{ne}\t{jk}\t{js}\t{je}")
    if not rows:
        raise SystemExit("FATAL: no PET sessions found")
    Path(args.out).write_text(
        "session\tnifti_key\tnifti_bytes\tnifti_md5\tjson_key\tjson_bytes\tjson_md5\n" + "\n".join(rows) + "\n",
        encoding="utf-8",
    )
    print(f"sessions={len(rows)} subjects={len({r.split(chr(9))[0].split('_')[0] for r in rows})}"
          f" nifti_bytes={sum(int(r.split(chr(9))[2]) for r in rows)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
