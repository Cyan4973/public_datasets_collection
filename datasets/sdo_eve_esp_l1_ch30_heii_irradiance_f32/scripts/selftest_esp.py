#!/usr/bin/env python3
"""Synthetic self-test for both ESP CH_30 decoders (build and verify paths).

Writes a small gzip FITS file shaped like an ESP L1 v008 product (empty
primary HDU, 32-column BINTABLE with the real TFORM list, multi-block header)
with known CH_30 values including -1.0 fill and a NaN with payload, then
checks that esp_ch30.parse_esp_file and verify_esp.decode both return exactly
the expected little-endian float32 bytes, that the statistics are right, and
that a wrong column unit or name is rejected.
"""
from __future__ import annotations

import datetime
import gzip
import os
import random
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import esp_ch30  # noqa: E402
import verify_esp  # noqa: E402

TFORMS = ["E"] * 20 + ["I", "E", "I", "J", "D", "E", "E", "E", "E", "B", "B", "D"]
NAMES = ["Q_0", "Q_1", "Q_2", "Q_3", "QD", "CH_18", "CH_26", "CH_30", "CH_36", "CH_D",
         "Q_0_PREC", "Q_1_PREC", "Q_2_PREC", "Q_3_PREC", "QD_PREC", "CH_18_PREC", "CH_26_PREC",
         "CH_30_PREC", "CH_36_PREC", "CH_D_PREC", "FILTER", "CH_TEMP", "YEAR", "DOY", "SOD",
         "EFF_QD", "EFF_CH_26", "EFF_CH_18", "EFF_CH_30", "L1C_FLAGS", "L1NC_FLAGS", "TAI_SECONDS"]


def card(key: str, value: str = "", comment: str = "") -> bytes:
    if key in ("COMMENT", "END"):
        text = f"{key:<8}{value}"
    else:
        text = f"{key:<8}= {value:>20}" + (f" / {comment}" if comment else "")
    return text[:80].ljust(80).encode("ascii")


def sval(s: str) -> str:
    return "'" + s.replace("'", "''").ljust(8) + "'"


def header(cards: list[bytes]) -> bytes:
    data = b"".join(cards) + card("END")
    return data + b" " * (-len(data) % 2880)


def make_fits(date: datetime.date, ch30_bits: list[int], unit: str = "W m^-2", name8: str = "CH_30") -> bytes:
    n = len(ch30_bits)
    doy = date.timetuple().tm_yday
    fn = f"esp_L1_{date.year}{doy:03d}_008.fit"
    prim = header([card("SIMPLE", "T"), card("BITPIX", "8"), card("NAXIS", "0"), card("EXTEND", "T")])
    cards = [card("XTENSION", sval("BINTABLE")), card("BITPIX", "8"), card("NAXIS", "2"),
             card("NAXIS1", "126"), card("NAXIS2", str(n)), card("PCOUNT", "0"), card("GCOUNT", "1"),
             card("TFIELDS", "32"), card("MISSION", "'                     SDO'"),
             card("TELESCOP", "'               SDO/EVE'"), card("INSTRUME", "'                 EVE_ESP'"),
             card("LEVEL", "'                       1'"), card("EXTNAME", sval("ESP_L1")),
             card("DATE_OBS", sval(f"{date.isoformat()}T00:00:00.100Z")), card("CADENCE", "0.25"),
             card("VERSION", "008"), card("FILENAME", sval(fn))]
    for i, nm in enumerate(NAMES, 1):
        cards.append(card(f"TTYPE{i}", sval(name8 if i == 8 else nm)))
        cards.append(card(f"TUNIT{i}", sval(unit if i == 8 else "NA")))
    for i, tf in enumerate(TFORMS, 1):
        cards.append(card(f"TFORM{i}", sval(tf)))
    cards += [card("COMMENT", "padding comment card to force a multi-block header")] * 40
    ext = header(cards)
    rows = []
    rnd = random.Random(7)
    tai0 = 1.7e9
    for r in range(n):
        f20 = [rnd.random() for _ in range(20)]
        rowvals = struct.pack(">20f", *f20)
        rowvals = rowvals[:28] + struct.pack(">I", ch30_bits[r]) + rowvals[32:]
        rowvals += struct.pack(">hfhidffffBBd", 3, 20.0, date.year, doy, r * 0.25, 1.0, 2.0, 3.0, 4.0, 0, 0,
                               tai0 + r * 0.25)
        assert len(rowvals) == 126
        rows.append(rowvals)
    data = b"".join(rows)
    data += b"\x00" * (-len(data) % 2880)
    return gzip.compress(prim + ext + data)


def main() -> None:
    date = datetime.date(2014, 3, 15)
    n = 3000
    bits = []
    for r in range(n):
        if 100 <= r < 160:
            bits.append(0xBF800000)  # fill
        elif r == 500:
            bits.append(0x7FC12345)  # NaN with payload
        else:
            bits.append(struct.unpack(">I", struct.pack(">f", 6.3e-4 + (r % 211) * 1.1e-7))[0])
    expected = struct.pack(f"<{n}I", *bits)
    with tempfile.TemporaryDirectory(prefix="esp_selftest_") as tmp:
        fn = f"esp_L1_{date.year}{date.timetuple().tm_yday:03d}_008.fit.gz"
        path = os.path.join(tmp, fn)
        with open(path, "wb") as fh:
            fh.write(make_fits(date, bits))
        res = esp_ch30.parse_esp_file(esp_ch30.load_gz(path), fn, date)
        assert res["values_le"] == expected, "build decoder mismatch"
        assert res["ch30_offset"] == 28 and res["nrows"] == n
        le2, n2 = verify_esp.decode(path, fn, date)
        assert le2 == expected and n2 == n, "verify decoder mismatch"
        st = esp_ch30.sample_stats(expected)
        assert st["fill_count"] == 60 and st["nan_count"] == 1 and st["valid_distinct"] == 211, st
        assert esp_ch30.day_policy(st) is None
        c = verify_esp.classify(expected)
        assert c["fill"] == 60 and c["nonfinite"] == 1 and c["distinct"] == 211
        assert c["min"] == st["min"] and c["max"] == st["max"]
        heavy = struct.pack(f"<{n}I", *([0xBF800000] * 700 + bits[700:]))
        assert esp_ch30.day_policy(esp_ch30.sample_stats(heavy)) is not None
        for kw in ({"unit": "c"}, {"name8": "CH_36"}):
            with open(path, "wb") as fh:
                fh.write(make_fits(date, bits, **kw))
            try:
                esp_ch30.parse_esp_file(esp_ch30.load_gz(path), fn, date)
            except esp_ch30.FitsError:
                pass
            else:
                raise AssertionError(f"build decoder accepted bad header {kw}")
            try:
                verify_esp.decode(path, fn, date)
            except SystemExit:
                pass
            else:
                raise AssertionError(f"verify decoder accepted bad header {kw}")
    print("selftest ok: synthetic ESP L1 FITS decoded bit-exactly by both decoders")


if __name__ == "__main__":
    main()
