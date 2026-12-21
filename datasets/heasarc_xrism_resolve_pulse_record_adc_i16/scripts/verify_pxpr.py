#!/usr/bin/env python3
"""Independent verifier for heasarc_xrism_resolve_pulse_record_adc_i16.

Re-derives every sample from the downloaded gzip prefixes with its own
decompressor (gzip.GzipFile streaming) and its own FITS header/TFORM walker
(array-based byteswap instead of struct), then checks samples, index,
selection.tsv and manifest totals, and rejects degenerate output.
Usage: verify_pxpr.py <recipe_dir> <data_root>
"""
from __future__ import annotations

import array
import collections
import gzip
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "heasarc_xrism_resolve_pulse_record_adc_i16"
SERIES_ID = "xrism_resolve_pulserec_i16"
N_KEEP = 800
NVAL = 1040
ROW = 3898
SIZES = dict(L=1, B=1, I=2, J=4, K=8, A=1, E=4, D=8, C=8, M=16, P=8, Q=16)
ITYPE = {0: "Hp", 1: "Mp", 2: "Ms", 3: "Lp", 4: "Ls"}

failures: list[str] = []


def fail(msg: str) -> None:
    failures.append(msg)
    print("FAIL", msg)


def inflate(path: Path) -> bytes:
    out = bytearray()
    with gzip.GzipFile(filename=str(path), mode="rb") as g:
        while True:
            try:
                chunk = g.read(1 << 16)
            except EOFError:  # truncated prefix
                break
            if not chunk:
                break
            out += chunk
    return bytes(out)


def headers(buf: bytes):
    """Yield (dict, data_start) for the first two HDUs by scanning 80-char cards."""
    pos = 0
    for _ in range(2):
        cards = {}
        while True:
            card = buf[pos:pos + 80].decode("ascii")
            pos += 80
            if card.startswith("END" + " " * 77):
                break
            m = re.match(r"([A-Z0-9_\-]{1,8})\s*= +('([^']*)'|[^/]*)", card)
            if m and m.group(1) not in cards:
                cards[m.group(1)] = (m.group(3).strip() if m.group(3) is not None else m.group(2).strip())
        pos = -(-pos // 2880) * 2880
        yield cards, pos


def layout(h: dict) -> dict:
    off, cols = 0, {}
    for i in range(1, int(h["TFIELDS"]) + 1):
        rep_s, t = re.match(r"\s*(\d*)([A-Z])", h[f"TFORM{i}"]).groups()
        rep = int(rep_s) if rep_s else 1
        cols[h[f"TTYPE{i}"].strip()] = (off, t, rep)
        off += -(-rep // 8) if t == "X" else rep * SIZES[t]
    if off != ROW or int(h["NAXIS1"]) != ROW:
        raise ValueError(f"row width {off} / NAXIS1 {h['NAXIS1']} != {ROW}")
    return cols


def be16(b: bytes) -> array.array:
    a = array.array("h")
    a.frombytes(b)
    if sys.byteorder == "little":
        a.byteswap()
    return a


def rederive(path: Path, obsid: str):
    buf = inflate(path)
    (h0, p1), (h1, data) = list(headers(buf))
    assert h0.get("TELESCOP") == "XRISM" and h0.get("INSTRUME") == "RESOLVE", "primary TELESCOP/INSTRUME"
    assert h1.get("XTENSION") == "BINTABLE" and h1.get("EXTNAME") == "EVENTS", "EVENTS HDU"
    assert h1.get("DATAMODE") == "PX_PULSEREC", "DATAMODE"
    assert h0.get("OBS_ID", obsid) == obsid, "OBS_ID"
    cols = layout(h1)
    assert cols["PULSEREC"][1:] == ("I", NVAL), "PULSEREC TFORM"
    nrows = min((len(buf) - data) // ROW, int(h1["NAXIS2"]))
    kept, rej = [], collections.Counter()
    for r in range(nrows):
        if len(kept) == N_KEEP:
            break
        row = buf[data + r * ROW:data + (r + 1) * ROW]
        g = lambda name, n=2: row[cols[name][0]:cols[name][0] + n]  # noqa: E731
        mode = g("PULSEREC_MODE", 1)[0]
        rlen = be16(g("RECORD_LEN"))[0]
        ewl = be16(g("EXP_WORD_LEN"))[0]
        err = be16(g("ERR_CNT"))[0] + 32768
        it = g("ITYPE", 1)[0]
        pr = be16(g("PULSEREC", 2 * NVAL))
        if mode != 0:
            rej["pulserec_mode"] += 1
        elif rlen != 1024:
            rej["record_len"] += 1
        elif ewl != NVAL:
            rej["exp_word_len"] += 1
        elif err != 0:
            rej["err_cnt"] += 1
        elif it not in ITYPE:
            rej["itype"] += 1
        elif min(pr) == max(pr):
            rej["constant"] += 1
        else:
            le = array.array("h", pr)
            if sys.byteorder != "little":
                le.byteswap()
            kept.append((r, ITYPE[it], g("PIXEL", 1)[0], le.tobytes(), min(pr), max(pr)))
    return kept, dict(rej)


def main() -> int:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
        return 1
    ser = series[0]
    dl = root / "downloads" / DATASET_ID
    # SHA256SUMS of the prefixes
    sums = dict(reversed(l.split("  ", 1)) for l in (dl / "SHA256SUMS").read_text().splitlines() if l.strip())
    sources = [l.split("\t") for l in (recipe / "sources.tsv").read_text().splitlines()[1:] if l.strip()]
    if len(sources) != 60 or len({s[0] for s in sources}) != 60:
        fail("sources.tsv must pin 60 distinct observations")
    idx = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_path = {r["sample_path"]: r for r in idx}
    if len(by_path) != len(idx):
        fail("duplicate sample_path in index")
    sel = {l.split("\t")[0]: l.split("\t") for l in
           (root / "filtered" / DATASET_ID / "selection.tsv").read_text().splitlines()[1:]}
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = {str(p.relative_to(root)) for p in sdir.rglob("*") if p.is_file()}

    expected_paths = set()
    hist = collections.Counter()
    digests = set()
    total_bytes = 0
    for obsid, _op, fname, _size, _lm in sources:
        path = dl / f"{obsid}_pxpr_prefix.evt.gz"
        if hashlib.sha256(path.read_bytes()).hexdigest() != sums.get(path.name):
            fail(f"{obsid}: prefix sha256 != SHA256SUMS")
        try:
            kept, rej = rederive(path, obsid)
        except (AssertionError, ValueError, KeyError) as exc:
            fail(f"{obsid}: re-derivation error {exc}")
            continue
        if len(kept) != N_KEEP:
            fail(f"{obsid}: re-derived {len(kept)} rows != {N_KEEP}")
        cat = hashlib.sha256()
        for r, it, pix, le, mn, mx in kept:
            sp = f"samples/{DATASET_ID}/{SERIES_ID}/{obsid}/{obsid}_r{r:07d}.i16"
            expected_paths.add(sp)
            cat.update(le)
            disk = root / sp
            if not disk.is_file() or disk.read_bytes() != le:
                fail(f"{sp}: sample bytes differ from re-derivation")
                continue
            row = by_path.get(sp)
            want = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, numeric_kind="int", bit_width=16,
                        endianness="little", element_size_bytes=2, sample_size_bytes=2 * NVAL,
                        value_count=NVAL, obsid=obsid, source_row=r, itype=it, pixel=pix, min=mn, max=mx,
                        sha256=hashlib.sha256(le).hexdigest())
            if row is None or any(row.get(k) != v for k, v in want.items()):
                fail(f"{sp}: index row mismatch")
            d = hashlib.sha256(le).digest()
            if d in digests:
                fail(f"{sp}: duplicate sample content")
            digests.add(d)
            hist.update(array.array("h", le))
            total_bytes += len(le)
        s = sel.get(obsid)
        if s is None or s[-1] != cat.hexdigest() or s[4] != str(len(kept)) or json.loads(s[7]) != rej:
            fail(f"{obsid}: selection.tsv mismatch")
    if on_disk != expected_paths or set(by_path) != expected_paths:
        fail(f"sample set mismatch: disk={len(on_disk)} index={len(by_path)} expected={len(expected_paths)}")

    n = len(expected_paths)
    nvals = sum(hist.values())
    if ser["sample_count"] != n or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {n}/{total_bytes}")
    if nvals < 10_000 or total_bytes > 1_000_000_000:
        fail("floor/cap")
    mode_val, mode_cnt = hist.most_common(1)[0]
    distinct = len(hist)
    lo, hi = min(hist), max(hist)
    rail = (hist[-8192] + hist[8191]) / nvals
    if distinct < 2000:
        fail(f"only {distinct} distinct values")
    if mode_cnt / nvals > 0.10:
        fail(f"modal value {mode_val} share {mode_cnt / nvals:.3f} > 0.10")
    if lo < -8192 or hi > 8191:
        fail(f"value range {lo}..{hi} outside 14-bit signed ADC range")
    print(f"samples={n} values={nvals} bytes={total_bytes} distinct={distinct} range={lo}..{hi} "
          f"mode={mode_val} share={mode_cnt / nvals:.4f} rail_share={rail:.4f}")
    if failures:
        print(f"VERIFY FAILED ({len(failures)} problems)")
        return 1
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
