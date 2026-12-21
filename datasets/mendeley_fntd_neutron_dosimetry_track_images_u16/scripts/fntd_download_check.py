"""Semantic validation of the downloaded byte ranges (used by download.sh).

usage: fntd_download_check.py meta <dataset_v3.json>
       fntd_download_check.py tail <cd_tail.bin>
       fntd_download_check.py prefix <cd_tail.bin> <prefix.bin.part>
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fntd_pins as P  # noqa: E402
import fntd_zip  # noqa: E402


def check_meta(path: str) -> None:
    meta = json.loads(Path(path).read_text(encoding="utf-8"))
    if meta.get("id") != P.MENDELEY_ID or int(meta.get("version", -1)) != P.VERSION:
        raise SystemExit(f"FATAL: dataset id/version {meta.get('id')!r}/{meta.get('version')!r}")
    if (meta.get("doi") or {}).get("id") != "10.17632/pwh8tph424.3":
        raise SystemExit(f"FATAL: DOI {meta.get('doi')!r}")
    if not str(meta.get("name", "")).startswith("Dataset of Fluorescent Nuclear Track Detector images"):
        raise SystemExit(f"FATAL: dataset name {meta.get('name')!r}")
    lic = meta.get("data_licence") or {}
    if lic.get("short_name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in str(lic.get("url", "")):
        raise SystemExit(f"FATAL: licence {lic.get('short_name')!r} {lic.get('url')!r} is not CC BY 4.0")
    print("metadata ok: pwh8tph424 v3, DOI 10.17632/pwh8tph424.3, licence CC BY 4.0")


def load_entries(tail_path: str) -> list[dict]:
    tail = Path(tail_path).read_bytes()
    if hashlib.sha256(tail).hexdigest() != P.CD_TAIL_SHA256:
        raise SystemExit("FATAL: central-directory tail sha256 mismatch")
    return fntd_zip.parse_cd_tail(tail, P.ZIP_SIZE, P.CD_OFFSET, P.CD_SIZE, P.ZIP_ENTRIES)


def check_tail(tail_path: str) -> None:
    entries = load_entries(tail_path)
    tr = [e for e in entries if P.member_index(e["name"]) is not None]
    if sorted(P.member_index(e["name"]) for e in tr) != list(range(1, P.N_FRAMES + 1)):
        raise SystemExit("FATAL: imagesTr members are not exactly cases 0001..1800")
    others = [e for e in entries if P.member_index(e["name"]) is None]
    if min(e["offset"] for e in others) != P.PREFIX_LEN or max(e["offset"] for e in tr) >= P.PREFIX_LEN:
        raise SystemExit("FATAL: imagesTr members are not the contiguous zip prefix")
    print(f"cd tail ok: {len(entries)} entries, {len(tr)} imagesTr members within the first {P.PREFIX_LEN} bytes")


def check_prefix(tail_path: str, prefix_path: str) -> None:
    entries = load_entries(tail_path)
    prefix = Path(prefix_path).read_bytes()
    if len(prefix) != P.PREFIX_LEN:
        raise SystemExit(f"FATAL: prefix length {len(prefix)} != {P.PREFIX_LEN}")
    tr = sorted((e for e in entries if P.member_index(e["name"]) is not None), key=lambda e: e["offset"])
    expect = 0
    for e in tr:
        if e["offset"] != expect:
            raise SystemExit(f"FATAL: gap before {e['name']}")
        png = fntd_zip.read_member(prefix, e)
        if png[:8] != b"\x89PNG\r\n\x1a\n" or png[12:16] != b"IHDR":
            raise SystemExit(f"FATAL: {e['name']} is not a PNG")
        ihdr = struct.unpack(">IIBBBBB", png[16:29])
        if ihdr != (P.WIDTH, P.HEIGHT, 16, 0, 0, 0, 0):
            raise SystemExit(f"FATAL: {e['name']} IHDR {ihdr} is not 504x504 16-bit grey non-interlaced")
        if png[-12:-4] != b"\x00\x00\x00\x00IEND":
            raise SystemExit(f"FATAL: {e['name']} does not end with IEND")
        expect = fntd_zip.member_end(e, prefix)
    if expect != P.PREFIX_LEN:
        raise SystemExit(f"FATAL: last member ends at {expect}, not {P.PREFIX_LEN}")
    sha = hashlib.sha256(prefix).hexdigest()
    if P.PREFIX_SHA256 and sha != P.PREFIX_SHA256:
        raise SystemExit(f"FATAL: prefix sha256 {sha} != pinned {P.PREFIX_SHA256}")
    print(f"prefix ok: {len(tr)} members CRC32/size/IHDR verified; sha256={sha}"
          + ("" if P.PREFIX_SHA256 else " (not yet pinned)"))


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "meta":
        check_meta(sys.argv[2])
    elif mode == "tail":
        check_tail(sys.argv[2])
    elif mode == "prefix":
        check_prefix(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(__doc__)
