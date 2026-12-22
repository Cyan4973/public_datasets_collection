"""Documentation probe: how the homogeneous export group was resolved (2026-12-21).

Not run by download.sh/build.sh. For every subject folder of SPARC 33 v3
files/primary it reads the anonymous bucket listing, then takes three 64 KiB
range GETs (head, middle, tail) of the data .txt with curl, and prints per
subject only: column count, time-step histogram, decimal-place histogram of
the pressure tokens and the hundredths digits seen. Source file names (which
embed patient metadata) are never printed.

Run from a scratch directory:  python3 -I probe_groups.py
Result on 2026-12-21: 22 subjects with a 0.1 s step and <= 2 decimals
(hundredths digit only 5); sub-01, 11, 13, 14, 15, 17, 39, 41 export 3-decimal
values (different processing); sub-27, 28, 29, 31 have a 0.02 s step.
"""
from __future__ import annotations

import re
import subprocess
import xml.etree.ElementTree as ET
from collections import Counter
from decimal import Decimal

HOST = "https://sparc-prod-aod-discover-publish50-use1.s3.amazonaws.com"
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


def curl(url: str, rng: str | None = None) -> bytes:
    cmd = ["curl", "-sf", "--max-time", "60"] + (["-r", rng] if rng else []) + [url]
    return subprocess.run(cmd, capture_output=True, check=True).stdout


def main() -> None:
    root = ET.fromstring(curl(f"{HOST}/?list-type=2&prefix=33/files/primary/"))
    for item in root.iter(f"{NS}Contents"):
        key = item.findtext(f"{NS}Key")
        size = int(item.findtext(f"{NS}Size"))
        parts = key.split("/")
        if len(parts) != 6 or not key.endswith(".txt") or key.endswith("_params.txt"):
            continue
        subject = parts[3]
        cols, steps, decs, hund = Counter(), Counter(), Counter(), Counter()
        for i, start in enumerate((0, size // 2, max(0, size - 65536))):
            text = curl(f"{HOST}/{key}", f"{start}-{start + 65535}").decode("latin-1")
            lines = re.split(r"\r\n|\r|\n", text)
            lines = lines[:-1] if i == 0 else lines[1:-1]
            rows = [ln.split("\t") for ln in lines if ln[:1].isdigit() or ln[:1] == "-"]
            times = [Decimal(r[0]) for r in rows]
            steps.update(str(b - a) for a, b in zip(times, times[1:]))
            for r in rows:
                cols[len(r)] += 1
                for tok in r[2:]:
                    d = len(tok.split(".")[1]) if "." in tok else 0
                    decs[d] += 1
                    if d == 2:
                        hund[tok[-1]] += 1
        print(subject, dict(cols), dict(steps.most_common(3)), dict(sorted(decs.items())), dict(hund))


if __name__ == "__main__":
    main()
