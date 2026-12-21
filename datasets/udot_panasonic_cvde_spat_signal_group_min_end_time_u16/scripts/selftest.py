"""Self-test of the build and verify decoders on synthetic Socrata-format shards.

Usage: selftest.py <scratch_dir>

Writes two synthetic gzip CSV hour shards in the exact SODA export layout
(all fields quoted, doubled inner quotes, pretty-printed multi-line J2735
MovementState JSON with shuffled element order, absent timing, timing with
only minEndTime, maxEndTime before/after minEndTime, hour wrap), then checks
that build.build_day and verify.rederive_day agree byte-for-byte with an
independently computed expectation, including the drop policy (a constant
group, an exact twin and a 95 % twin must be dropped).
"""
import csv
import gzip
import io
import json
import os
import random
import shutil
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import pins  # noqa: E402
import verify  # noqa: E402


def synth_values(n, rng):
    v = {g: [] for g in pins.SIGNAL_GROUPS}
    t = 35000
    for i in range(n):
        t = (t + 1) % 36000
        v[1].append((t + 37 * (i // 50)) % 36000)
        v[2].append((i * 7) % 36000 if i % 13 else pins.UNAVAILABLE)
        v[3].append((t * 3 + i // 9) % 36000)
        v[4].append(rng.randrange(0, 36000))
        v[5].append((i // 3) % 36000)
        v[7].append(v[2][i] if i % 20 else (v[2][i] + 1) % 36000)  # 95 % twin of 2
        v[8].append(1234)                                         # constant -> degenerate
    v[6] = list(v[2])                                             # exact twin of 2
    return v


def write_shard(path, day, hour, vals, lo, hi, rng):
    buf = io.StringIO(newline="")
    w = csv.writer(buf, quoting=csv.QUOTE_ALL, lineterminator="\n")
    w.writerow(pins.CSV_FIELDS)
    for i in range(lo, hi):
        # every 97th message repeats the previous timestamp (the source has
        # distinct messages sharing one tmstp_utc)
        k = i - lo
        sec = (k - (1 if k % 97 == 1 else 0)) * 0.1
        ts = f"{day}T{hour:02d}:{int(sec // 60):02d}:{sec % 60:06.3f}"
        arr = []
        for g in pins.SIGNAL_GROUPS:
            v = vals[g][i]
            if v == pins.UNAVAILABLE:
                s = {"eventState": "unavailable"}
            elif i % 3 == 0:
                s = {"eventState": "stop-And-Remain", "timing": {"minEndTime": v}}
            elif i % 3 == 1:
                s = {"eventState": "protected-Movement-Allowed", "timing": {"maxEndTime": 35999, "minEndTime": v}}
            else:
                s = {"eventState": "permissive-clearance", "timing": {"minEndTime": v, "maxEndTime": 0}}
            arr.append({"signalGroup": g, "state-time-speed": [s]})
        rng.shuffle(arr)
        w.writerow([ts, f"{i:032x}", json.dumps(arr, indent=2)])
    with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
        f.write(buf.getvalue())


def main():
    scratch = sys.argv[1]
    if os.path.isdir(scratch):
        shutil.rmtree(scratch)
    os.makedirs(scratch)
    rng = random.Random(7)
    n = 1500
    vals = synth_values(n, rng)
    day = "2025-02-02"
    p0 = os.path.join(scratch, "h00.csv.gz")
    p1 = os.path.join(scratch, "h01.csv.gz")
    write_shard(p0, day, 0, vals, 0, 700, rng)
    write_shard(p1, day, 1, vals, 700, n, rng)
    task = (9999, day, [(p0, 700), (p1, n - 700)], n)

    res = build.build_day(task)
    _, _, ver = verify.rederive_day(task)
    expect_kept = [1, 2, 3, 4, 5]
    assert res["kept"] == expect_kept, res["kept"]
    assert sorted(ver) == expect_kept, sorted(ver)
    assert set(res["dropped"]) == {"6", "7", "8"}, res["dropped"]
    assert res["dropped"]["8"].startswith("degenerate"), res["dropped"]
    assert "signal group 2" in res["dropped"]["6"] and "signal group 2" in res["dropped"]["7"], res["dropped"]
    for g in expect_kept:
        want = struct.pack(f"<{n}H", *vals[g])
        assert res["samples"][g] == want, f"build mismatch group {g}"
        assert ver[g] == want, f"verify mismatch group {g}"
    assert res["groups"]["2"]["timing_absent_by_state"] == {"unavailable": sum(1 for v in vals[2] if v == pins.UNAVAILABLE)}

    # negative cases: both decoders must reject these
    bad_states = [
        '[{"signalGroup": 1, "state-time-speed": [{"eventState": "x", "timing": {"minEndTime": 36000}}]}]',
        '[{"signalGroup": 1, "state-time-speed": [{"eventState": "x", "timing": {"maxEndTime": 5}}]}]',
    ]
    full = [{"signalGroup": g, "state-time-speed": [{"eventState": "x", "timing": {"minEndTime": 5}}]} for g in range(1, 8)]
    bad_states.append(json.dumps(full))                                     # missing group 8
    two = full + [{"signalGroup": 8, "state-time-speed": [{"eventState": "x", "timing": {"minEndTime": 1}},
                                                          {"eventState": "y", "timing": {"minEndTime": 2}}]}]
    bad_states.append(json.dumps(two))                                      # two state-time-speed entries
    for s in bad_states:
        for fn, exc in ((build.decode_states, build.BuildError), (verify.parse_states, verify.VerifyError)):
            try:
                fn(s)
            except exc:
                continue
            raise AssertionError(f"{fn.__module__}.{fn.__name__} accepted bad input {s[:80]}")
    print("selftest ok: build and verify decoders agree on synthetic shards; drop policy and rejections checked")


if __name__ == "__main__":
    main()
