#!/usr/bin/env python3
"""DESI DR1 redrock-*.fits REDSHIFTS.COEFF extractor (pure standard library).

Commands:
  selftest                       parse a synthetic FITS file and check bit-exact output
  validate --path F --healpix H --sha256sum S
                                 check a downloaded redrock file against the
                                 per-directory sha256sum file and its structure
  build --pins P --download-dir D --data-root R --dataset-id ID --series-id S
                                 emit one little-endian float64 sample per file

The FITS layout is never hard-coded: every file's REDSHIFTS header is parsed,
the TFORMn widths are summed to locate COEFF, and NAXIS1 must equal the sum.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

BLOCK = 2880
CARD = 80
TFORM_WIDTH = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8, "C": 8, "M": 16, "P": 8, "Q": 16}
# Redrock template slot usage per spectral class (NCOEFF), redrock 0.17 / templates 0.8.
# STAR fits use 5 slots except the cataclysmic-variable template (SUBTYPE CV),
# which has 3 basis vectors (observed in DR1: 33 of 2,000 pinned files).
CLASS_NCOEFF = {"GALAXY": 10, "QSO": 4, "STAR": 5}
SUBTYPE_NCOEFF = {("STAR", "CV"): 3}


def expected_ncoeff(spectype: str, subtype: str) -> int:
    return SUBTYPE_NCOEFF.get((spectype, subtype), CLASS_NCOEFF[spectype])
NCOEFF_SLOTS = 10


class FitsError(Exception):
    pass


def parse_header(buf: bytes, start: int) -> tuple[dict, list[str], int]:
    """Parse one FITS header starting at `start`; return (cards, keys order, header end offset)."""
    cards: dict[str, str] = {}
    order: list[str] = []
    pos = start
    while True:
        if pos + BLOCK > len(buf):
            raise FitsError(f"truncated header at offset {start}")
        block = buf[pos:pos + BLOCK]
        pos += BLOCK
        for i in range(0, BLOCK, CARD):
            card = block[i:i + CARD]
            try:
                text = card.decode("ascii")
            except UnicodeDecodeError as exc:
                raise FitsError(f"non-ASCII header card at offset {pos - BLOCK + i}") from exc
            key = text[:8].rstrip()
            if key == "END":
                return cards, order, pos
            if text[8:10] != "= ":
                continue
            value = text[10:]
            value = value.strip()
            if value.startswith("'"):
                m = re.match(r"'((?:[^']|'')*)'", value)
                if not m:
                    raise FitsError(f"bad string card {key}")
                value = "'" + m.group(1).replace("''", "'").rstrip() + "'"
            else:
                value = value.split("/", 1)[0].strip()
            if key in cards:
                raise FitsError(f"duplicate card {key}")
            cards[key] = value
            order.append(key)


def card_int(cards: dict, key: str) -> int:
    if key not in cards:
        raise FitsError(f"missing card {key}")
    return int(cards[key])


def card_str(cards: dict, key: str) -> str:
    if key not in cards:
        raise FitsError(f"missing card {key}")
    v = cards[key]
    if not (v.startswith("'") and v.endswith("'")):
        raise FitsError(f"card {key} is not a string: {v}")
    return v[1:-1].strip()


def padded(n: int) -> int:
    return (n + BLOCK - 1) // BLOCK * BLOCK


def table_columns(cards: dict) -> tuple[list[dict], int]:
    nfields = card_int(cards, "TFIELDS")
    cols = []
    offset = 0
    for i in range(1, nfields + 1):
        name = card_str(cards, f"TTYPE{i}")
        form = card_str(cards, f"TFORM{i}")
        m = re.fullmatch(r"(\d*)([LXBIJKAEDCMPQ])(.*)", form)
        if not m:
            raise FitsError(f"unsupported TFORM{i}={form!r}")
        repeat = int(m.group(1)) if m.group(1) else 1
        code = m.group(2)
        if code == "X":
            width = (repeat + 7) // 8
        elif code in "PQ":
            raise FitsError(f"variable-length column {name} not supported")
        else:
            width = repeat * TFORM_WIDTH[code]
        cols.append({"index": i, "name": name, "form": form, "repeat": repeat, "code": code, "offset": offset, "width": width})
        offset += width
    return cols, offset


def parse_redrock(buf: bytes) -> dict:
    """Locate the REDSHIFTS table of a redrock file and walk every HDU to the end of file."""
    prim, _, pend = parse_header(buf, 0)
    if prim.get("SIMPLE") != "T":
        raise FitsError("not a FITS primary header")
    if card_int(prim, "NAXIS") != 0:
        raise FitsError("primary HDU unexpectedly has data")
    hdr, _, hend = parse_header(buf, pend)
    if card_str(hdr, "XTENSION") != "BINTABLE":
        raise FitsError("HDU1 is not a BINTABLE")
    if card_str(hdr, "EXTNAME") != "REDSHIFTS":
        raise FitsError(f"HDU1 EXTNAME={hdr.get('EXTNAME')} (expected REDSHIFTS)")
    if card_int(hdr, "BITPIX") != 8 or card_int(hdr, "NAXIS") != 2:
        raise FitsError("REDSHIFTS BITPIX/NAXIS unexpected")
    if card_int(hdr, "PCOUNT") != 0 or card_int(hdr, "GCOUNT") != 1:
        raise FitsError("REDSHIFTS PCOUNT/GCOUNT unexpected")
    naxis1 = card_int(hdr, "NAXIS1")
    naxis2 = card_int(hdr, "NAXIS2")
    cols, rowlen = table_columns(hdr)
    if rowlen != naxis1:
        raise FitsError(f"sum of TFORM widths {rowlen} != NAXIS1 {naxis1}")
    by_name = {c["name"]: c for c in cols}
    for name in ("COEFF", "SPECTYPE", "SUBTYPE", "NCOEFF", "ZWARN", "TARGETID"):
        if name not in by_name:
            raise FitsError(f"REDSHIFTS lacks column {name}")
    coeff = by_name["COEFF"]
    if coeff["form"] != "10D":
        raise FitsError(f"COEFF TFORM={coeff['form']!r} (expected 10D)")
    if by_name["NCOEFF"]["form"] != "K" or by_name["ZWARN"]["form"] != "K" or by_name["TARGETID"]["form"] != "K":
        raise FitsError("NCOEFF/ZWARN/TARGETID are not K columns")
    if by_name["SPECTYPE"]["code"] != "A" or by_name["SUBTYPE"]["code"] != "A":
        raise FitsError("SPECTYPE/SUBTYPE is not a character column")
    data_start = hend
    data_bytes = naxis1 * naxis2
    if data_start + padded(data_bytes) > len(buf):
        raise FitsError("REDSHIFTS data unit truncated")
    # Walk remaining HDUs so a truncated or padded-wrong file is rejected.
    pos = data_start + padded(data_bytes)
    extnames = ["REDSHIFTS"]
    while pos < len(buf):
        h, _, e = parse_header(buf, pos)
        if "XTENSION" not in h:
            raise FitsError(f"garbage after HDU at offset {pos}")
        size = abs(card_int(h, "BITPIX")) // 8 * card_int(h, "GCOUNT") * (card_int(h, "PCOUNT") + _naxis_product(h))
        extnames.append(card_str(h, "EXTNAME") if "EXTNAME" in h else "")
        pos = e + padded(size)
    if pos != len(buf):
        raise FitsError(f"file length {len(buf)} != end of last HDU {pos}")
    return {
        "primary": prim,
        "header": hdr,
        "naxis1": naxis1,
        "naxis2": naxis2,
        "data_start": data_start,
        "columns": by_name,
        "extnames": extnames,
    }


def _naxis_product(h: dict) -> int:
    n = card_int(h, "NAXIS")
    if n == 0:
        return 0
    p = 1
    for i in range(1, n + 1):
        p *= card_int(h, f"NAXIS{i}")
    return p


def extract(buf: bytes, info: dict) -> dict:
    """Return little-endian float64 COEFF bytes (rows x 10) plus per-row checks and stats."""
    cols = info["columns"]
    n1, n2, d0 = info["naxis1"], info["naxis2"], info["data_start"]
    co = cols["COEFF"]["offset"]
    so, sw = cols["SPECTYPE"]["offset"], cols["SPECTYPE"]["width"]
    uo, uw = cols["SUBTYPE"]["offset"], cols["SUBTYPE"]["width"]
    no = cols["NCOEFF"]["offset"]
    zo = cols["ZWARN"]["offset"]
    unpack_coeff = struct.Struct(">10d").unpack_from
    pack_le = struct.Struct("<10d").pack
    out = bytearray()
    stats = {"rows": n2, "classes": {}, "subtype_ncoeff": {}, "zero_values": 0, "all_zero_rows": 0, "zwarn_nonzero_rows": 0, "padding_violations": 0}
    vmin = math.inf
    vmax = -math.inf
    for r in range(n2):
        base = d0 + r * n1
        vals = unpack_coeff(buf, base + co)
        spectype = buf[base + so:base + so + sw].decode("ascii").rstrip(" \x00")
        subtype = buf[base + uo:base + uo + uw].decode("ascii").rstrip(" \x00")
        ncoeff = struct.unpack_from(">q", buf, base + no)[0]
        zwarn = struct.unpack_from(">q", buf, base + zo)[0]
        if spectype not in CLASS_NCOEFF:
            raise FitsError(f"row {r}: unexpected SPECTYPE {spectype!r}")
        want_nc = expected_ncoeff(spectype, subtype)
        if ncoeff != want_nc:
            raise FitsError(f"row {r}: NCOEFF {ncoeff} != {want_nc} for {spectype}/{subtype}")
        key = f"{spectype}/{subtype}:{ncoeff}"
        stats["subtype_ncoeff"][key] = stats["subtype_ncoeff"].get(key, 0) + 1
        for v in vals:
            if not math.isfinite(v):
                raise FitsError(f"row {r}: non-finite COEFF")
        if any(v != 0.0 for v in vals[ncoeff:]):
            stats["padding_violations"] += 1
        z = sum(1 for v in vals if v == 0.0)
        stats["zero_values"] += z
        if z == NCOEFF_SLOTS:
            stats["all_zero_rows"] += 1
        if zwarn != 0:
            stats["zwarn_nonzero_rows"] += 1
        stats["classes"][spectype] = stats["classes"].get(spectype, 0) + 1
        vmin = min(vmin, *vals)
        vmax = max(vmax, *vals)
        out += pack_le(*vals)
    stats["min"] = vmin
    stats["max"] = vmax
    return {"bytes": bytes(out), "stats": stats}


def read_sha256sum(path: Path, name: str) -> str:
    found = None
    for line in path.read_text(encoding="ascii").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            if not re.fullmatch(r"[0-9a-f]{64}", parts[0]):
                raise FitsError(f"bad digest line in {path}")
            found = parts[0]
    if not found:
        raise FitsError(f"{name} not listed in {path}")
    return found


def validate(path: Path, healpix: int, sha_path: Path) -> dict:
    data = path.read_bytes()
    want = read_sha256sum(sha_path, path.name)
    got = hashlib.sha256(data).hexdigest()
    if got != want:
        raise FitsError(f"{path.name}: sha256 {got} != published {want}")
    info = parse_redrock(data)
    prim = info["primary"]
    if card_int(prim, "HPXPIXEL") != healpix or card_str(prim, "SURVEY") != "main" or card_str(prim, "PROGRAM") != "dark":
        raise FitsError(f"{path.name}: primary header HPXPIXEL/SURVEY/PROGRAM mismatch")
    if card_int(prim, "HPXNSIDE") != 64:
        raise FitsError(f"{path.name}: HPXNSIDE != 64")
    if not card_str(prim, "RRVER").startswith("0.17"):
        raise FitsError(f"{path.name}: unexpected redrock version {prim.get('RRVER')}")
    res = extract(data, info)
    if info["naxis2"] < 1:
        raise FitsError(f"{path.name}: empty REDSHIFTS table")
    if res["stats"]["padding_violations"]:
        raise FitsError(f"{path.name}: {res['stats']['padding_violations']} rows have nonzero COEFF beyond NCOEFF")
    return {"sha256": got, "rows": info["naxis2"], "naxis1": info["naxis1"], "rrver": card_str(prim, "RRVER")}


def validate_all(pins_path: Path, download_dir: Path) -> int:
    """Validate every pinned file; delete invalid ones so a re-run refetches them."""
    pins = [line.split("\t") for line in pins_path.read_text().splitlines()[1:] if line.strip()]
    bad = []
    lines = ["healpix\tgroup\tfile_bytes\tsha256\trows"]
    total = 0
    rows = 0
    for hp_s, grp_s in pins:
        d = download_dir / grp_s
        f = d / f"redrock-main-dark-{hp_s}.fits"
        s = d / f"redux_iron_healpix_main_dark_{grp_s}_{hp_s}.sha256sum"
        try:
            if not f.is_file() or not s.is_file():
                raise FitsError("missing file")
            r = validate(f, int(hp_s), s)
        except (FitsError, OSError, ValueError) as exc:
            bad.append((hp_s, str(exc)))
            for p in (f, s):
                if p.exists():
                    p.unlink()
            continue
        size = f.stat().st_size
        total += size
        rows += r["rows"]
        lines.append(f"{hp_s}\t{grp_s}\t{size}\t{r['sha256']}\t{r['rows']}")
    for hp_s, why in bad[:50]:
        print(f"invalid healpix={hp_s}: {why}", file=sys.stderr)
    if bad:
        print(f"FATAL: {len(bad)} of {len(pins)} files invalid or missing (deleted; re-run download.sh)", file=sys.stderr)
        return 1
    (download_dir / "validated.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated files={len(pins)} bytes={total} rows={rows}")
    return 0


# ---------------------------------------------------------------- selftest

def _card(key: str, value) -> bytes:
    if isinstance(value, str) and value != "T":
        v = "'" + value.ljust(8) + "'"
        text = f"{key:<8}= {v:<20}"
    else:
        text = f"{key:<8}= {str(value):>20}"
    return text.ljust(CARD).encode("ascii")


def _header(cards: list[tuple[str, object]]) -> bytes:
    raw = b"".join(_card(k, v) for k, v in cards) + b"END".ljust(CARD)
    return raw + b" " * (padded(len(raw)) - len(raw))


def synthetic_file(rows: list[tuple]) -> bytes:
    prim = _header([("SIMPLE", "T"), ("BITPIX", 8), ("NAXIS", 0), ("EXTEND", "T"), ("RRVER", "0.17.0"),
                    ("HPXPIXEL", 4242), ("HPXNSIDE", 64), ("SURVEY", "main"), ("PROGRAM", "dark")])
    fields = [("TARGETID", "K"), ("Z", "D"), ("ZERR", "D"), ("ZWARN", "K"), ("CHI2", "D"), ("COEFF", "10D"),
              ("NPIXELS", "K"), ("SPECTYPE", "6A"), ("SUBTYPE", "20A"), ("NCOEFF", "K"), ("DELTACHI2", "D")]
    cards = [("XTENSION", "BINTABLE"), ("BITPIX", 8), ("NAXIS", 2), ("NAXIS1", 170), ("NAXIS2", len(rows)),
             ("PCOUNT", 0), ("GCOUNT", 1), ("TFIELDS", len(fields))]
    for i, (n, f) in enumerate(fields, 1):
        cards += [(f"TTYPE{i}", n), (f"TFORM{i}", f)]
    cards.append(("EXTNAME", "REDSHIFTS"))
    data = bytearray()
    for row in rows:
        tid, coeff, spectype, ncoeff = row[:4]
        subtype = row[4] if len(row) > 4 else ""
        data += struct.pack(">qddqd", tid, 1.5, 1e-4, 0, 1234.5)
        data += struct.pack(">10d", *coeff)
        data += struct.pack(">q", 7000) + spectype.ljust(6).encode() + subtype.ljust(20).encode()
        data += struct.pack(">qd", ncoeff, 99.0)
    data = bytes(data) + b"\0" * (padded(len(data)) - len(data))
    # A trailing image HDU (BITPIX -32, 3x2) to exercise the HDU walk.
    img = _header([("XTENSION", "IMAGE"), ("BITPIX", -32), ("NAXIS", 2), ("NAXIS1", 3), ("NAXIS2", 2),
                   ("PCOUNT", 0), ("GCOUNT", 1), ("EXTNAME", "EXTRA")])
    imgdata = struct.pack(">6f", *range(6))
    imgdata += b"\0" * (padded(len(imgdata)) - len(imgdata))
    return prim + _header(cards) + data + img + imgdata


def selftest() -> None:
    rows = [
        (1, [34.6068, 20.9127, -4.41397, 1e-3, -2.5e2, 5.0, 6.0, -7.0, 8.0, 9.25], "GALAXY", 10),
        (2, [0.738842, -51.9385, -1.82337, 26.0169] + [0.0] * 6, "QSO", 4),
        (3, [3722.01, 551.217, -196.854, -109.241, 87.0934] + [0.0] * 5, "STAR", 5),
        (4, [0.0] * 10, "GALAXY", 10),
        (5, [12.5, -3.25, 0.125] + [0.0] * 7, "STAR", 3, "CV"),
    ]
    buf = synthetic_file(rows)
    info = parse_redrock(buf)
    assert info["naxis1"] == 170 and info["naxis2"] == 5, info
    assert info["columns"]["COEFF"]["offset"] == 40, info["columns"]["COEFF"]
    assert info["extnames"] == ["REDSHIFTS", "EXTRA"], info["extnames"]
    res = extract(buf, info)
    expect = b"".join(struct.pack("<10d", *r[1]) for r in rows)
    assert res["bytes"] == expect, "COEFF bytes mismatch"
    st = res["stats"]
    assert st["zero_values"] == 0 + 6 + 5 + 10 + 7 and st["all_zero_rows"] == 1, st
    assert st["classes"] == {"GALAXY": 2, "QSO": 1, "STAR": 2}, st
    assert st["padding_violations"] == 0
    # Negative tests: truncated file, wrong COEFF form, padding violation.
    for bad, why in ((buf[:-BLOCK], "truncated"), (buf.replace(b"'10D     '", b"'9D      '"), "form")):
        try:
            parse_redrock(bad)
        except FitsError:
            pass
        else:
            raise AssertionError(f"selftest: {why} not rejected")
    for bad_rows in ([(8, [1.0, 2.0, 3.0] + [0.0] * 7, "STAR", 3, "G")], [(8, [1.0] * 5 + [0.0] * 5, "STAR", 5, "CV")]):
        bad_nc = synthetic_file(bad_rows)
        try:
            extract(bad_nc, parse_redrock(bad_nc))
        except FitsError:
            pass
        else:
            raise AssertionError("selftest: wrong STAR subtype NCOEFF not rejected")
    badrow = synthetic_file([(9, [1.0, 2.0, 3.0, 4.0, 5.0] + [0.0] * 5, "QSO", 4)])
    assert extract(badrow, parse_redrock(badrow))["stats"]["padding_violations"] == 1
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "redrock-main-dark-4242.fits"
        p.write_bytes(buf)
        s = Path(td) / "x.sha256sum"
        s.write_text(hashlib.sha256(buf).hexdigest() + "  redrock-main-dark-4242.fits\n")
        assert validate(p, 4242, s)["rows"] == 5
    print("selftest_ok")


# ---------------------------------------------------------------- build

def build(args) -> None:
    pins = [line.split("\t") for line in Path(args.pins).read_text().splitlines()[1:] if line.strip()]
    dl = Path(args.download_dir)
    root = Path(args.data_root)
    rel_dir = Path("samples") / args.dataset_id / args.series_id
    out_dir = root / rel_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    index_dir = root / "index" / args.dataset_id
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir = root / "filtered" / args.dataset_id
    filt_dir.mkdir(parents=True, exist_ok=True)
    rows_out = []
    tot = {"samples": 0, "values": 0, "bytes": 0, "zero_values": 0, "all_zero_rows": 0, "rows": 0, "classes": {}, "subtype_ncoeff": {}, "zwarn_nonzero_rows": 0}
    for hp_s, grp_s in pins:
        hp = int(hp_s)
        src = dl / grp_s / f"redrock-main-dark-{hp}.fits"
        data = src.read_bytes()
        info = parse_redrock(data)
        if card_int(info["primary"], "HPXPIXEL") != hp:
            raise FitsError(f"{src}: HPXPIXEL mismatch")
        res = extract(data, info)
        st = res["stats"]
        if st["padding_violations"]:
            raise FitsError(f"{src}: COEFF padding violations")
        values = st["rows"] * NCOEFF_SLOTS
        if st["zero_values"] == values:
            raise FitsError(f"{src}: COEFF all zero")
        if st["all_zero_rows"] * 2 > st["rows"]:
            raise FitsError(f"{src}: more than 50% all-zero COEFF rows")
        if st["min"] == st["max"]:
            raise FitsError(f"{src}: constant COEFF")
        name = f"redrock-main-dark-{hp}.coeff.f64le.bin"
        tmp = out_dir / (name + ".tmp")
        tmp.write_bytes(res["bytes"])
        os.replace(tmp, out_dir / name)
        rows_out.append({
            "dataset_id": args.dataset_id,
            "series_id": args.series_id,
            "sample_path": str(rel_dir / name),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(res["bytes"]),
            "value_count": values,
            "shape": [st["rows"], NCOEFF_SLOTS],
            "healpix": hp,
            "healpix_group": int(grp_s),
            "source_file": f"{grp_s}/{hp}/redrock-main-dark-{hp}.fits",
            "rows": st["rows"],
            "class_rows": st["classes"],
            "zero_values": st["zero_values"],
            "all_zero_rows": st["all_zero_rows"],
            "zwarn_nonzero_rows": st["zwarn_nonzero_rows"],
            "min": st["min"],
            "max": st["max"],
            "sha256": hashlib.sha256(res["bytes"]).hexdigest(),
        })
        tot["samples"] += 1
        tot["values"] += values
        tot["bytes"] += len(res["bytes"])
        tot["zero_values"] += st["zero_values"]
        tot["all_zero_rows"] += st["all_zero_rows"]
        tot["zwarn_nonzero_rows"] += st["zwarn_nonzero_rows"]
        tot["rows"] += st["rows"]
        for k, v in st["classes"].items():
            tot["classes"][k] = tot["classes"].get(k, 0) + v
        for k, v in st["subtype_ncoeff"].items():
            tot["subtype_ncoeff"][k] = tot["subtype_ncoeff"].get(k, 0) + v
    keep = {r["sample_path"].rsplit("/", 1)[1] for r in rows_out}
    for stale in out_dir.iterdir():
        if stale.name not in keep:
            stale.unlink()
    tmp_index = index_dir / "samples.jsonl.tmp"
    with tmp_index.open("w") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(tmp_index, index_dir / "samples.jsonl")
    vc = sorted(r["value_count"] for r in rows_out)
    tot["median_values"] = vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2
    tot["min_values"], tot["max_values"] = vc[0], vc[-1]
    tot["zero_fraction"] = tot["zero_values"] / tot["values"]
    (filt_dir / "ingest_stats.json").write_text(json.dumps(tot, indent=2, sort_keys=True) + "\n")
    if tot["zero_fraction"] >= 0.5:
        raise FitsError(f"overall exact-zero share {tot['zero_fraction']:.3f} too high")
    print(json.dumps(tot, sort_keys=True))


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    v = sub.add_parser("validate")
    v.add_argument("--path", required=True)
    v.add_argument("--healpix", type=int, required=True)
    v.add_argument("--sha256sum", required=True)
    va = sub.add_parser("validate-all")
    va.add_argument("--pins", required=True)
    va.add_argument("--download-dir", required=True)
    b = sub.add_parser("build")
    for k in ("--pins", "--download-dir", "--data-root", "--dataset-id", "--series-id"):
        b.add_argument(k, required=True)
    args = ap.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
        elif args.cmd == "validate-all":
            return validate_all(Path(args.pins), Path(args.download_dir))
        elif args.cmd == "validate":
            print(json.dumps(validate(Path(args.path), args.healpix, Path(args.sha256sum)), sort_keys=True))
        else:
            build(args)
    except FitsError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
