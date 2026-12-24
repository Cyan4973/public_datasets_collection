#!/usr/bin/env python3
"""Self-test of the IXPE L1 PIX_PHAS prefix reader on synthetic FITS files (no network, temp dir only)."""
from __future__ import annotations

import contextlib
import gzip
import io
import os
import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ixpe_fits as F  # noqa: E402
import download_check as D  # noqa: E402

N = F.N_EVENTS + 200
# Subset of the real IXPE L1 EVENTS layout (same column types, other order).
COLS = [("TRG_ID", "1J", None), ("TIME", "1D", "s"), ("MIN_CHIPX", "1I", None), ("MAX_CHIPX", "1I", None),
        ("MIN_CHIPY", "1I", None), ("MAX_CHIPY", "1I", None), ("ROI_SIZE", "1J", None), ("STATUS", "16X", None),
        ("STATUS2", "16X", None), ("NUM_PIX", "1I", None), ("PHA", "1J", "ADC counts"),
        ("PIX_PHAS", "QI(3952)", "channel"), ("X", "E", "pixel")]


def card(key, value=None, comment=""):
    if value is None:
        s = key.ljust(80)
    else:
        if isinstance(value, bool):
            v = ("T" if value else "F").rjust(20)
        elif isinstance(value, str):
            v = f"'{value.ljust(8)}'".ljust(20)
        else:
            v = str(value).rjust(20)
        s = f"{key.ljust(8)}= {v} / {comment}"
    return s[:80].ljust(80).encode("ascii")


def header(cards):
    raw = b"".join(cards) + card("END")
    return raw + b" " * (-len(raw) % 2880)


def make_fits(n=N, detnam="DU2", obs_id="01001001", extra=None, mut=None, seed=1, theap_gap=0, reverse_heap=False,
              pix_tform="QI(3952)", zsup=None):
    """Return (raw fits bytes, expected values list in row order, table_off, naxis1, info)."""
    rnd = random.Random(seed)
    prim = header([card("SIMPLE", True), card("BITPIX", 8), card("NAXIS", 0), card("EXTEND", True),
                   card("TELESCOP", "IXPE"), card("INSTRUME", "GPD"), card("DETNAM", detnam),
                   card("FILE_LVL", "1"), card("OBS_MODE", "OBSERVATION"), card("OBS_ID", obs_id)])
    cols = [(c, pix_tform if c == "PIX_PHAS" else t, u) for c, t, u in COLS]
    naxis1 = sum(F.tform_bytes(t) for _, t, _ in cols)
    events = []
    for r in range(n):
        w, h = rnd.randint(6, 12), rnd.randint(6, 12)
        vals = [0] * (w * h)
        cx, cy = rnd.randrange(w), rnd.randrange(h)
        peak = rnd.choice([60, 120, 300, 900, 4000]) if r % 7 else 200
        for y in range(h):
            for x in range(w):
                d2 = (x - cx) ** 2 + (y - cy) ** 2
                v = int(peak / (1 + d2)) + rnd.randint(-3, 3)
                vals[y * w + x] = v if v >= 18 else 0
        nz = sum(1 for v in vals if v)
        events.append({"w": w, "h": h, "vals": vals, "nump": max(0, nz - rnd.randint(0, 3)),
                       "x0": rnd.randint(0, 280), "y0": rnd.randint(0, 340)})
        if mut:
            mut(r, events[-1])
    # heap layout: row order (contiguous) or reversed row order (non-contiguous)
    order = list(range(n))[::-1] if reverse_heap else list(range(n))
    heap = bytearray()
    offs = [0] * n
    for r in order:
        offs[r] = len(heap)
        heap += struct.pack(f">{len(events[r]['vals'])}h", *events[r]["vals"])
    rows = []
    for r, e in enumerate(events):
        cnt = e.get("cnt", len(e["vals"]))
        roi = e.get("roi", len(e["vals"]))
        row = struct.pack(">id", r, 1.0e8 + r) + struct.pack(">4h", e["x0"], e["x0"] + e["w"] - 1, e["y0"],
                                                             e["y0"] + e["h"] - 1)
        row += struct.pack(">i", roi) + b"\x00\x00" + (b"\x00\x04" if r % 5 == 0 else b"\x00\x00")
        row += struct.pack(">h", e["nump"]) + struct.pack(">i", 1000)
        if pix_tform.startswith("Q") or pix_tform.startswith("1Q"):
            row += struct.pack(">qq", cnt, e.get("off", offs[r]))
        else:
            row += struct.pack(">ii", cnt, e.get("off", offs[r]))
        row += struct.pack(">f", 1.5)
        assert len(row) == naxis1, (len(row), naxis1)
        rows.append(row)
    table = b"".join(rows)
    gap = b"\xee" * theap_gap
    pcount = len(gap) + len(heap)
    cards = [card("XTENSION", "BINTABLE"), card("BITPIX", 8), card("NAXIS", 2), card("NAXIS1", naxis1),
             card("NAXIS2", n), card("PCOUNT", pcount), card("GCOUNT", 1), card("TFIELDS", len(cols)),
             card("EXTNAME", "EVENTS"), card("DETNAM", detnam), card("OBS_ID", obs_id),
             card("CHECKSUM", "ABCDEFGH"), card("DATASUM", "12345"), card("ZSUPTHR", 18 if zsup is None else zsup)]
    if theap_gap:
        cards.append(card("THEAP", naxis1 * n + theap_gap))
    for i, (name, tform, unit) in enumerate(cols, 1):
        cards.append(card(f"TTYPE{i}", name))
        cards.append(card(f"TFORM{i}", tform))
        if unit:
            cards.append(card(f"TUNIT{i}", unit))
    for c in extra or []:
        cards.append(c)
    ev = header(cards)
    body = table + gap + bytes(heap)
    body += b"\x00" * (-len(body) % 2880)
    raw = prim + ev + body
    expect = [v for e in events[:F.N_EVENTS] for v in e["vals"]]
    info = {"pcount": pcount, "heap_start": naxis1 * n + theap_gap, "pix_off": naxis1 - 16 - 4}
    return raw, expect, len(prim) + len(ev), naxis1, info


def gz(raw, members=1):
    if members == 1:
        return gzip.compress(raw, compresslevel=6, mtime=0)
    cut = len(raw) // 3
    return gzip.compress(raw[:cut], mtime=0) + gzip.compress(raw[cut:], mtime=0)


def src_for(raw, toff, naxis1, info, n=N, **kw):
    s = {"cycle": "01", "obs_dir": "01001099", "file_name": "ixpe01001001_det2_evt1_v01.fits.gz",
         "url": "https://x/y", "size_bytes": str(len(raw)), "etag": "e", "obs_id": "01001001", "object": "SYN",
         "zsupthr": "-", "naxis1": str(naxis1), "naxis2": str(n), "pcount": str(info["pcount"]),
         "table_offset": str(toff), "heap_start": str(info["heap_start"]), "pix_offset": str(info["pix_off"]),
         "events_checksum": "ABCDEFGH", "events_datasum": "12345", "table_sha256": "-", "pix_sha256": "-"}
    s.update({k: str(v) for k, v in kw.items()})
    return s


def run(raw, **kw):
    prim, ev, toff = F.locate_events(raw)
    lay = F.pix_layout(ev)
    info = {"pcount": lay["pcount"], "heap_start": lay["heap_start"], "pix_off": lay["pix_off"]}
    return D.validate_prefix(src_for(raw, toff, lay["naxis1"], info, n=lay["naxis2"], **kw), raw)


def expect_fail(fn, what):
    try:
        fn()
    except (F.FitsError, KeyError, ValueError) as exc:
        print(f"  ok rejects {what}: {str(exc)[:100]}")
        return
    raise SystemExit(f"selftest FAILED: {what} accepted")


def write_sources(path, src):
    cols = list(src)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\t".join(cols) + "\n")
        fh.write("\t".join(src[c] for c in cols) + "\n")


def main() -> int:
    raw, expect, toff, naxis1, info = make_fits()
    # 1. exact extraction from single- and multi-member streams
    for label, blob in (("single-member", gz(raw)), ("multi-member", gz(raw, 2))):
        buf = F.decompress_prefix(blob)
        assert buf == raw, label
        values, _t, pdig, st, need = run(buf)
        assert list(values) == expect, label
        assert F.to_le_bytes(values) == struct.pack(f"<{len(expect)}h", *expect)
        assert st["heap_contiguous"] and st["events"] == F.N_EVENTS
        print(f"  ok {label}: {F.N_EVENTS} events, {len(expect)} int16 values exact, pix_off {info['pix_off']}, "
              f"max {st['max']}, zeros {st['zero_fraction']:.3f}")
    # need == end of the kept events' heap arrays
    kept_bytes = 2 * len(expect)
    assert need == toff + info["heap_start"] + kept_bytes, (need, toff, info, kept_bytes)

    # 2. THEAP honoured, non-contiguous heap read per descriptor in row order
    raw2, expect2, _, _, _ = make_fits(theap_gap=4000, seed=2)
    v2, *_ = run(raw2)
    assert list(v2) == expect2
    print("  ok THEAP gap honoured")
    raw3, expect3, _, _, _ = make_fits(reverse_heap=True, seed=3)
    v3, _t, _p, st3, need3 = run(raw3)
    assert list(v3) == expect3 and not st3["heap_contiguous"]
    print(f"  ok non-contiguous heap read per descriptor in row order (need {need3})")

    # 3. download_check.cmd_check on truncated prefixes through a temp sources.tsv
    blob = gz(raw)
    tend = toff + naxis1 * N

    def covering(limit):
        lo, hi = 1, len(blob)
        while lo < hi:
            mid = (lo + hi) // 2
            if len(F.decompress_prefix(blob[:mid])) >= limit:
                hi = mid
            else:
                lo = mid + 1
        return lo

    c_table, c_need = covering(tend), covering(need)
    with tempfile.TemporaryDirectory() as td:
        src = src_for(blob, toff, naxis1, info, size_bytes=len(blob))
        stsv = os.path.join(td, "s.tsv")
        write_sources(stsv, src)
        cases = {"short": blob[:c_table // 2], "table_only": blob[:c_table + (c_need - c_table) // 3],
                 "good": blob[:c_need]}
        res = {}
        for label, b in cases.items():
            p = os.path.join(td, label)
            Path(p).write_bytes(b)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = D.cmd_check(stsv, src["file_name"], p)
            res[label] = (rc, out.getvalue().strip())
        assert res["short"][0] == 3 and res["short"][1].startswith("more "), res
        assert res["table_only"][0] == 3 and res["table_only"][1].startswith("more "), res
        assert res["good"][0] == 0 and res["good"][1].startswith("ok "), res
        okf = res["good"][1].split()
        assert int(okf[3]) == len(expect) and int(okf[4]) == need
        print(f"  ok check: short -> {res['short'][1]}, table-only -> {res['table_only'][1]} "
              f"(need {c_need} gzip bytes), covering -> ok")
        good = os.path.join(td, "good")
        for key, val in (("pcount", info["pcount"] + 2), ("naxis2", N + 1), ("heap_start", 0),
                         ("table_sha256", "0" * 64), ("pix_sha256", "0" * 64)):
            write_sources(stsv, dict(src, **{key: str(val)}))
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                assert D.cmd_check(stsv, src["file_name"], good) in (1, 3), key
        write_sources(stsv, dict(src, pix_sha256=okf[2], table_sha256=okf[1]))
        with contextlib.redirect_stdout(io.StringIO()):
            assert D.cmd_check(stsv, src["file_name"], good) == 0
        print("  ok check rejects PCOUNT/NAXIS2/THEAP/table-sha/sample-sha pin mismatches, accepts true pins")

    # 4. negatives
    small = dict(seed=4)
    expect_fail(lambda: run(make_fits(detnam="DU1", **small)[0]), "DETNAM DU1")
    expect_fail(lambda: run(make_fits(extra=[card("PHASCALE", 0.688)], **small)[0]), "PHASCALE=0.688 rescaled regime")
    expect_fail(lambda: run(make_fits(zsup=26, **small)[0]), "ZSUPTHR=26")
    run(make_fits(extra=[card("XPPHASCL", True), card("PHASCALE", 1.0), card("XPPEDMAP", True)], **small)[0])
    print("  ok accepts PHASCALE=1.0 (unscaled) with XPPEDMAP=T")
    expect_fail(lambda: run(make_fits(extra=[card("TZERO12", 32768)], **small)[0]), "TZERO on PIX_PHAS")
    expect_fail(lambda: run(make_fits(extra=[card("TSCAL12", 2)], **small)[0]), "TSCAL on PIX_PHAS")
    expect_fail(lambda: run(make_fits(pix_tform="PI(3952)", **small)[0]), "32-bit P descriptor")
    expect_fail(lambda: run(make_fits(mut=lambda r, e: e.update(roi=len(e["vals"]) + 1) if r == 9 else None,
                                      **small)[0]), "count != ROI_SIZE")
    expect_fail(lambda: run(make_fits(mut=lambda r, e: e.update(w=e["w"] + 1) if r == 11 else None,
                                      **small)[0]), "count != ROI rectangle")
    expect_fail(lambda: run(make_fits(mut=lambda r, e: e.update(off=10 ** 9) if r == 5 else None,
                                      **small)[0]), "heap range outside PCOUNT")
    expect_fail(lambda: run(make_fits(mut=lambda r, e: e.update(cnt=0, roi=0, w=0) if r == 3 else None,
                                      **small)[0]), "zero-length PIX_PHAS")

    def zero(r, e):
        e["vals"] = [0] * len(e["vals"])
        e["nump"] = 0
    expect_fail(lambda: run(make_fits(mut=zero, **small)[0]), "all-zero (constant) images")

    def low(r, e):
        e["vals"] = [min(v, 200) for v in e["vals"]]
    expect_fail(lambda: run(make_fits(mut=low, **small)[0]), "no value above 255")

    def nump(r, e):
        if r % 10 == 0:
            e["nump"] = len(e["vals"]) + 5
    expect_fail(lambda: run(make_fits(mut=nump, **small)[0]), "NUM_PIX above nonzero count")
    expect_fail(lambda: run(make_fits(obs_id="02002002", **small)[0]), "OBS_ID mismatch")
    r2 = make_fits(**small)[0].replace(card("NAXIS1", naxis1), card("NAXIS1", naxis1 + 2), 1)
    expect_fail(lambda: run(r2), "NAXIS1 vs TFORM mismatch")
    expect_fail(lambda: run(make_fits(n=F.N_EVENTS - 1, **small)[0]), "fewer rows than N_EVENTS")

    # negatives values are kept (documented, never clipped)
    def neg(r, e):
        if r == 2:
            e["vals"][0] = -7
    vneg, *_rest = run(make_fits(mut=neg, **small)[0])
    assert -7 in vneg and _rest[2]["negatives"] >= 1
    print("  ok negative pixel values kept and counted")
    # corrupt deflate data
    try:
        bad = bytearray(gz(raw))
        for k in range(2000, 2400):
            bad[k] ^= 0x5A
        F.decompress_prefix(bytes(bad))
        raise SystemExit("selftest FAILED: corrupt gzip accepted")
    except zlib.error as exc:
        print(f"  ok rejects corrupt deflate stream: {exc}")
    print("selftest passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
