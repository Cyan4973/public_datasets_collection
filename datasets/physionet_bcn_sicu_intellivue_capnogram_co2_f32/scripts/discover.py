#!/usr/bin/env python3
"""Regenerate sources.tsv from locally fetched discovery material.

Inputs (fetched by discover.sh into WORK):
  metadata.json, SHA256SUMS.txt, vitals_index.html (nginx listing of vitals/,
  exact byte sizes) and heads/<stem>.head (first 16,384 bytes of each pool
  file, a partial gzip stream).

Selection rule (pinned):
  1. pool  = metadata sessions with duration_minutes >= 60,
             n_waveform_tracks >= 3 and file_size_mb <= 40;
  2. keep  = pool files whose partial-gunzipped head lists a track named CO2
             with rectype 1 (waveform), recfmt 1 (float32), srate 62.5 Hz,
             gain 1, offset 0, AND a numeric track AWAY_CO2_ET (files without
             it carried all-zero CO2 tracks in 4 of 4 probes);
  3. sort keep by filename (M files) and take the N = 65 evenly spaced
     entries keep[(2i+1)*M // (2N)], i = 0..N-1.
"""

from __future__ import annotations

import io
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import vital_co2 as V  # noqa: E402

N_SELECT = 65


def main() -> None:
    work = Path(sys.argv[1])
    out = Path(sys.argv[2])
    meta = {s["filename"]: s for s in json.loads((work / "metadata.json").read_text())["sessions"]}
    html = (work / "vitals_index.html").read_text()
    size = {m.group(1): int(m.group(2)) for m in re.finditer(r"(vitals_\d{5}\.vital)</a>\s+\S+\s+\S+\s+(\d+)", html)}
    sha = {}
    for line in (work / "SHA256SUMS.txt").read_text().splitlines():
        digest, path = line.split()
        if path.startswith("vitals/"):
            sha[path.split("/")[-1]] = digest
    pool = sorted(f for f, s in meta.items()
                  if s["duration_minutes"] >= 60 and s["n_waveform_tracks"] >= 3 and s["file_size_mb"] <= 40)
    keep = []
    for fn in pool:
        head = (work / "heads" / (fn[:-6] + ".head")).read_bytes()
        co2 = None
        et = False
        ntrk = 0
        for typ, p in V.iter_packets(io.BytesIO(head)):
            if typ == 0:
                t = V.parse_trkinfo(p)
                ntrk += 1
                if t["name"] == "CO2":
                    co2 = t
                elif t["name"] == "AWAY_CO2_ET":
                    et = True
        if ntrk != meta[fn]["n_tracks"]:
            print(f"warning {fn}: head lists {ntrk} of {meta[fn]['n_tracks']} tracks", file=sys.stderr)
        if co2 and et and (co2["rectype"], co2["recfmt"], co2["srate"], co2["gain"], co2["offset"]) == (1, 1, 62.5, 1.0, 0.0):
            keep.append((fn, co2["tid"]))
    m = len(keep)
    sel = [keep[(2 * i + 1) * m // (2 * N_SELECT)] for i in range(N_SELECT)]
    with open(out, "w") as o:
        o.write("filename\tsize_bytes\tsha256\tco2_tid\tduration_minutes\tn_waveform_tracks\n")
        for fn, tid in sel:
            o.write(f"{fn}\t{size[fn]}\t{sha[fn]}\t{tid}\t{meta[fn]['duration_minutes']}\t{meta[fn]['n_waveform_tracks']}\n")
    print(f"pool={len(pool)} co2_with_et={m} selected={len(sel)} bytes={sum(size[f] for f, _ in sel)}")


if __name__ == "__main__":
    main()
