"""Shared helpers for R2R BagIt fileset tarballs (pure standard library).

An R2R fileset bag is `<cruise>_<fileset>_<devicetype>.tar.gz` whose first
members are `<cruise>/<fileset>/bag-info.txt`, `bagit.txt`, `file-info.txt`,
`manifest-md5.txt` and `tagmanifest-md5.txt`, followed by `data/...` payload
files. These helpers read the tag files from a short gzip prefix (range GET)
and parse them. Constants are specific to the R/V Sikuliaq DgS AT1M (S/N 33)
raw gravimeter filesets (R2R format 100558).
"""
from __future__ import annotations

import re
import zlib

PERMISSIVE_LICENSES = (
    "Creative Commons - Public Domain Mark 1.0",
    "Creative Commons - Public Domain Dedication CC0 1.0 Universal. "
    "https://creativecommons.org/publicdomain/zero/1.0/",
)
EXPECTED_MODEL = "DgS AT1M"
EXPECTED_FORMAT = "100558"
EXPECTED_PROCESS = "0 (raw)"
DATA_MEMBER_RE = re.compile(r"data/grav_dgs_33_raw\.\d{8}T\d{4}Z")


def tar_prefix_members(gz_prefix: bytes) -> dict[str, bytes | None]:
    """Decompress a gzip prefix and return {relative_name: body-or-None}.

    Bodies cut by the prefix boundary are returned as None. Names are made
    relative to the `<cruise>/<fileset>/` bag root.
    """
    raw = zlib.decompressobj(31).decompress(gz_prefix)
    members: dict[str, bytes | None] = {}
    off = 0
    while off + 512 <= len(raw):
        hdr = raw[off:off + 512]
        if hdr == b"\0" * 512:
            break
        name = hdr[:100].rstrip(b"\0").decode("utf-8")
        prefix = hdr[345:500].rstrip(b"\0").decode("utf-8") if hdr[257:263] == b"ustar\0" else ""
        if prefix:
            name = prefix + "/" + name
        size_field = hdr[124:136].rstrip(b"\0 ").decode("ascii").strip()
        size = int(size_field, 8) if size_field else 0
        body = raw[off + 512:off + 512 + size]
        rel = name.split("/", 2)[2] if name.count("/") >= 2 else name
        members[rel] = body if len(body) == size else None
        off += 512 + ((size + 511) // 512) * 512
    return members


def parse_bag_info(text: str) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            key, _, value = line.partition(":")
            info[key.strip()] = value.strip()
    return info


def parse_file_info(text: str) -> list[tuple[str, str, int]]:
    """file-info.txt rows: fileid, md5, path, size -> [(path, md5, size)]."""
    rows = []
    for line in text.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        if len(parts) != 4:
            raise ValueError(f"bad file-info row: {line!r}")
        rows.append((parts[2], parts[1].lower(), int(parts[3])))
    return rows


def parse_manifest_md5(text: str) -> dict[str, str]:
    out = {}
    for line in text.splitlines():
        if line.strip():
            md5, path = line.split(None, 1)
            out[path.strip()] = md5.lower()
    return out


def check_bag_info(info: dict[str, str], cruise: str, fileset: str) -> list[str]:
    """Return a list of problems (empty when the bag is eligible)."""
    problems = []
    if info.get("R2R-License") not in PERMISSIVE_LICENSES:
        problems.append(f"license={info.get('R2R-License')!r}")
    if info.get("R2R-DeviceModel") != EXPECTED_MODEL:
        problems.append(f"model={info.get('R2R-DeviceModel')!r}")
    if info.get("R2R-FormatID") != EXPECTED_FORMAT:
        problems.append(f"format={info.get('R2R-FormatID')!r}")
    if info.get("R2R-ProcessType") != EXPECTED_PROCESS:
        problems.append(f"process={info.get('R2R-ProcessType')!r}")
    if info.get("R2R-CruiseID") != cruise:
        problems.append(f"cruise={info.get('R2R-CruiseID')!r}")
    if info.get("R2R-FilesetID") != fileset:
        problems.append(f"fileset={info.get('R2R-FilesetID')!r}")
    if info.get("R2R-DeviceType") != "gravimeter":
        problems.append(f"devicetype={info.get('R2R-DeviceType')!r}")
    return problems
