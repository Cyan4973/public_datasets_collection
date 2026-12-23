"""Self-test of both monitor-file parsers and reader B on synthetic inputs.

Builds a synthetic TriKinetics DAM5H file (status-24 'Ct' header row, CT +
C1..C4 + CBOE rows per minute, a month boundary, one 3-minute gap, an
all-zero channel), checks parser A and parser B agree byte for byte and
report the gap, then checks each fatal rule on corrupted copies, and reads a
synthetic deflate zip through reader B.
"""
import os
import random
import sys
import tempfile
import zipfile

for k in ("DATA_ROOT", "DOWNLOAD_DIR", "SAMPLES_DIR", "INDEX_DIR", "RECIPE_DIR"):
    os.environ.setdefault(k, "/nonexistent")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dam_parse_a as A  # noqa: E402
import dam_pins as P  # noqa: E402
import dam_verify as B  # noqa: E402

MON = 7
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def line(idx, day, mon, hh, mm, status, tube, dtype, light, vals):
    f = [str(idx), "%d %s 23" % (day, MONTHS[mon - 1]), "%02d:%02d:00" % (hh, mm), str(status), "0",
         str(MON), str(tube), dtype, "0", str(light)] + [str(v) for v in vals]
    return "\t".join(f)


def synth(n=1500):
    rng = random.Random(1234)
    out = [line(1, 30, 6, 22, 0, 24, 0, "Ct", 0, [0] * 32)]
    day, mon, hh, mm = 30, 6, 22, 1
    expect = [bytearray() for _ in range(32)]
    for i in range(n):
        if i == 700:  # 3-minute gap: skip 2 minutes
            mm += 2
        hh, mm = hh + mm // 60, mm % 60
        if hh >= 24:
            hh -= 24
            day, mon = (1, 7) if (day, mon) == (30, 6) else (day + 1, mon)
        beams = [[0 if c == 4 else (rng.randrange(0, 15) if rng.random() < 0.4 else 0) for c in range(32)] for _ in range(4)]
        ct = [sum(b[c] for b in beams) for c in range(32)]
        idx = i + 2
        out.append(line(idx, day, mon, hh, mm, 1, 0, "CT", 1, ct))
        for k in range(4):
            out.append(line(idx, day, mon, hh, mm, 1, 0, "C%d" % (k + 1), 1, beams[k]))
        for tube in (1, 3):
            out.append(line(idx, day, mon, hh, mm, 1, tube, "CBOE", 1, [rng.randrange(0, 8) for _ in range(32)]))
        for c in range(32):
            expect[c].append(ct[c])
        mm += 1
    return "\r\n".join(out) + "\r\n", [bytes(e) for e in expect]


def expect_fail_a(text, what):
    try:
        A.parse_monitor(text.encode(), MON)
    except A.ParseError:
        return
    sys.exit("selftest: parser A accepted " + what)


def expect_fail_b(text, what):
    try:
        B.parse_b(text.encode(), MON)
    except SystemExit:
        return
    sys.exit("selftest: parser B accepted " + what)


def replace_ct_field(text, nth, field, value):
    lines = text.split("\r\n")
    ct = [i for i, l in enumerate(lines) if "\tCT\t" in l]
    f = lines[ct[nth]].split("\t")
    f[field] = value
    lines[ct[nth]] = "\t".join(f)
    return "\r\n".join(lines)


def main():
    text, expect = synth()
    ra = A.parse_monitor(text.encode(), MON)
    chans_b, gaps_b, miss_b = B.parse_b(text.encode(), MON)
    assert ra["channels"] == expect == chans_b, "parsers disagree with synthetic truth"
    assert (ra["gap_count"], ra["missing_minutes"]) == (1, 2) == (gaps_b, miss_b), (ra["gap_count"], gaps_b)
    assert ra["type_counts"] == {"Ct": 1, "CT": 1500, "C1": 1500, "C2": 1500, "C3": 1500, "C4": 1500, "CBOE": 3000}
    assert ra["channels"][4].count(0) == 1500
    assert A.minute_to_iso(ra["first_minute"]) == "2023-06-30T22:01"
    assert B.ts_minutes(b"1 Jul 23", b"00:00:00") - B.ts_minutes(b"30 Jun 23", b"23:59:00") == 1
    assert A.minute_of("1 Jul 23", "00:00:00") - A.minute_of("30 Jun 23", "23:59:00") == 1
    assert B.ts_minutes(b"6 Jul 23", b"13:39:00") - A.minute_of("6 Jul 23", "13:39:00") == B.ts_minutes(b"1 Jan 00", b"00:00:00")

    # Fatal rules, both parsers.
    bad = replace_ct_field(text, 10, P.F_CH0 + 3, "256")
    expect_fail_a(bad, "value 256")
    expect_fail_b(bad, "value 256 (also breaks CT sum)")
    bad = replace_ct_field(text, 10, P.F_STATUS, "51")
    expect_fail_a(bad, "CT status 51")
    expect_fail_b(bad, "CT status 51")
    bad = replace_ct_field(text, 10, P.F_MONITOR, "8")
    expect_fail_a(bad, "wrong monitor number")
    expect_fail_b(bad, "wrong monitor number")
    bad = replace_ct_field(text, 10, P.F_TIME, "22:00:00")
    expect_fail_a(bad, "non-increasing time")
    expect_fail_b(bad, "non-increasing time")
    bad = replace_ct_field(text, 10, P.F_TYPE, "CX")
    expect_fail_a(bad, "unknown data type")
    expect_fail_b(bad, "unknown data type")
    bad = replace_ct_field(text, 10, P.F_CH0, "x")
    expect_fail_a(bad, "non-integer count")
    bad = text.replace("\r\n", "\tEXTRA\r\n", 3)
    expect_fail_a(bad, "43-field line")
    expect_fail_b(bad, "43-field line")
    bad = replace_ct_field(text, 10, P.F_CH0 + 3, str(int(text.split("\r\n")[1 + 10 * 7].split("\t")[P.F_CH0 + 3]) + 1))
    expect_fail_b(bad, "CT != C1+C2+C3+C4")

    # Leading CT minute without C1-C4 rows (as in the upstream w1118 files):
    # tolerated by parser B only for the first CT minute and only if all four
    # are absent; parser A ignores C rows and must be unaffected.
    def drop_beams(nth, which=(1, 2, 3, 4)):
        lines = text.split("\r\n")
        ct = [i for i, l in enumerate(lines) if "\tCT\t" in l]
        kill = set()
        for k in which:
            j = ct[nth] + k
            assert lines[j].split("\t")[P.F_TYPE] == "C%d" % k
            kill.add(j)
        return "\r\n".join(l for i, l in enumerate(lines) if i not in kill)
    lead = drop_beams(0)
    n_before = len(B.UNCHECKED_FIRST)
    assert B.parse_b(lead.encode(), MON)[0] == expect
    assert len(B.UNCHECKED_FIRST) == n_before + 1
    del B.UNCHECKED_FIRST[n_before:]
    assert A.parse_monitor(lead.encode(), MON)["channels"] == expect
    expect_fail_b(drop_beams(10), "C1-C4 missing at a non-leading minute")
    expect_fail_b(drop_beams(0, (2,)), "partial C rows at the leading minute")

    # Reader B on a synthetic zip with data descriptors like the upstream.
    with tempfile.TemporaryDirectory() as td:
        zpath = os.path.join(td, "t.zip")
        payload = text.encode()
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(P.member_name("a.txt"), b"hello" * 100)
            z.writestr(P.member_name("CS_Monitor7.txt"), payload)
        with zipfile.ZipFile(zpath) as z:
            pins = {i.filename[len(P.PREFIX):]: (i.CRC, i.compress_size, i.file_size, i.header_offset) for i in z.infolist()}
        saved = P.MEMBERS
        P.MEMBERS = pins
        try:
            with open(zpath, "rb") as fh:
                assert B.read_member_b(fh, "CS_Monitor7.txt") == payload
                P.MEMBERS = dict(pins, **{"a.txt": (pins["a.txt"][0] ^ 1,) + pins["a.txt"][1:]})
                try:
                    B.read_member_b(fh, "a.txt")
                    sys.exit("selftest: reader B accepted a bad CRC")
                except SystemExit as e:
                    if "selftest" in str(e):
                        raise
        finally:
            P.MEMBERS = saved
    print("selftest ok")


if __name__ == "__main__":
    main()
