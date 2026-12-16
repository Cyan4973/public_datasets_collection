"""Synthetic self-test of the l2Book parse paths in scripts/l2book.py (no network, no downloads).

Builds a synthetic hour of 20+20-level BTC snapshots in the exact upstream JSON Lines
shape, checks the exact sz -> 1e-5 lot and px -> USD conversions on both the build path
(parse_file, string arithmetic) and the independent verify path (verify_values, Decimal),
and checks that each documented rejection rule fires.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import l2book  # noqa: E402


def snapshot(t, mid, k):
    bids = [{"px": f"{mid - 1 - i - (i // 7)}.0", "sz": f"{(k * 31 + i * 7) % 13}.{(k * 7919 + i) % 100000:05d}".rstrip("0").rstrip("."), "n": 1 + (i + k) % 9} for i in range(20)]
    asks = [{"px": f"{mid + i + (i // 5)}.0", "sz": f"0.{(k * 104729 + i * 13) % 99999 + 1:05d}".rstrip("0"), "n": 1 + (i * k) % 5} for i in range(20)]
    for lv in bids + asks:
        if lv["sz"] in ("0", ""):
            lv["sz"] = "0.001"
    return {"time": "2025-06-01T00:00:00.000000000", "ver_num": 1,
            "raw": {"channel": "l2Book", "data": {"coin": "BTC", "time": t, "levels": [bids, asks]}}}


def make_hour(date="20250601", hour=0, n=6400, mutate=None):
    hs = l2book.hour_start_ms(date, hour)
    out = []
    for k in range(n):
        s = snapshot(hs + 300 + k * 560, 104500 + (k // 50) % 30, k)
        if mutate:
            mutate(k, s)
        out.append(json.dumps(s, separators=(",", ":")))
    return ("\n".join(out) + "\n").encode()


def expect_bad(raw, what):
    try:
        l2book.parse_file(raw, "20250601", 0)
    except l2book.Bad:
        return
    raise SystemExit("selftest_l2book: rule did not fire: " + what)


def main():
    # exact scalar conversions
    assert l2book.parse_sz("4.59026") == 459026
    assert l2book.parse_sz("0.44") == 44000
    assert l2book.parse_sz("0.0001") == 10
    assert l2book.parse_sz("12") == 1200000
    assert l2book.parse_sz("42949.67295") == 0xFFFFFFFF
    assert l2book.parse_px("104594.0") == 104594
    for bad in ("0.000001", "1.5e-3", "-1.0", "0", "0.00000", "42949.67296", " 1.0", "1."):
        try:
            l2book.parse_sz(bad)
        except l2book.Bad:
            continue
        raise SystemExit(f"selftest_l2book: sz {bad!r} accepted")
    for bad in ("104594", "104594.5", "104594.00", "0.0", "01.0"):
        try:
            l2book.parse_px(bad)
        except l2book.Bad:
            continue
        raise SystemExit(f"selftest_l2book: px {bad!r} accepted")

    raw = make_hour()
    sizes, prices, st = l2book.parse_file(raw, "20250601", 0)
    vs, vp, ns = l2book.verify_values(raw)
    assert ns == st["snapshots"] == 6400
    assert list(sizes) == vs and list(prices) == vp and len(vs) == 6400 * 40
    # spot-check native layout and exact lots against the JSON
    first = json.loads(raw.split(b"\n", 1)[0])["raw"]["data"]["levels"]
    flat = first[0] + first[1]
    assert [int(x["px"][:-2]) for x in flat] == list(prices[:40])
    assert [round(float(x["sz"]) * 100000) for x in flat] == list(sizes[:40])

    def set_level(field, value, side=0, idx=3, at=100):
        def m(k, s):
            if k == at:
                s["raw"]["data"]["levels"][side][idx][field] = value
        return m

    expect_bad(make_hour(mutate=set_level("sz", "1.123456")), "more than 5 size decimals")
    expect_bad(make_hour(mutate=set_level("px", "104000.5")), "non-integer price")
    expect_bad(make_hour(mutate=set_level("sz", "0")), "zero size")
    expect_bad(make_hour(mutate=set_level("n", 0)), "zero order count")

    def coin(k, s):
        if k == 5:
            s["raw"]["data"]["coin"] = "ETH"
    expect_bad(make_hour(mutate=coin), "coin != BTC")

    def short(k, s):
        if k == 7:
            s["raw"]["data"]["levels"][1].pop()
    expect_bad(make_hour(mutate=short), "19 ask levels")

    def crossed(k, s):
        if k == 9:
            s["raw"]["data"]["levels"][0][0]["px"] = s["raw"]["data"]["levels"][1][0]["px"]
    expect_bad(make_hour(mutate=crossed), "crossed book")

    def unsorted(k, s):
        if k == 11:
            lv = s["raw"]["data"]["levels"][1]
            lv[3], lv[4] = lv[4], lv[3]
    expect_bad(make_hour(mutate=unsorted), "unsorted asks")

    def coarse(k, s):
        if k == 13:
            for side in s["raw"]["data"]["levels"]:
                for i, lv in enumerate(side):
                    lv["px"] = f"{(104000 - 10 * i) if side is s['raw']['data']['levels'][0] else (104010 + 10 * i)}.0"
    expect_bad(make_hour(mutate=coarse), "$10-coarsened ladder")

    def late(k, s):
        if k == 20:
            s["raw"]["data"]["time"] += 4 * 3600000
    expect_bad(make_hour(mutate=late), "timestamp outside hour / decreasing")
    expect_bad(make_hour(n=600), "low-cadence regime (600 snapshots)")

    def replay(at, back_ms):
        def m(k, s):
            if k in at:
                s["raw"]["data"]["time"] -= 560 + back_ms  # behind the previous snapshot
        return m
    # one small reconnect inversion (the 20251106 h00 shape: -109 ms) is tolerated and counted
    _, _, st2 = l2book.parse_file(make_hour(mutate=replay({1214}, 109)), "20250601", 0)
    assert st2["time_inversions"] == 1, st2
    expect_bad(make_hour(mutate=replay({30}, 5000)), "time inversion > 1 s")
    expect_bad(make_hour(mutate=replay(set(range(30, 30 + 21 * 30, 30)), 50)), "more than 20 time inversions")
    _, _, st3 = l2book.parse_file(make_hour(mutate=replay(set(range(30, 30 + 20 * 30, 30)), 50)), "20250601", 0)
    assert st3["time_inversions"] == 20, st3

    # a gappy hour (the 20251110 h07 shape: 14 feed gaps of ~130 s at normal cadence) is kept
    lines = make_hour().split(b"\n")[:-1]
    gappy = [ln for k, ln in enumerate(lines) if not any(400 * g <= k < 400 * g + 232 for g in range(1, 15))]
    _, _, st4 = l2book.parse_file(b"\n".join(gappy) + b"\n", "20250601", 0)
    assert st4["snapshots"] == 6400 - 14 * 232 and st4["max_gap_ms"] == 233 * 560, st4
    # but a mostly empty hour is not
    expect_bad(b"\n".join(lines[:2400]) + b"\n", "fewer than 2,500 snapshots")
    print("selftest_l2book=ok")


if __name__ == "__main__":
    main()
