#!/usr/bin/env python3
"""Select the pinned HiSPARC station-days from the discover.sh API responses.

Selection rule (one regime: HiSPARC III electronics, firmware FPGA 30, four
scintillators, identical trigger):
  * station info lists exactly 4 scintillators on that day;
  * DAQ config of that day: master and slave both 'FPGA: 30'; trigger
    trig_low_signals == 3, trig_high_signals == 2, trig_and_or true
    (3 low OR 2 high), trig_external == 0; all eight low/high channel
    thresholds 81 / 150 (DAQ config units); coinctime 1.5 us;
  * num_events of that day >= 20,000 and >= 0.80 x the station's median daily
    count over the month (drops outage days).
Writes sources.tsv to stdout: station, date, num_events, bytes, sha256
(bytes/sha256 "-" until pinned after the first fetch).
"""
import json
import statistics
import sys
from pathlib import Path

disc = Path(sys.argv[1])
stations = [int(s) for s in sys.argv[2].split()]
days = [f"2020-03-{d:02d}" for d in range(1, 32)]

rows = []
for s in stations:
    counts = {d: int((disc / f"num_{s}_{d}.txt").read_text().strip()) for d in days}
    med = statistics.median(counts.values())
    for d in days:
        info = json.loads((disc / f"info_{s}_{d}.json").read_text())
        cfg = json.loads((disc / f"config_{s}_{d}.json").read_text())
        why = []
        if len(info.get("scintillators", [])) != 4:
            why.append("not 4 detectors")
        if "FPGA: 30" not in cfg.get("mas_version", "") or "FPGA: 30" not in cfg.get("slv_version", ""):
            why.append(f"firmware {cfg.get('mas_version')!r}")
        if (cfg.get("trig_low_signals"), cfg.get("trig_high_signals"), cfg.get("trig_and_or"), cfg.get("trig_external")) != (3, 2, True, 0):
            why.append("trigger")
        for side in ("mas", "slv"):
            for ch in (1, 2):
                if (cfg.get(f"{side}_ch{ch}_thres_low"), cfg.get(f"{side}_ch{ch}_thres_high")) != (81.0, 150.0):
                    why.append(f"{side}_ch{ch} thresholds")
        if cfg.get("coinctime") != 1.5:
            why.append("coinctime")
        n = counts[d]
        if n < 20000 or n < 0.80 * med:
            why.append(f"outage n={n} median={med:.0f}")
        if why:
            print(f"exclude {s} {d}: {'; '.join(why)}", file=sys.stderr)
            continue
        rows.append((s, d, n))

print("station\tdate\tnum_events\tbytes\tsha256")
for s, d, n in rows:
    print(f"{s}\t{d}\t{n}\t-\t-")
