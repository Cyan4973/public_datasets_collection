"""Shared helpers for R2R CTD BagIt fileset tarballs (pure standard library).

An R2R fileset bag is `<cruise>_<fileset>_ctd.tar.gz`. Its first members are
`<cruise>/<fileset>/bag-info.txt`, `bagit.txt`, `file-info.txt`,
`manifest-md5.txt` and `tagmanifest-md5.txt`, followed by the `data/...`
payload (Sea-Bird .hex/.XMLCON/.hdr/.bl files per cast). These helpers read
the tag files from a short gzip prefix (range GET) and check bag-info.txt.
Tar parsing always goes through the stdlib `tarfile` module (some bags carry
GNU long-name entries that a naive 512-byte header walk misreads).
"""
from __future__ import annotations

import io
import tarfile
import zlib

# Exact R2R-License strings accepted (public-domain mark / dedication only).
PERMISSIVE_LICENSES = (
    "Creative Commons - Public Domain Mark 1.0",
    "Creative Commons - Public Domain Dedication CC0 1.0 Universal. "
    "https://creativecommons.org/publicdomain/zero/1.0/",
    "Public Domain (CC0 1.0 Universal)",
)
EXPECTED_MODELS = ("SeaBird SBE-911+", "Sea-Bird SBE-911+", "Sea-Bird SBE-911plus")
EXPECTED_FORMAT = "100073"
EXPECTED_PROCESS = "0 (raw)"
TAG_FILES = ("bag-info.txt", "bagit.txt", "file-info.txt", "manifest-md5.txt", "tagmanifest-md5.txt")


def rel_name(name: str) -> str:
    """Strip the `<cruise>/<fileset>/` bag root from a tar member name."""
    parts = name.split("/", 2)
    return parts[2] if len(parts) == 3 else name


def prefix_tag_files(gz_prefix: bytes) -> dict[str, bytes]:
    """Return the complete tag files found in a gzip prefix of a bag."""
    raw = zlib.decompressobj(31).decompress(gz_prefix)
    out: dict[str, bytes] = {}
    tf = tarfile.open(fileobj=io.BytesIO(raw), mode="r:")
    try:
        for ti in tf:
            rel = rel_name(ti.name)
            if rel.startswith("data/"):
                break
            if ti.offset_data + ti.size > len(raw):
                break
            fh = tf.extractfile(ti)
            if fh is not None:
                out[rel] = fh.read()
            if rel == "tagmanifest-md5.txt":
                break
    except (tarfile.TarError, EOFError):
        pass
    return out


def parse_bag_info(text: str) -> dict[str, str]:
    info: dict[str, str] = {}
    for line in text.splitlines():
        if ":" in line and not line.startswith((" ", "\t")):
            key, _, value = line.partition(":")
            info[key.strip()] = value.strip()
    return info


def parse_md5_manifest(text: str) -> dict[str, str]:
    """BagIt manifest lines `<md5> <path>` -> {path: md5}."""
    out: dict[str, str] = {}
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
    if info.get("R2R-DeviceModel") not in EXPECTED_MODELS:
        problems.append(f"model={info.get('R2R-DeviceModel')!r}")
    if info.get("R2R-FormatID") != EXPECTED_FORMAT:
        problems.append(f"format={info.get('R2R-FormatID')!r}")
    if info.get("R2R-ProcessType") != EXPECTED_PROCESS:
        problems.append(f"process={info.get('R2R-ProcessType')!r}")
    if info.get("R2R-CruiseID") != cruise:
        problems.append(f"cruise={info.get('R2R-CruiseID')!r}")
    if info.get("R2R-FilesetID") != fileset:
        problems.append(f"fileset={info.get('R2R-FilesetID')!r}")
    if info.get("R2R-DeviceType") != "ctd":
        problems.append(f"devicetype={info.get('R2R-DeviceType')!r}")
    return problems
