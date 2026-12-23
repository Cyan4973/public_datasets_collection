#!/usr/bin/env python3
"""download.sh / build.py helpers: transport and semantic validation of fetched range pieces.

  check_payload.py response <http_headers> <body> <sources.tsv> <filename> <start> <end>
        -> 206 status, Content-Range start-end/size, ETag and x-amz-version-id equal the pins
  check_payload.py file <piece_dir> <sources.tsv> <filename>
        -> EXTNAME walk over the header pieces, pinned layout and header SHA-256, CON byte count
           = NAXIS1*NAXIS2*4, CON semantics; prints the SHA-256 of con.bin on success
  check_payload.py evidence <path>     -> MAST data-use policy check
"""
from __future__ import annotations

import hashlib
import html
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import i2d_fits as fx  # noqa: E402

MIN_DISTINCT = 8


def source_row(sources: Path, filename: str) -> dict:
    rows = [r for r in fx.read_sources(sources) if r["filename"] == filename]
    if len(rows) != 1:
        raise fx.I2DError(f"{filename}: not exactly one row in sources.tsv")
    return rows[0]


def parse_layout(text: str) -> list[tuple[str, int, int]]:
    out = []
    for item in text.split(";"):
        name, off, length = item.split(":")
        out.append((name, int(off), int(length)))
    return out


def check_response(hdr_path: Path, body_path: Path, src: dict, start: int, end: int) -> None:
    blocks = re.split(r"\r?\n\r?\n", hdr_path.read_text(encoding="latin-1").strip())
    lines = blocks[-1].splitlines()
    if not lines or not re.match(r"^HTTP/\S+ 206\b", lines[0]):
        raise fx.I2DError(f"expected HTTP 206, got {lines[:1]}")
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    want_range = f"bytes {start}-{end}/{src['size_bytes']}"
    if headers.get("content-range") != want_range:
        raise fx.I2DError(f"Content-Range {headers.get('content-range')!r} != {want_range!r}")
    if headers.get("etag", "").strip('"') != src["etag"]:
        raise fx.I2DError(f"ETag {headers.get('etag')!r} != pinned {src['etag']!r}")
    if headers.get("x-amz-version-id") != src["version_id"]:
        raise fx.I2DError(f"version id {headers.get('x-amz-version-id')!r} != pinned {src['version_id']!r}")
    size = body_path.stat().st_size
    if size != end - start + 1:
        raise fx.I2DError(f"body {size} bytes, expected {end - start + 1}")


def load_headers(piece_dir: Path, src: dict) -> tuple[fx.Pieces, bytes]:
    pieces: dict[int, bytes] = {}
    concat = []
    for name, off, length in parse_layout(src["hdu_layout"]):
        data = (piece_dir / f"h_{off}.bin").read_bytes()
        if len(data) != length:
            raise fx.I2DError(f"header piece {name}@{off} has {len(data)} bytes, expected {length}")
        pieces[off] = data
        concat.append(data)
    if hashlib.sha256(b"".join(concat)).hexdigest() != src["headers_sha256"]:
        raise fx.I2DError(f"{src['filename']}: header pieces differ from the discovery SHA-256 pin")
    return fx.Pieces(pieces), b"".join(concat)


def check_layout(pieces: fx.Pieces, src: dict) -> dict:
    layout = fx.walk(pieces, src["filename"])
    fx.check_selection(layout)
    walked = [("PRIMARY", 0, layout["primary_len"])] + [
        (h["extname"], h["header_offset"], h["header_len"]) for h in layout["hdus"]]
    if walked != parse_layout(src["hdu_layout"]):
        raise fx.I2DError(f"walked HDU layout {walked} != pinned {src['hdu_layout']}")
    con = layout["con"]
    got = {"con_header_offset": con["header_offset"], "con_header_len": con["header_len"],
           "con_data_offset": con["data_offset"], "naxis1": layout["naxis1"], "naxis2": layout["naxis2"],
           "con_bytes": con["data_len"], "n_inputs": layout["inputs"]}
    for key, value in got.items():
        if str(value) != src[key]:
            raise fx.I2DError(f"{key} {value} != pinned {src[key]}")
    primary = layout["primary"]
    for key, col in (("FILTER", "filter"), ("PUPIL", "pupil"), ("MODULE", "module"),
                     ("PROGRAM", "program"), ("OBSERVTN", "observation"), ("CAL_VER", "cal_ver"),
                     ("CRDS_CTX", "crds_ctx"), ("DATE-OBS", "date_obs"), ("NDRIZ", "ndriz")):
        if primary.get(key, "") != src[col]:
            raise fx.I2DError(f"primary {key}={primary.get(key)!r} != pinned {src[col]!r}")
    return layout


def con_semantics(le_bytes: bytes, n_inputs: int) -> dict:
    """Checks shared by download and build."""
    st = fx.stats_int32_le(le_bytes, n_inputs)
    if st["min"] == st["max"]:
        raise fx.I2DError("constant CON plane")
    if st["max_unsigned"] <= 0xFFFF:
        raise fx.I2DError(f"max context word {st['max_unsigned']:#x} <= 0xFFFF (hollow for 32 bits)")
    if st["out_of_range_bits"]:
        raise fx.I2DError(f"context bits set at or above the input count {n_inputs}")
    if st["distinct"] < MIN_DISTINCT:
        raise fx.I2DError(f"only {st['distinct']} distinct context words")
    if st["top_fraction"] > fx.MAX_ONE_VALUE_FRACTION:
        raise fx.I2DError(f"one word ({st['top_value']:#x}) covers {st['top_fraction']:.4f} of the plane")
    return st


def check_file(piece_dir: Path, sources: Path, filename: str) -> dict:
    src = source_row(sources, filename)
    pieces, _ = load_headers(piece_dir, src)
    layout = check_layout(pieces, src)
    raw = (piece_dir / "con.bin").read_bytes()
    want = layout["naxis1"] * layout["naxis2"] * 4
    if len(raw) != want:
        raise fx.I2DError(f"con.bin has {len(raw)} bytes, expected NAXIS1*NAXIS2*4 = {want}")
    digest = hashlib.sha256(raw).hexdigest()
    if src.get("con_sha256") and digest != src["con_sha256"]:
        raise fx.I2DError(f"{filename}: CON SHA-256 {digest} != pinned {src['con_sha256']}")
    st = con_semantics(fx.be_to_le_int32(raw), layout["inputs"])
    return {"sha256": digest, "layout": layout, "stats": st, "raw": raw}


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
            or re.search(r"\bJWST\b|\bWebb\b|NIRCam", section, flags=re.I):
        raise SystemExit("MAST copyrighted-collections list changed or now names JWST")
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
        res = check_file(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
        st = res["stats"]
        print(f"{res['sha256']}\tinputs={res['layout']['inputs']} max={st['max_unsigned']:#x} "
              f"distinct={st['distinct']} zero={st['zero_fraction']:.4f} top={st['top_value']:#x}:"
              f"{st['top_fraction']:.4f}")
    elif mode == "evidence":
        check_evidence(Path(sys.argv[2]))
    else:
        raise SystemExit(f"unknown mode {mode}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (fx.I2DError, KeyError, ValueError, OSError) as exc:
        print(f"payload rejected: {exc}", file=sys.stderr)
        sys.exit(3)
