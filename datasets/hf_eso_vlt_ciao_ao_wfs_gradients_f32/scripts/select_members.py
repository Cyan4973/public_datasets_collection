#!/usr/bin/env python3
"""Discovery helper: derive the pinned members.tsv selection.

Inputs (produced by discover.sh / probe_member_headers.py):
  all_members.tsv  full tar member table of the 12 shards (4,501 rows)
  labels.csv       the dataset's label table (first member of train-000.tar)
  pool_probe.tsv   header probe of the middle record of every (night, telescope)
Rule: walk the 59 nights in time order; for each night take the middle record of
the next telescope in the cycle UT1->UT2->UT3->UT4 that observed that night.
Then add a second telescope (next in the cycle) for the 5 nights with the most
records, giving 64 records. Every chosen record was header-probed: both loops
'Closed', HO FRAMERATE within 1 Hz of 500 Hz, GRADIENTS axes [68, 2, 15000].
The gzip trailer (CRC32, ISIZE) of each chosen member is read with an 8-byte
range GET and pinned. Usage: select_members.py DISC_DIR LABELS POOL OUT
"""
from __future__ import annotations

import csv
import struct
import subprocess
import sys

BASE = ("https://huggingface.co/datasets/Emulated-Inc/sci-vlt-turbulence-from-ao-telemetry/"
        "resolve/bae8db0a4f1989458f23bc8a8108925da846ea14/")
CYCLE = ["UT1", "UT2", "UT3", "UT4"]
EXTRA_NIGHTS = 5


def main() -> None:
    disc, labels_path, pool_path, out_path = sys.argv[1:5]
    members = [l.rstrip("\n").split("\t") for l in open(f"{disc}/all_members.tsv")]
    assert members[0][4] == "labels.csv"
    members = members[1:]
    labels = list(csv.DictReader(open(labels_path)))
    assert [m[4] for m in members] == ["records/" + r["file"] for r in labels]
    probe = {}
    for line in open(pool_path):
        f = line.rstrip("\n").split("\t")
        probe[f[0]] = f
    groups: dict[tuple[str, str], list[int]] = {}
    nights: list[str] = []
    for i, r in enumerate(labels):
        if r["night"] not in nights:
            nights.append(r["night"])
        groups.setdefault((r["night"], r["telescope"]), []).append(i)

    def mid(night: str, ut: str) -> int:
        v = groups[(night, ut)]
        return v[len(v) // 2]

    chosen: list[int] = []
    cursor = 0
    used: dict[str, list[str]] = {}
    for night in nights:
        for k in range(4):
            ut = CYCLE[(cursor + k) % 4]
            if (night, ut) in groups:
                chosen.append(mid(night, ut))
                used[night] = [ut]
                cursor = (cursor + k + 1) % 4
                break
    by_size = sorted(nights, key=lambda n: (-sum(len(groups.get((n, u), [])) for u in CYCLE), n))
    for night in by_size[:EXTRA_NIGHTS]:
        first = CYCLE.index(used[night][0])
        for k in range(1, 4):
            ut = CYCLE[(first + k) % 4]
            if (night, ut) in groups:
                chosen.append(mid(night, ut))
                break
    chosen.sort()
    with open(out_path, "w") as out:
        out.write("shard\theader_offset\tdata_offset\tsize\tname\tnight\ttelescope\t"
                  "framerate_hz\tgzip_crc32\tgzip_isize\n")
        for i in chosen:
            shard, hoff, doff, size, name = members[i]
            lab = labels[i]
            p = probe[name.split("/")[-1]]
            assert p[2] == "Closed" and p[3] == "Closed" and p[5] == "[68, 2, 15000]", p
            assert abs(float(p[4]) - 500.0) <= 1.0, p
            end = int(doff) + int(size) - 1
            tail = subprocess.run(["curl", "-sSfL", "--max-time", "60", "-r", f"{end - 7}-{end}",
                                   f"{BASE}{shard}.tar"], capture_output=True, check=True).stdout
            crc, isize = struct.unpack("<II", tail)
            out.write(f"{shard}\t{hoff}\t{doff}\t{size}\t{name}\t{lab['night']}\t{lab['telescope']}\t"
                      f"{p[4]}\t{crc:08x}\t{isize}\n")
    print(f"selected {len(chosen)} records over {len({labels[i]['night'] for i in chosen})} nights")


if __name__ == "__main__":
    main()
