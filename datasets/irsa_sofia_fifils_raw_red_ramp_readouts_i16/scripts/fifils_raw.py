#!/usr/bin/env python3
"""SOFIA FIFI-LS raw (Level-1 "RAW") red-channel FITS helper (pure standard library).

Subcommands
  selftest                      round-trip a synthetic FIFI-LS raw file (multi-block
                                primary header, HEADER 8I + DATA 468I BINTABLE) and a
                                synthetic restrictive-notice file
  check FILE N_READOUTS         validate one downloaded raw file (FITS structure, pinned
                                instrument regime, BINTABLE layout, 32-readout ramp
                                structure, restrictive-notice scan); prints one JSON line
  build --data-root R --files T decode the 16 x 25 science pixels of every pinned file
                                into one pixel-major little-endian int16 sample per file
                                plus index/<id>/samples.jsonl

Raw FIFI-LS file layout (verified on the files and in the SOFIA Redux pipeline,
sofia_redux/instruments/fifi_ls/fit_ramps.py, resize_data):
  primary HDU (NAXIS = 0, ~20 kB of keywords), then one BINTABLE EXTNAME
  'FIFILS_rawdata' with NAXIS1 = 952 and one row per detector readout:
    HEADER  8I  (TZERO1 = 32768, i.e. unsigned 16-bit housekeeping words; word 1 is a
                 running readout counter, word 4 the readout index inside the ramp
                 (0..31), word 5 the ramp index in the file)
    DATA  468I  TDIM2 = '(26,18)', NO TZERO2/TSCAL2: signed big-endian int16
                 integrating-amplifier codes. FITS TDIM is Fortran order, so the 468
                 values of a row are 18 spexel rows of 26 spaxel columns
                 (index = spexel * 26 + spaxel), i.e. numpy shape (18, 26).
  The pipeline keeps data[:, 1:17, :25]: spexel row 0 is the "empty pixel" bias
  reference, spexel row 17 is the unused last spexel, and spaxel column 25 carries
  chopper / grating-inductosyn housekeeping words. This helper keeps exactly
  those 16 x 25 = 400 science pixels.
"""
import array
import hashlib
import json
import os
import re
import struct
import sys

BLOCK = 2880
CARD = 80
DATASET_ID = "irsa_sofia_fifils_raw_red_ramp_readouts_i16"
SERIES_ID = "fifils_red_ramp_readout_i16"
N_SPAXEL_COLS = 26
N_SPEXEL_ROWS = 18
ROW_VALUES = N_SPAXEL_COLS * N_SPEXEL_ROWS     # 468
ROW_BYTES = 16 + 2 * ROW_VALUES               # 952
SCI_SPEXELS = range(1, 17)                    # 16 spectral pixels
SCI_SPAXELS = range(0, 25)                    # 25 spatial pixels
SCI_INDEX = [s * N_SPAXEL_COLS + x for s in SCI_SPEXELS for x in SCI_SPAXELS]
N_PIXELS = len(SCI_INDEX)                     # 400
RAMP_LEN = 32
# Instrument regime pinned by the recipe (primary-header keywords).
REGIME_STR = {
    "INSTRUME": "FIFI-LS",
    "DATAPROD": "RAW",
    "DETCHAN": "RED",
    "OBSTYPE": "OBJECT",
    "INSTMODE": "SYMMETRIC_CHOP",
    "C_SCHEME": "2POINT",
}
REGIME_NUM = {"RAMPLN_R": 32.0, "C_CHOPLN": 64.0, "CAP_R": 1330.0, "ZBIAS_R": 60.0}
# Any of these words in any header card aborts the run: the NASA CC0 grant excludes
# "data file[s] marked with a restrictive notice or license".
RESTRICTIVE = re.compile(
    r"propriet|restrict|copyright|confidential|embargo|licen[cs]e|\bITAR\b|export.control|"
    r"do not distribute|all rights reserved", re.IGNORECASE)


class FitsError(Exception):
    pass


def read_header(f):
    cards = []
    nbytes = 0
    while True:
        blk = f.read(BLOCK)
        if len(blk) != BLOCK:
            raise FitsError("truncated header block")
        nbytes += BLOCK
        for i in range(0, BLOCK, CARD):
            card = blk[i:i + CARD].decode("ascii", "replace")
            cards.append(card)
            if card.startswith("END") and card[3:].strip() == "":
                return cards, nbytes


def card_value(cards, key):
    for c in cards:
        if c[:8].rstrip() == key and c[8:10] == "= ":
            v = c[10:].lstrip()
            if v.startswith("'"):
                end = v.find("'", 1)
                while end != -1 and v[end + 1:end + 2] == "'":
                    end = v.find("'", end + 2)
                return v[1:end].replace("''", "'").rstrip()
            return v.split("/", 1)[0].strip()
    return None


def int_value(cards, key, default=None):
    v = card_value(cards, key)
    if v is None:
        if default is None:
            raise FitsError("missing keyword %s" % key)
        return default
    return int(v)


def data_size(cards):
    bitpix = int_value(cards, "BITPIX")
    naxis = int_value(cards, "NAXIS")
    n = 0
    if naxis > 0:
        n = 1
        for a in range(1, naxis + 1):
            n *= int_value(cards, "NAXIS%d" % a)
    pcount = int_value(cards, "PCOUNT", 0)
    gcount = int_value(cards, "GCOUNT", 1)
    raw = abs(bitpix) // 8 * gcount * (pcount + n)
    return raw, (raw + BLOCK - 1) // BLOCK * BLOCK


def walk(path):
    size = os.path.getsize(path)
    hdus = []
    with open(path, "rb") as f:
        pos = 0
        while pos < size:
            f.seek(pos)
            cards, hbytes = read_header(f)
            if not hdus and not cards[0].startswith("SIMPLE  =                    T"):
                raise FitsError("not a FITS primary header")
            if hdus and card_value(cards, "XTENSION") is None:
                raise FitsError("HDU %d lacks XTENSION" % len(hdus))
            raw, padded = data_size(cards)
            hdus.append({"index": len(hdus), "cards": cards, "header_offset": pos,
                         "data_offset": pos + hbytes, "data_raw": raw, "data_padded": padded})
            pos += hbytes + padded
    if pos != size:
        raise FitsError("HDU walk ends at %d but file has %d bytes" % (pos, size))
    return hdus


def restrictive_hits(hdus):
    hits = []
    for h in hdus:
        for c in h["cards"]:
            if RESTRICTIVE.search(c):
                hits.append("HDU%d: %s" % (h["index"], c.rstrip()))
    return hits


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def inspect(path):
    hdus = walk(path)
    if len(hdus) != 2:
        raise FitsError("expected primary + 1 BINTABLE, found %d HDUs" % len(hdus))
    prim = hdus[0]["cards"]
    if int_value(prim, "NAXIS") != 0:
        raise FitsError("primary HDU has data")
    for k, want in REGIME_STR.items():
        got = card_value(prim, k)
        if (got or "").strip().upper() != want:
            raise FitsError("primary %s=%r, expected %r" % (k, got, want))
    for k, want in REGIME_NUM.items():
        got = _num(card_value(prim, k))
        if got is None or abs(got - want) > 1e-6:
            raise FitsError("primary %s=%r, expected %r" % (k, card_value(prim, k), want))
    t = hdus[1]["cards"]
    expect = {"XTENSION": "BINTABLE", "EXTNAME": "FIFILS_rawdata", "TTYPE1": "HEADER",
              "TFORM1": "8I", "TTYPE2": "DATA", "TFORM2": "468I", "TDIM2": "(26,18)"}
    for k, want in expect.items():
        got = (card_value(t, k) or "").replace(" ", "")
        if got != want:
            raise FitsError("BINTABLE %s=%r, expected %r" % (k, card_value(t, k), want))
    if int_value(t, "TFIELDS") != 2 or int_value(t, "NAXIS1") != ROW_BYTES \
            or int_value(t, "PCOUNT", 0) != 0 or int_value(t, "BITPIX") != 8:
        raise FitsError("unexpected BINTABLE geometry")
    tz, ts = card_value(t, "TZERO2"), card_value(t, "TSCAL2")
    if (tz is not None and _num(tz) != 0.0) or (ts is not None and _num(ts) != 1.0):
        raise FitsError("DATA column carries TZERO2=%r / TSCAL2=%r" % (tz, ts))
    n = int_value(t, "NAXIS2")
    if n <= 0 or n % RAMP_LEN:
        raise FitsError("NAXIS2=%d is not a whole number of %d-readout ramps" % (n, RAMP_LEN))
    info = {k.lower().replace("-", "_"): card_value(prim, k) for k in
            ("OBJECT", "DATE-OBS", "MISSN-ID", "AOR_ID", "OBS_ID", "FILENAME", "DICHROIC",
             "G_WAVE_R", "C_CYC_R", "G_PSUP_R")}
    info.update({"data_offset": hdus[1]["data_offset"], "n_readouts": n,
                 "restrictive_hits": restrictive_hits(hdus)})
    return info


def read_table(path, info):
    """Return (header_words: array('H') n*8, data: array('h') n*468), native order."""
    n = info["n_readouts"]
    with open(path, "rb") as f:
        f.seek(info["data_offset"])
        buf = f.read(n * ROW_BYTES)
    if len(buf) != n * ROW_BYTES:
        raise FitsError("truncated table data")
    mv = memoryview(buf)
    hw = array.array("H")
    hw.frombytes(b"".join(mv[r * ROW_BYTES:r * ROW_BYTES + 16] for r in range(n)))
    dv = array.array("h")
    dv.frombytes(b"".join(mv[r * ROW_BYTES + 16:(r + 1) * ROW_BYTES] for r in range(n)))
    if hw.itemsize != 2 or dv.itemsize != 2:
        raise FitsError("platform short is not 16-bit")
    if sys.byteorder == "little":
        hw.byteswap()
        dv.byteswap()
    return hw, dv


def check_ramps(hw, n):
    """HEADER word 4 - 32768 is the readout index in the ramp, word 5 - 32768 the ramp
    index; word 1 a running readout counter (+1 per row, mod 2**16)."""
    for r in range(n):
        if hw[r * 8 + 4] - 32768 != r % RAMP_LEN or hw[r * 8 + 5] - 32768 != r // RAMP_LEN:
            raise FitsError("row %d breaks the 32-readout ramp structure (HEADER %s)"
                            % (r, list(hw[r * 8:r * 8 + 8])))
    gaps = sum(1 for r in range(1, n) if (hw[r * 8 + 1] - hw[(r - 1) * 8 + 1]) % 65536 != 1)
    return gaps


def pixel_major(dv, n):
    """Science pixels, pixel-major: for each (spexel 1..16, spaxel 0..24) its n readouts."""
    out = array.array("h")
    for idx in SCI_INDEX:
        out.extend(dv[idx::ROW_VALUES])
    if len(out) != N_PIXELS * n:
        raise FitsError("pixel-major size mismatch")
    return out


def to_le_bytes(a):
    if sys.byteorder == "little":
        return a.tobytes()
    b = array.array(a.typecode, a)
    b.byteswap()
    return b.tobytes()


def cmd_check(path, n_readouts):
    info = inspect(path)
    if info["n_readouts"] != n_readouts:
        raise FitsError("NAXIS2=%d, pinned %d" % (info["n_readouts"], n_readouts))
    if info["restrictive_hits"]:
        raise FitsError("restrictive notice in headers: %s" % info["restrictive_hits"][:5])
    hw, dv = read_table(path, info)
    info["counter_gaps"] = check_ramps(hw, info["n_readouts"])
    print(json.dumps(info, sort_keys=True))


def read_files(tsv):
    rows = []
    with open(tsv) as f:
        head = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows


def cmd_build(data_root, files_tsv):
    dl = os.path.join(data_root, "downloads", DATASET_ID, "files")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    index, stats = [], []
    for r in sorted(read_files(files_tsv), key=lambda r: r["local_name"]):
        src = os.path.join(dl, r["local_name"])
        if not os.path.isfile(src):
            raise FitsError("missing local file %s (run download.sh)" % src)
        if os.path.getsize(src) != int(r["size_bytes"]):
            raise FitsError("size mismatch for %s" % src)
        info = inspect(src)
        n = info["n_readouts"]
        if n != int(r["n_readouts"]):
            raise FitsError("NAXIS2 mismatch for %s" % src)
        if info["restrictive_hits"]:
            raise FitsError("restrictive notice in %s: %s" % (src, info["restrictive_hits"][:5]))
        hw, dv = read_table(src, info)
        gaps = check_ramps(hw, n)
        sci = pixel_major(dv, n)
        vmin, vmax = min(sci), max(sci)
        if vmin == vmax:
            raise FitsError("constant sample %s" % src)
        rails = sci.count(-32768) + sci.count(32767)
        const_pix = sum(1 for p in range(N_PIXELS)
                        if min(sci[p * n:(p + 1) * n]) == max(sci[p * n:(p + 1) * n]))
        b = to_le_bytes(sci)
        stem = r["local_name"][:-len(".fits")]
        out = os.path.join(out_dir, stem + ".bin")
        with open(out + ".part", "wb") as o:
            o.write(b)
        os.replace(out + ".part", out)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": os.path.relpath(out, data_root),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(b), "value_count": len(sci),
            "shape": [N_PIXELS, n], "axes": ["science_pixel", "readout"],
            "pixel_order": "spexel 1..16 (outer) x spaxel 0..24 (inner) of the (18,26) frame",
            "min": vmin, "max": vmax, "rail_fraction": round(rails / len(sci), 8),
            "constant_pixel_streams": const_pix, "sha256": hashlib.sha256(b).hexdigest(),
            "source_file": r["local_name"], "source_url": r["url"], "obs_cycle": r["obs_cycle"],
            "flight_dir": r["flight_dir"], "object": info.get("object"),
            "date_obs": info.get("date_obs"), "dichroic_um": info.get("dichroic"),
            "readout_counter_gaps": gaps,
        }
        index.append(row)
        stats.append({"file": r["local_name"], "n_readouts": n, "data_offset": info["data_offset"],
                      "min": vmin, "max": vmax, "rails": rails, "constant_pixel_streams": const_pix,
                      "counter_gaps": gaps, "g_wave_r": info.get("g_wave_r"),
                      "aor_id": info.get("aor_id")})
        print("built %s readouts=%d values=%d min=%d max=%d rails=%d const_pix=%d gaps=%d" % (
            stem, n, len(sci), vmin, vmax, rails, const_pix, gaps), flush=True)
    with open(os.path.join(idx_dir, "samples.jsonl.part"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.part"), os.path.join(idx_dir, "samples.jsonl"))
    total_vals = sum(r["value_count"] for r in index)
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w") as f:
        json.dump({"files": stats, "sample_count": len(index),
                   "total_size_bytes": sum(r["sample_size_bytes"] for r in index),
                   "total_values": total_vals,
                   "rail_fraction": sum(s["rails"] for s in stats) / max(1, total_vals)},
                  f, indent=1, sort_keys=True)
    print("samples=%d total_bytes=%d" % (len(index), sum(r["sample_size_bytes"] for r in index)))


# ---------------------------------------------------------------- self-test

def _card(key, value=None, comment=""):
    if value is None:
        s = key
    elif isinstance(value, str):
        s = "%-8s= %-20s / %s" % (key, "'%s'" % value.ljust(8), comment)
    elif isinstance(value, bool):
        s = "%-8s= %20s / %s" % (key, "T" if value else "F", comment)
    else:
        s = "%-8s= %20s / %s" % (key, value, comment)
    return s[:80].ljust(80).encode("ascii")


def _header(cards):
    b = b"".join(cards) + _card("END")
    return b + b" " * ((-len(b)) % BLOCK)


def synth(path, n, notice=None, filler=400):
    prim = [_card("SIMPLE", True), _card("BITPIX", 8), _card("NAXIS", 0), _card("EXTEND", True)]
    prim += [_card(k, v) for k, v in REGIME_STR.items()]
    prim += [_card("RAMPLN_R", 32), _card("C_CHOPLN", 64), _card("CAP_R", 1330),
             _card("ZBIAS_R", 60.0), _card("OBJECT", "synthetic")]
    prim += [_card("COMMENT   filler card %05d" % i) for i in range(filler)]
    if notice:
        prim.append(_card("COMMENT   " + notice))
    tb = [_card("XTENSION", "BINTABLE"), _card("BITPIX", 8), _card("NAXIS", 2),
          _card("NAXIS1", ROW_BYTES), _card("NAXIS2", n), _card("PCOUNT", 0), _card("GCOUNT", 1),
          _card("TFIELDS", 2), _card("TTYPE1", "HEADER"), _card("TFORM1", "8I"),
          _card("TTYPE2", "DATA"), _card("TFORM2", "468I"), _card("EXTNAME", "FIFILS_rawdata"),
          _card("TDIM2", "(26,18)"), _card("TSCAL1", 1), _card("TZERO1", 32768)]
    data = bytearray()
    expected = [[] for _ in range(N_PIXELS)]
    for r in range(n):
        hdr = [32768, (40000 + r) % 65536, 32787, 32769, 32768 + r % 32, 32768 + r // 32, 32936, 65535]
        vals = [((r * 911 + k * 7919) % 65536) - 32768 for k in range(ROW_VALUES)]
        vals[1 * 26 + 0] = 32767 if r % 2 else -32768       # rails at a science pixel
        for p, idx in enumerate(SCI_INDEX):
            expected[p].append(vals[idx])
        data += struct.pack(">8H", *hdr) + struct.pack(">468h", *vals)
    with open(path, "wb") as f:
        f.write(_header(prim))
        f.write(_header(tb))
        f.write(bytes(data) + b"\0" * ((-len(data)) % BLOCK))
    return [v for p in expected for v in p]


def cmd_selftest(tmpdir):
    p = os.path.join(tmpdir, "synthetic_lw.fits")
    n = 96
    expected = synth(p, n)
    info = inspect(p)
    assert info["n_readouts"] == n and info["data_offset"] >= 2 * BLOCK, info
    assert not info["restrictive_hits"], info
    hw, dv = read_table(p, info)
    assert check_ramps(hw, n) == 0
    sci = pixel_major(dv, n)
    got = array.array("h")
    got.frombytes(to_le_bytes(sci))
    if sys.byteorder != "little":
        got.byteswap()
    assert list(got) == expected, "decoded values differ from synthetic input"
    assert min(got) == -32768 and max(got) == 32767
    # layout sanity: pixel 0 is spexel 1 / spaxel 0 -> flat index 26
    assert SCI_INDEX[0] == 26 and SCI_INDEX[-1] == 16 * 26 + 24 and N_PIXELS == 400
    p2 = os.path.join(tmpdir, "synthetic_notice_lw.fits")
    synth(p2, 32, notice="PROPRIETARY DATA - DO NOT DISTRIBUTE", filler=5)
    assert inspect(p2)["restrictive_hits"], "restrictive notice not detected"
    p3 = os.path.join(tmpdir, "synthetic_badramp_lw.fits")
    synth(p3, 64)
    with open(p3, "r+b") as f:     # corrupt HEADER word 4 of row 5
        f.seek(inspect(p3)["data_offset"] + 5 * ROW_BYTES + 8)
        f.write(struct.pack(">H", 32768))
    try:
        check_ramps(read_table(p3, inspect(p3))[0], 64)
        raise AssertionError("ramp corruption not detected")
    except FitsError:
        pass
    for q in (p, p2, p3):
        os.remove(q)
    print("selftest ok")


def main(argv):
    if len(argv) >= 2 and argv[1] == "selftest":
        import tempfile
        with tempfile.TemporaryDirectory(prefix="fifils_selftest_") as d:
            cmd_selftest(d)
    elif len(argv) == 4 and argv[1] == "check":
        cmd_check(argv[2], int(argv[3]))
    elif len(argv) == 6 and argv[1] == "build" and argv[2] == "--data-root" and argv[4] == "--files":
        cmd_build(argv[3], argv[5])
    else:
        sys.stderr.write(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except FitsError as e:
        sys.stderr.write("FATAL: %s\n" % e)
        sys.exit(1)
