#!/usr/bin/env python3
"""Self-test of both ENC_POS parsers (build.py and verify.py) on synthetic input.

Checks exact token conversion (fixed decimals, stripped trailing zeros,
exponent form, -0.0, int32 limits), rejection of malformed / sub-nanometre /
overflowing tokens, and whole synthetic ZIP members: a different column order,
one missing cell, the CYCLE and field-count rules, and a CRC tamper case.

Usage: selftest.py SCRATCH_DIR
"""
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import verify  # noqa: E402

GOOD = {
    "-3.530037": -3530037, "12.08": 12080000, "-60.4999": -60499900, "35.757785": 35757785,
    "1e-05": 10, "-1.2e-05": -12, "2e-06": 2, "-0.0": 0, "0.0": 0, "7": 7000000,
    "2147.483647": 2147483647, "-2147.483648": -2147483648, "1.5e+02": 150000000,
}
BAD = ["1.0000001", "2147.483648", "-2147.483649", "1e-07", "abc", "inf", "-inf", "1,0",
       " 1.0", "1.0 ", "+1.0", "--1.0", "1..0", "0x10", "3.000000001"]


def fails(fn, *a):
    try:
        fn(*a)
    except (SystemExit, Exception):
        return True
    return False


def make_member(path, name, text, bad_crc=False):
    raw = text.encode("ascii")
    c = zlib.compressobj(6, zlib.DEFLATED, -15)
    comp = c.compress(raw) + c.flush()
    nb = name.encode()
    extra = struct.pack("<HH", 0x5455, 5) + b"\x01\x00\x00\x00\x00"   # an extra field, as in the source
    hdr = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 8, 8, 0, 0, 0, 0, 0, len(nb), len(extra))
    with open(path, "wb") as f:
        f.write(hdr + nb + extra + comp)
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    return {"exp": "SYN", "name": name, "crc": crc ^ (1 if bad_crc else 0), "csize": len(comp),
            "usize": len(raw), "status": "keep"}


def synth_csv(n=2000, missing_at=None, swap_at=None, short_at=None):
    lines = ["CYCLE,LOAD|1,ENC_POS|2,ENC_POS|1,ENC2_POS|1"]
    expect = []
    for i in range(n):
        cyc = 1000 + i + (5 if i > 1500 else 0)          # one CYCLE gap of 5
        nm = -39305066 + (i * 37) % 977 - (i // 7) * 10     # varied lattice-like values
        if i == 3:
            tok = "-0.0" if False else "1e-05"
            nm = 10
        elif i == 4:
            tok = "-1.2e-05"
            nm = -12
        else:
            s = "-" if nm < 0 else ""
            a = abs(nm)
            tok = "%s%d.%06d" % (s, a // 1000000, a % 1000000)
            tok = tok.rstrip("0")
            if tok.endswith("."):
                tok += "0"
        if missing_at is not None and i == missing_at:
            tok = ""
        else:
            expect.append(nm)
        if swap_at is not None and i == swap_at:
            cyc = 1000
        row = "%d,0.45,174.161633,%s,%s" % (cyc, tok, tok)
        if short_at is not None and i == short_at:
            row = "%d,0.45,174.161633" % cyc
        lines.append(row)
    return "\r\n".join(lines) + "\r\n", expect


def main():
    scratch = sys.argv[1]
    os.makedirs(scratch, exist_ok=True)
    for tok, want in GOOD.items():
        a, b = build.parse_nm(tok), verify.to_nm(tok)
        assert a == want and b == want, (tok, a, b, want)
    for tok in BAD:
        assert fails(build.parse_nm, tok), "build accepted %r" % tok
        assert fails(verify.to_nm, tok), "verify accepted %r" % tok

    path = os.path.join(scratch, "SYN.member")
    text, expect = synth_csv(missing_at=10)
    pin = make_member(path, "Data/Dataset/Syn part/SYN/processed_data/SYN_hfdata.csv", text)
    vals, st = build.process_member(path, pin["csize"])
    assert list(vals) == expect, "build values differ"
    assert st["skipped_missing_rows"] == 1 and st["rows"] == 2000 and st["cycle_gaps"] == 1, st
    assert st["missing_cycles"] == 5 and st["enc_pos_x_col"] == 3, st
    blob, rows, missing, gaps = verify.rederive(path, pin)
    assert blob == struct.pack("<%di" % len(expect), *expect), "verify bytes differ"
    assert (rows, missing, gaps) == (2000, 1, 1)
    assert vals.tobytes() == blob if sys.byteorder == "little" else True

    # tamper / policy cases: each must be rejected by both parsers
    cases = {
        "cycle_not_increasing": synth_csv(swap_at=700)[0],
        "short_row": synth_csv(short_at=900)[0],
        "too_many_missing": None,
    }
    lines = synth_csv()[0].split("\r\n")
    for k in range(1, 6):   # 5 missing of 2000 rows = 0.25% > 0.1%
        f = lines[k * 100].split(",")
        f[3] = "nan"
        lines[k * 100] = ",".join(f)
    cases["too_many_missing"] = "\r\n".join(lines)
    for label, t in cases.items():
        p = make_member(path, pin["name"], t)
        assert fails(build.process_member, path, p["csize"]), "build accepted " + label
        assert fails(verify.rederive, path, p), "verify accepted " + label
    p = make_member(path, pin["name"], text, bad_crc=True)
    assert fails(verify.rederive, path, p), "verify accepted bad CRC"
    p = make_member(path, pin["name"], text.replace("ENC_POS|1", "ENC_POS|9"))
    assert fails(build.process_member, path, p["csize"]) and fails(verify.rederive, path, p), "missing column accepted"
    p = make_member(path, pin["name"], text[:-2])   # last line without CRLF
    assert fails(build.process_member, path, p["csize"]), "build accepted missing final CRLF"
    os.remove(path)
    print("selftest ok: %d good tokens, %d bad tokens, synthetic member + 6 rejection cases" % (len(GOOD), len(BAD)))


if __name__ == "__main__":
    main()
