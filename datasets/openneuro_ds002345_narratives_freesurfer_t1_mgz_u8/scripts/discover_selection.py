#!/usr/bin/env python3
"""Metadata-only discovery of the pinned Narratives (ds002345) FreeSurfer T1.mgz selection.

Uses anonymous S3 ListObjectsV2 requests, 4 KiB range GETs of each T1.mgz
gzip prefix (enough to decode the 284-byte MGH header) and the small raw BIDS
sub-NNN_T1w.json sidecars, all through curl. It never downloads full volumes.

Output: a selection TSV with one row per object the downloader must fetch

    kind  subject  key  bytes  md5

kind is one of t1_mgz, build_stamp, raw_t1w_json. Keys of t1_mgz and
build_stamp are relative to the openneuro-derivatives bucket; raw_t1w_json
keys are relative to the openneuro.org bucket.

Selection rule (deterministic):
  1. Enumerate sub-NNN prefixes below
     fmriprep/ds002345-fmriprep/sourcedata/freesurfer/ (fsaverage* dropped).
  2. A participant is eligible when its listing has mri/T1.mgz with a
     single-part MD5 ETag, scripts/recon-all.done and no
     scripts/recon-all.error; scripts/build-stamp.txt equals the pinned
     FreeSurfer 7.3.2 stamp (size and MD5); the T1.mgz MGH header reads
     version 1, 256x256x256, nframes 1, type 0 (UCHAR), goodRASflag 1 and
     isotropic conformed voxel size 0.859375 mm (|d - 0.859375| < 1e-4); the
     raw BIDS anat/ folder holds exactly one *_T1w.nii.gz (single run, so
     recon-all did not average several acquisitions); and the raw
     sub-NNN_T1w.json reports ManufacturersModelName "Skyra".
     This keeps one scanner, one acquisition per volume and one conformed
     geometry: the Prisma subjects (1.0 mm conform), the single 0.8477 mm
     conform and the two-run subjects are excluded.
  3. Sort the E eligible participants and take TARGET evenly spaced
     positions floor(i * E / TARGET), i = 0..TARGET-1.
"""

from __future__ import annotations

import argparse
import json
import re
import struct
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

DERIV_BUCKET = "https://openneuro-derivatives.s3.amazonaws.com"
RAW_BUCKET = "https://s3.amazonaws.com/openneuro.org"
ROOT_PREFIX = "fmriprep/ds002345-fmriprep/sourcedata/freesurfer/"
RAW_PREFIX = "ds002345/"
SUBJECT_RE = re.compile(r"^sub-\d{3}$")
MD5_RE = re.compile(r"^[0-9a-f]{32}$")
STAMP_MD5 = "2001e58495e6dd7ba34e096a2b4863f1"
STAMP_BYTES = 56
VOXEL_MM = 0.859375
SCANNER = "Skyra"
USER_AGENT = "openzl-public-datasets-metadata-discovery/1.0"


def curl(url: str, byte_range: str | None = None) -> bytes:
    cmd = [
        "curl", "--fail", "--silent", "--show-error", "--location",
        "--retry", "5", "--retry-delay", "2", "--retry-all-errors",
        "--max-time", "120", "--user-agent", USER_AGENT,
    ]
    if byte_range:
        cmd += ["--range", byte_range]
    result = subprocess.run(cmd + [url], check=True, stdout=subprocess.PIPE)
    return result.stdout


def list_objects(bucket: str, prefix: str, delimiter: str | None = None):
    """Yield ('prefix', name) and ('object', key, size, etag) entries."""
    token = None
    while True:
        query = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if delimiter:
            query["delimiter"] = delimiter
        if token:
            query["continuation-token"] = token
        root = ET.fromstring(curl(f"{bucket}/?{urllib.parse.urlencode(query)}"))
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
    prefix = curl(f"{DERIV_BUCKET}/{key}", byte_range="0-4095")
    head = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(prefix)
    if len(head) < 42:
        raise ValueError("gzip prefix decoded to fewer than 42 bytes")
    version, width, height, depth, nframes, mtype, dof = struct.unpack(">7i", head[:28])
    (good_ras,) = struct.unpack(">h", head[28:30])
    spacing = struct.unpack(">3f", head[30:42])
    return {
        "version": version, "dims": [width, height, depth], "nframes": nframes,
        "type": mtype, "dof": dof, "good_ras": good_ras, "spacing": list(spacing),
    }


def eligibility(subject: str) -> tuple[list[tuple[str, str, int, str]] | None, str, dict]:
    base = f"{ROOT_PREFIX}{subject}/"
    objects = {}
    for entry in list_objects(DERIV_BUCKET, base):
        if entry[0] == "object":
            _, key, size, etag = entry
            objects[key[len(base):]] = (key, size, etag)
    info: dict = {}
    t1 = objects.get("mri/T1.mgz")
    if t1 is None:
        return None, "missing mri/T1.mgz", info
    if not MD5_RE.match(t1[2]):
        return None, f"T1.mgz has non-MD5 ETag {t1[2]}", info
    if "scripts/recon-all.done" not in objects:
        return None, "missing scripts/recon-all.done", info
    if "scripts/recon-all.error" in objects:
        return None, "has scripts/recon-all.error", info
    stamp = objects.get("scripts/build-stamp.txt")
    if stamp is None:
        return None, "missing scripts/build-stamp.txt", info
    if stamp[2] != STAMP_MD5 or stamp[1] != STAMP_BYTES:
        return None, f"build stamp differs (etag={stamp[2]} bytes={stamp[1]})", info
    header = mgh_header(t1[0])
    info["header"] = header
    if (header["version"], header["dims"], header["nframes"], header["type"], header["good_ras"]) != (
        1, [256, 256, 256], 1, 0, 1
    ):
        return None, f"header not v1 256^3 1-frame UCHAR goodRAS: {header}", info
    if any(abs(d - VOXEL_MM) >= 1e-4 for d in header["spacing"]):
        return None, f"conformed voxel size {header['spacing']} != {VOXEL_MM}", info
    raw_listing = [e for e in list_objects(RAW_BUCKET, f"{RAW_PREFIX}{subject}/anat/") if e[0] == "object"]
    t1w_images = [e for e in raw_listing if e[1].endswith("_T1w.nii.gz")]
    info["raw_t1w_runs"] = len(t1w_images)
    if len(t1w_images) != 1:
        return None, f"{len(t1w_images)} raw T1w runs (recon-all averages multiple runs): excluded", info
    raw_rows = [e for e in raw_listing if e[1].endswith(f"/{subject}_T1w.json")]
    if len(raw_rows) != 1:
        return None, f"expected one raw {subject}_T1w.json, found {len(raw_rows)}", info
    _, raw_key, raw_size, raw_etag = raw_rows[0]
    if not MD5_RE.match(raw_etag):
        return None, f"raw T1w json has non-MD5 ETag {raw_etag}", info
    sidecar = json.loads(curl(f"{RAW_BUCKET}/{raw_key}"))
    model = sidecar.get("ManufacturersModelName")
    info["scanner"] = model
    if model != SCANNER:
        return None, f"scanner {model!r} != {SCANNER!r}", info
    rows = [
        ("t1_mgz", t1[0], t1[1], t1[2]),
        ("build_stamp", stamp[0], stamp[1], stamp[2]),
        ("raw_t1w_json", raw_key, raw_size, raw_etag),
    ]
    return rows, "ok", info


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=int, default=50)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()

    prefixes = [e[1] for e in list_objects(DERIV_BUCKET, ROOT_PREFIX, delimiter="/") if e[0] == "prefix"]
    names = [p[len(ROOT_PREFIX):].rstrip("/") for p in prefixes]
    subjects = sorted(n for n in names if SUBJECT_RE.match(n))
    others = sorted(n for n in names if not SUBJECT_RE.match(n))
    print(f"listed_prefixes={len(names)} participants={len(subjects)} non_participant={others}", flush=True)

    eligible: dict[str, list] = {}
    rejected: dict[str, str] = {}
    for n, subject in enumerate(subjects, 1):
        rows, reason, info = eligibility(subject)
        if rows is None:
            rejected[subject] = reason
            print(f"skip {subject}: {reason}", flush=True)
        else:
            eligible[subject] = rows
        if n % 25 == 0:
            print(f"checked {n}/{len(subjects)} eligible={len(eligible)}", flush=True)

    pool = sorted(eligible)
    if len(pool) < args.target:
        raise SystemExit(f"only {len(pool)} eligible participants, need {args.target}")
    chosen = [pool[i * len(pool) // args.target] for i in range(args.target)]
    rows = [(kind, s, key, size, etag) for s in chosen for kind, key, size, etag in eligible[s]]
    rows.sort(key=lambda r: (r[1], r[0]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("kind\tsubject\tkey\tbytes\tmd5\n")
        for kind, subject, key, size, etag in rows:
            handle.write(f"{kind}\t{subject}\t{key}\t{size}\t{etag}\n")
    t1 = [r for r in rows if r[0] == "t1_mgz"]
    summary = {
        "participants_listed": len(subjects),
        "non_participant_prefixes": others,
        "eligible_participants": len(pool),
        "rejected_participants": rejected,
        "target_participants": args.target,
        "selected_participants": chosen,
        "t1_mgz_files": len(t1),
        "t1_mgz_bytes": sum(r[3] for r in t1),
        "all_bytes": sum(r[3] for r in rows),
    }
    args.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "selected_participants"}, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
