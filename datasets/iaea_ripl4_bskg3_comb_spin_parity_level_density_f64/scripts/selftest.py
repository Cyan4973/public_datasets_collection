#!/usr/bin/env python3
"""Self-test the strict zXXX.tab parser (ripl_common.parse_tab) and the independent
verify parser (verify.parse_tab_independent) on synthetic files that mimic the RIPL-4
bskg3-comb layout, including every failure mode the parsers must reject."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ripl_common as rc  # noqa: E402
from verify import parse_tab_independent  # noqa: E402

STAR = " " * 20 + "*" * 137


def banner(z: int, a: int, par: str) -> str:
    return (" " * 20 + f"*  Z={z:3d} A={a:3d}: {par}-Parity Spin-dependent Level Density [MeV-1] for O {a:3d}"
            " b20= 0.23 b22= 0.00 b30= 0.00 b32= 0.00 Icr=   0.07  *")


def value(a: int, p: int, i: int, j: int) -> float:
    if j > i + 3:
        return 0.0
    return 1.38e-4 * (1.0 + 0.37 * j) * (10.0 ** (1.2 * i)) * (1 + p) * (a / 16.0)


def make_file(z: int, masses: list[int]) -> tuple[str, list[float]]:
    lines: list[str] = []
    expect: list[float] = []
    for a in masses:
        for p, par in enumerate(("Positive", "Negative")):
            lines += [STAR, banner(z, a, par), STAR, rc.HEADER_ODD_A if a % 2 else rc.HEADER_EVEN_A]
            for i, u in enumerate(rc.ENERGY_GRID):
                rho = [value(a, p, i, j) for j in range(rc.N_SPINS)]
                aux = [sum(rho) * 3, sum(rho), sum(rho) * 2]
                fields = "".join("%9.2E" % v for v in aux + rho)
                lines.append("%7.2f%7.3f " % (u, 0.4 + 0.01 * i) + fields)
                expect += [float("%.2E" % v) for v in rho]
            lines.append(" ")
    return "\n".join(lines) + "\n", expect


def must_fail(label: str, text: str, z: int) -> None:
    for name, fn in (("parse_tab", rc.parse_tab), ("independent", parse_tab_independent)):
        try:
            fn(text.encode("latin-1"), z)
        except (rc.ParseError, ValueError) as exc:
            continue
        raise SystemExit(f"selftest FAIL: {name} accepted mutation {label!r}")


def main() -> int:
    z = 8
    text, expect = make_file(z, [16, 17, 19])
    vals, masses, stats = rc.parse_tab(text.encode("ascii"), z)
    if list(vals) != expect or masses != [16, 17, 19] or stats["n_nuclei"] != 3:
        raise SystemExit("selftest FAIL: parse_tab values/masses mismatch")
    vals2, masses2 = parse_tab_independent(text.encode("ascii"), z)
    if vals2 != expect or masses2 != masses:
        raise SystemExit("selftest FAIL: independent parser mismatch")
    if max(expect) <= rc.F32_MAX:
        raise SystemExit("selftest FAIL: synthetic data should exceed float32 range")
    lines = text.split("\n")
    first_data = 4  # line index of first data row
    dl = lines[first_data]

    def sub(line_idx: int, new: str) -> str:
        cp = list(lines)
        cp[line_idx] = new
        return "\n".join(cp)

    field_k = 10  # a RHO field (J=07)
    off = 15 + 9 * field_k
    for bad in ("*********", " 1.00+100", "      NaN", "-1.00E+00", " 0.12E+01", " 1.0E+001", " 1.00D+05", " 0.00E-00"):
        must_fail(f"field {bad!r}", sub(first_data, dl[:off] + bad + dl[off + 9:]), z)
    off_aux = 15  # NCUMUL field must parse too
    must_fail("aux overflow", sub(first_data, dl[:off_aux] + "*********" + dl[off_aux + 9:]), z)
    must_fail("short line", sub(first_data, dl[:-9]), z)
    must_fail("long line", sub(first_data, dl + " 1.00E+00"), z)
    must_fail("wrong U", sub(first_data, "   0.30" + dl[7:]), z)
    must_fail("bad T", sub(first_data, dl[:7] + "  0.4x0" + dl[14:]), z)
    must_fail("wrong Z", text.replace("Z=  8 A= 17", "Z=  9 A= 17"), z)
    must_fail("negative before positive", text.replace("Negative", "Xegative").replace("Positive", "Negative", 1)
              .replace("Xegative", "Positive"), z)
    must_fail("negative A mismatch", sub(1 + 65, banner(z, 18, "Negative")), z)
    must_fail("decreasing A", text.replace("A= 19", "A= 15"), z)
    must_fail("header swapped", sub(3, rc.HEADER_ODD_A), z)
    must_fail("missing row", "\n".join(lines[:first_data + 5] + lines[first_data + 6:]), z)
    must_fail("truncated file", "\n".join(lines[:-70]), z)
    must_fail("stray text", text + "garbage\n", z)
    must_fail("non-ascii", text.replace("for O", "for \xd6"), z)
    must_fail("missing star", "\n".join(lines[1:]), z)
    print("selftest ok: synthetic 3-nucleus file parsed identically by both parsers; 23 mutations rejected")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
