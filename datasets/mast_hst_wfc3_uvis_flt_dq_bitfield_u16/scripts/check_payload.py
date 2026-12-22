#!/usr/bin/env python3
"""download.sh / build helpers: transport and semantic validation of fetched range pieces.

  check_payload.py response <http_headers> <body> <sources.tsv> <filename> <start> <end>
        -> 206 status, Content-Range start-end/size, ETag and x-amz-version-id equal the pins
  check_payload.py file <piece_dir> <sources.tsv> <filename>
        -> HDU walk over the six pieces, pinned offsets, header SHA-256, primary pins, DQ
           semantics for both chips; prints "<dq1_sha256> <dq2_sha256>" (SHA-256 of the raw
           big-endian DQ data units) on success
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
import hst_dq as hd  # noqa: E402

PRIMARY_PINS = (("FILTER", "filter"), ("APERTURE", "aperture"), ("EXPTIME", "exptime"),
                ("DATE-OBS", "date_obs"), ("CAL_VER", "cal_ver"), ("PROPOSID", "proposal"),
                ("CRDS_CTX", "crds_ctx"), ("BPIXTAB", "bpixtab"))


def source_row(sources: Path, filename: str) -> dict:
    rows = [r for r in hd.read_sources(sources) if r["filename"] == filename]
    if len(rows) != 1:
        raise hd.DQError(f"{filename}: not exactly one row in sources.tsv")
    return rows[0]


def check_response(hdr_path: Path, body_path: Path, src: dict, start: int, end: int) -> None:
    blocks = re.split(r"\r?\n\r?\n", hdr_path.read_text(encoding="latin-1").strip())
    lines = blocks[-1].splitlines()
    if not lines or not re.match(r"^HTTP/\S+ 206\b", lines[0]):
        raise hd.DQError(f"expected HTTP 206, got {lines[:1]}")
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    want_range = f"bytes {start}-{end}/{src['size_bytes']}"
    if headers.get("content-range") != want_range:
        raise hd.DQError(f"Content-Range {headers.get('content-range')!r} != {want_range!r}")
    if headers.get("etag", "").strip('"') != src["etag"]:
        raise hd.DQError(f"ETag {headers.get('etag')!r} != pinned {src['etag']!r}")
    if headers.get("x-amz-version-id") != src["version_id"]:
        raise hd.DQError(f"version id {headers.get('x-amz-version-id')!r} != pinned {src['version_id']!r}")
    size = body_path.stat().st_size
    if size != end - start + 1:
        raise hd.DQError(f"body {size} bytes, expected {end - start + 1}")


def load_pieces(piece_dir: Path, src: dict) -> dict[str, bytes]:
    out = {}
    for name, _start, length in hd.piece_plan(src):
        data = (piece_dir / f"{name}.bin").read_bytes()
        if len(data) != length:
            raise hd.DQError(f"piece {name} has {len(data)} bytes, expected {length}")
        out[name] = data
    return out


def header_digest(pieces: dict[str, bytes], src: dict) -> str:
    digest = hashlib.sha256()
    for name, start, length in hd.piece_plan(src):
        if name in ("dq1", "dq2"):
            length = int(src[f"{name}_data_offset"]) - start
        digest.update(pieces[name][:length])
    return digest.hexdigest()


def check_layout(pieces: dict[str, bytes], src: dict) -> dict:
    sparse = hd.Pieces({start: pieces[name] for name, start, _ in hd.piece_plan(src)})
    layout = hd.walk(sparse, src["filename"])
    got = hd.layout_columns(layout)
    for key, value in got.items():
        if value != src[key]:
            raise hd.DQError(f"{key} {value} != pinned {src[key]}")
    if layout["image_end"] > int(src["size_bytes"]):
        raise hd.DQError("image HDUs run past the pinned object size")
    primary = layout["primary"]
    for key, col in PRIMARY_PINS:
        if primary.get(key, "") != src[col]:
            raise hd.DQError(f"primary {key}={primary.get(key)!r} != pinned {src[col]!r}")
    if primary.get("ASN_ID", "").lower() != src["association"]:
        raise hd.DQError(f"ASN_ID {primary.get('ASN_ID')!r} != pinned {src['association']}")
    return layout


def decode_chip(raw_dq: bytes) -> array.array:
    words = array.array("H")
    words.frombytes(hd.decode_dq_le(raw_dq))
    if sys.byteorder == "big":
        words.byteswap()
    return words


def check_file(piece_dir: Path, sources: Path, filename: str) -> tuple[str, str]:
    """Full semantic check of one file's pieces; returns the two DQ data-unit SHA-256s."""
    src = source_row(sources, filename)
    pieces = load_pieces(piece_dir, src)
    if header_digest(pieces, src) != src["headers_sha256"]:
        raise hd.DQError(f"{filename}: header bytes differ from the discovery pin")
    check_layout(pieces, src)
    digests = []
    for name in ("dq1", "dq2"):
        hlen = int(src[f"{name}_data_offset"]) - int(src[f"{name}_header_offset"])
        raw = pieces[name][hlen:]
        hd.dq_semantics(hd.dq_stats(decode_chip(raw)))
        digest = hashlib.sha256(raw).hexdigest()
        if src.get(f"{name}_sha256") and digest != src[f"{name}_sha256"]:
            raise hd.DQError(f"{filename}: {name} SHA-256 {digest} != pinned {src[f'{name}_sha256']}")
        digests.append(digest)
    return digests[0], digests[1]


def check_evidence(path: Path) -> None:
    text = path.read_text(encoding="utf-8", errors="replace")
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", text, flags=re.S | re.I)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"\s+", " ", text)
    if "Most data hosted at MAST are in the public domain" not in text:
        raise SystemExit("MAST data-use page no longer states the public-domain default")
    cc0 = "licensed under CC0" in text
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
            or re.search(r"\bHST\b|\bHubble\b|WFC3", section, flags=re.I):
        raise SystemExit("MAST copyrighted-collections list changed or now names HST/WFC3")
    h = text.find("HLSP Data")
    if h >= 0 and re.search(r"\bWFC3\b|calwf3|\b_flt\b", text[h:h + 1200], flags=re.I):
        raise SystemExit("MAST CC BY 4.0 (HLSP) exception now names WFC3 pipeline products")
    print(f"evidence_ok public_domain_default=yes cc0={'yes' if cc0 else 'no'} "
          "hst_in_copyrighted_list=no")


def main() -> int:
    mode = sys.argv[1]
    if mode == "response":
        src = source_row(Path(sys.argv[4]), sys.argv[5])
        check_response(Path(sys.argv[2]), Path(sys.argv[3]), src, int(sys.argv[6]), int(sys.argv[7]))
    elif mode == "file":
        print(*check_file(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4]))
    elif mode == "evidence":
        check_evidence(Path(sys.argv[2]))
    else:
        raise SystemExit(f"unknown mode {mode}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (hd.DQError, KeyError, ValueError, OSError) as exc:
        print(f"payload rejected: {exc}", file=sys.stderr)
        sys.exit(3)
