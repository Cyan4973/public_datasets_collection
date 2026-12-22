"""Shared helpers for R2R BagIt fileset tarballs (pure standard library).

Adapted from the accepted r2r_endeavor_furuno_ds50_doppler_speedlog recipe.

An R2R fileset bag is `<cruise>_<fileset>_singlebeam.tar.gz` whose first
members are `<cruise>/<fileset>/bag-info.txt`, `bagit.txt`, `file-info.txt`,
`manifest-md5.txt` and `tagmanifest-md5.txt`, followed by `data/...` payload
files. These helpers read the tag files from a short gzip prefix (range GET)
and parse them. Eligibility here is specific to this recipe: R/V Endeavor
Knudsen 320B/R singlebeam echosounder, NOAA SCS NMEA0183-style Knudsen $PKEL
format (R2R 100171), raw, Public Domain Mark 1.0 or CC0 1.0 only (fail closed
on any other license string, e.g. CC BY-NC-SA).
"""
from __future__ import annotations

import re
import zlib

PERMISSIVE_LICENSES = (
    "Creative Commons - Public Domain Mark 1.0",
    "Creative Commons - Public Domain Dedication CC0 1.0 Universal. "
    "https://creativecommons.org/publicdomain/zero/1.0/",
)
EXPECTED_MODEL = "Knudsen 320B/R"
EXPECTED_FORMAT = "100171"
EXPECTED_PROCESS = "0 (raw)"
EXPECTED_DEVICE_TYPE = "singlebeam"
DATA_MEMBER_RE = re.compile(r"data/SingleBeam-Knudsen-PKEL99_\d{8}-\d{6}\.Raw")


def bag_name(cruise: str, fileset: str) -> str:
    return f"{cruise}_{fileset}_singlebeam.tar.gz"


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
        prefix = hdr[345:500].rstrip(b"\0").decode("utf-8") if hdr[257:262] == b"ustar" else ""
        if prefix:
            name = prefix + "/" + name
        size_field = hdr[124:136].rstrip(b"\0 ").decode("ascii").strip()
        size = int(size_field, 8) if size_field else 0
        body = raw[off + 512:off + 512 + size]
        rel = name.split("/", 2)[2] if name.count("/") >= 2 else name
        members[rel] = body if len(body) == size else None
        off += 512 + ((size + 511) // 512) * 512
    return members


def pkel_lines(gz_prefix: bytes) -> list[bytes]:
    """Return the complete lines containing ',$PKEL99,' in a gzip tar prefix."""
    raw = zlib.decompressobj(31).decompress(gz_prefix)
    out = []
    for line in raw.split(b"\n")[:-1]:          # the last piece may be cut
        i = line.find(b",$PKEL99,")
        if i < 0:
            continue
        # The first line of a member follows a tar header (NUL padding).
        line = line[line.rfind(b"\0", 0, i) + 1:].rstrip(b"\r")
        out.append(line)
    return out


def lf_config(line: bytes) -> str:
    """Classify a $PKEL99 line by its 12 kHz (LF) slot.

    The NOAA SCS 100171 sentence has 12 comma fields:
    'MM/DD/YYYY,hh:mm:ss.sss,$PKEL99,<HF label>,<HF depth>,<HF flag>,<HF draft>,
     <LF label>,<LF depth>,<LF flag>,<LF draft>,<sound speed>'.
    lf12:   LF slot '12.0kHz' ... '5.00' and sound speed '1500' (the only
            configuration this recipe uses; the HF slot may be empty or carry
            a 3.5 kHz / 50 kHz channel, which is never emitted);
    lf_off: LF slot empty, HF slot in use, sound speed '1500';
    other:  anything else (other sound speed or draft, legacy layouts).
    """
    f = line.split(b",")
    if len(f) != 12 or f[2] != b"$PKEL99":
        return "other"
    if f[7] == b"12.0kHz" and f[10] == b"5.00" and f[11] == b"1500":
        return "lf12"
    if f[7:11] == [b"", b"", b"", b""] and f[3].endswith(b"kHz") and f[11] == b"1500":
        return "lf_off"
    return "other"


def head_layout(gz_prefix: bytes) -> str:
    """'lf12_v2' when most $PKEL99 lines in the head are lf12, else a reason."""
    lines = pkel_lines(gz_prefix)
    if not lines:
        return "no_pkel99_lines"
    n = sum(1 for l in lines if lf_config(l) == "lf12")
    if 2 * n > len(lines):
        return "lf12_v2"
    other = next((l for l in lines if lf_config(l) != "lf12"), b"")
    return (f"lf12_minority:{n}/{len(lines)}:" +
            other[:80].decode("ascii", "replace").replace("\t", " "))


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
    if info.get("R2R-DeviceType") != EXPECTED_DEVICE_TYPE:
        problems.append(f"devicetype={info.get('R2R-DeviceType')!r}")
    return problems
