#!/usr/bin/env python3
"""Synthetic self-test of both MF33 readers (build: endf_mf33, verify: verify.walk).

Builds ENDF-6 text with an MF1 stub, MF3 stub, MF33 sections covering
LB=1, 2, 5 (LS=1 and LS=0), 6, the skipped LB=0 and LB=8, NC sub-subsections
(LTY=0 and LTY=1), a cross-material subsection (MAT1 != 0), partial last
lines and blank padding, then checks that both readers return exactly the
expected values and that malformed inputs fail loudly.
"""
from __future__ import annotations

import io
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build  # noqa: E402
import endf_mf33  # noqa: E402
import verify  # noqa: E402

MAT = 2631


def ef(x: float) -> str:
    """ENDF 11-char float without 'E' (exactly representable test values)."""
    if x == 0.0:
        return " 0.000000+0"
    s = f"{x:.6e}"  # d.dddddde+XX
    mant, exp = s.split("e")
    e = int(exp)
    out = f"{mant}{'+' if e >= 0 else '-'}{abs(e)}"
    return out.rjust(11)


def ei(n: int) -> str:
    return f"{n:11d}"


class Tape:
    def __init__(self):
        self.lines: list[str] = []
        self.ns = 0

    def raw(self, six: list[str], mf: int, mt: int) -> None:
        body = "".join(six).ljust(66)
        self.ns += 1
        self.lines.append(f"{body}{MAT:4d}{mf:2d}{mt:3d}{self.ns:5d}")

    def cont(self, mf, mt, c1, c2, l1, l2, n1, n2) -> None:
        self.raw([c1 if isinstance(c1, str) else ef(c1), c2 if isinstance(c2, str) else ef(c2),
                  ei(l1), ei(l2), ei(n1), ei(n2)], mf, mt)

    def list_(self, mf, mt, c1, c2, l1, l2, n1, n2, items) -> None:
        self.cont(mf, mt, c1, c2, l1, l2, n1, n2)
        toks = [x if isinstance(x, str) else ef(x) for x in items]
        for i in range(0, len(toks), 6):
            self.raw(toks[i:i + 6], mf, mt)

    def send(self, mf):
        self.lines.append(f"{' 0.000000+0 0.000000+0          0          0          0          0'}{MAT:4d}{mf:2d}  099999")


def make_tape(expected: list[float]) -> str:
    t = Tape()
    t.lines.append(" JEFF-4.0 synthetic test tape                                         1 0  0    0")
    t.cont(1, 451, 26056.0, 55.45, 1, 0, 0, 0)
    t.send(1)
    t.cont(3, 1, 26056.0, 55.45, 0, 0, 0, 0)
    t.send(3)

    # ---- MT1: NL=2
    t.cont(33, 1, 26056.0, 55.45, 0, 0, 0, 2)
    # subsection 1: MT1=1, NC=1 (LTY=0), NI=4 (LB=1, LB=5 LS=1, LB=0 skipped, LB=8 skipped)
    t.cont(33, 1, 0.0, 0.0, 0, 1, 1, 4)
    t.cont(33, 1, 0.0, 0.0, 0, 0, 0, 0)                 # NC CONT, LTY=0
    t.list_(33, 1, 1.0e5, 2.0e7, 0, 0, 4, 2, [1.0, 2.0, -1.0, 102.0])
    e4 = [1.0e-5, 1.0, 1.0e3, 2.0e7]
    f4 = [0.0123, 0.25, 1.5, 0.0]                       # last F is the placeholder
    t.list_(33, 1, 0.0, 0.0, 0, 1, 8, 4, [x for p in zip(e4, f4) for x in p])
    expected += f4[:-1]
    e5 = [1.0e-5, 0.5, 100.0, 1.0e6, 2.0e7]
    tri = [0.01, 0.002, -0.003, 0.0, 0.04, 0.005, 0.0, 0.09, -0.0125, 0.16]  # NE*(NE-1)/2 = 10
    t.list_(33, 1, 0.0, 0.0, 1, 5, 15, 5, e5 + tri)
    expected += tri
    t.list_(33, 1, 0.0, 0.0, 0, 0, 6, 3, [1.0, 12345.0, 2.0, 99999.0, 3.0, 0.0])        # LB=0 absolute
    t.list_(33, 1, 0.0, 0.0, 0, 8, 4, 2, [1.0, 5.0e4, 2.0e7, 0.0])                    # LB=8
    # subsection 2: MT1=102, NC=0, NI=1 (LB=6, NER=3, NEC=4 -> 6 values; NT=13)
    t.cont(33, 1, 0.0, 0.0, 0, 102, 0, 1)
    er = [1.0e-5, 1.0e3, 2.0e7]
    ec = [1.0e-5, 10.0, 1.0e4, 2.0e7]
    rect = [0.001, -0.002, 0.003, 0.0, 0.5, -1.25]
    t.list_(33, 1, 0.0, 0.0, 0, 6, 13, 3, er + ec + rect)
    expected += rect
    t.send(33)

    # ---- MT4: cross-material subsection (MAT1=2625), LB=5 LS=1 NE=3
    t.cont(33, 4, 26056.0, 55.45, 0, 0, 0, 1)
    t.cont(33, 4, 0.0, 0.0, 2625, 4, 0, 1)
    cx = [0.2, 0.1, 0.3]
    t.list_(33, 4, 0.0, 0.0, 1, 5, 6, 3, [1.0e5, 1.0e6, 2.0e7] + cx)
    expected += cx
    t.send(33)

    # ---- MT102: NC=1 (LTY=1), NI=3 (LB=5 LS=0 NE=3 -> 4 values, LB=2, LB=1 with blank field)
    t.cont(33, 102, 26056.0, 55.45, 0, 0, 0, 1)
    t.cont(33, 102, 0.0, 0.0, 0, 102, 1, 3)
    t.cont(33, 102, 0.0, 0.0, 0, 1, 0, 0)               # NC CONT, LTY=1
    t.list_(33, 102, 1.0e5, 2.0e7, 9237, 102, 6, 2, [0.0, 0.0, 1.0e5, 0.01, 2.0e7, 0.0])
    asym = [0.04, -0.01, 0.02, 0.09]
    t.list_(33, 102, 0.0, 0.0, 0, 5, 7, 3, [1.0e-5, 1.0e4, 2.0e7] + asym)
    expected += asym
    # LB=2 (fractional std-dev components F_k, not covariance elements): consumed, not emitted
    t.list_(33, 102, 0.0, 0.0, 0, 2, 6, 3, [1.0e-5, 0.0004, 1.0e6, 0.0009, 2.0e7, 0.0])
    # LB=1 with odd float spellings: blank F, ' 1.0-10', '-1.2345+1', '          5' integer-like
    odd = ["   1.0000-5", "           ", "   1.0000+3", "     1.0-10", "   1.0000+5", " -1.2345+ 1",
           "   2.0000+7", "          5", "   2.1000+7", " 0.000000+0"]
    t.list_(33, 102, 0.0, 0.0, 0, 1, 10, 5, odd)
    expected += [0.0, 1.0e-10, -12.345, 5.0]
    t.send(33)
    t.lines.append(f"{'':66}{MAT:4d} 0  0    0")
    t.lines.append(f"{'':66}{-1:4d} 0  0    0")
    return "\n".join(t.lines) + "\n"


def run_build(text: str) -> dict:
    return endf_mf33.read_mf33(io.StringIO(text))


def run_verify(text: str) -> dict:
    return verify.rederive_text(io.StringIO(text))


def must_fail(text: str, what: str) -> None:
    for name, fn, exc in (("build", run_build, endf_mf33.EndfError), ("verify", run_verify, ValueError)):
        try:
            fn(text)
        except exc:
            continue
        raise AssertionError(f"{name} reader accepted malformed input: {what}")


def main() -> int:
    # float forms
    cases = {"1.234567-3": 1.234567e-3, "-1.2345+10": -1.2345e10, " 1.0-10": 1.0e-10, "           ": 0.0,
             "          5": 5.0, "1.26000+ 2": 126.0, " 2.01963312": 2.01963312, "1.0D-3": 1.0e-3,
             "-0.000000+0": -0.0, "1.04310-300": 1.0431e-300}
    for tok, want in cases.items():
        a = endf_mf33.endf_float(tok.rjust(11))
        b = verify.num(tok.rjust(11))
        assert struct.pack("<d", a) == struct.pack("<d", want) == struct.pack("<d", b), (tok, a, b, want)

    expected: list[float] = []
    text = make_tape(expected)
    want = struct.pack(f"<{len(expected)}d", *expected)
    r = run_build(text)
    got = struct.pack(f"<{len(r['values'])}d", *r["values"])
    assert got == want, (r["values"], expected)
    assert r["mat"] == MAT and r["mts"] == [1, 4, 102], r["mts"]
    assert r["lb5_ls1"] == 2 and r["lb5_ls0"] == 1 and r["nc_subsubsections"] == 2, r
    assert r["values_cross_material"] == 3 and r["subsections_cross_material"] == 1, r
    assert r["ni_by_lb"] == {"1": 2, "5": 3, "0": 1, "8": 1, "6": 1, "2": 1}, r["ni_by_lb"]
    assert r["values_by_lb"].get("2") is None, r["values_by_lb"]
    assert len(r["blocks"]) == 6 and sum(n for n, _ in r["blocks"]) == len(expected), r["blocks"]
    assert r["blank_fields"] >= 1, r
    v = run_verify(text)
    assert v["payload"] == want and v["mat"] == MAT and v["cross"] == 3 and v["has_mf33"], "verify mismatch"
    assert v["recs"] == r["blocks"], (v["recs"], r["blocks"])

    # near-duplicate selection: member B = A without its MT4 section (blocks subset of A's)
    # must be excluded; member C = A with two LB=1 F-values and the LB=6 block changed keeps
    # only 21/30 values in A's blocks (share 0.7) and must stay.
    sub = "\n".join(ln for ln in text.splitlines() if ln[70:75] != "33  4") + "\n"
    alt = text.replace(ef(0.0123), ef(0.0321), 1).replace(ef(-1.25), ef(-2.5), 1)
    assert alt != text
    reg = build.BlockRegistry()
    kept_hashes: dict[str, list[str]] = {}
    decisions = {}
    for name, tape in (("a.jeff", text), ("b.jeff", sub), ("c.jeff", alt)):
        bb, vv = run_build(tape)["blocks"], run_verify(tape)["recs"]
        assert bb == vv, name
        share_b, top_b = reg.match(bb)
        share_v, top_v = verify.near_duplicate(kept_hashes, vv)
        assert (share_b, top_b) == (share_v, top_v), (name, share_b, top_b, share_v, top_v)
        dup = share_b >= build.NEAR_DUP_SHARE
        assert dup == (share_v >= verify.NEAR_DUP_SHARE)
        decisions[name] = (dup, round(share_b, 4), top_b)
        if not dup:
            reg.add(name, bb)
            for _, h in vv:
                kept_hashes.setdefault(h, []).append(name)
    assert decisions == {"a.jeff": (False, 0.0, None), "b.jeff": (True, 1.0, "a.jeff"),
                         "c.jeff": (False, round(21 / 30, 4), "a.jeff")}, decisions

    # no MF33 at all
    stub = "\n".join(line for line in text.splitlines() if line[70:72] != "33") + "\n"
    assert run_build(stub)["has_mf33"] is False and run_verify(stub)["has_mf33"] is False

    lines = text.splitlines()
    # malformed 1: drop one data line of the LB=5 LS=1 list (MT1) -> misalignment
    idx = next(i for i, ln in enumerate(lines) if ln[70:75] == "33  1" and ln.startswith(ef(1.0e-5) + ef(0.5)))
    must_fail("\n".join(lines[:idx] + lines[idx + 1:]) + "\n", "truncated LB=5 list")
    # malformed 2: wrong NT for LB=6 (13 -> 12)
    i6 = next(i for i, ln in enumerate(lines) if ln[22:44] == ei(0) + ei(6) and ln[70:75] == "33  1")
    bad = lines[:]
    bad[i6] = bad[i6][:44] + ei(12) + bad[i6][55:]
    must_fail("\n".join(bad) + "\n", "LB=6 NT mismatch")
    # malformed 3: unknown LB=7
    bad = lines[:]
    bad[i6] = bad[i6][:33] + ei(7) + bad[i6][44:]
    must_fail("\n".join(bad) + "\n", "unknown LB")
    # malformed 4: extra line at the end of MT4 section (left-over data)
    i4 = max(i for i, ln in enumerate(lines) if ln[70:75] == "33  4")
    must_fail("\n".join(lines[:i4 + 1] + [lines[i4]] + lines[i4 + 1:]) + "\n", "left-over line")
    # malformed 5: energy leaking as a value (NE declared one too small for LB=5 LS=0 -> NT check)
    i0 = next(i for i, ln in enumerate(lines) if ln[22:44] == ei(0) + ei(5) and ln[70:75] == "33102")
    bad = lines[:]
    bad[i0] = bad[i0][:55] + ei(2) + bad[i0][66:]
    must_fail("\n".join(bad) + "\n", "LB=5 NE mismatch")
    # not malformed: a huge (near-threshold) relative variance inside a kept matrix is
    # real data (JEFF-4.0 Mn-55 MT856 stores 3.6e9); both readers must keep it, build counts it
    big = text.replace(ef(0.16), ef(2.0e7), 1)
    assert big != text
    rb, rv = run_build(big), run_verify(big)
    assert rb["abs_ge_1e5_values"] == 1 and 2.0e7 in rb["values"], "build lost large value"
    assert struct.pack(f"<{len(rb['values'])}d", *rb["values"]) == rv["payload"], "large-value mismatch"
    print(f"selftest_ok values={len(expected)} cases={len(cases)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
