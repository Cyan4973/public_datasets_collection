#!/usr/bin/env python3
"""Range-only header walk of one GrandTour `hesai_points.tar`.

Usage: walk_members.py <mission> <tar_url> <tar_size> <out_dir>

Network I/O goes through curl (subprocess, -L each time: the HF resolve URL
redirects to a signed, expiring CDN URL that must never be cached). The tar is
walked header by header with windowed HTTP range GETs (about 45 GETs per tar);
member payloads larger than the window are skipped, never downloaded.

Selection (fixed rule): the middle intensity row chunk c = nchunks // 2 of
`hesai_points/intensity` (512 sweeps), the `hesai_points/time` chunks that
cover the same rows (two 256-row chunks), and the single `hesai_points/valid`
chunk (per-sweep valid point count).

Writes (atomically) <out_dir>/<mission>.members.tsv (every member) and
<out_dir>/<mission>.targets.json. A mission whose layout breaks the contract is
written as <mission>.skip.json with the reason instead.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hz_zarr as hz  # noqa: E402

WINDOW = 65536
GROUP = "hesai_points/"
UA = "openzl-public-datasets-grandtour-hesai-intensity/1.0"


class RangeReader:
    def __init__(self, url: str, total: int):
        self.url = url
        self.total = total
        self.buf_start = -1
        self.buf = b""
        self.requests = 0

    def read(self, off: int, n: int) -> bytes:
        if off + n > self.total:
            raise hz.DecodeError(f"read past archive end: {off}+{n} > {self.total}")
        if not (self.buf_start >= 0 and off >= self.buf_start and off + n <= self.buf_start + len(self.buf)):
            end = min(self.total, off + max(n, WINDOW)) - 1
            want = end - off + 1
            for attempt in range(6):
                proc = subprocess.run(
                    ["curl", "-fsSL", "--retry", "8", "--retry-delay", "3", "--retry-all-errors",
                     "--connect-timeout", "30", "--max-time", "180", "--user-agent", UA,
                     "-r", f"{off}-{end}", self.url],
                    capture_output=True,
                )
                if proc.returncode == 0 and len(proc.stdout) == want:
                    break
                print(f"range retry {attempt + 1} off={off} rc={proc.returncode} got={len(proc.stdout)} "
                      f"{proc.stderr.decode(errors='replace').strip()[:200]}", file=sys.stderr, flush=True)
                time.sleep(5 * (attempt + 1))
            else:
                raise SystemExit(f"FATAL: range read failed at {off}-{end} of {self.url}")
            self.requests += 1
            self.buf_start, self.buf = off, proc.stdout
        s = off - self.buf_start
        return self.buf[s:s + n]


def atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_text(text)
    os.replace(tmp, path)


def select(mission: str, members: dict, small: dict) -> dict:
    def meta(name: str) -> dict:
        if name not in small:
            raise hz.DecodeError(f"missing {name}")
        return json.loads(small[name])

    attrs = meta(GROUP + ".zattrs")
    if "Hesai XT-32" not in str(attrs.get("description", "")) or attrs.get("topic") != "hesai_points":
        raise hz.DecodeError(f"unexpected hesai_points/.zattrs: {attrs}")
    za = {a: meta(f"{GROUP}{a}/.zarray") for a in ("intensity", "time", "valid")}
    ci = hz.check_zarray("intensity", za["intensity"])
    ct = hz.check_zarray("time", za["time"])
    cv = hz.check_zarray("valid", za["valid"])
    if not (ci["n"] == ct["n"] == cv["n"]):
        raise hz.DecodeError(f"row counts differ: intensity {ci['n']} time {ct['n']} valid {cv['n']}")
    c = ci["nchunks"] // 2
    lo = c * ci["chunk_rows"]
    hi = min(ci["n"], lo + ci["chunk_rows"])
    wanted = [("intensity", f"{GROUP}intensity/{c}.0")]
    for tc in range(lo // ct["chunk_rows"], (hi - 1) // ct["chunk_rows"] + 1):
        wanted.append(("time", f"{GROUP}time/{tc}.0"))
    wanted.append(("valid", f"{GROUP}valid/0.0"))
    out = []
    for role, name in wanted:
        m = members.get(name)
        if m is None or m["typeflag"] not in ("0", "\0") or m["size"] <= 0:
            raise hz.DecodeError(f"missing chunk member {name}")
        out.append({"role": role, "member": name, "header_start": m["header_start"],
                    "data_offset": m["data_offset"], "size": m["size"]})
    return {"mission": mission, "zattrs": attrs, "zarrays": za, "intensity_chunk": c,
            "rows": [lo, hi], "n_sweeps": ci["n"], "members": out}


def main() -> None:
    mission, url, total, out_dir = sys.argv[1], sys.argv[2], int(sys.argv[3]), Path(sys.argv[4])
    out_dir.mkdir(parents=True, exist_ok=True)
    reader = RangeReader(url, total)
    t0 = time.time()
    members = {}
    lines = ["name\theader_start\tdata_offset\tsize\ttypeflag"]
    small = {}
    for m in hz.walk_tar(reader.read, total):
        if m["name"] in members:
            raise SystemExit(f"FATAL: {mission}: duplicate member {m['name']}")
        members[m["name"]] = m
        lines.append(f"{m['name']}\t{m['header_start']}\t{m['data_offset']}\t{m['size']}\t{m['typeflag']}")
        if m["name"].startswith(GROUP) and m["name"].endswith((".zarray", ".zattrs")) and 0 < m["size"] < 65536:
            small[m["name"]] = reader.read(m["data_offset"], m["size"])
    atomic_write(out_dir / f"{mission}.members.tsv", "\n".join(lines) + "\n")
    try:
        targets = select(mission, members, small)
    except (hz.DecodeError, ValueError) as exc:
        atomic_write(out_dir / f"{mission}.skip.json", json.dumps({"mission": mission, "reason": str(exc)}) + "\n")
        print(f"SKIP {mission}: {exc}", flush=True)
        return
    atomic_write(out_dir / f"{mission}.targets.json", json.dumps(targets, indent=1, sort_keys=True) + "\n")
    print(f"walked {mission} members={len(members)} requests={reader.requests} chunk={targets['intensity_chunk']} "
          f"rows={targets['rows']} seconds={time.time() - t0:.0f}", flush=True)


if __name__ == "__main__":
    main()
