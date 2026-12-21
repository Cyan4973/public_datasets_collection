#!/usr/bin/env python3
"""download.sh helpers: transport and semantic validation of fetched range pieces.

  check_payload.py response <http_headers> <body> <sources.tsv> <filename> <start> <end>
        -> 206 status, Content-Range start-end/size, ETag and x-amz-version-id equal the pins
  check_payload.py file <piece_dir> <sources.tsv> <filename>
        -> HDU walk over the three pieces, pinned offsets and header SHA-256s, DQ semantics;
           prints the SHA-256 of the DQ header+data piece on success
  check_payload.py evidence <path>     -> MAST data-use policy check
"""
from __future__ import annotations

import array
import hashlib
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jwst_dq as jd  # noqa: E402

REF = 4


def source_row(sources: Path, filename: str) -> dict:
    rows = [r for r in jd.read_sources(sources) if r["filename"] == filename]
    if len(rows) != 1:
        raise jd.DQError(f"{filename}: not exactly one row in sources.tsv")
    return rows[0]


def check_response(hdr_path: Path, body_path: Path, src: dict, start: int, end: int) -> None:
    blocks = re.split(r"\r?\n\r?\n", hdr_path.read_text(encoding="latin-1").strip())
    lines = blocks[-1].splitlines()
    if not lines or not re.match(r"^HTTP/\S+ 206\b", lines[0]):
        raise jd.DQError(f"expected HTTP 206, got {lines[:1]}")
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    want_range = f"bytes {start}-{end}/{src['size_bytes']}"
    if headers.get("content-range") != want_range:
        raise jd.DQError(f"Content-Range {headers.get('content-range')!r} != {want_range!r}")
    if headers.get("etag", "").strip('"') != src["etag"]:
        raise jd.DQError(f"ETag {headers.get('etag')!r} != pinned {src['etag']!r}")
    if headers.get("x-amz-version-id") != src["version_id"]:
        raise jd.DQError(f"version id {headers.get('x-amz-version-id')!r} != pinned {src['version_id']!r}")
    size = body_path.stat().st_size
    if size != end - start + 1:
        raise jd.DQError(f"body {size} bytes, expected {end - start + 1}")


def load_pieces(piece_dir: Path, src: dict) -> tuple[jd.Pieces, bytes]:
    a = (piece_dir / "a.bin").read_bytes()
    b = (piece_dir / "b.bin").read_bytes()
    dq = (piece_dir / "dq.bin").read_bytes()
    if len(a) != int(src["sci_data_offset"]):
        raise jd.DQError(f"piece a has {len(a)} bytes, expected {src['sci_data_offset']}")
    if len(b) != int(src["err_header_len"]):
        raise jd.DQError(f"piece b has {len(b)} bytes, expected {src['err_header_len']}")
    want_dq = int(src["dq_data_offset"]) - int(src["dq_header_offset"]) + jd.DQ_BYTES
    if len(dq) != want_dq:
        raise jd.DQError(f"piece dq has {len(dq)} bytes, expected {want_dq}")
    return jd.Pieces({0: a, int(src["err_header_offset"]): b, int(src["dq_header_offset"]): dq}), dq


def check_layout(pieces: jd.Pieces, src: dict) -> dict:
    layout = jd.walk(pieces, src["filename"])
    got = {
        "sci_header_offset": layout["primary_len"],
        "sci_data_offset": layout["sci"]["data_offset"],
        "err_header_offset": layout["err"]["header_offset"],
        "err_header_len": layout["err"]["header_len"],
        "dq_header_offset": layout["dq"]["header_offset"],
        "dq_data_offset": layout["dq"]["data_offset"],
    }
    for key, value in got.items():
        if str(value) != src[key]:
            raise jd.DQError(f"{key} {value} != pinned {src[key]}")
    primary = layout["primary"]
    for key, col in (("DETECTOR", "detector"), ("FILTER", "filter"), ("PUPIL", "pupil"),
                     ("PROGRAM", "program"), ("OBSERVTN", "observation"), ("CAL_VER", "cal_ver"),
                     ("CRDS_CTX", "crds_ctx"), ("EFFEXPTM", "effexptm"), ("DATE-OBS", "date_obs")):
        if primary.get(key, "") != src[col]:
            raise jd.DQError(f"primary {key}={primary.get(key)!r} != pinned {src[col]!r}")
    return layout


def dq_semantics(words: array.array) -> dict:
    """Checks shared by download and build: zero share, reference-pixel border, non-degeneracy."""
    n = jd.NPIX
    zero = words.count(0) / len(words)
    if zero > jd.MAX_ZERO_FRACTION:
        raise jd.DQError(f"zero (good-pixel) fraction {zero:.4f} > {jd.MAX_ZERO_FRACTION}")
    lo, hi = min(words), max(words)
    if lo == hi:
        raise jd.DQError("constant DQ image")
    ref_bit = 1 << 31
    border = list(words[:REF * n]) + list(words[(n - REF) * n:])
    for r in range(REF, n - REF):
        row = words[r * n:(r + 1) * n]
        border += list(row[:REF]) + list(row[n - REF:])
    if any(not (w & ref_bit) for w in border):
        raise jd.DQError("reference-pixel border word without REFERENCE_PIXEL (bit 31)")
    ref_total = sum(1 for w in words if w & ref_bit) if hi & ref_bit else 0
    if ref_total != len(border):
        raise jd.DQError(f"{ref_total} words carry bit 31, expected exactly the {len(border)} border pixels")
    return {"zero_fraction": zero, "minimum": lo, "maximum": hi}


def check_file(piece_dir: Path, sources: Path, filename: str) -> None:
    src = source_row(sources, filename)
    pieces, dq = load_pieces(piece_dir, src)
    a = (piece_dir / "a.bin").read_bytes()
    b = (piece_dir / "b.bin").read_bytes()
    hlen = int(src["dq_data_offset"]) - int(src["dq_header_offset"])
    for name, data, col in (("a", a, "piece_a_sha256"), ("b", b, "piece_b_sha256"),
                            ("dq header", dq[:hlen], "dq_header_sha256")):
        if hashlib.sha256(data).hexdigest() != src[col]:
            raise jd.DQError(f"{filename}: {name} SHA-256 differs from the discovery pin")
    check_layout(pieces, src)
    words = array.array("I")
    words.frombytes(jd.decode_dq_le(dq[hlen:]))
    if sys.byteorder == "big":
        words.byteswap()
    dq_semantics(words)
    digest = hashlib.sha256(dq).hexdigest()
    if src.get("dq_sha256") and digest != src["dq_sha256"]:
        raise jd.DQError(f"{filename}: DQ piece SHA-256 {digest} != pinned {src['dq_sha256']}")
    print(digest)


def check_evidence(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"\s+", " ", text)
    if "Most data hosted at MAST are in the public domain" not in text:
        raise SystemExit("MAST data-use page no longer states the public-domain default")
    cc0 = "licensed under CC0" in text
    # Layout 2026-12 (observed 2026-12-21): "GSC & DSS The following collections ... are not in
    # the public domain: ... According to the original agreement". Older layout: "Copyrighted
    # Data ... Scientists and educators". Either way the non-public-domain list must still be
    # exactly DSS + GSC and must not name JWST.
    for head, tail in (("are not in the public domain", "According to the original agreement"),
                       ("Copyrighted Data", "Scientists and educators")):
        start = text.find(head)
        stop = text.find(tail, start) if start >= 0 else -1
        if start >= 0 and 0 < stop - start <= 2000:
            break
    else:
        raise SystemExit("MAST data-use page lacks the copyrighted-collections section")
    section = text[start:stop]
    if "Digitized Sky Survey" not in section or "Guide Star Catalogs" not in section \
            or re.search(r"\bJWST\b|\bWebb\b|NIRCam", section, flags=re.I):
        raise SystemExit("MAST copyrighted-collections list changed or now names JWST")
    # The CC BY 4.0 exception covers community HLSPs only; fail if it starts naming JWST.
    h = text.find("HLSP Data")
    if h >= 0 and re.search(r"\bJWST\b|\bWebb\b|NIRCam", text[h:h + 1200], flags=re.I):
        raise SystemExit("MAST CC BY 4.0 (HLSP) exception now names JWST")
    print(f"evidence_ok public_domain_default=yes cc0={'yes' if cc0 else 'no'} "
          "jwst_in_copyrighted_list=no")


def main() -> int:
    mode = sys.argv[1]
    if mode == "response":
        src = source_row(Path(sys.argv[4]), sys.argv[5])
        check_response(Path(sys.argv[2]), Path(sys.argv[3]), src, int(sys.argv[6]), int(sys.argv[7]))
    elif mode == "file":
        check_file(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    elif mode == "evidence":
        check_evidence(Path(sys.argv[2]))
    else:
        raise SystemExit(f"unknown mode {mode}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (jd.DQError, KeyError, ValueError, OSError) as exc:
        print(f"payload rejected: {exc}", file=sys.stderr)
        sys.exit(3)
