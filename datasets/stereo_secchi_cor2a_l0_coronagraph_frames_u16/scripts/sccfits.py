"""FITS header parsing and regime checks for STEREO-A SECCHI COR2 L0 'd4' frames.

Pure standard library. Used by discover.py, download.sh (check-file) and build.py.
verify.py deliberately carries its own independent header reader and decoder.

File layout of one COR2-A L0 d4 file (confirmed on probes, see README):
  primary header (2880-byte blocks, ends with END)
  primary data: NAXIS2=2048 rows x NAXIS1=2048 big-endian int16, BZERO=32768 -> uint16 DN
  zero padding to a 2880 multiple
  one ASCII TABLE extension (per-exposure metadata, N_IMAGES rows); not emitted.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

BLOCK = 2880
CARD = 80
MAX_HEADER_BLOCKS = 32
NAXIS = 2048
DATA_BYTES = NAXIS * NAXIS * 2
DATA_PAD = (-DATA_BYTES) % BLOCK  # 832


# Onboard image-processing program of the 2008+ COR2-A total-brightness sequence:
# 41 use SSR1 APID, 61/62 add saved images 0/1 to the current image, 71/72 release them,
# 76 IP trim, 130 clip at 10485 above bias, 93 ICER3. Function 60 ("tag as saved image 4",
# present in 2008-2009 headers) is bookkeeping only and is ignored; 0 is "no operation".
IP_PROGRAM = [41, 61, 62, 71, 72, 76, 130, 93]
IP_IGNORED = {0, 60}


class RegimeError(ValueError):
    pass


def ip_program(cards: dict) -> list[int]:
    out = []
    for i in range(20):
        value = cards.get(f"IP_PROG{i}")
        if value is None:
            break
        if not isinstance(value, int) or isinstance(value, bool):
            raise RegimeError(f"IP_PROG{i}={value!r}")
        if value not in IP_IGNORED:
            out.append(value)
    return out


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

    Returns (cards, comments, end_offset) where end_offset is the absolute offset of the
    first byte after the 2880-padded header. COMMENT/HISTORY text is returned separately.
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


def _num(cards: dict, key: str):
    value = cards.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RegimeError(f"{key}={value!r} is not numeric")
    return value


def check_primary(cards: dict, comments: list[str]) -> dict:
    """Validate the COR2-A full-resolution total-brightness (double) regime."""

    def need(key, expected):
        if cards.get(key) != expected:
            raise RegimeError(f"{key}={cards.get(key)!r}, expected {expected!r}")

    need("SIMPLE", True)
    need("BITPIX", 16)
    need("NAXIS", 2)
    need("NAXIS1", NAXIS)
    need("NAXIS2", NAXIS)
    need("OBSRVTRY", "STEREO_A")
    need("INSTRUME", "SECCHI")
    need("DETECTOR", "COR2")
    need("SEB_PROG", "DOUBLE")
    need("BUNIT", "DN")
    need("COMPRSSN", 93)  # ICER3
    need("NMISSING", 0)
    need("DIV2CORR", True)
    need("RECTIFY", True)
    if _num(cards, "BZERO") != 32768 or _num(cards, "BSCALE") != 1:
        raise RegimeError(f"BZERO/BSCALE {cards.get('BZERO')!r}/{cards.get('BSCALE')!r}")
    if _num(cards, "POLAR") != 1001:
        raise RegimeError(f"POLAR={cards.get('POLAR')!r}, expected 1001 (0+90 deg total brightness)")
    for key in ("SUMMED", "IPSUM", "CCDSUM", "SUMROW", "SUMCOL"):
        if key in cards and _num(cards, key) != 1:
            raise RegimeError(f"{key}={cards.get(key)!r}, expected 1 (unbinned)")
    for key in ("SUMMED", "IPSUM"):
        if key not in cards:
            raise RegimeError(f"{key} missing")
    if _num(cards, "DATAZER") != 0:
        raise RegimeError(f"DATAZER={cards.get('DATAZER')!r}, expected 0 (no zero/missing pixels)")
    if _num(cards, "N_IMAGES") != 3:
        raise RegimeError(f"N_IMAGES={cards.get('N_IMAGES')!r}, expected 3 (onboard sum of saved images)")
    program = ip_program(cards)
    if program != IP_PROGRAM:
        raise RegimeError(f"onboard IP program {program} != {IP_PROGRAM}")
    if cards.get("GAINMODE") != "HIGH" or _num(cards, "OFFSET") != 600:
        raise RegimeError(f"GAINMODE/OFFSET {cards.get('GAINMODE')!r}/{cards.get('OFFSET')!r}")
    if not 2000 <= _num(cards, "BIASMEAN") <= 2100:
        raise RegimeError(f"BIASMEAN={cards.get('BIASMEAN')!r} outside the 2008+ bias regime")
    name = str(cards.get("FILENAME", ""))
    if not name.endswith("_d4c2A.fts"):
        raise RegimeError(f"FILENAME={name!r} is not a d4c2A product")
    return {
        "date_obs": str(cards.get("DATE-OBS")),
        "filename": name,
        "exptime": cards.get("EXPTIME"),
        "datamin": cards.get("DATAMIN"),
        "datamax": cards.get("DATAMAX"),
        "datasat": cards.get("DATASAT"),
        "biasmean": cards.get("BIASMEAN"),
        "idecomp_status1_warning": any("Error in Status1" in c for c in comments),
    }


def check_layout(blob_head: bytes, file_size: int, tail: bytes | None = None) -> dict:
    """Header + data + pad + exactly one ASCII TABLE extension. `tail` = bytes after the data."""
    cards, comments, header_bytes = parse_header(blob_head)
    facts = check_primary(cards, comments)
    data_end = header_bytes + DATA_BYTES
    ext_start = data_end + DATA_PAD
    if file_size <= ext_start:
        raise RegimeError(f"file size {file_size} leaves no room for the extension (data ends {data_end})")
    facts.update(header_bytes=header_bytes, data_offset=header_bytes, data_end=data_end, ext_start=ext_start)
    if tail is not None:
        # tail starts at data_end
        pad = tail[:DATA_PAD]
        if any(pad):
            raise RegimeError("nonzero bytes in primary data padding")
        ext = tail[DATA_PAD:]
        xcards, _, xhdr_end = parse_header(ext)
        if xcards.get("XTENSION") != "TABLE":
            raise RegimeError(f"extension XTENSION={xcards.get('XTENSION')!r}, expected 'TABLE'")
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
    cards, comments, header_bytes = parse_header(blob)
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
        raise SystemExit("usage: sccfits.py check-file <fits>   (pin looked up in ../sources.tsv by file name)")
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
