#!/usr/bin/env python3
"""Metadata-only discovery of the pinned QTAB (OpenNeuro ds004146) MP2RAGE
UNI selection.

Uses anonymous S3 ListObjectsV2 requests on the public openneuro.org bucket,
4 KiB range GETs of each candidate sub-XXXX_ses-01_UNIT1.nii.gz gzip prefix
(enough to decode the 352-byte NIfTI-1 header) and the small JSON sidecars,
all through curl. It never downloads full volumes.

Output: a selection TSV with one row per object the downloader must fetch

    kind  subject  key  bytes  md5

kind is unit1_nii (the volume) or unit1_json (its BIDS sidecar, homogeneity
evidence only); keys are raw S3 keys relative to the bucket root.

Selection rule (deterministic):
  1. Enumerate sub-XXXX prefixes directly below ds004146/ (non-subject
     prefixes such as derivatives/ and .datalad/ are dropped).
  2. A subject is eligible when ses-01/anat/ holds sub-XXXX_ses-01_UNIT1.nii.gz
     with a single-part MD5 ETag and its .json sidecar, the sidecar says
     Manufacturer Siemens, ManufacturersModelName Prisma_fit, ImageType
     contains UNI, ProtocolName/SeriesDescription contains MP2RAGE and
     ConversionSoftware dcm2niix, and the NIfTI-1 header reads sizeof_hdr
     348, dim = [3, 192, 300, 320], datatype 16 (float32), bitpix 32,
     pixdim[1..3] = 0.8 mm, scl_slope in {0, 1}, scl_inter 0, vox_offset 352.
     Ineligible subjects are logged and skipped; no other series (inv-1,
     inv-2, UNIT1_denoised, ses-02) is ever substituted.
  3. Sort eligible subjects and take COUNT evenly spaced slots
     eligible[floor(i * len(eligible) / COUNT)], i = 0..COUNT-1.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import re
import struct
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path

BUCKET = "https://s3.amazonaws.com/openneuro.org"
ROOT_PREFIX = "ds004146/"
SUBJECT_RE = re.compile(r"^sub-\d{4}$")
MD5_RE = re.compile(r"^[0-9a-f]{32}$")
USER_AGENT = "openzl-public-datasets-metadata-discovery/1.0"
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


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
    token = None
    while True:
        query = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if delimiter:
            query["delimiter"] = delimiter
        if token:
            query["continuation-token"] = token
        root = ET.fromstring(curl(f"{BUCKET}?{urllib.parse.urlencode(query)}"))
        for cp in root.findall(f"{NS}CommonPrefixes"):
            yield ("prefix", cp.find(f"{NS}Prefix").text)
        for c in root.findall(f"{NS}Contents"):
            yield (
                "object",
                c.find(f"{NS}Key").text,
                int(c.find(f"{NS}Size").text),
                c.find(f"{NS}ETag").text.strip('"'),
            )
        if root.find(f"{NS}IsTruncated").text != "true":
            return
        token = root.find(f"{NS}NextContinuationToken").text


def parse_nifti_header(hdr: bytes) -> dict:
    if len(hdr) < 352:
        raise ValueError("short header")
    (sizeof_hdr,) = struct.unpack_from("<i", hdr, 0)
    if sizeof_hdr != 348:
        raise ValueError(f"sizeof_hdr {sizeof_hdr}")
    dim = struct.unpack_from("<8h", hdr, 40)
    datatype, bitpix = struct.unpack_from("<hh", hdr, 70)
    pixdim = struct.unpack_from("<8f", hdr, 76)
    (vox_offset,) = struct.unpack_from("<f", hdr, 108)
    scl_slope, scl_inter = struct.unpack_from("<ff", hdr, 112)
    magic = hdr[344:348]
    return {
        "dim": list(dim), "datatype": datatype, "bitpix": bitpix,
        "pixdim": [round(p, 6) for p in pixdim], "vox_offset": vox_offset,
        "scl_slope": scl_slope, "scl_inter": scl_inter, "magic": magic.decode("latin-1"),
    }


def header_problems(h: dict) -> list[str]:
    p = []
    if h["dim"][:4] != [3, 192, 300, 320]:
        p.append(f"dim {h['dim']}")
    if h["datatype"] != 16 or h["bitpix"] != 32:
        p.append(f"datatype {h['datatype']} bitpix {h['bitpix']}")
    if any(abs(h["pixdim"][i] - 0.8) > 1e-4 for i in (1, 2, 3)):
        p.append(f"pixdim {h['pixdim']}")
    if h["vox_offset"] != 352.0:
        p.append(f"vox_offset {h['vox_offset']}")
    s, i = h["scl_slope"], h["scl_inter"]
    if math.isnan(s) or s not in (0.0, 1.0):
        p.append(f"scl_slope {s}")
    if math.isnan(i) or i != 0.0:
        p.append(f"scl_inter {i}")
    if h["magic"] != "n+1\x00":
        p.append(f"magic {h['magic']!r}")
    return p


SIDECAR_EXPECT = {
    "Manufacturer": "Siemens",
    "ManufacturersModelName": "Prisma_fit",
    "DeviceSerialNumber": "167001",
    "SoftwareVersions": "syngo_MR_E11",
    "ImageType": ["DERIVED", "PRIMARY", "M", "UNI", "DIS3D", "DIS2D"],
    "ImageComments": "MP2RAGE_UNIFORM_NCC",
    "SequenceName": "tfl3d1_16ns",
    "RepetitionTime": 4,
    "EchoTime": 0.00299,
    "PixelBandwidth": 240,
    "BaseResolution": 320,
    "SliceThickness": 0.8,
    "ConversionSoftware": "dcm2niix",
    "ConversionSoftwareVersion": "v1.0.20190410  GCC6.3.0",
}
PROTOCOLS = {"MP2RAGE_wip900C_VE11C", "MP2RAGE_wip900D_VE11C"}


def sidecar_problems(meta: dict) -> list[str]:
    """Same rule as scripts/qtab_uni.py check_sidecar (kept in sync)."""
    p = [f"{k} {meta.get(k)!r}" for k, v in SIDECAR_EXPECT.items() if meta.get(k) != v]
    proto = meta.get("ProtocolName")
    if proto not in PROTOCOLS or meta.get("SeriesDescription") != f"{proto}_UNI_Images":
        p.append(f"protocol {proto!r} / {meta.get('SeriesDescription')!r}")
    return p


def inspect_subject(subject: str) -> dict:
    prefix = f"{ROOT_PREFIX}{subject}/ses-01/anat/"
    objs = {o[1]: o for o in list_objects(prefix) if o[0] == "object"}
    nii_key = f"{prefix}{subject}_ses-01_UNIT1.nii.gz"
    json_key = f"{prefix}{subject}_ses-01_UNIT1.json"
    rec = {"subject": subject, "problems": []}
    if nii_key not in objs or json_key not in objs:
        rec["problems"].append("no ses-01 UNIT1 nii.gz + json")
        return rec
    _, _, nsize, netag = objs[nii_key]
    _, _, jsize, jetag = objs[json_key]
    if not MD5_RE.match(netag) or not MD5_RE.match(jetag):
        rec["problems"].append(f"multipart etag {netag} {jetag}")
        return rec
    head = zlib.decompressobj(16 + zlib.MAX_WBITS).decompress(curl(key_url(nii_key), "0-4095"))
    hdr = parse_nifti_header(head)
    meta = json.loads(curl(key_url(json_key)))
    rec["problems"] += header_problems(hdr) + sidecar_problems(meta)
    rec.update({
        "nii": (nii_key, nsize, netag), "json": (json_key, jsize, jetag),
        "header": hdr,
        "sidecar": {k: meta.get(k) for k in (
            "ProtocolName", "InstitutionName", "StationName", "ReceiveCoilName",
            "PartialFourier", "PercentPhaseFOV", "AcquisitionMatrixPE")},
    })
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", type=int, default=20)
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary", required=True)
    args = ap.parse_args()

    subjects = sorted(
        p[len(ROOT_PREFIX):].rstrip("/") for kind, p in
        ((e[0], e[1]) for e in list_objects(ROOT_PREFIX, "/")) if kind == "prefix"
    )
    subjects = [s for s in subjects if SUBJECT_RE.match(s)]
    print(f"subject prefixes: {len(subjects)} ({subjects[0]} .. {subjects[-1]})")

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
        records = list(pool.map(inspect_subject, subjects))
    eligible = [r for r in records if not r["problems"]]
    for r in records:
        if r["problems"]:
            print(f"skip {r['subject']}: {'; '.join(r['problems'])}")
    n = len(eligible)
    print(f"eligible: {n} of {len(subjects)}")
    if n < args.count:
        print("FATAL: fewer eligible subjects than requested", file=sys.stderr)
        return 1
    chosen = [eligible[(i * n) // args.count] for i in range(args.count)]

    lines = ["kind\tsubject\tkey\tbytes\tmd5"]
    for r in chosen:
        for kind, (key, size, etag) in (("unit1_nii", r["nii"]), ("unit1_json", r["json"])):
            lines.append(f"{kind}\t{r['subject']}\t{key}\t{size}\t{etag}")
    Path(args.out).write_text("\n".join(lines) + "\n")

    sizes = [r["nii"][1] for r in eligible]
    summary = {
        "subject_prefixes": len(subjects),
        "eligible": n,
        "skipped": {r["subject"]: r["problems"] for r in records if r["problems"]},
        "chosen": [r["subject"] for r in chosen],
        "chosen_nii_bytes": sum(r["nii"][1] for r in chosen),
        "chosen_json_bytes": sum(r["json"][1] for r in chosen),
        "eligible_nii_bytes_min_max": [min(sizes), max(sizes)],
        "distinct_sidecar_fields": {
            k: sorted({json.dumps(r["sidecar"][k]) for r in eligible})
            for k in eligible[0]["sidecar"]
        },
    }
    Path(args.summary).write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: summary[k] for k in ("eligible", "chosen", "chosen_nii_bytes", "chosen_json_bytes")}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
