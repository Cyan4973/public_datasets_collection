#!/usr/bin/env python3
"""Pure-stdlib helpers for the OVRO-LWA 2024 all-day spectrogram recipe.

The 2024 spec_fits files (2026-02 reprocessing) are FITS files whose primary
HDU is a big-endian BITPIX -64 cube with axes NAXIS1=time, NAXIS2=731
frequency channels, NAXIS3=1, NAXIS4=2 (plane 0 = Stokes I, plane 1 =
Stokes V, per lwa-solar-util `load_spectrum_fits`). The primary HDU is
followed by an SFREQ BINTABLE (731 x float32 GHz), a UT BINTABLE (mjd, ms)
and one trailing 40,320-byte extension block.

Subcommands:
  sources       listing + headers -> sources.tsv (used by discover.sh)
  check-listing pinned keys must still have the same Size and ETag
  check-range   validate an HTTP 206 reply (status + Content-Range)
  check-header  pinned header SHA-256 + semantic cards
  check-sfreq   SFREQ extension header + pinned channel frequency bits
  check-row     row length, optional pinned SHA-256, sha256 sidecar
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import struct
import sys
import xml.etree.ElementTree as ET

BLOCK = 2880
NCHAN = 731
CHANNEL = 180
CHANNEL_SFREQ_HEX = "3d04272b"  # float32 big-endian 0.0322639159... GHz
FREQMIN = "0.015037353515625"
FREQMAX = "0.084900634765625"
DATE_PREFIX = "2026-02"
MIN_NAXIS1 = 1000
TRAILING_EXT_BYTES = 40320
S3_NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"

SOURCE_COLUMNS = [
    "day", "key", "size_bytes", "etag", "last_modified", "naxis1",
    "header_bytes", "date", "date_obs", "date_end", "header_sha256",
    "row_offset", "row_bytes", "sfreq_offset", "row_sha256",
]


def pad(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def parse_cards(data: bytes) -> tuple[dict[str, str], int]:
    """Return (cards, header_length) for a FITS header starting at data[0]."""
    cards: dict[str, str] = {}
    for i in range(0, len(data) - 79, 80):
        card = data[i:i + 80].decode("ascii")
        key = card[:8].strip()
        if key == "END":
            return cards, pad(i + 80)
        if card[8:10] == "= ":
            raw = card[10:]
            if raw.lstrip().startswith("'"):
                m = re.match(r"\s*'((?:[^']|'')*)'", raw)
                value = m.group(1).replace("''", "'").rstrip() if m else raw.strip()
            else:
                value = raw.split("/", 1)[0].strip()
            cards[key] = value
    raise ValueError("END card not found in header bytes")


def primary_layout(cards: dict[str, str], header_bytes: int, size: int) -> dict[str, int]:
    """Validate the 2024 primary-HDU regime and compute offsets."""
    want = {"SIMPLE": "T", "BITPIX": "-64", "NAXIS": "4", "NAXIS2": str(NCHAN),
            "NAXIS3": "1", "NAXIS4": "2", "FREQMIN": FREQMIN, "FREQMAX": FREQMAX,
            "BUNIT": "jy", "POLARIZA": "I"}
    for key, value in want.items():
        if cards.get(key) != value:
            raise ValueError(f"card {key}={cards.get(key)!r}, expected {value!r}")
    if not cards.get("DATE", "").startswith(DATE_PREFIX):
        raise ValueError(f"DATE={cards.get('DATE')!r} is not a {DATE_PREFIX} processing stamp")
    if header_bytes != BLOCK:
        raise ValueError(f"header length {header_bytes} != {BLOCK}")
    n1 = int(cards["NAXIS1"])
    data_end = header_bytes + 2 * NCHAN * n1 * 8
    sfreq_offset = pad(data_end)
    expected_size = sfreq_offset + BLOCK + 2 * BLOCK + BLOCK + pad(n1 * 8) + TRAILING_EXT_BYTES
    if size != expected_size:
        raise ValueError(f"object size {size} != layout prediction {expected_size} (NAXIS1={n1})")
    return {
        "naxis1": n1,
        "row_offset": header_bytes + CHANNEL * n1 * 8,  # plane 0 (Stokes I)
        "row_bytes": n1 * 8,
        "sfreq_offset": sfreq_offset,
    }


def parse_listing(path: str) -> dict[str, dict[str, str]]:
    root = ET.parse(path).getroot()
    if root.findtext(f"{S3_NS}IsTruncated") != "false":
        raise ValueError("listing is truncated")
    out = {}
    for c in root.findall(f"{S3_NS}Contents"):
        key = c.findtext(f"{S3_NS}Key")
        out[key] = {
            "size": c.findtext(f"{S3_NS}Size"),
            "etag": (c.findtext(f"{S3_NS}ETag") or "").strip('"'),
            "last_modified": c.findtext(f"{S3_NS}LastModified"),
        }
    return out


def read_sources(path: str) -> list[dict[str, str]]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        if header != SOURCE_COLUMNS:
            raise ValueError(f"unexpected sources.tsv header {header}")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def source_for(path: str, day: str) -> dict[str, str]:
    for row in read_sources(path):
        if row["day"] == day:
            return row
    raise SystemExit(f"FATAL: day {day} not in {path}")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_sources(a: argparse.Namespace) -> int:
    listing = parse_listing(a.listing)
    keys = sorted(k for k in listing if re.fullmatch(r"spec_fits/2024/2024\d{4}\.fits", k))
    rows, excluded = [], []
    for key in keys:
        day = os.path.basename(key)[:-5]
        meta = listing[key]
        data = open(os.path.join(a.headers, f"{day}.hdr"), "rb").read()
        try:
            cards, hlen = parse_cards(data)
            lay = primary_layout(cards, hlen, int(meta["size"]))
        except (ValueError, KeyError) as exc:
            excluded.append((day, str(exc)))
            continue
        if lay["naxis1"] < MIN_NAXIS1:
            excluded.append((day, f"NAXIS1={lay['naxis1']} < {MIN_NAXIS1}"))
            continue
        rows.append([day, key, meta["size"], meta["etag"], meta["last_modified"],
                     str(lay["naxis1"]), str(hlen), cards["DATE"], cards.get("DATE_OBS", ""),
                     cards.get("DATE_END", ""), hashlib.sha256(data[:hlen]).hexdigest(),
                     str(lay["row_offset"]), str(lay["row_bytes"]), str(lay["sfreq_offset"]), "-"])
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(SOURCE_COLUMNS) + "\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    with open(a.excluded, "w", encoding="utf-8") as fh:
        fh.write("day\treason\n")
        for day, why in excluded:
            fh.write(f"{day}\t{why}\n")
    total = sum(int(r[12]) for r in rows)
    print(f"keys={len(keys)} selected={len(rows)} excluded={len(excluded)} row_bytes={total}")
    return 0


def cmd_check_listing(a: argparse.Namespace) -> int:
    listing = parse_listing(a.listing)
    bad = 0
    for row in read_sources(a.sources):
        meta = listing.get(row["key"])
        if meta is None:
            print(f"listing: {row['key']} missing", file=sys.stderr); bad += 1; continue
        if meta["size"] != row["size_bytes"] or meta["etag"] != row["etag"]:
            print(f"listing: {row['key']} changed size/etag {meta['size']}/{meta['etag']} "
                  f"(pinned {row['size_bytes']}/{row['etag']})", file=sys.stderr)
            bad += 1
    if bad:
        print(f"FATAL: {bad} pinned objects missing or changed upstream", file=sys.stderr)
        return 1
    print(f"listing ok: {len(read_sources(a.sources))} pinned objects unchanged")
    return 0


def cmd_check_range(a: argparse.Namespace) -> int:
    """Exit 0 for a valid 206 reply, 3 for a hard HTTP refusal, 1 otherwise."""
    try:
        text = open(a.headers, "rb").read().decode("latin-1")
    except FileNotFoundError:
        return 1
    blocks = [b for b in re.split(r"\r?\n\r?\n", text) if b.strip()]
    if not blocks:
        return 1
    last = blocks[-1].splitlines()
    m = re.match(r"HTTP/\S+\s+(\d+)", last[0])
    status = int(m.group(1)) if m else 0
    if status in (401, 403, 404, 410, 416):
        return 3
    if status != 206:
        return 1
    want = f"bytes {a.start}-{a.end}/{a.total}"
    for line in last[1:]:
        if line.lower().startswith("content-range:"):
            return 0 if line.split(":", 1)[1].strip() == want else 1
    return 1


def cmd_check_header(a: argparse.Namespace) -> int:
    row = source_for(a.sources, a.day)
    data = open(a.header, "rb").read()
    if len(data) != int(row["header_bytes"]):
        raise SystemExit(f"FATAL: {a.day} header length {len(data)}")
    if hashlib.sha256(data).hexdigest() != row["header_sha256"]:
        raise SystemExit(f"FATAL: {a.day} header SHA-256 differs from pin")
    cards, hlen = parse_cards(data)
    lay = primary_layout(cards, hlen, int(row["size_bytes"]))
    for k in ("naxis1", "row_offset", "row_bytes", "sfreq_offset"):
        if str(lay[k]) != row[k]:
            raise SystemExit(f"FATAL: {a.day} {k} {lay[k]} != pinned {row[k]}")
    if cards.get("DATE") != row["date"]:
        raise SystemExit(f"FATAL: {a.day} DATE {cards.get('DATE')} != pinned {row['date']}")
    return 0


def check_sfreq_block(data: bytes) -> float:
    cards, hlen = parse_cards(data)
    want = {"XTENSION": "BINTABLE", "BITPIX": "8", "NAXIS": "2", "NAXIS1": "4",
            "NAXIS2": str(NCHAN), "TFIELDS": "1", "TTYPE1": "sfreq", "TFORM1": "E",
            "EXTNAME": "SFREQ"}
    for key, value in want.items():
        if cards.get(key) != value:
            raise ValueError(f"SFREQ card {key}={cards.get(key)!r}, expected {value!r}")
    nvals = (len(data) - hlen) // 4
    freqs = struct.unpack(f">{nvals}f", data[hlen:hlen + 4 * nvals])
    if data[hlen + 4 * CHANNEL:hlen + 4 * CHANNEL + 4].hex() != CHANNEL_SFREQ_HEX:
        raise ValueError(f"sfreq[{CHANNEL}]={freqs[CHANNEL]!r} differs from pinned {CHANNEL_SFREQ_HEX}")
    steps = [freqs[i + 1] - freqs[i] for i in range(nvals - 1)]
    if not all(9.56e-5 < s < 9.58e-5 for s in steps):
        raise ValueError("sfreq is not uniformly spaced at ~95.7 kHz")
    return freqs[CHANNEL]


def cmd_check_sfreq(a: argparse.Namespace) -> int:
    data = open(a.block, "rb").read()
    if len(data) != 2 * BLOCK:
        raise SystemExit(f"FATAL: {a.day} SFREQ block length {len(data)}")
    try:
        f = check_sfreq_block(data)
    except ValueError as exc:
        raise SystemExit(f"FATAL: {a.day} {exc}")
    print(f"sfreq ok day={a.day} channel={CHANNEL} freq_mhz={f * 1e3:.6f}")
    return 0


def cmd_check_row(a: argparse.Namespace) -> int:
    row = source_for(a.sources, a.day)
    size = os.path.getsize(a.row)
    if size != int(row["row_bytes"]):
        print(f"FATAL: {a.day} row length {size} != NAXIS1*8 {row['row_bytes']}", file=sys.stderr)
        return 1
    digest = sha256_file(a.row)
    if row["row_sha256"] not in ("", "-") and digest != row["row_sha256"]:
        print(f"FATAL: {a.day} row SHA-256 {digest} != pinned {row['row_sha256']}", file=sys.stderr)
        return 1
    with open(a.row + ".sha256", "w", encoding="ascii") as fh:
        fh.write(f"{digest}  {os.path.basename(a.row)}\n")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sources"); s.add_argument("--listing", required=True)
    s.add_argument("--headers", required=True); s.add_argument("--out", required=True)
    s.add_argument("--excluded", required=True); s.set_defaults(fn=cmd_sources)
    s = sub.add_parser("check-listing"); s.add_argument("--listing", required=True)
    s.add_argument("--sources", required=True); s.set_defaults(fn=cmd_check_listing)
    s = sub.add_parser("check-range"); s.add_argument("--headers", required=True)
    s.add_argument("--start", type=int, required=True); s.add_argument("--end", type=int, required=True)
    s.add_argument("--total", type=int, required=True); s.set_defaults(fn=cmd_check_range)
    s = sub.add_parser("check-header"); s.add_argument("--header", required=True)
    s.add_argument("--sources", required=True); s.add_argument("--day", required=True)
    s.set_defaults(fn=cmd_check_header)
    s = sub.add_parser("check-sfreq"); s.add_argument("--block", required=True)
    s.add_argument("--day", required=True); s.set_defaults(fn=cmd_check_sfreq)
    s = sub.add_parser("check-row"); s.add_argument("--row", required=True)
    s.add_argument("--sources", required=True); s.add_argument("--day", required=True)
    s.set_defaults(fn=cmd_check_row)
    a = p.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
