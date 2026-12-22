#!/usr/bin/env python3
"""Helper for discover.sh (one-off resolver of sources.tsv; not used by
download/build/verify).

Subcommands
  groups  <search.json>                -> TSV: group_key, identifier, recorder, site, season, date, licenseurl
  pick    <metadata.json>              -> TSV: name, size, md5, sha1, mtime, length  (or nothing)
  check   <prefix.flac>                -> JSON summary; exit 1 when the prefix is not the pinned profile
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import flacqlp as F  # noqa: E402

CC_BY = {"http://creativecommons.org/licenses/by/4.0/", "https://creativecommons.org/licenses/by/4.0/"}
ID_RE = re.compile(r"(?i)HNCSW([1-5])(\d{8})")
SLOT = "060000"  # first 40-minute file starting at or after 06:00:00 recorder time (dawn chorus window)
ADDED_BEFORE = "2021-01-01"  # Internet Archive derives before 2021 used libFLAC 1.3.1


def season(ymd: str) -> str:
    y, m = int(ymd[:4]), int(ymd[4:6])
    name = ["DJF", "DJF", "MAM", "MAM", "MAM", "JJA", "JJA", "JJA", "SON", "SON", "SON", "DJF"][m - 1]
    return f"{y + 1 if m == 12 else y}{name}"


def cmd_groups(path: str) -> None:
    docs = json.load(open(path))["response"]["docs"]
    groups = defaultdict(list)
    for x in docs:
        ident = x["identifier"]
        m = ID_RE.fullmatch(ident)
        if not m or x.get("licenseurl") not in CC_BY:
            continue
        if (x.get("addeddate") or "9999") >= ADDED_BEFORE:
            continue
        title = x.get("title", "")
        tm = re.fullmatch(r"HNCSW[1-5] \d{4}\.\d{2}\.\d{2} (.+) Soundscape", title)
        if not tm or tm.group(1) == "Unknown":
            continue
        rec, ymd = m.group(1), m.group(2)
        site = tm.group(1)
        groups[(rec, site, season(ymd))].append((ymd, ident, x["licenseurl"]))
    for key in sorted(groups):
        items = sorted(groups[key])
        ords = [date(int(y[:4]), int(y[4:6]), int(y[6:8])).toordinal() for y, _, _ in items]
        med = sorted(ords)[(len(ords) - 1) // 2]
        order = sorted(range(len(items)), key=lambda i: (abs(ords[i] - med), items[i][1].upper()))
        for i in order:
            ymd, ident, lic = items[i]
            print("|".join(key), ident, key[0], key[1], key[2], ymd, lic, sep="\t")


def cmd_pick(path: str) -> None:
    m = json.load(open(path))
    md = m.get("metadata", {})
    if md.get("licenseurl") not in CC_BY:
        return
    cands = []
    for f in m.get("files", []):
        name = f.get("name", "")
        mm = re.fullmatch(r"HNCSW[1-5]_\d{8}_(\d{6})\.flac", name)
        if not mm or f.get("source") != "derivative" or f.get("format") != "Flac":
            continue
        if not str(f.get("original", "")).endswith(".wav"):
            continue
        try:
            length = float(f.get("length", "0"))
        except ValueError:
            continue
        if not 2399.0 <= length <= 2401.0:
            continue
        if mm.group(1) >= SLOT:
            cands.append((mm.group(1), f))
    if not cands:
        return
    _, f = min(cands, key=lambda c: c[0])
    print(f["name"], f["size"], f["md5"], f["sha1"], f["mtime"], f["length"], md["licenseurl"], sep="\t")


def cmd_check(path: str) -> None:
    data = Path(path).read_bytes()
    meta = F.parse_metadata(data)
    out = {k: meta.get(k) for k in ("sample_rate", "channels", "bits_per_sample", "min_blocksize",
                                     "max_blocksize", "total_samples", "vendor", "audio_offset")}
    try:
        F.check_profile(meta)
        frames = list(F.walk(data, meta, partial=True))
        precs = sorted({s["precision"] for _, _, s in frames if s["kind"] == "LPC"})
        out["prefix_frames"] = len(frames)
        out["prefix_lpc_precisions"] = precs
        if len(frames) < 5 or precs != [F.EXPECTED_PRECISION]:
            raise F.FlacError(f"prefix frames {len(frames)}, LPC precisions {precs}")
    except F.FlacError as exc:
        out["error"] = str(exc)
        print(json.dumps(out))
        sys.exit(1)
    print(json.dumps(out))


if __name__ == "__main__":
    {"groups": cmd_groups, "pick": cmd_pick, "check": cmd_check}[sys.argv[1]](*sys.argv[2:])
