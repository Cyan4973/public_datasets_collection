#!/usr/bin/env python3
"""Self-test both ENDF MF7/MT4 readers (build's endf_tsl and verify's token reader)
on synthetic ENDF-6 files written in a temporary directory.

Covers: ENDF floats without 'E' ('1.0-32', '-1.2+3', '1.04310-300'), a space inside
the exponent ('1.26000+ 2'), plain decimals, Fortran 'D', blank fields (= 0),
signed zero, partial last lines, NR>1 interpolation tables, LT>0 extra-temperature
LIST records that must be skipped, a free-form tape-ID line, and LLN/LASYM flags.
"""
from __future__ import annotations

import io
import math
import struct
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import endf_tsl  # noqa: E402
import verify  # noqa: E402

MAT = 77


def ctl(mf: int, mt: int, seq: int) -> str:
    return f"{MAT:4d}{mf:2d}{mt:3d}{seq:5d}"


def line(fields: list[str], mf: int, mt: int, seq: int) -> str:
    f = [x.rjust(11) if x.strip() else " " * 11 for x in fields] + [" " * 11] * (6 - len(fields))
    return "".join(f) + ctl(mf, mt, seq) + "\n"


def data_lines(tokens: list[str], mf: int, mt: int, seq: list[int]) -> str:
    out = ""
    for i in range(0, len(tokens), 6):
        seq[0] += 1
        out += line(tokens[i:i + 6], mf, mt, seq[0])
    return out


def build_file(lln: int, lasym: int, s_tokens: list[list[str]], alphas: list[str], betas: list[str], lt: int) -> str:
    txt = "Synthetic free-form tape id line                                      1 0 0    0\n"
    txt += line(["1.001000+3", "9.991673-1", "-1", "0", "0", "0"], 1, 451, 1)
    txt += line(["", "", "", "", "", ""], 1, 0, 99999)
    seq = [0]
    np_ = len(alphas)
    nb = len(betas)
    seq[0] += 1
    txt += line(["1.001000+3", "9.991673-1", "0", "1", str(lasym), "0"], 7, 4, seq[0])
    seq[0] += 1
    txt += line(["0.0", "0.0", str(lln), "0", "6", "0"], 7, 4, seq[0])
    txt += data_lines(["2.04480+1", "6.30000+2", "9.991673-1", "5.00000+0", "0.000000+0", "1.000000+0"], 7, 4, seq)
    seq[0] += 1
    txt += line(["0.0", "0.0", "0", "0", "1", str(nb)], 7, 4, seq[0])
    txt += data_lines([str(nb), "4"], 7, 4, seq)
    for ib, beta in enumerate(betas):
        seq[0] += 1
        txt += line(["2.936000+2", beta, str(lt), "0", "2", str(np_)], 7, 4, seq[0])
        txt += data_lines(["3", "2", str(np_), "4"], 7, 4, seq)
        pairs: list[str] = []
        for a, s in zip(alphas, s_tokens[ib]):
            pairs += [a, s]
        txt += data_lines(pairs, 7, 4, seq)
        for k in range(lt):
            seq[0] += 1
            txt += line([f"{400 + 100 * k}.0", beta, "4", "0", str(np_), "0"], 7, 4, seq[0])
            txt += data_lines(["9.999999+9"] * np_, 7, 4, seq)
    txt += line(["", "", "", "", "", ""], 7, 0, 99999)
    txt += line(["", "", "", "", "", ""], 0, 0, 0)
    txt += line(["", "", "", "", "", ""], 0, 0, 0)[:66] + "  -1 0  0    0\n"
    return txt


def main() -> int:
    fails = 0

    def check(cond: bool, msg: str) -> None:
        nonlocal fails
        if not cond:
            fails += 1
            print("FAIL", msg)

    cases = {
        " 1.904543+0": 1.904543, " 9.810609-3": 9.810609e-3, "1.0-32": 1.0e-32, "-1.2+3": -1200.0,
        "1.04310-300": 1.0431e-300, " 1.26000+ 2": 126.0, " 2.01963312": 2.01963312, "1.5D+03": 1500.0,
        "1.5E-03": 1.5e-3, "           ": 0.0, "-0.000000+0": -0.0, " 7": 7.0, "-.5-1": -0.05,
    }
    for tok, want in cases.items():
        a = endf_tsl.endf_float(tok)
        b = verify.num(tok)
        check(a == want and math.copysign(1, a) == math.copysign(1, want), f"endf_float({tok!r})={a!r} want {want!r}")
        check(b == want and math.copysign(1, b) == math.copysign(1, want), f"verify.num({tok!r})={b!r} want {want!r}")
    for bad in ("1.0+-3", "abc", "1.0e", "nan", "inf"):
        for fn in (endf_tsl.endf_float, verify.num):
            try:
                fn(bad)
                check(False, f"{fn.__name__} accepted {bad!r}")
            except ValueError:
                pass

    alphas = ["1.000000-2", "2.000000-2", "4.000000-2", "8.000000-2", "1.600000-1", "3.200000-1", "6.400000-1"]
    betas = ["0.000000+0", "1.000000-1", "5.000000-1"]
    s_tok = [
        ["1.0-32", "-1.2+3", "1.04310-300", " 1.26000+ 2", "2.01963312", "", "-0.000000+0"],
        ["3.3333-1", "2.2222-1", "1.1111-1", "5.5555-2", "2.7777-2", "1.3888-2", "6.9444-3"],
        ["9.0-1", "8.0-1", "7.0-1", "6.0-1", "5.0-1", "4.0-1", "3.0-1"],
    ]
    want = [verify.num(x) for row in s_tok for x in row]
    want_bytes = b"".join(struct.pack("<d", v) for v in want)

    with tempfile.TemporaryDirectory(prefix="tsl_selftest_") as tmp:
        zpath = Path(tmp) / "t.zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("tsl_X_ok.jeff", build_file(0, 0, s_tok, alphas, betas, lt=2))
            zf.writestr("tsl_X_lt0.jeff", build_file(0, 0, s_tok, alphas, betas, lt=0))
            zf.writestr("tsl_X_lln.jeff", build_file(1, 1, s_tok, alphas, betas, lt=1))
            zf.writestr("tsl_X_nomt4.jeff", line(["1.0", "1.0", "0", "0", "0", "0"], 1, 451, 1))
            zf.writestr("tsl_X_trunc.jeff", build_file(0, 0, s_tok, alphas, betas, lt=2)[:2000])
        with zipfile.ZipFile(zpath) as zf:
            for name, lt in (("tsl_X_ok.jeff", 2), ("tsl_X_lt0.jeff", 0)):
                with zf.open(name) as raw:
                    r = endf_tsl.read_mt4_first_temperature(endf_tsl.iter_text_lines(raw))
                got = b"".join(struct.pack("<d", v) for v in r["values"])
                check(got == want_bytes, f"{name}: endf_tsl values differ")
                check(r["lln"] == 0 and r["lasym"] == 0 and r["n_beta"] == 3 and r["n_alpha"] == [7]
                      and r["lt"] == lt and r["temperature_k"] == 293.6 and r["mat"] == MAT, f"{name}: meta {r}")
                check(r["blank_fields"] == 1, f"{name}: blank field count {r['blank_fields']}")
                check(r["other_temperatures_k"] == [400.0 + 100 * k for k in range(lt)], f"{name}: temps")
                v = verify.rederive((str(zpath), name))
                check(v["payload"] == want_bytes and v["lln"] == 0 and v["lasym"] == 0 and v["count"] == 21,
                      f"{name}: verify.rederive differs")
            with zf.open("tsl_X_lln.jeff") as raw:
                r = endf_tsl.read_mt4_first_temperature(endf_tsl.iter_text_lines(raw))
            check(r["lln"] == 1 and r["lasym"] == 1, "LLN/LASYM flags not read")
            v = verify.rederive((str(zpath), "tsl_X_lln.jeff"))
            check(v["lln"] == 1 and v["lasym"] == 1, "verify LLN/LASYM flags not read")
            with zf.open("tsl_X_nomt4.jeff") as raw:
                check(not endf_tsl.read_mt4_first_temperature(endf_tsl.iter_text_lines(raw))["has_mt4"], "no-MT4 not detected")
            check(not verify.rederive((str(zpath), "tsl_X_nomt4.jeff"))["has_mt4"], "verify no-MT4 not detected")
            try:
                with zf.open("tsl_X_trunc.jeff") as raw:
                    endf_tsl.read_mt4_first_temperature(endf_tsl.iter_text_lines(raw))
                check(False, "truncated MT4 accepted by endf_tsl")
            except endf_tsl.EndfError:
                pass
            try:
                verify.rederive((str(zpath), "tsl_X_trunc.jeff"))
                check(False, "truncated MT4 accepted by verify")
            except (IndexError, ValueError):
                pass
    print("selftest", "FAILED" if fails else "ok", f"failures={fails}")
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
