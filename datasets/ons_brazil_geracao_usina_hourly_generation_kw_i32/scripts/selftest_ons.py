"""Synthetic self-test of the ONS layer (no network, no data files).

Writes a small parquet with the exact GERACAO_USINA-2 layout (12 OPTIONAL
columns, din_instante INT96, the rest BYTE_ARRAY; dictionary page, then an
RLE_DICTIONARY v1 page and a PLAIN fallback v1 page per column; snappy) and
checks that:
  * ons_pq decodes INT96 instants and strings exactly,
  * ons_build.build_month and ons_verify.derive_month_parquet both produce
    the expected kW values (PQU_* groups and TIPO III plants excluded, empty
    values dropped, TIPO III rows counted),
  * the two decimal parsers agree and reject off-lattice / malformed text,
  * build_month rejects a month containing an off-lattice value or an
    unknown cod_modalidadeoperacao.
Run: python3 -I scripts/selftest_ons.py
"""

from __future__ import annotations

import datetime
import os
import random
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ons_build  # noqa: E402
import ons_pq  # noqa: E402
import ons_verify  # noqa: E402
from selftest_minipq import W, page, plain_ba, rle_bitpacked, rle_run, snappy_literal_block  # noqa: E402


def encode_column(values, ptype):
    """Dictionary page + dict-index page (first half) + PLAIN page (second half)."""
    def plain(vs):
        return b"".join(vs) if ptype == 3 else plain_ba(vs)

    half = len(values) // 2
    dict_vals = []
    for v in values[:half]:
        if v is not None and v not in dict_vals:
            dict_vals.append(v)
    out = bytearray()
    raw = plain(dict_vals)
    dict_page = page(2, len(raw), snappy_literal_block(raw), 7, [(1, 5, len(dict_vals)), (2, 5, 0)])
    out += dict_page
    data_rel = len(out)
    a = values[:half]
    defs = [0 if v is None else 1 for v in a]
    idx = [dict_vals.index(v) for v in a if v is not None]
    bw = max(1, (len(dict_vals) - 1).bit_length())
    vals = bytes([bw]) + rle_run(idx[0], 1, bw) + rle_bitpacked(idx[1:], bw)
    dlev = rle_bitpacked(defs, 1)
    raw = struct.pack("<I", len(dlev)) + dlev + vals
    out += page(0, len(raw), snappy_literal_block(raw), 5, [(1, 5, len(a)), (2, 5, 8), (3, 5, 3), (4, 5, 3)])
    b = values[half:]
    defs = [0 if v is None else 1 for v in b]
    dlev = rle_run(1, len(defs), 1) if all(defs) else rle_bitpacked(defs, 1)
    raw = struct.pack("<I", len(dlev)) + dlev + plain([v for v in b if v is not None])
    out += page(0, len(raw), snappy_literal_block(raw), 5, [(1, 5, len(b)), (2, 5, 0), (3, 5, 3), (4, 5, 3)])
    return bytes(out), data_rel


def write_parquet(path, columns):
    """columns: list of (name, ptype, values)."""
    body = bytearray(b"PAR1")
    chunks = []
    nrows = len(columns[0][2])
    for name, ptype, values in columns:
        enc, data_rel = encode_column(values, ptype)
        off = len(body)
        body += enc
        chunks.append([(2, 6, off), (3, 12, [
            (1, 5, ptype), (2, 9, (5, [2, 0, 3])), (3, 9, (8, [name.encode()])), (4, 5, 1),
            (5, 6, nrows), (6, 6, len(enc)), (7, 6, len(enc)), (9, 6, off + data_rel), (11, 6, off),
        ])])
    schema = [[(4, 8, b"schema"), (5, 5, len(columns))]]
    schema += [[(1, 5, ptype), (3, 5, 1), (4, 8, name.encode())] for name, ptype, _ in columns]
    meta = W.struct([
        (1, 5, 1),
        (2, 9, (12, schema)),
        (3, 6, nrows),
        (4, 9, (12, [[(1, 9, (12, chunks)), (2, 6, len(body)), (3, 6, nrows)]])),
        (6, 8, b"parquet-cpp-arrow version 5.0.0 (selftest)"),
    ])
    body += meta + struct.pack("<I", len(meta)) + b"PAR1"
    with open(path, "wb") as fh:
        fh.write(body)


def synthetic_month(bad_value=False, bad_modality=False):
    rng = random.Random(7)
    plants = [  # (modality, id_ons)
        (b"TIPO I", b"RSUHQJ"),
        (b"Conjunto de Usinas", b"CJU_BAABL"),
        (b"Pequenas Usinas (MMGD)", b"PQU_ACRAC_GD"),
        (b"TIPO II-B", b"RJUHAT"),
        (b"Pequenas Usinas (Tipo III)", b"PQU_ALPEAL_H"),
        (b"TIPO III", b"MGUSAN"),  # unsupervised plant: forecast, excluded
        (b"TIPO II-A", b"BAUTCF"),
    ]
    if bad_modality:
        plants[5] = (b"TIPO IV", b"BAUTCF")
    hours = ons_pq.month_hours(2023, 2)
    rows = []
    expected = []
    for h, dt in enumerate(hours):
        for p, (mod, ido) in enumerate(plants):
            r = rng.random()
            if p == 3:
                text = b""  # whole plant-month unpublished
            elif r < 0.25:
                text = b"0E-8"
            else:
                kw = rng.randrange(0, 9_000_000)
                text = b"%d.%03d00000" % (kw // 1000, kw % 1000)
            if bad_value and h == 300 and p == 0:
                text = b"12.34560000"
            if not ido.startswith(b"PQU_") and mod != b"TIPO III" and text:
                expected.append(0 if text == b"0E-8" else int(text.replace(b".", b"")) // 100000)
            rows.append((ons_pq.datetime_to_int96(dt), mod, ido, text))
    cols = []
    for name in ons_pq.EXPECTED_COLUMNS:
        if name == "din_instante":
            cols.append((name, 3, [r[0] for r in rows]))
        elif name == "cod_modalidadeoperacao":
            cols.append((name, 6, [r[1] for r in rows]))
        elif name == "id_ons":
            cols.append((name, 6, [r[2] for r in rows]))
        elif name == "val_geracao":
            cols.append((name, 6, [r[3] for r in rows]))
        else:
            cols.append((name, 6, [b"x" for _ in rows]))
    return cols, rows, expected


def test_parsers():
    good = {"0E-8": 0, "-0E-8": 0, "185.99600000": 185996, "6057.35500000": 6057355, "1.5E+3": 1500000, "7": 7000, "0.001": 1, "-2.50000000": -2500}
    for text, kw in good.items():
        assert ons_build.to_kw(text.encode()) == kw, text
        assert ons_verify.kw_from_text(text) == kw, text
    for text in ["1.23456", "NaN", "1_0.0", " 1.0", "", "1.", ".5", "1E", "0.0001"]:
        for fn in (lambda t: ons_build.to_kw(t.encode()), ons_verify.kw_from_text):
            try:
                fn(text)
            except (ValueError, ArithmeticError):
                pass
            else:
                raise AssertionError(f"accepted {text!r}")
    print("decimal parsers ok")


def test_month():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "m.parquet")
        cols, rows, expected = synthetic_month()
        write_parquet(path, cols)
        fh, info, c = ons_pq.open_month(path)
        stamps = list(ons_pq.iter_int96_column(fh, c["din_instante"]))
        assert [ons_pq.int96_to_datetime(s) for s in stamps] == [ons_pq.int96_to_datetime(r[0]) for r in rows]
        assert ons_pq.int96_to_datetime(stamps[0]) == datetime.datetime(2023, 2, 1)
        assert ons_pq.read_strings(fh, c["val_geracao"]) == [r[3] for r in rows]
        fh.close()
        got, stats = ons_build.build_month(path, "2023_02", min_values=100, min_distinct=100)
        assert list(got) == expected, "build values differ"
        assert stats["excluded_group_rows"] == 2 * 672 and stats["missing_rows"] == 672, stats
        assert stats["excluded_tipo3_rows"] == 672, stats
        vgot, vt3 = ons_verify.derive_month_parquet(path)
        assert list(vgot) == expected, "verify values differ"
        assert vt3 == 672, vt3
        try:
            ons_build.build_month(path, "2023_03", min_values=100, min_distinct=100)
        except ons_build.BuildError:
            pass
        else:
            raise AssertionError("wrong month accepted")
        cols, _, _ = synthetic_month(bad_modality=True)
        write_parquet(path, cols)
        try:
            ons_build.build_month(path, "2023_02", min_values=100, min_distinct=100)
        except ons_build.BuildError as exc:
            assert "unknown cod_modalidadeoperacao" in str(exc), exc
        else:
            raise AssertionError("unknown modality accepted")
        cols, _, _ = synthetic_month(bad_value=True)
        write_parquet(path, cols)
        try:
            ons_build.build_month(path, "2023_02", min_values=100, min_distinct=100)
        except ons_build.OffLatticeError:
            pass
        else:
            raise AssertionError("off-lattice month accepted")
        try:
            ons_verify.derive_month_parquet(path)
        except ons_verify.OffLatticeError:
            pass
        else:
            raise AssertionError("verify accepted off-lattice month")
        print(f"synthetic month ok rows={len(rows)} kept={len(expected)}")


if __name__ == "__main__":
    test_parsers()
    test_month()
    print("selftest_ons ok")
