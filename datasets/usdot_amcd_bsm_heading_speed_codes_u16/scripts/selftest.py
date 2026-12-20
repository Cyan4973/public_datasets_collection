"""Synthetic self-test: build.py and verify.py must agree with hand-computed
J2735 codes, collapse multi-RSU relay copies identically, apply the same
missing/sentinel policy and reject off-lattice and degenerate records.

Relay-copy cases (DEDUP_WINDOW_MS = 50):
  (a) one BSM via 2 RSUs 5 ms apart                       -> 1 message
  (b) one BSM via 3 RSUs at +0, +3, +40 ms                -> 1 message
  (c) two identical-payload BSMs 100 ms apart (native)    -> 2 messages
  (d) copy of message k arriving after message k+1 but
      within 50 ms of k                                   -> collapsed
  (e) same-ms rows with different payloads                -> both kept
  plus boundaries: identical payload +49 ms -> collapsed, +50 ms -> kept;
  identical payload at the same ms -> collapsed.

Usage: selftest.py <scratch_dir>
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import pins  # noqa: E402
import verify  # noqa: E402

HEADER = ",".join(f'"{f}"' for f in pins.CSV_FIELDS) + "\n"


def write_csv(path, rows):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(HEADER)
        for r in rows:
            fh.write(",".join(f'"{x}"' for x in r) + "\n")


def fmt(code, step):
    """Socrata-style text: 7 decimals, or a bare integer for whole numbers."""
    from decimal import Decimal
    v = Decimal(code) * Decimal(step)
    if v == v.to_integral_value():
        return str(int(v))
    return f"{v:.7f}"


def payload(i, s_txt, h_txt):
    """Part-I payload fields in pins.PAYLOAD_FIELDS order."""
    vals = {
        "latitude": f"{38.9 + i * 1e-5:.7f}", "longitude": f"{-77.2 + i * 1e-5:.7f}",
        "elevation": "124.2000000", "speed": s_txt, "heading": h_txt,
        "longitudinal_acceleration": "-0.0800000", "lateral_acceleration": "0.2300000",
        "vertical_acceleration": "-1", "yaw_rate": "0", "steering_wheel_angle": "1.5000000",
        "brake_applied_status": "0000",
    }
    return [vals[f] for f in pins.PAYLOAD_FIELDS]


def row(rid, t, mode, pl, obu="32", test="5"):
    r = [""] * len(pins.CSV_FIELDS)
    r[pins.COL[":id"]] = rid
    r[pins.COL["obu_id"]] = obu
    r[pins.COL["test_no"]] = test
    r[pins.COL["time_received"]] = str(t)
    r[pins.COL["mode_of_transmission"]] = str(mode)
    for f, v in zip(pins.PAYLOAD_FIELDS, pl):
        r[pins.COL[f]] = v
    return r


def main():
    scratch = sys.argv[1]
    os.makedirs(scratch, exist_ok=True)
    assert pins.DEDUP_WINDOW_MS == 50
    rows = []
    expected = []   # (t, rid, h, s) of the messages that must survive
    t0 = 1479309556796
    copies = 0
    missing_exp = sentinel_exp = 0
    pl_prev = None
    for i in range(1200):
        h = (i * 37) % 28800
        s = (i * 7) % 1200
        t = t0 + 100 * i
        if i == 51:                 # (d) message k+1 arrives only 20 ms after k
            t = t0 + 100 * 50 + 20
        s_txt, h_txt = fmt(s, pins.SPEED_STEP), fmt(h, pins.HEADING_STEP)
        if i == 20:
            s_txt = ""              # empty field -> missing
        if i == 21:
            h_txt = "360"           # heading unavailable -> sentinel
        if i == 22:
            s_txt = "163.8200000"   # speed unavailable -> sentinel
        if i == 31:                 # (c) native repeat: identical payload to i=30, 100 ms later
            pl = list(pl_prev)
            h, s = exp_prev
        else:
            pl = payload(i, s_txt, h_txt)
        rid = f"row-m{i:05d}"
        rows.append(row(rid, t, 87, pl))
        if i == 20:
            missing_exp += 1
        elif i in (21, 22):
            sentinel_exp += 1
        else:
            expected.append((t, rid, h, s))
        if i % 3 == 0 and i not in (50, 70, 71):     # (a) second RSU, +5 ms
            rows.append(row(f"row-c{i:05d}", t + 5, 88, pl))
            copies += 1
        if i == 40:                 # (b) RSUs at +3 and +40 ms (on top of +5 from (a))
            rows.append(row("row-c40b", t + 3, 89, pl))
            rows.append(row("row-c40c", t + 40, 90, pl))
            copies += 2
        if i == 50:                 # (d) copy of k after k+1 (k+1 at +20), at +45
            rows.append(row("row-c50d", t + 45, 89, pl))
            copies += 1
        if i == 60:                 # (e) same ms, different payload -> kept, ordered by :id
            pl_e = payload(100000, fmt(1, pins.SPEED_STEP), fmt(2, pins.HEADING_STEP))
            rows.append(row("row-a00060", t, 91, pl_e))
            expected.append((t, "row-a00060", 2, 1))
            # identical payload at the same ms -> collapsed
            rows.append(row("row-z00060", t, 92, pl))
            copies += 1
        if i == 70:                 # boundary: +50 ms is a new message (kept)
            rows.append(row("row-c70", t + 50, 88, pl))
            expected.append((t + 50, "row-c70", h, s))
        if i == 71:                 # boundary: +49 ms is a relay copy
            rows.append(row("row-c71", t + 49, 88, pl))
            copies += 1
        pl_prev, exp_prev = pl, (h, s)
    expected.sort()
    exp_h = [e[2] for e in expected]
    exp_s = [e[3] for e in expected]
    # scramble physical order; both readers must not depend on it
    rows = rows[700:] + rows[:700]
    good = os.path.join(scratch, "good.csv")
    write_csv(good, rows)

    rec = build.read_group(good, 32, 5)
    assert rec["heading"] == exp_h, "build heading codes"
    assert rec["speed"] == exp_s, "build speed codes"
    assert rec["relay_copies_dropped"] == copies, (rec["relay_copies_dropped"], copies)
    assert rec["missing_dropped"] == missing_exp and rec["sentinel_dropped"] == sentinel_exp, rec
    assert rec["source_rows"] == len(rows)
    build.qc(rec)
    vh, vs, info = verify.rederive(good, 32, 5)
    assert vh == exp_h and vs == exp_s, f"verify codes {info}"
    assert info["dups"] == copies and info["missing"] == missing_exp and info["sentinel"] == sentinel_exp, info

    # hand-rolled splitter: bare empty fields and "" escapes
    assert verify.split_line('"a",,"b""c",7') == ["a", "", 'b"c', "7"]
    assert verify.split_line('"x","",""') == ["x", "", ""]

    # off-lattice heading -> record rejected by both
    bad = [list(r) for r in rows]
    bad[5][pins.COL["heading"]] = "12.3456000"
    badp = os.path.join(scratch, "offlattice.csv")
    write_csv(badp, bad)
    try:
        build.read_group(badp, 32, 5)
        raise AssertionError("build accepted off-lattice heading")
    except build.RecordReject:
        pass
    assert verify.rederive(badp, 32, 5)[0] is None, "verify accepted off-lattice heading"

    # degenerate record (>= 80 % zeros) -> rejected by both
    deg = []
    for i in range(1200):
        z = i % 10 < 8
        pl = payload(i, "0" if z else fmt(i, pins.SPEED_STEP), "0" if z else fmt(i * 11, pins.HEADING_STEP))
        deg.append(row(f"row-{i:05d}", t0 + 100 * i, 87, pl))
    degp = os.path.join(scratch, "degenerate.csv")
    write_csv(degp, deg)
    try:
        build.qc(build.read_group(degp, 32, 5))
        raise AssertionError("build accepted degenerate record")
    except build.RecordReject:
        pass
    assert verify.rederive(degp, 32, 5)[0] is None, "verify accepted degenerate record"
    print(f"selftest ok: {len(rows)} synthetic rows -> {len(exp_h)} messages, {copies} relay copies; "
          f"relay-collapse cases a-e, missing/sentinel/lattice/degenerate paths agree")


if __name__ == "__main__":
    main()
