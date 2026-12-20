#!/usr/bin/env python3
"""Metadata-only discovery of the pinned AOMIC-PIOP1 (ds002785) FreeSurfer
mri/aparc.a2009s+aseg.mgz selection.

Uses anonymous S3 ListObjectsV2 requests on the public openneuro.org bucket
and 4 KiB range GETs of each aparc.a2009s+aseg.mgz gzip prefix (enough to
decode the 284-byte MGH header), all through curl. It never downloads full
volumes.

Output: a selection TSV with one row per object the downloader must fetch

    kind  subject  key  bytes  md5

kind is a2009s_mgz or build_stamp; keys are raw S3 keys relative to the
openneuro.org bucket root (the '+' in the file name must be percent-encoded
as %2B in request URLs).

Selection rule (deterministic):
  1. Enumerate sub-NNNN prefixes below ds002785/derivatives/freesurfer/
     (fsaverage, fsaverage5 and any other non-sub-NNNN prefix dropped).
  2. A participant is eligible when mri/aparc.a2009s+aseg.mgz exists with a
     single-part MD5 ETag, scripts/recon-all.done exists,
     scripts/recon-all.error does not, scripts/build-stamp.txt matches the
     pinned FreeSurfer v6.0.1 stamp (size 58, MD5
     774616272edc9c5e46abf1ead8e96ff4), and the MGH header reads version 1,
     256x256x256, nframes 1, type 1 (MRI_INT), goodRASflag 1 and 1.0 mm
     isotropic voxels. Ineligible participants are logged and skipped; no
     other file (aparc+aseg, DKT) is ever substituted.
  3. Sort eligible participants and take COUNT evenly spaced slots
     eligible[floor(i * len(eligible) / COUNT)], i = 0..COUNT-1.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import struct
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

BUCKET = "https://s3.amazonaws.com/openneuro.org"
ROOT_PREFIX = "ds002785/derivatives/freesurfer/"
VOLUME = "mri/aparc.a2009s+aseg.mgz"
SUBJECT_RE = re.compile(r"^sub-\d{4}$")
MD5_RE = re.compile(r"^[0-9a-f]{32}$")
STAMP_MD5 = "774616272edc9c5e46abf1ead8e96ff4"
STAMP_BYTES = 58
USER_AGENT = "openzl-public-datasets-metadata-discovery/1.0"


def key_url(key: str) -> str:
    return f"{BUCKET}/{urllib.parse.quote(key, safe='/')}"


def curl(url: str, byte_range: str | None = None) -> bytes:
    cmd = [
        "curl", "--fail", "--silent", "--show-error", "--location",
        "--retry", "5", "--retry-delay", "2", "--retry-all-errors",
        "--max-time", "120", "--user-agent", USER_AGENT,
    ]
    if byte_range:
        cmd += ["--range", byte_range]
    return subprocess.run(cmd + [url], check=True, stdout=subprocess.PIPE).stdout


def list_objects(prefix: str, delimiter: str | None = None):
    """Yield ('prefix', name) and ('object', key, size, etag) entries (paginated)."""
    token = None
    while True:
        query = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if delimiter:
            query["delimiter"] = delimiter
        if token:
            query["continuation-token"] = token
        root = ET.fromstring(curl(f"{BUCKET}/?{urllib.parse.urlencode(query)}"))
        ns = root.tag.split("}", 1)[0] + "}" if root.tag.startswith("{") else ""
        for common in root.findall(f"{ns}CommonPrefixes"):
            yield ("prefix", common.findtext(f"{ns}Prefix") or "")
        for content in root.findall(f"{ns}Contents"):
            yield (
                "object",
                content.findtext(f"{ns}Key") or "",
                int(content.findtext(f"{ns}Size") or -1),
                (content.findtext(f"{ns}ETag") or "").strip('"').lower(),
            )
        if (root.findtext(f"{ns}IsTruncated") or "false").lower() != "true":
            return
        token = root.findtext(f"{ns}NextContinuationToken")
        if not token:
            raise SystemExit(f"truncated listing without continuation token: {prefix}")


def mgh_header(key: str) -> dict:
    prefix = curl(key_url(key), byte_range="0-4095")
    head = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(prefix)
    if len(head) < 42:
        raise ValueError("gzip prefix decoded to fewer than 42 bytes")
    version, width, height, depth, nframes, mtype, dof = struct.unpack(">7i", head[:28])
    (good_ras,) = struct.unpack(">h", head[28:30])
    spacing = struct.unpack(">3f", head[30:42])
    return {"version": version, "dims": [width, height, depth], "nframes": nframes,
            "type": mtype, "good_ras": good_ras, "spacing": list(spacing)}


def eligibility(subject: str):
    base = f"{ROOT_PREFIX}{subject}/"
    objects = {}
    for sub_prefix in (VOLUME, "scripts/"):
        for entry in list_objects(base + sub_prefix):
            if entry[0] == "object":
                _, key, size, etag = entry
                objects[key[len(base):]] = (key, size, etag)
    vol = objects.get(VOLUME)
    if vol is None:
        return None, f"missing {VOLUME}"
    if not MD5_RE.match(vol[2]):
        return None, f"{VOLUME} has non-MD5 ETag {vol[2]}"
    if "scripts/recon-all.done" not in objects:
        return None, "missing scripts/recon-all.done"
    if "scripts/recon-all.error" in objects:
        return None, "has scripts/recon-all.error"
    stamp = objects.get("scripts/build-stamp.txt")
    if stamp is None:
        return None, "missing scripts/build-stamp.txt"
    if stamp[2] != STAMP_MD5 or stamp[1] != STAMP_BYTES:
        return None, f"build stamp differs (etag={stamp[2]} bytes={stamp[1]})"
    header = mgh_header(vol[0])
    if (header["version"], header["dims"], header["nframes"], header["type"], header["good_ras"]) != (
        1, [256, 256, 256], 1, 1, 1
    ) or any(abs(d - 1.0) >= 1e-4 for d in header["spacing"]):
        return None, f"header not v1 256^3 1-frame MRI_INT goodRAS 1mm: {header}"
    return [("a2009s_mgz", vol[0], vol[1], vol[2]),
            ("build_stamp", stamp[0], stamp[1], stamp[2])], "ok"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=24)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--jobs", type=int, default=8)
    args = parser.parse_args()

    prefixes = [e[1] for e in list_objects(ROOT_PREFIX, delimiter="/") if e[0] == "prefix"]
    names = [p[len(ROOT_PREFIX):].rstrip("/") for p in prefixes]
    subjects = sorted(n for n in names if SUBJECT_RE.match(n))
    others = sorted(n for n in names if not SUBJECT_RE.match(n))
    print(f"listed_prefixes={len(names)} participants={len(subjects)} non_participant={others}", flush=True)

    eligible: dict[str, list] = {}
    rejected: dict[str, str] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for subject, (rows, reason) in zip(subjects, pool.map(eligibility, subjects)):
            if rows is None:
                rejected[subject] = reason
                print(f"skip {subject}: {reason}", flush=True)
            else:
                eligible[subject] = rows

    ordered = sorted(eligible)
    if len(ordered) < args.count:
        raise SystemExit(f"only {len(ordered)} eligible participants < {args.count}")
    chosen = [ordered[(i * len(ordered)) // args.count] for i in range(args.count)]
    rows = [(kind, s, key, size, etag) for s in chosen for kind, key, size, etag in eligible[s]]
    rows.sort(key=lambda r: (r[1], r[0]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("kind\tsubject\tkey\tbytes\tmd5\n")
        for kind, subject, key, size, etag in rows:
            handle.write(f"{kind}\t{subject}\t{key}\t{size}\t{etag}\n")
    vols = [r for r in rows if r[0] == "a2009s_mgz"]
    summary = {
        "participants_listed": len(subjects),
        "non_participant_prefixes": others,
        "eligible_participants": len(ordered),
        "rejected_participants": rejected,
        "count": args.count,
        "selected_participants": chosen,
        "a2009s_mgz_files": len(vols),
        "a2009s_mgz_bytes": sum(r[3] for r in vols),
        "selection_objects": len(rows),
        "selection_bytes": sum(r[3] for r in rows),
    }
    args.summary.parent.mkdir(parents=True, exist_ok=True)
    args.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
