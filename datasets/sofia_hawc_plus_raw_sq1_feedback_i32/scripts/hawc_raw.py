#!/usr/bin/env python3
"""SOFIA HAWC+ Level-0 RAW FITS helper (pure standard library).

Subcommands
  selftest                      parse a synthetic multi-HDU FITS file (multi-block
                                headers, BINTABLE with SQ1Feedback not at offset 0)
  check FILE N_FRAMES           validate one downloaded RAW file (structure, regime
                                keywords, restrictive-notice scan); prints JSON
  build --data-root R --files T decode Timestream.SQ1Feedback of every pinned file into
                                one little-endian int32 sample per file + samples.jsonl

The FITS structure walk follows the FITS 4.0 standard: every header is a sequence
of 2880-byte blocks of 36 80-character cards ending with an END card; every data
unit is padded to a multiple of 2880 bytes. The HAWC+ RAW files carry a primary
HDU, a 'Configuration' IMAGE HDU whose header alone is ~0.86 MB, and the
'Timestream' BINTABLE (one row per 203.25 Hz readout frame).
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
DATASET_ID = "sofia_hawc_plus_raw_sq1_feedback_i32"
SERIES_ID = "hawc_band_a_sq1_feedback_i32"
N_CHANNELS = 5248          # 41 mux rows x 128 columns (R0/R1/T0/T1 subarrays)
COLUMN = "SQ1Feedback"
SMPLFREQ = 203.2520325203252
TFORM_SIZES = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8,
               "C": 8, "M": 16, "P": 8, "Q": 16}
# Regime pinned by the recipe: one observation type, band, HWP setting and scan mode.
REGIME = {
    "INSTRUME": "HAWC_PLUS",
    "PROCSTAT": "Level_0",
    "INSTCFG": "TOTAL_INTENSITY",
    "INSTMODE": "OTFMAP",
    "SPECTEL1": "HAW_A",
    "SPECTEL2": "HAW_HWP_Open",
}
# Any of these words in any header card (primary or extension) aborts the run:
# the NASA CC0 grant excludes "data file[s] marked with a restrictive notice or license".
RESTRICTIVE = re.compile(
    r"propriet|restrict|copyright|confidential|embargo|licen[cs]e|\bITAR\b|export.control|"
    r"do not distribute|all rights reserved", re.IGNORECASE)


class FitsError(Exception):
    pass


def read_header(f):
    """Read one header starting at the current position; return (cards, header_bytes)."""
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
    if naxis == 0:
        n = 0
    else:
        n = 1
        for a in range(1, naxis + 1):
            n *= int_value(cards, "NAXIS%d" % a)
    pcount = int_value(cards, "PCOUNT", 0)
    gcount = int_value(cards, "GCOUNT", 1)
    raw = abs(bitpix) // 8 * gcount * (pcount + n)
    return raw, (raw + BLOCK - 1) // BLOCK * BLOCK


def tform_bytes(tform):
    m = re.match(r"^\s*(\d*)([LXBIJKAEDCMPQ])", tform)
    if not m:
        raise FitsError("unsupported TFORM %r" % tform)
    rep = int(m.group(1)) if m.group(1) else 1
    if m.group(2) == "X":
        return rep, "X", (rep + 7) // 8
    return rep, m.group(2), rep * TFORM_SIZES[m.group(2)]


def walk(path):
    """Return the list of HDUs: dict(index, cards, header_offset, data_offset, data_raw, data_padded)."""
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


def column_layout(cards, name):
    """Return (byte offset in row, repeat, code, row width) of column `name`."""
    tfields = int_value(cards, "TFIELDS")
    off = 0
    found = None
    for k in range(1, tfields + 1):
        rep, code, nb = tform_bytes(card_value(cards, "TFORM%d" % k))
        if (card_value(cards, "TTYPE%d" % k) or "").strip() == name:
            if found is not None:
                raise FitsError("column %s appears twice" % name)
            found = (off, rep, code)
        off += nb
    if found is None:
        raise FitsError("column %s not found" % name)
    if off != int_value(cards, "NAXIS1"):
        raise FitsError("TFORM widths sum to %d, NAXIS1=%d" % (off, int_value(cards, "NAXIS1")))
    return found[0], found[1], found[2], off


def restrictive_hits(hdus):
    hits = []
    for h in hdus:
        for c in h["cards"]:
            if RESTRICTIVE.search(c):
                hits.append("HDU%d: %s" % (h["index"], c.rstrip()))
    return hits


def inspect(path, n_channels=N_CHANNELS, regime=True):
    hdus = walk(path)
    prim = hdus[0]["cards"]
    info = {"n_hdus": len(hdus)}
    if regime:
        for k, want in REGIME.items():
            got = card_value(prim, k)
            if (got or "").upper() != want.upper():
                raise FitsError("primary %s=%r, expected %r" % (k, got, want))
        if card_value(prim, "CHOPPING") != "F":
            raise FitsError("CHOPPING=%r, expected F" % card_value(prim, "CHOPPING"))
        sf = float(card_value(prim, "SMPLFREQ"))
        if abs(sf - SMPLFREQ) > 0.01:
            raise FitsError("SMPLFREQ=%r" % sf)
        info.update({k.lower(): card_value(prim, k) for k in
                     ("OBJECT", "DATE-OBS", "MISSN-ID", "SCNPATT", "AOR_ID", "OBS_ID")})
        info["smplfreq"] = sf
    ts = [h for h in hdus if (card_value(h["cards"], "EXTNAME") or "") == "Timestream"]
    if len(ts) != 1:
        raise FitsError("expected exactly one Timestream HDU, found %d" % len(ts))
    t = ts[0]
    if card_value(t["cards"], "XTENSION") != "BINTABLE":
        raise FitsError("Timestream is not a BINTABLE")
    off, rep, code, width = column_layout(t["cards"], COLUMN)
    if code != "J" or rep != n_channels:
        raise FitsError("%s is %d%s, expected %dJ" % (COLUMN, rep, code, n_channels))
    if int_value(t["cards"], "PCOUNT", 0) != 0:
        raise FitsError("Timestream has a heap (PCOUNT != 0)")
    for k in ("TSCAL", "TZERO"):
        for i in range(1, int_value(t["cards"], "TFIELDS") + 1):
            if (card_value(t["cards"], "TTYPE%d" % i) or "").strip() == COLUMN and \
                    card_value(t["cards"], "%s%d" % (k, i)) not in (None, "1", "1.0", "0", "0.0"):
                raise FitsError("%s has %s scaling" % (COLUMN, k))
    info.update({"data_offset": t["data_offset"], "row_bytes": width,
                 "n_frames": int_value(t["cards"], "NAXIS2"), "col_offset": off,
                 "n_channels": rep, "restrictive_hits": restrictive_hits(hdus)})
    return info


def extract(path, info, out_path):
    """Stream SQ1Feedback rows, big-endian -> little-endian int32, frame-major."""
    w, off, n = info["row_bytes"], info["col_offset"], info["n_channels"]
    nb = n * 4
    rows = info["n_frames"]
    sha = hashlib.sha256()
    vmin, vmax, zeros, total = None, None, 0, 0
    chunk_rows = 512
    swap = sys.byteorder == "little"
    with open(path, "rb") as f, open(out_path + ".part", "wb") as o:
        f.seek(info["data_offset"])
        done = 0
        while done < rows:
            k = min(chunk_rows, rows - done)
            buf = f.read(k * w)
            if len(buf) != k * w:
                raise FitsError("truncated Timestream data")
            mv = memoryview(buf)
            a = array.array("i")
            if a.itemsize != 4:
                raise FitsError("platform int is not 32-bit")
            a.frombytes(b"".join(mv[r * w + off:r * w + off + nb] for r in range(k)))
            if swap:
                a.byteswap()   # stored big-endian -> native little-endian
            lo, hi = min(a), max(a)
            vmin = lo if vmin is None else min(vmin, lo)
            vmax = hi if vmax is None else max(vmax, hi)
            zeros += a.count(0)
            total += len(a)
            b = a.tobytes() if swap else _to_le(a)
            sha.update(b)
            o.write(b)
            done += k
    os.replace(out_path + ".part", out_path)
    return {"value_count": total, "min": vmin, "max": vmax, "zero_count": zeros,
            "sha256": sha.hexdigest()}


def _to_le(a):
    b = array.array("i", a)
    b.byteswap()
    return b.tobytes()


def read_files(tsv):
    rows = []
    with open(tsv) as f:
        head = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows


def cmd_check(path, n_frames):
    info = inspect(path)
    if info["n_frames"] != n_frames:
        raise FitsError("NAXIS2=%d, pinned %d" % (info["n_frames"], n_frames))
    if info["restrictive_hits"]:
        raise FitsError("restrictive notice in headers: %s" % info["restrictive_hits"][:5])
    print(json.dumps(info, sort_keys=True))


def cmd_build(data_root, files_tsv):
    dl = os.path.join(data_root, "downloads", DATASET_ID, "files")
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    rows = read_files(files_tsv)
    index, stats = [], []
    for r in sorted(rows, key=lambda r: r["file_name"]):
        src = os.path.join(dl, r["file_name"])
        if not os.path.isfile(src):
            raise FitsError("missing local file %s (run download.sh)" % src)
        if os.path.getsize(src) != int(r["size_bytes"]):
            raise FitsError("size mismatch for %s" % src)
        info = inspect(src)
        if info["n_frames"] != int(r["n_frames"]):
            raise FitsError("NAXIS2 mismatch for %s" % src)
        if info["restrictive_hits"]:
            raise FitsError("restrictive notice in %s: %s" % (src, info["restrictive_hits"][:5]))
        stem = r["file_name"][:-len(".fits")]
        out = os.path.join(out_dir, stem + ".bin")
        st = extract(src, info, out)
        if st["min"] == st["max"]:
            raise FitsError("constant sample %s" % stem)
        rel = os.path.relpath(out, data_root)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": st["value_count"] * 4,
            "value_count": st["value_count"], "shape": [info["n_frames"], info["n_channels"]],
            "axes": ["readout_frame", "detector_channel"], "min": st["min"], "max": st["max"],
            "zero_fraction": round(st["zero_count"] / st["value_count"], 6),
            "sha256": st["sha256"], "source_file": r["file_name"], "obs_cycle": r["obs_cycle"],
            "flight": r["flight"], "object": info.get("object"), "date_obs": info.get("date-obs"),
            "smplfreq_hz": info["smplfreq"],
        }
        index.append(row)
        stats.append({"file": r["file_name"], "n_frames": info["n_frames"],
                      "data_offset": info["data_offset"], "row_bytes": info["row_bytes"],
                      "col_offset": info["col_offset"], "scnpatt": info.get("scnpatt"),
                      "aor_id": info.get("aor_id"), **{k: st[k] for k in ("min", "max", "zero_count")}})
        print("built %s frames=%d values=%d min=%d max=%d zero_frac=%.4f" % (
            stem, info["n_frames"], st["value_count"], st["min"], st["max"],
            st["zero_count"] / st["value_count"]), flush=True)
    with open(os.path.join(idx_dir, "samples.jsonl.part"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.part"), os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w") as f:
        json.dump({"files": stats, "sample_count": len(index),
                   "total_size_bytes": sum(r["sample_size_bytes"] for r in index),
                   "total_values": sum(r["value_count"] for r in index)}, f, indent=1, sort_keys=True)
    print("samples=%d total_bytes=%d" % (len(index), sum(r["sample_size_bytes"] for r in index)))


# ---------------------------------------------------------------- self-test

def _card(key, value=None, comment=""):
    if value is None:
        s = key.ljust(80)
    else:
        if isinstance(value, str):
            v = "'%s'" % value.ljust(8)
            s = "%-8s= %-20s / %s" % (key, v, comment)
        elif isinstance(value, bool):
            s = "%-8s= %20s / %s" % (key, "T" if value else "F", comment)
        else:
            s = "%-8s= %20s / %s" % (key, value, comment)
    return s[:80].ljust(80).encode("ascii")


def _header(cards):
    b = b"".join(cards) + _card("END")
    return b + b" " * ((-len(b)) % BLOCK)


def _pad(b):
    return b + b"\0" * ((-len(b)) % BLOCK)


def synth(path, n_frames, n_ch, filler_cards=900, notice=None):
    prim = [_card("SIMPLE", True), _card("BITPIX", 8), _card("NAXIS", 1), _card("NAXIS1", 0),
            _card("EXTEND", True)]
    for k, v in REGIME.items():
        prim.append(_card(k, v))
    prim += [_card("CHOPPING", False), _card("SMPLFREQ", SMPLFREQ), _card("OBJECT", "synthetic")]
    if notice:
        prim.append(_card("COMMENT", None) [:8] + ("  " + notice).ljust(72).encode())
    conf = [_card("XTENSION", "IMAGE"), _card("BITPIX", 8), _card("NAXIS", 1), _card("NAXIS1", 1),
            _card("PCOUNT", 0), _card("GCOUNT", 1), _card("EXTNAME", "Configuration")]
    conf += [_card("HIERARCH", None)[:8] + ("CFG%05d = %d" % (i, i)).ljust(72).encode()
             for i in range(filler_cards)]
    # columns: FrameCounter 1K, Flag 1J, SQ1Feedback n_ch J, FluxJumps n_ch I, bits 3X, chop 1B
    cols = [("FrameCounter", "1K"), ("Flag", "1J"), ("SQ1Feedback", "%dJ" % n_ch),
            ("FluxJumps", "%dI" % n_ch), ("bits", "3X"), ("chop", "1B")]
    width = 8 + 4 + 4 * n_ch + 2 * n_ch + 1 + 1
    ts = [_card("XTENSION", "BINTABLE"), _card("BITPIX", 8), _card("NAXIS", 2),
          _card("NAXIS1", width), _card("NAXIS2", n_frames), _card("PCOUNT", 0),
          _card("GCOUNT", 1), _card("TFIELDS", len(cols))]
    for i, (n, t) in enumerate(cols, 1):
        ts += [_card("TFORM%d" % i, t), _card("TTYPE%d" % i, n)]
    ts.append(_card("EXTNAME", "Timestream"))
    expected = []
    data = bytearray()
    for r in range(n_frames):
        vals = [((r * 7919 + c * 104729) % 11000001) - 5500000 if c % 3 else 0 for c in range(n_ch)]
        vals[1] = 2147483647 if r % 2 else -2147483648
        expected.extend(vals)
        data += struct.pack(">qi", r, r % 4) + struct.pack(">%di" % n_ch, *vals)
        data += struct.pack(">%dh" % n_ch, *[(c - r) % 100 for c in range(n_ch)]) + b"\x05\x7f"
    with open(path, "wb") as f:
        f.write(_header(prim))
        f.write(_header(conf) + _pad(b"\0"))
        f.write(_header(ts) + _pad(bytes(data)))
    return expected


def cmd_selftest(tmpdir):
    os.makedirs(tmpdir, exist_ok=True)
    p = os.path.join(tmpdir, "synthetic_hawc.fits")
    n_frames, n_ch = 1100, 37
    expected = synth(p, n_frames, n_ch)
    info = inspect(p, n_channels=n_ch)
    assert info["n_frames"] == n_frames and info["col_offset"] == 12, info
    assert info["row_bytes"] == 8 + 4 + 6 * n_ch + 2, info
    assert info["data_offset"] > 2880 * 20, info      # multi-block Configuration header
    assert not info["restrictive_hits"], info
    out = os.path.join(tmpdir, "synthetic.bin")
    st = extract(p, info, out)
    got = array.array("i")
    with open(out, "rb") as f:
        got.frombytes(f.read())
    if sys.byteorder != "little":
        got.byteswap()
    assert list(got) == expected, "decoded values differ from synthetic input"
    assert st["min"] == -2147483648 and st["max"] == 2147483647, st
    assert st["value_count"] == n_frames * n_ch
    p2 = os.path.join(tmpdir, "synthetic_notice.fits")
    synth(p2, 3, n_ch, filler_cards=10, notice="PROPRIETARY DATA - DO NOT DISTRIBUTE")
    assert inspect(p2, n_channels=n_ch)["restrictive_hits"], "restrictive notice not detected"
    os.remove(p)
    os.remove(p2)
    os.remove(out)
    print("selftest ok")


def main(argv):
    if len(argv) >= 2 and argv[1] == "selftest":
        import tempfile
        if len(argv) > 2:
            cmd_selftest(argv[2])
        else:
            with tempfile.TemporaryDirectory(prefix="hawc_selftest_") as d:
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
