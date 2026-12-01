"""Self-test of the strict row parser on synthetic lines (run by build/verify).

Synthetic rows are produced with Python's repr of a 13-tuple of lists (the
format the NIST logger wrote); the regex parser must agree bit-for-bit with
ast.literal_eval, and malformed variants must be rejected.
"""

import ast
import os
import random
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rtde_rows  # noqa: E402


def synth_row(rng, t):
    groups = [[t]]
    for _ in range(12):
        g = []
        for _ in range(6):
            kind = rng.random()
            if kind < 0.1:
                g.append(0.0)
            elif kind < 0.15:
                g.append(-0.0)
            elif kind < 0.3:
                g.append(rng.uniform(-1, 1) * 10 ** rng.randint(-20, -5))
            elif kind < 0.35:
                g.append(rng.uniform(-1, 1) * 1e18)
            else:
                g.append(rng.uniform(-200, 200))
        groups.append(g)
    return tuple(groups)


def main():
    rng = random.Random(1962)
    lines = []
    for i in range(500):
        tup = synth_row(rng, 10578.16 + 0.008 * i)
        line = repr(tup)
        lines.append(line)
        parsed = rtde_rows.parse_line(line)
        ref = ast.literal_eval(line)
        for a, b in zip(parsed, ref):
            if struct.pack("<%dd" % len(a), *a) != struct.pack("<%dd" % len(b), *b):
                raise SystemExit("selftest: parser disagrees with literal_eval on %r" % line[:80])
    good = lines[0]
    bad = [
        good.replace("], [", "], [1.0, ", 1),          # 7 values in group 1
        good[:-1],                                       # missing ')'
        good.replace("[", "[nan, ", 1),                  # nan token
        "(" + good[1:].split("], ", 1)[1],               # 12 groups
        good.replace(")", ", [1.0])"),                   # 14 groups
        good.replace("0.0", "0.0x", 1) if "0.0" in good else good + "x",
        "<html>",
    ]
    for b in bad:
        try:
            rtde_rows.parse_line(b)
        except rtde_rows.RowError:
            continue
        raise SystemExit("selftest: malformed line accepted: %r" % b[:80])
    # file-level: CRLF lines, no trailing newline, as in the source files
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "run.csv")
        with open(path, "wb") as fh:
            fh.write("\r\n".join(lines).encode("ascii"))
        rows = list(rtde_rows.iter_rows(path))
        if len(rows) != len(lines):
            raise SystemExit("selftest: iter_rows returned %d rows" % len(rows))
        with open(path, "ab") as fh:
            fh.write(b"\r\n\r\n" + lines[1].encode("ascii"))
        try:
            list(rtde_rows.iter_rows(path))
        except rtde_rows.RowError:
            pass
        else:
            raise SystemExit("selftest: interior empty line accepted")
    print("selftest ok: 500 synthetic rows bit-exact vs ast.literal_eval, %d malformed lines rejected" % len(bad))


if __name__ == "__main__":
    main()
