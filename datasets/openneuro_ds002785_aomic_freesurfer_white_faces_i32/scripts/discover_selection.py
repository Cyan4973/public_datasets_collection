#!/usr/bin/env python3
"""Metadata-only discovery of the pinned AOMIC-PIOP1 white-surface selection.

Uses anonymous S3 ListObjectsV2 requests and 128-byte header range GETs
(through curl) against the public OpenNeuro bucket. It never downloads whole
surface payloads. Output is a selection TSV with one row per object the
downloader must fetch:

    kind  subject  key  bytes  md5  nvertices  nfaces

kind is white_lh or white_rh (FreeSurfer triangle surfaces), or build_stamp
(nvertices/nfaces = 0).

Selection rule (deterministic):
  1. Enumerate the delimiter prefixes below ds002785/derivatives/freesurfer/
     and keep only participant directories matching sub-NNNN (this drops the
     fsaverage and fsaverage5 template subjects).
  2. Sort the N participant IDs and compute TARGET evenly spaced slot
     positions floor(i * N / TARGET), i = 0..TARGET-1.
  3. For each slot, walk forward (wrapping) to the first participant not yet
     chosen whose listing contains surf/lh.white and surf/rh.white (single-part
     MD5 ETags), scripts/recon-all.done, no scripts/recon-all.error, and a
     scripts/build-stamp.txt equal to the pinned FreeSurfer v6.0.1 stamp, and
     whose two surface headers parse (magic FF FF FE, 'created by' line,
     nfaces == 2*nvertices - 4, size >= header + 12*nv + 12*nf).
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
from pathlib import Path

BUCKET = "https://s3.amazonaws.com/openneuro.org"
ROOT_PREFIX = "ds002785/derivatives/freesurfer/"
SUBJECT_RE = re.compile(r"^sub-\d{4}$")
MD5_RE = re.compile(r"^[0-9a-f]{32}$")
STAMP_MD5 = "774616272edc9c5e46abf1ead8e96ff4"
STAMP_BYTES = 58
USER_AGENT = "openzl-public-datasets-metadata-discovery/1.0"


def curl(url: str, byte_range: str | None = None) -> bytes:
    cmd = [
        "curl", "--fail", "--silent", "--show-error", "--location",
        "--retry", "5", "--retry-delay", "2", "--retry-all-errors",
        "--max-time", "120", "--user-agent", USER_AGENT,
    ]
    if byte_range:
        cmd += ["--range", byte_range]
    cmd.append(url)
    return subprocess.run(cmd, check=True, stdout=subprocess.PIPE).stdout


def list_objects(prefix: str, delimiter: str | None = None):
    token = None
    while True:
        query = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if delimiter:
            query["delimiter"] = delimiter
        if token:
            query["continuation-token"] = token
        root = ET.fromstring(curl(f"{BUCKET}?{urllib.parse.urlencode(query)}"))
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


def parse_header(head: bytes) -> tuple[int, int, int]:
    """Return (nvertices, nfaces, coord_offset) from the first bytes of a surface."""
    if head[:3] != b"\xff\xff\xfe":
        raise ValueError(f"bad magic {head[:3].hex()}")
    end = head.find(b"\n\n", 3)
    if end < 0:
        raise ValueError("no comment terminator in header range")
    offset = end + 2
    nv, nf = struct.unpack(">ii", head[offset:offset + 8])
    return nv, nf, offset + 8


def subject_eligibility(subject: str):
    base = f"{ROOT_PREFIX}{subject}/"
    objects = {}
    for entry in list_objects(base):
        if entry[0] == "object":
            _, key, size, etag = entry
            objects[key[len(base):]] = (key, size, etag)
    if "scripts/recon-all.done" not in objects:
        return None, "missing scripts/recon-all.done"
    if "scripts/recon-all.error" in objects:
        return None, "has scripts/recon-all.error"
    stamp = objects.get("scripts/build-stamp.txt")
    if stamp is None:
        return None, "missing scripts/build-stamp.txt"
    if stamp[2] != STAMP_MD5 or stamp[1] != STAMP_BYTES:
        return None, f"build stamp differs (etag={stamp[2]} bytes={stamp[1]})"
    rows = []
    for kind, rel in (("white_lh", "surf/lh.white"), ("white_rh", "surf/rh.white")):
        if rel not in objects:
            return None, f"missing {rel}"
        key, size, etag = objects[rel]
        if not MD5_RE.match(etag):
            return None, f"{rel} has non-MD5 ETag {etag}"
        try:
            nv, nf, coord_offset = parse_header(curl(f"{BUCKET}/{key}", "0-127"))
        except (ValueError, struct.error) as exc:
            return None, f"{rel} header: {exc}"
        if nv < 1000 or nf != 2 * nv - 4:
            return None, f"{rel} not a closed genus-0 mesh (nv={nv} nf={nf})"
        if size < coord_offset + 12 * nv + 12 * nf:
            return None, f"{rel} truncated (size={size} nv={nv} nf={nf})"
        rows.append((kind, key, size, etag, nv, nf))
    rows.append(("build_stamp", stamp[0], stamp[1], stamp[2], 0, 0))
    return rows, "ok"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", type=int, default=60)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--summary", type=Path, required=True)
    args = parser.parse_args()

    prefixes = [e[1] for e in list_objects(ROOT_PREFIX, delimiter="/") if e[0] == "prefix"]
    names = [p[len(ROOT_PREFIX):].rstrip("/") for p in prefixes]
    subjects = sorted(n for n in names if SUBJECT_RE.match(n))
    skipped = sorted(n for n in names if not SUBJECT_RE.match(n))
    total = len(subjects)
    if total < args.target:
        raise SystemExit(f"only {total} participant directories, need {args.target}")
    print(f"listed_prefixes={len(names)} participants={total} non_participant={skipped}", flush=True)

    chosen: list[str] = []
    chosen_set: set[str] = set()
    rows = []
    rejected: dict[str, str] = {}
    checked: dict[str, list] = {}
    for slot in range(args.target):
        position = slot * total // args.target
        for step in range(total):
            subject = subjects[(position + step) % total]
            if subject in chosen_set or subject in rejected:
                continue
            if subject not in checked:
                result, reason = subject_eligibility(subject)
                if result is None:
                    rejected[subject] = reason
                    print(f"skip {subject}: {reason}", flush=True)
                    continue
                checked[subject] = result
            chosen.append(subject)
            chosen_set.add(subject)
            for kind, key, size, etag, nv, nf in checked[subject]:
                rows.append((kind, subject, key, size, etag, nv, nf))
            break
        else:
            raise SystemExit(f"slot {slot}: no eligible participant left")
        if (slot + 1) % 10 == 0:
            print(f"selected {slot + 1}/{args.target}", flush=True)

    rows.sort(key=lambda r: (r[1], r[0]))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8") as handle:
        handle.write("kind\tsubject\tkey\tbytes\tmd5\tnvertices\tnfaces\n")
        for row in rows:
            handle.write("\t".join(str(v) for v in row) + "\n")
    surfaces = [r for r in rows if r[0].startswith("white")]
    summary = {
        "participants_listed": total,
        "non_participant_prefixes": skipped,
        "target_participants": args.target,
        "selected_participants": len(chosen),
        "rejected_participants": rejected,
        "surface_files": len(surfaces),
        "surface_bytes": sum(r[3] for r in surfaces),
        "all_bytes": sum(r[3] for r in rows),
        "face_values": sum(3 * r[6] for r in surfaces),
        "face_bytes": sum(12 * r[6] for r in surfaces),
        "nvertices_min": min(r[5] for r in surfaces),
        "nvertices_max": max(r[5] for r in surfaces),
        "first_subject": min(chosen),
        "last_subject": max(chosen),
    }
    args.summary.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
