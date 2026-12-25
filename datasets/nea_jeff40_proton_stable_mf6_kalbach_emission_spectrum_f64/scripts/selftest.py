#!/usr/bin/env python3
"""Self-test both MF6/MT5 readers (build's endf_mf6 and verify's token reader)
on synthetic ENDF-6 files written to a temporary directory.

Covers: ENDF floats without 'E' ('1.000000-19', '3.068646+2', '-1.2345-5'),
explicit 'E'/'e', Fortran 'D', a space inside the exponent, blank fields (= 0),
signed zero, LIST records wrapping across lines with NW = NEP*(NA+2) not a
multiple of 6, ND>0 discrete tuples (skipped), LANG=2 with NA=1 and NA=2,
LANG=1 subsections (skipped), LAW 0/2/4/5/6/7 bodies (skipped exactly; LAW 7
nests TAB2/TAB1), an MF6/MT2 section that must be ignored, a free-form tape-ID
line, and the failure modes (NW mismatch, leftover lines, r > 1, E' decreasing,
negative b0, unsupported LAW).
"""
from __future__ import annotations

import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import endf_mf6  # noqa: E402
import verify  # noqa: E402

MAT = 2631


def line(fields: list[str], mf: int, mt: int, seq: int) -> str:
    f = [x.rjust(11) if x.strip() else " " * 11 for x in fields] + [" " * 11] * (6 - len(fields))
    return "".join(f) + f"{MAT:4d}{mf:2d}{mt:3d}{seq:5d}\n"


class Writer:
    def __init__(self, mf: int, mt: int):
        self.mf, self.mt, self.seq, self.txt = mf, mt, 0, ""

    def cont(self, fields: list[str]) -> None:
        self.seq += 1
        self.txt += line(fields, self.mf, self.mt, self.seq)

    def data(self, tokens: list[str]) -> None:
        for i in range(0, len(tokens), 6):
            self.cont(tokens[i:i + 6])

    def tab1(self, c1: str, c2: str, l1: int, l2: int, pairs: list[str]) -> None:
        self.cont([c1, c2, str(l1), str(l2), "1", str(len(pairs) // 2)])
        self.data([str(len(pairs) // 2), "2"])
        self.data(pairs)

    def subsection_head(self, zap: str, awp: str, lip: int, law: int) -> None:
        self.tab1(zap, awp, lip, law, ["1.000000+6", "1.000000+0", "-1.2345-5", "1.0E+0"])


def mt5_text(kalbach_lists, kalbach_a, extra_line: bool = False, law_override: int | None = None) -> tuple[str, list, list]:
    w = Writer(6, 5)
    nk = 9
    w.cont(["2.605600+4", "5.545443+1", "0", "3", str(nk), "0"])
    exp_b0: list[float] = []
    exp_r: list[float] = []
    # 1) LAW=1 LANG=2 NA=1 (neutron)
    w.subsection_head("1.000000+0", "1.008665+0", 0, 1 if law_override is None else law_override)
    w.cont(["0.0", "0.0", "2", "1", "1", str(len(kalbach_lists))])
    w.data([str(len(kalbach_lists)), "2"])
    for e, nd, tuples in kalbach_lists:
        toks = [t for tup in tuples for t in tup]
        w.cont(["0.0", e, str(nd), "1", str(len(toks)), str(len(tuples))])
        w.data(toks)
        for tup in tuples[nd:]:
            exp_b0.append(endf_mf6.endf_float(tup[1]))
            exp_r.append(endf_mf6.endf_float(tup[2]))
    # 2) LAW=1 LANG=1 NA=0 (gamma) -> skipped
    w.subsection_head("0.000000+0", "0.000000+0", 0, 1)
    w.cont(["0.0", "0.0", "1", "1", "1", "2"])
    w.data(["2", "2"])
    w.cont(["0.0", "2.000000+7", "1", "0", "6", "3"])
    w.data(["5.000000+5", "4.000000-1", "1.000000+3", "9.000000-7", "2.000000+6", "1.000000-19"])
    w.cont(["0.0", "3.000000+7", "0", "0", "8", "4"])
    w.data(["1.000000+3", "9.000000-7", "2.000000+6", "1.000000-19", "3.0+6", "1.0-8", "4.0+6", "0.0"])
    # 3) LAW=2 -> skipped
    w.subsection_head("1.001000+3", "9.986234-1", 0, 2)
    w.cont(["0.0", "0.0", "0", "0", "1", "2"])
    w.data(["2", "2"])
    w.cont(["0.0", "1.000000+6", "0", "0", "3", "3"])
    w.data(["1.0+0", "2.0-1", "3.0-2"])
    w.cont(["0.0", "2.000000+6", "0", "0", "7", "7"])
    w.data(["1.0+0", "2.0-1", "3.0-2", "4.0-3", "5.0-4", "6.0-5", "7.0-6"])
    # 4) LAW=5 -> skipped
    w.subsection_head("1.001000+3", "9.986234-1", 0, 5)
    w.cont(["5.000000-1", "0.0", "1", "0", "1", "1"])
    w.data(["1", "2"])
    w.cont(["0.0", "1.000000+6", "1", "0", "8", "4"])
    w.data(["1.0", "2.0", "3.0", "4.0", "5.0", "6.0", "7.0", "8.0"])
    # 5) LAW=6 -> CONT only
    w.subsection_head("1.000000+0", "1.008665+0", 0, 6)
    w.cont(["3.000000+0", "0.0", "0", "0", "0", "3"])
    # 6) LAW=7 nested TAB2/TAB1 -> skipped
    w.subsection_head("1.000000+0", "1.008665+0", 0, 7)
    w.cont(["0.0", "0.0", "0", "0", "1", "2"])
    w.data(["2", "2"])
    for e in ("1.000000+6", "2.000000+6"):
        w.cont(["0.0", e, "0", "0", "1", "2"])
        w.data(["2", "2"])
        for mu in ("-1.000000+0", "1.000000+0"):
            w.tab1("0.0", mu, 0, 0, ["0.0", "1.0-6", "1.0+5", "2.0-6", "2.0+5", "3.0-6", "3.0+5", "0.0"])
    # 7) LAW=0 and 8) LAW=4: no body
    w.subsection_head("2.605500+4", "5.445000+1", 0, 0)
    w.subsection_head("2.605600+4", "5.545443+1", 1, 4)
    # 9) LAW=1 LANG=2 NA=2 (alpha)
    w.subsection_head("2.004000+3", "3.968219+0", 0, 1)
    w.cont(["0.0", "0.0", "2", "1", "1", "1"])
    w.data(["1", "2"])
    toks = [t for tup in kalbach_a for t in tup]
    w.cont(["0.0", "4.000000+7", "0", "2", str(len(toks)), str(len(kalbach_a))])
    w.data(toks)
    for tup in kalbach_a:
        exp_b0.append(endf_mf6.endf_float(tup[1]))
        exp_r.append(endf_mf6.endf_float(tup[2]))
    if extra_line:
        w.cont(["1.0", "2.0", "0", "0", "0", "0"])
    w.txt += line([""] * 6, 6, 0, 99999)
    return w.txt, exp_b0, exp_r


def full_file(mt5: str) -> str:
    txt = "Synthetic tape id                                                    1 0  0    0\n"
    txt += line(["2.605600+4", "5.545443+1", "-1", "0", "0", "0"], 1, 451, 1)
    txt += line(["0.0", "0.0", "0", "0", "0", "6"], 1, 451, 2)
    txt += line(["1.0", "2.0+8", "1", "0", "10010", "2025"], 1, 451, 3)
    txt += line(["0.0", "0.0", "0", "0", "3", "7"], 1, 451, 4)
    txt += " 26-Fe- 56 SYNTH      EVAL-JAN25 Nobody                           2631 1451    5\n"
    txt += line([""] * 6, 1, 0, 99999)
    # An MF6/MT2 section placed before MT5 must be ignored by both readers.
    txt += line(["2.605600+4", "5.545443+1", "0", "2", "1", "0"], 6, 2, 1)
    txt += line(["1.0", "1.0", "0", "2", "1", "2"], 6, 2, 2)
    txt += line([""] * 6, 6, 0, 99999)
    txt += mt5
    txt += line([""] * 6, 0, 0, 0)
    return txt


GOOD_LISTS = [
    ("1.000000+6", 0, [  # NEP=5 -> NW=15 (wraps, not a multiple of 6)
        ("0.000000+0", "1.000000-19", "0.000000+0"),
        ("1.445945+3", "3.169325-7", "4.061912-4"),
        ("3.068646+2".replace("3.068646+2", "3.373873+3"), "1.42487-7", "1.0E-3"),
        ("7.229727+3", " 1.26000- 2", "2.5e-1"),
        ("7.229727+3", "", "1.000000+0"),
    ]),
    ("2.200000+7", 1, [  # ND=1: first tuple is a discrete line (skipped)
        ("3.068646+6", "5.000000-1", "1.000000+0"),
        ("0.000000+0", "1.5D-7", "-0.000000+0"),
        ("1.445945+5", "3.71494-13", "4.822628-4"),
        ("2.409909+5", "2.22864-10", "1.189123-4"),
        ("3.373873+5", "3.300719-9", "1.64194-4"),
        ("4.337836+5", "1.0000000-3", "9.999999-1"),
        ("5.301800+5", "1.234567+3", "1.0"),
    ]),
]
GOOD_ALPHA = [
    ("0.000000+0", "1.000000-19", "1.000000+0", "0.000000+0"),
    ("1.000000+5", "2.000000-9", "5.000000-1", "1.000000+0"),
    ("2.000000+5", "3.000000-8", "2.500000-1", "2.000000+0"),
    ("3.000000+5", "0.000000+0", "0.000000+0", "3.000000+0"),
]


def read_build(text: str) -> dict:
    return endf_mf6.read_mf6_mt5(text.splitlines(keepends=True))


def read_verify(tmp: Path, text: str, name: str) -> dict:
    zpath = tmp / f"{name}.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr(name, text)
    return verify.rederive((str(zpath), name))


def expect_fail(tmp: Path, text: str, name: str, both: bool = True) -> None:
    try:
        read_build(text)
    except endf_mf6.EndfError:
        pass
    else:
        raise AssertionError(f"{name}: build reader accepted a bad file")
    if both:
        try:
            read_verify(tmp, text, name)
        except ValueError:
            pass
        else:
            raise AssertionError(f"{name}: verify reader accepted a bad file")


def main() -> int:
    ef = endf_mf6.endf_float
    assert ef("1.000000-19") == 1e-19
    assert ef("3.068646+2") == 306.8646
    assert ef(" -1.2345-5") == -1.2345e-5
    assert ef("1.0E-3") == 1e-3 and ef("2.5e-1") == 0.25 and ef("1.5D-7") == 1.5e-7
    assert ef("1.26000- 2") == 0.0126 and ef("           ") == 0.0 and ef("2.01963312") == 2.01963312
    for tok in ("1.000000-19", "3.068646+2", " -1.2345-5", "1.0E-3", "2.5e-1", "1.5D-7", "1.26000- 2", "", "-0.0+0"):
        assert verify.num(tok) == ef(tok), tok
    for bad in ("abc", "1.0+", "--1.0"):
        for fn in (ef, verify.num):
            try:
                fn(bad)
            except ValueError:
                continue
            raise AssertionError(f"accepted {bad!r}")

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        mt5, exp_b0, exp_r = mt5_text(GOOD_LISTS, GOOD_ALPHA)
        text = full_file(mt5)
        res = read_build(text)
        assert res["has_mf6_mt5"] and res["mat"] == MAT and res["nk"] == 9, res
        assert res["b0"] == exp_b0, (res["b0"], exp_b0)
        assert res["r"] == exp_r, (res["r"], exp_r)
        assert len(exp_b0) == 5 + 6 + 4
        assert res["discrete_skipped"] == 1 and res["blank_fields"] == 1, res
        assert res["lang1_subsections"] == 1
        assert res["lang2_subsections"] == [[1, 0, 2, 11], [2004, 0, 1, 4]], res["lang2_subsections"]
        assert res["law_counts"] == {"1": 3, "2": 1, "5": 1, "6": 1, "7": 1, "0": 1, "4": 1}, res["law_counts"]
        assert res["header_text"][4].startswith(" 26-Fe- 56 SYNTH")
        vres = read_verify(tmp, text, "good.jeff")
        assert vres["has"] and vres["mat"] == MAT and vres["nk"] == 9
        import struct
        assert vres["payload"]["b0"] == struct.pack(f"<{len(exp_b0)}d", *exp_b0)
        assert vres["payload"]["r"] == struct.pack(f"<{len(exp_r)}d", *exp_r)

        # No MF6/MT5 at all.
        none_text = full_file("")
        assert read_build(none_text)["has_mf6_mt5"] is False
        assert read_verify(tmp, none_text, "none.jeff")["has"] is False

        # NW != NEP*(NA+2): corrupt the first LIST CONT word count.
        bad = text.replace("          0          1         15          5", "          0          1         16          5", 1)
        assert bad != text
        expect_fail(tmp, bad, "nw.jeff")
        # Leftover line after the NK subsections.
        mt5x, _, _ = mt5_text(GOOD_LISTS, GOOD_ALPHA, extra_line=True)
        expect_fail(tmp, full_file(mt5x), "extra.jeff")
        # r > 1.
        lists = [(e, nd, [tuple(t) for t in tups]) for e, nd, tups in GOOD_LISTS]
        lists[0][2][1] = ("1.445945+3", "3.169325-7", "1.000001+0")
        expect_fail(tmp, full_file(mt5_text(lists, GOOD_ALPHA)[0]), "rgt1.jeff")
        # E' decreasing inside a LIST.
        lists = [(e, nd, [tuple(t) for t in tups]) for e, nd, tups in GOOD_LISTS]
        lists[0][2][2] = ("1.000000+3", "1.42487-7", "1.0E-3")
        expect_fail(tmp, full_file(mt5_text(lists, GOOD_ALPHA)[0]), "edec.jeff")
        # Negative b0.
        lists = [(e, nd, [tuple(t) for t in tups]) for e, nd, tups in GOOD_LISTS]
        lists[1][2][3] = ("2.409909+5", "-2.22864-10", "1.189123-4")
        expect_fail(tmp, full_file(mt5_text(lists, GOOD_ALPHA)[0]), "neg.jeff")
        # Unsupported LAW.
        expect_fail(tmp, full_file(mt5_text(GOOD_LISTS, GOOD_ALPHA, law_override=9)[0]), "law9.jeff")
    print("selftest_ok: build and verify MF6/MT5 readers agree on synthetic ENDF-6 input "
          f"({len(exp_b0)} Kalbach tuples, all failure modes rejected)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
