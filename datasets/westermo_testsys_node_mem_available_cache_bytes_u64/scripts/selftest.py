#!/usr/bin/env python3
"""Self-test of both CSV extractors (build and verify) on synthetic files."""
import os
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import westermo_mem as wm  # noqa: E402
import verify_samples as vs  # noqa: E402


def row(cols, ts, up, total, avail, cache):
    vals = {c: "0.5" for c in cols}
    vals.update({"timestamp": str(ts), "server-up": up, "sys-mem-total": str(total),
                 "sys-mem-available": avail, "sys-mem-cache": cache})
    return ",".join(vals[c] for c in cols)


def write(path, header, rows):
    with open(path, "w") as f:
        f.write(header + "\n")
        for r in rows:
            f.write(r + "\n")


def expect_fatal(path, label):
    try:
        wm.extract(path)
    except wm.Fatal:
        pass
    else:
        raise AssertionError(f"build extractor accepted {label}")
    try:
        vs.derive(path)
    except SystemExit:
        pass
    else:
        raise AssertionError(f"verify extractor accepted {label}")


def main():
    total = 4096 * 1000000
    with tempfile.TemporaryDirectory() as td:
        for header in wm.ALLOWED_HEADERS:
            cols = header.split(",")
            rows, exp_a, exp_c = [], [], []
            ts = 0
            for i in range(200):
                step = 30
                if i == 50:
                    step = 0      # duplicate timestamp
                elif i == 80:
                    step = 90     # gap
                elif i == 120:
                    step = 45     # irregular
                ts = ts + step if i else 0
                a = 4096 * (500000 + i * 7)
                c = 4096 * (200000 + (i // 3))
                up = "2"
                acell, ccell = str(a), str(c)
                if i in (10, 11):
                    up = "0"      # server down -> dropped
                elif i == 12:
                    up = ""       # missing heartbeat -> dropped
                elif i == 20:
                    acell = ""    # empty available -> dropped for that series only
                elif i == 21:
                    ccell = ""
                if up not in ("0", ""):
                    if acell:
                        exp_a.append(a)
                    if ccell:
                        exp_c.append(c)
                rows.append(row(cols, ts, up, total, acell, ccell))
            p = os.path.join(td, "ok.csv")
            write(p, header, rows)
            values, st = wm.extract(p)
            assert values[0] == exp_a and values[1] == exp_c, "build values"
            assert st["rows_total"] == 200 and st["rows_dropped_server_down"] == 3
            assert st["duplicate_timestamps"] == 1 and st["gaps_multiple_of_30s"] == 1
            assert st["irregular_steps"] == 1 and st["mem_total_bytes"] == total
            assert st["empty_cells_dropped"] == {"mem_available_bytes_u64": 1, "mem_cache_bytes_u64": 1}
            out, emp, st2 = vs.derive(p)
            assert list(out["mem_available_bytes_u64"]) == exp_a
            assert list(out["mem_cache_bytes_u64"]) == exp_c
            for k, v in st2.items():
                assert st[k] == v, (k, st[k], v)
            assert struct.pack(f"<{len(exp_a)}Q", *exp_a) == out["mem_available_bytes_u64"].tobytes()

            bad_cases = {
                "decimal value": (5, None, "4096.0"),
                "exponent value": (6, None, "4.096e3"),
                "negative value": (7, None, "-4096"),
                "off-lattice value": (8, None, "4097"),
                "value above total": (9, None, str(total + 4096)),
                "changing total without gap": (30, total + 4096, None),
            }
            for label, (i, tot, acell) in bad_cases.items():
                r = list(rows)
                f = r[i].split(",")
                if tot is not None:
                    f[cols.index("sys-mem-total")] = str(tot)
                if acell is not None:
                    f[cols.index("sys-mem-available")] = acell
                r[i] = ",".join(f)
                bp = os.path.join(td, "bad.csv")
                write(bp, header, r)
                expect_fatal(bp, label)
            # small total change right after the gap row (i == 80): accepted and recorded
            r = list(rows)
            for i in range(80, 200):
                f = r[i].split(",")
                f[cols.index("sys-mem-total")] = str(total + 4096)
                r[i] = ",".join(f)
            gp = os.path.join(td, "reboot.csv")
            write(gp, header, r)
            v2, st3 = wm.extract(gp)
            out3, _, st4 = vs.derive(gp)
            assert v2 == values and st3["mem_total_changes"] == [[st3["mem_total_changes"][0][0], total, total + 4096]]
            assert st3["mem_total_changes"] == st4["mem_total_changes"] and st3["mem_total_bytes"] == total
            # large total jump after the gap: fatal
            for i in range(80, 200):
                f = r[i].split(",")
                f[cols.index("sys-mem-total")] = str(total + 4096 * 1024)
                r[i] = ",".join(f)
            write(os.path.join(td, "bad.csv"), header, r)
            expect_fatal(os.path.join(td, "bad.csv"), "large total jump after gap")
            r = list(rows)
            r[3], r[4] = r[4], r[3]
            write(os.path.join(td, "bad.csv"), header, r)
            expect_fatal(os.path.join(td, "bad.csv"), "decreasing timestamp")
            write(os.path.join(td, "bad.csv"), header.replace("sys-mem-cache", "sys-mem-cached"), rows)
            expect_fatal(os.path.join(td, "bad.csv"), "unknown header")
            with open(os.path.join(td, "bad.csv"), "w") as fh:
                fh.write(header + "\n" + "\n".join(rows))  # no trailing newline
            try:
                wm.extract(os.path.join(td, "bad.csv"))
                raise AssertionError("accepted truncated file")
            except wm.Fatal:
                pass
    print("selftest ok (both header variants, drop policy, strict integer/lattice/total/timestamp checks)")


if __name__ == "__main__":
    main()
