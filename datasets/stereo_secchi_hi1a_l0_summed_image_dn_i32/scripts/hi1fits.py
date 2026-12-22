"""FITS header parsing and regime checks for STEREO-A SECCHI HI-1 L0 's4h1A' summed images.

Pure standard library. Used by discover.py, download.sh (check-file), build.py and selftest.py.
verify.py deliberately carries its own independent header reader and decoder.

File layout of one HI-1A L0 s4h1A file (confirmed on probes, see README):
  primary header (2880-byte blocks, ends with END)
  primary data: NAXIS2=1024 rows x NAXIS1=1024 big-endian int32 (BZERO 0, BSCALE 1) -> DN
  zero padding to a 2880 multiple (1856 bytes)
  one ASCII TABLE extension (per-exposure metadata, N_IMAGES = 30 rows); not emitted.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

BLOCK = 2880
CARD = 80
MAX_HEADER_BLOCKS = 32
NAXIS = 1024
N_IMAGES = 30
DATA_BYTES = NAXIS * NAXIS * 4
DATA_PAD = (-DATA_BYTES) % BLOCK  # 1856
EXPTIME_RANGE = (1199.0, 1201.0)  # 30 x 40 s commanded; 1199.94 s on every probe
# Zero is the FITS BLANK value: pixels of telemetry blocks lost on the ground (NMISSING blocks)
# come out as 0. They are kept as source values; a frame is off-regime only when more than
# 5% of its pixels are zero (header DATAZER), i.e. a frame dominated by dropouts.
MAX_ZERO_FRACTION = 0.05
MAX_ZERO_PIXELS = int(MAX_ZERO_FRACTION * NAXIS * NAXIS)  # 52,428

# Onboard image-processing program of the HI-1A synoptic summed sequence (IP_00_19, trailing
# zero no-ops removed): 41 SSR1 APID, 128 IP_CRS25, 31 cosmic-ray scrub (2 image), 34 add image to
# the HI-1 summing buffer, 37 use the HI-1 summing buffer as output, 113 HI cosmic report,
# 121 IP_32LO, 7 Rice (lossless), then the second output chain 41 37 120 129 7.
# Set from discovery (see README); any other program is off-regime.
IP_PROGRAM = [41, 128, 31, 34, 37, 113, 121, 7, 41, 37, 120, 129, 7]


class RegimeError(ValueError):
    pass


def _card_value(raw: str):
    body = raw[10:]
    stripped = body.lstrip()
    if stripped.startswith("'"):
        out = []
        i = 1
        while i < len(stripped):
            ch = stripped[i]
            if ch == "'":
                if i + 1 < len(stripped) and stripped[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                break
            out.append(ch)
            i += 1
        return "".join(out).rstrip()
    value = stripped.split("/", 1)[0].strip()
    if value in ("T", "F"):
        return value == "T"
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def parse_header(blob: bytes, start: int = 0) -> tuple[dict, list[str], int]:
    """Parse one HDU header starting at `start`.

    Returns (cards, comments, end_offset) where end_offset is the absolute offset of the first
    byte after the 2880-padded header. COMMENT/HISTORY text is returned separately.
    """
    cards: dict = {}
    comments: list[str] = []
    limit = min(len(blob), start + BLOCK * MAX_HEADER_BLOCKS)
    for offset in range(start, limit, CARD):
        chunk = blob[offset : offset + CARD]
        if len(chunk) < CARD:
            break
        try:
            raw = chunk.decode("ascii")
        except UnicodeDecodeError as exc:
            raise RegimeError(f"non-ASCII header card at byte {offset}") from exc
        key = raw[:8].rstrip()
        if key == "END" and raw[3:].strip() == "":
            return cards, comments, start + ((offset - start) // BLOCK + 1) * BLOCK
        if key in ("COMMENT", "HISTORY"):
            comments.append(raw[8:].strip())
            continue
        if raw[8:10] == "= " and key and key not in cards:
            cards[key] = _card_value(raw)
    raise RegimeError("END card not found in header blocks")


def ip_program(cards: dict) -> list[int]:
    """Onboard IP program from IP_00_19 (20 right-aligned 3-char slots), trailing zeros removed.

    Cross-checked against the individual IP_PROG0..IP_PROG9 cards.
    """
    text = cards.get("IP_00_19")
    if not isinstance(text, str):
        raise RegimeError(f"IP_00_19={text!r}")
    text = text.rjust(60)
    if len(text) != 60:
        raise RegimeError(f"IP_00_19 has {len(text)} chars, expected 60")
    try:
        slots = [int(text[i : i + 3]) for i in range(0, 60, 3)]
    except ValueError as exc:
        raise RegimeError(f"IP_00_19={text!r} not numeric") from exc
    for i in range(10):
        if f"IP_PROG{i}" in cards and cards[f"IP_PROG{i}"] != slots[i]:
            raise RegimeError(f"IP_PROG{i}={cards[f'IP_PROG{i}']!r} != IP_00_19 slot {slots[i]}")
    while slots and slots[-1] == 0:
        slots.pop()
    return slots


def _num(cards: dict, key: str):
    value = cards.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RegimeError(f"{key}={value!r} is not numeric")
    return value


def violations(cards: dict) -> list[str]:
    """Every deviation from the HI-1A synoptic summed-image regime (empty list = on regime)."""
    bad: list[str] = []

    def need(key, expected):
        if cards.get(key) != expected:
            bad.append(f"{key}={cards.get(key)!r}!={expected!r}")

    def need_num(key, expected):
        v = cards.get(key)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or v != expected:
            bad.append(f"{key}={v!r}!={expected!r}")

    need("SIMPLE", True)
    need("BITPIX", 32)
    need("NAXIS", 2)
    need("NAXIS1", NAXIS)
    need("NAXIS2", NAXIS)
    need("OBSRVTRY", "STEREO_A")
    need("INSTRUME", "SECCHI")
    need("DETECTOR", "HI1")
    need("SEB_PROG", "SERIES")
    need("BUNIT", "DN")
    need("COMPRSSN", 7)  # Rice, lossless
    need("RECTIFY", True)
    need("GAINMODE", "HIGH")
    need_num("BZERO", 0)
    need_num("BSCALE", 1)
    need_num("BLANK", 0)
    need_num("N_IMAGES", N_IMAGES)
    need_num("IPSUM", 2)
    need_num("SUMMED", 2)
    need_num("CCDSUM", 1)
    nmissing = cards.get("NMISSING")
    if isinstance(nmissing, bool) or not isinstance(nmissing, (int, float)) or nmissing < 0:
        bad.append(f"NMISSING={nmissing!r} not a count")
    datazer = cards.get("DATAZER")
    if isinstance(datazer, bool) or not isinstance(datazer, int) or not 0 <= datazer <= MAX_ZERO_PIXELS:
        bad.append(f"DATAZER={datazer!r} outside 0..{MAX_ZERO_PIXELS} (mostly-dropout frame)")
    exptime = cards.get("EXPTIME")
    if isinstance(exptime, bool) or not isinstance(exptime, (int, float)) or not (
        EXPTIME_RANGE[0] <= exptime <= EXPTIME_RANGE[1]
    ):
        bad.append(f"EXPTIME={exptime!r} outside {EXPTIME_RANGE}")
    try:
        program = ip_program(cards)
        if program != IP_PROGRAM:
            bad.append(f"IP_PROGRAM={program}")
    except RegimeError as exc:
        bad.append(str(exc))
    name = str(cards.get("FILENAME", ""))
    if not name.endswith("_s4h1A.fts"):
        bad.append(f"FILENAME={name!r}")
    return bad


def check_primary(cards: dict) -> dict:
    bad = violations(cards)
    if bad:
        raise RegimeError("; ".join(bad))
    return {
        "date_obs": str(cards.get("DATE-OBS")),
        "filename": str(cards.get("FILENAME")),
        "exptime": cards.get("EXPTIME"),
        "datamin": cards.get("DATAMIN"),
        "datamax": cards.get("DATAMAX"),
        "datasat": cards.get("DATASAT"),
        "dsatval": cards.get("DSATVAL"),
        "biasmean": cards.get("BIASMEAN"),
        "cosmics": cards.get("COSMICS"),
        "nmissing": cards.get("NMISSING"),
        "datazer": cards.get("DATAZER"),
    }


def check_layout(blob_head: bytes, file_size: int, tail: bytes | None = None) -> dict:
    """Header + data + pad + exactly one ASCII TABLE extension. `tail` = bytes after the data."""
    cards, _, header_bytes = parse_header(blob_head)
    facts = check_primary(cards)
    data_end = header_bytes + DATA_BYTES
    ext_start = data_end + DATA_PAD
    if file_size <= ext_start:
        raise RegimeError(f"file size {file_size} leaves no room for the extension (data ends {data_end})")
    facts.update(header_bytes=header_bytes, data_end=data_end, ext_start=ext_start)
    if tail is not None:
        pad = tail[:DATA_PAD]
        if len(pad) != DATA_PAD or any(pad):
            raise RegimeError("short or nonzero primary data padding")
        ext = tail[DATA_PAD:]
        xcards, _, xhdr_end = parse_header(ext)
        if xcards.get("XTENSION") != "TABLE":
            raise RegimeError(f"extension XTENSION={xcards.get('XTENSION')!r}, expected 'TABLE'")
        if xcards.get("NAXIS2") != N_IMAGES:
            raise RegimeError(f"extension rows {xcards.get('NAXIS2')!r} != N_IMAGES {N_IMAGES}")
        nbytes = int(xcards["NAXIS1"]) * int(xcards["NAXIS2"])
        ext_len = xhdr_end + nbytes + ((-nbytes) % BLOCK)
        if ext_start + ext_len != file_size:
            raise RegimeError(f"file size {file_size} != ext_start {ext_start} + table HDU {ext_len} (extra HDUs?)")
        facts["table_rows"] = int(xcards["NAXIS2"])
    return facts


def read_tsv(path: Path) -> list[dict]:
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln and not ln.startswith("#")]
    head = lines[0].split("\t")
    rows = []
    for ln in lines[1:]:
        parts = ln.split("\t")
        if len(parts) != len(head):
            raise SystemExit(f"malformed TSV row in {path}: {ln!r}")
        rows.append(dict(zip(head, parts)))
    return rows


def check_file(path: Path, pin: dict) -> dict:
    """Full semantic check of one downloaded file against its pin; returns facts incl. sha256."""
    size = path.stat().st_size
    if size != int(pin["size_bytes"]):
        raise RegimeError(f"{path.name}: size {size} != pinned {pin['size_bytes']}")
    blob = path.read_bytes()
    cards, _, header_bytes = parse_header(blob)
    if hashlib.sha256(blob[:header_bytes]).hexdigest() != pin["header_sha256"]:
        raise RegimeError(f"{path.name}: primary header sha256 differs from pin")
    facts = check_layout(blob, size, blob[header_bytes + DATA_BYTES :])
    if facts["date_obs"] != pin["date_obs"]:
        raise RegimeError(f"DATE-OBS {facts['date_obs']} != pinned {pin['date_obs']}")
    if facts["filename"] != pin["filename"]:
        raise RegimeError(f"FILENAME {facts['filename']} != pinned {pin['filename']}")
    facts["sha256"] = hashlib.sha256(blob).hexdigest()
    return facts


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 3 or sys.argv[1] != "check-file":
        raise SystemExit("usage: hi1fits.py check-file <fits>   (pin looked up in ../sources.tsv by file name)")
    src = Path(__file__).resolve().parent.parent / "sources.tsv"
    target = Path(sys.argv[2])
    name = target.name[:-5] if target.name.endswith(".part") else target.name
    pins = {row["filename"]: row for row in read_tsv(src)}
    if name not in pins:
        raise SystemExit(f"REJECT {name}: not pinned")
    try:
        facts = check_file(target, pins[name])
    except RegimeError as exc:
        raise SystemExit(f"REJECT {name}: {exc}")
    print(f"ok {name} date_obs={facts['date_obs']} table_rows={facts['table_rows']} sha256={facts['sha256']}")
