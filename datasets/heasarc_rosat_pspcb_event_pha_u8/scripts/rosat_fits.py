"""FITS header/HDU walker and selection rules for ROSAT PSPC RDF basic files
(<seq>_bas.fits). Pure standard library. Shared by discover.py,
check_payload.py and build.py (verify.py has its own independent reader).
"""

import datetime
import re
import struct

BLOCK = 2880
DATASET_ID = "heasarc_rosat_pspcb_event_pha_u8"
BASE_URL = "https://heasarc.gsfc.nasa.gov/FTP/rosat/data/pspc/processed_data/"
# Science target-class groups only. 000000 ("mispoints") and 100000
# ("calibration") are excluded: they hold dummy/mispointed pointings and
# instrument calibration runs, not a guest-observer science pointing.
GROUPS = ["200000", "300000", "400000", "500000",
          "600000", "700000", "800000", "900000"]
# HEASARC "THE ROSAT PSPC RESPONSE MATRICES": pspcb_gain1 is "valid for PSPCB
# data taken BEFORE 1991 Oct 14", pspcb_gain2 "AFTER 1991 Oct 14".
GAIN_CUTOVER = datetime.date(1991, 10, 14)
MIN_EVENTS = 1000
EVENT_EXT = "STDEVT"

TFORM_SIZES = {"L": 1, "X": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1,
               "E": 4, "D": 8, "C": 8, "M": 16}


STRUCTURAL = re.compile(r"^(SIMPLE|XTENSION|BITPIX|NAXIS\d*|PCOUNT|GCOUNT|TFIELDS|EXTNAME|TTYPE\d+|TFORM\d+|TL(MIN|MAX)\d+|TZERO\d+|TSCAL\d+|TNULL\d+|INSTRUME|TELESCOP|DATE-OBS|FILTER|OBS_MODE|SETUPID)$")


class FitsError(ValueError):
    pass


def parse_header(buf, off):
    """Return (cards dict, ordered keys, header_end_offset) or None if the
    header is not complete within buf."""
    cards = {}
    keys = []
    i = off
    while True:
        if i + 80 > len(buf):
            return None
        card = buf[i:i + 80]
        i += 80
        try:
            text = card.decode("ascii")
        except UnicodeDecodeError:
            raise FitsError("non-ASCII header card at %d" % (i - 80))
        key = text[:8].rstrip()
        if key == "END":
            break
        if text[8:10] == "= ":
            raw = text[10:].strip()
            if raw.startswith("'"):
                m = re.match(r"'((?:[^']|'')*)'", raw)
                if not m:
                    raise FitsError("bad string card %r" % text)
                val = m.group(1).replace("''", "'").rstrip()
            else:
                val = raw.split("/", 1)[0].strip()
            if key in cards:
                # RDF headers repeat a few informational keys (e.g. EQUINOX);
                # keep the first, but never tolerate conflicting structure.
                if STRUCTURAL.match(key) and cards[key] != val:
                    raise FitsError("conflicting duplicate keyword %s" % key)
                continue
            cards[key] = val
            keys.append(key)
    hend = -(-i // BLOCK) * BLOCK
    return cards, keys, hend


def data_size(cards):
    naxis = int(cards["NAXIS"])
    if naxis == 0:
        return 0
    size = abs(int(cards["BITPIX"])) // 8
    for k in range(1, naxis + 1):
        size *= int(cards["NAXIS%d" % k])
    size = (size + int(cards.get("PCOUNT", "0"))) * int(cards.get("GCOUNT", "1"))
    return size


def walk_hdus(buf, complete=True):
    """Yield dicts {cards, keys, start, hend, dsize, dend} for each HDU.
    With complete=False stop quietly when the buffer ends."""
    off = 0
    while off < len(buf):
        parsed = parse_header(buf, off)
        if parsed is None:
            if complete:
                raise FitsError("truncated header at %d" % off)
            return
        cards, keys, hend = parsed
        dsize = data_size(cards)
        dend = hend + -(-dsize // BLOCK) * BLOCK
        if complete and dend > len(buf):
            raise FitsError("truncated data in HDU at %d" % off)
        yield {"cards": cards, "keys": keys, "start": off, "hend": hend,
               "dsize": dsize, "dend": dend}
        off = dend


def ones_complement_ok(chunk):
    """FITS CHECKSUM convention: the 32-bit ones-complement sum of a whole HDU
    (header + data) is -0 (0xFFFFFFFF). The end-around-carry sum is congruent
    to the big-endian integer value modulo 2**32-1."""
    if len(chunk) % 4:
        return False
    if not any(chunk):
        return False
    return int.from_bytes(chunk, "big") % 0xFFFFFFFF == 0


def parse_rosat_date(s):
    m = re.fullmatch(r"(\d\d)/(\d\d)/(\d\d)", s or "")
    if not m:
        raise FitsError("unexpected DATE-OBS format %r" % s)
    dd, mm, yy = (int(x) for x in m.groups())
    year = 1900 + yy if yy >= 50 else 2000 + yy
    return datetime.date(year, mm, dd)


def column_layout(cards):
    """Return {TTYPE: (offset, code, repeat)} for a BINTABLE header."""
    nf = int(cards["TFIELDS"])
    off = 0
    cols = {}
    for k in range(1, nf + 1):
        name = cards["TTYPE%d" % k].strip()
        tform = cards["TFORM%d" % k].strip()
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCM])", tform)
        if not m:
            raise FitsError("unsupported TFORM%d %r" % (k, tform))
        rep = int(m.group(1) or "1")
        code = m.group(2)
        width = (rep + 7) // 8 if code == "X" else rep * TFORM_SIZES[code]
        if name in cols:
            raise FitsError("duplicate column %s" % name)
        cols[name] = (off, code, rep, k)
        off += width
    if off != int(cards["NAXIS1"]):
        raise FitsError("TFORM widths %d != NAXIS1 %s" % (off, cards["NAXIS1"]))
    return cols


def check_primary(cards):
    """Selection rules on the primary header. Returns (ok, reason, date)."""
    want = {"SIMPLE": "T", "NAXIS": "0", "TELESCOP": "ROSAT",
            "INSTRUME": "PSPCB", "OBS_MODE": "POINTING", "FILTER": "NONE",
            "SETUPID": "NOMINAL"}
    for k, v in want.items():
        if cards.get(k, "").strip() != v:
            return False, "%s=%r" % (k, cards.get(k)), None
    try:
        date = parse_rosat_date(cards.get("DATE-OBS"))
    except FitsError as exc:
        return False, str(exc), None
    if date <= GAIN_CUTOVER:
        return False, "DATE-OBS %s not after gain cutover" % date, date
    return True, "", date


def check_events_header(cards):
    """Schema rules for the STDEVT table. Returns (ok, reason, info)."""
    if cards.get("XTENSION") != "BINTABLE":
        return False, "XTENSION=%r" % cards.get("XTENSION"), None
    if cards.get("NAXIS") != "2" or cards.get("PCOUNT", "0") != "0" or cards.get("GCOUNT", "1") != "1":
        return False, "unexpected table geometry", None
    try:
        cols = column_layout(cards)
    except (FitsError, KeyError) as exc:
        return False, str(exc), None
    if "PHA" not in cols or "TIME" not in cols:
        return False, "missing PHA/TIME column", None
    poff, pcode, prep, pk = cols["PHA"]
    toff, tcode, trep, tk = cols["TIME"]
    if (pcode, prep) != ("I", 1):
        return False, "PHA TFORM not 1I", None
    if (tcode, trep) != ("D", 1):
        return False, "TIME TFORM not 1D", None
    if cards.get("TLMIN%d" % pk) != "1" or cards.get("TLMAX%d" % pk) != "256":
        return False, "PHA TLMIN/TLMAX %r/%r" % (cards.get("TLMIN%d" % pk), cards.get("TLMAX%d" % pk)), None
    for k in ("TZERO", "TSCAL", "TNULL"):
        if ("%s%d" % (k, pk)) in cards:
            return False, "PHA has %s" % k, None
    naxis2 = int(cards["NAXIS2"])
    info = {"naxis1": int(cards["NAXIS1"]), "naxis2": naxis2,
            "pha_offset": poff, "pha_col": pk, "time_offset": toff,
            "columns": ",".join(cards["TTYPE%d" % k].strip() for k in range(1, int(cards["TFIELDS"]) + 1)),
            "checksum": cards.get("CHECKSUM", ""), "datasum": cards.get("DATASUM", "")}
    if naxis2 < MIN_EVENTS:
        return False, "only %d events" % naxis2, info
    return True, "", info


def read_pha(buf, hdu, info):
    """Return (pha bytes as PHA-1 uint8, time_decreases) from a complete STDEVT HDU."""
    n1 = info["naxis1"]
    n2 = info["naxis2"]
    start = hdu["hend"]
    table = buf[start:start + n1 * n2]
    if len(table) != n1 * n2:
        raise FitsError("event table truncated")
    po = info["pha_offset"]
    to = info["time_offset"]
    hi = table[po::n1]
    lo = table[po + 1::n1]
    # Big-endian int16, legal range TLMIN..TLMAX = 1..256: high byte 0 with
    # low byte 1..255, or exactly 256 (high byte 1, low byte 0).
    if not set(hi) <= {0, 1}:
        raise FitsError("PHA outside 1..256")
    n256 = hi.count(1)
    if lo.count(0) != n256 or (n256 and any(l for h, l in zip(hi, lo) if h == 1)):
        raise FitsError("PHA outside 1..256 (value 0 or >256 present)")
    out = lo.translate(MINUS_ONE)  # PHA-1; the only lo==0 rows are PHA=256 -> 255
    unpack = struct.Struct(">d").unpack_from
    prev = None
    dec = 0
    for i in range(n2):
        t = unpack(table, i * n1 + to)[0]
        if prev is not None and t < prev:
            dec += 1
        prev = t
    return out, dec


MINUS_ONE = bytes([255] + list(range(255)))
