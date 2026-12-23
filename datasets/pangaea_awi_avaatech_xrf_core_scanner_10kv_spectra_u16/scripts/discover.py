#!/usr/bin/env python3
"""Resolve cores.tsv / excluded.tsv from a probe directory (see discover.sh).

Probe layout: <probe>/<pangaea_id>/{jsonld.json, h1.txt, size.txt, tail.bin, [cd.bin]}
and <probe>/ids.tsv (pangaea_id<TAB>core label, the Kuhn, G (2015)
'awixrfraw2015' datasets in ascending PANGAEA id order).

Selection rule (no data values are looked at, only JSON-LD and ZIP central
directories):
  * JSON-LD license == CC BY 3.0, conditionsOfAccess == unrestricted;
  * a folder whose .spe members ALL have file names
    '<core>_<section> <depth>mm 12s 10kV <1199|1200|1201>uA F1.spe';
  * exactly one such folder in the ZIP (cores scanned twice in this regime,
    e.g. thawed/frozen or first/second run, are excluded as ambiguous);
  * all ZIP members stored between the first and the last member of that
    folder belong to the folder, so one byte range covers the run.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import xrfzip  # noqa: E402


def main() -> int:
    probe, out_dir = sys.argv[1], sys.argv[2]
    ids = [line.rstrip("\n").split("\t") for line in open(os.path.join(probe, "ids.tsv"), encoding="utf-8") if line.strip()]
    kept, excluded = [], []
    for pid, core in ids:
        d = os.path.join(probe, pid)
        try:
            j = json.load(open(os.path.join(d, "jsonld.json"), encoding="utf-8"))
        except (OSError, ValueError):
            excluded.append((pid, core, "no JSON-LD (401/unreachable at probe time)"))
            continue
        if j.get("license") != xrfzip.LICENSE_URL or j.get("conditionsOfAccess") != "unrestricted":
            excluded.append((pid, core, f"license/access {j.get('license')} {j.get('conditionsOfAccess')}"))
            continue
        dist = j["distribution"][0] if isinstance(j["distribution"], list) else j["distribution"]
        url = dist["contentUrl"]
        try:
            size = int(open(os.path.join(d, "size.txt")).read().strip())
            tail = open(os.path.join(d, "tail.bin"), "rb").read()
            cdoff, cdsz, n = xrfzip.parse_eocd(tail, size)
        except (OSError, ValueError) as exc:
            excluded.append((pid, core, f"zip directory not probed ({exc})"))
            continue
        base = size - len(tail)
        if cdoff >= base:
            cd = tail[cdoff - base:cdoff - base + cdsz]
        else:
            try:
                cd = open(os.path.join(d, "cd.bin"), "rb").read()
            except OSError:
                excluded.append((pid, core, "central directory not probed"))
                continue
        if len(cd) != cdsz:
            excluded.append((pid, core, "central directory size mismatch"))
            continue
        entries = xrfzip.parse_cd(cd, n)
        hdr = open(os.path.join(d, "h1.txt"), encoding="latin-1").read()
        lm = re.findall(r"(?im)^last-modified:\s*(.+?)\s*$", hdr)
        folders: dict[str, list[dict]] = {}
        for e in entries:
            if e["name"].endswith(".spe") and "/" in e["name"]:
                folders.setdefault(e["name"].rsplit("/", 1)[0], []).append(e)
        good = []
        for folder, spes in folders.items():
            metas = [xrfzip.parse_name(e["name"].rsplit("/", 1)[1]) for e in spes]
            if all(xrfzip.in_regime(m) for m in metas):
                good.append((folder, metas))
        if len(good) != 1:
            tens = sorted({f"{m['live']}s {m['ua']}uA {m['filter']}" if m else "unparsed-name"
                           for s in folders.values() if "10kV" in s[0]["name"].rsplit("/", 1)[1]
                           for m in (xrfzip.parse_name(s[0]["name"].rsplit("/", 1)[1]),)})
            mixed = sum(1 for s in folders.values()
                        if any(xrfzip.in_regime(xrfzip.parse_name(e["name"].rsplit("/", 1)[1])) for e in s))
            if good:
                why = f"{len(good)} folders in the 12s/1200uA/F1 regime (repeat scans, ambiguous)"
            elif mixed:
                why = "12s/1200uA/F1 spectra only in folders mixed with other settings"
            else:
                why = "no 12s/1200uA/F1 10 kV run folder"
            excluded.append((pid, core, f"{why} (first-spectrum 10 kV settings per folder: {', '.join(tens) or 'none'})"))
            continue
        folder, metas = good[0]
        members = xrfzip.run_entries(entries, folder)
        start = min(e["lho"] for e in members)
        last = max(e["lho"] for e in members)
        after = [e["lho"] for e in entries if e["lho"] > last]
        end = (min(after) if after else cdoff) - 1
        names = {e["name"] for e in members}
        intruders = [e["name"] for e in entries if start <= e["lho"] <= end and e["name"] not in names]
        if intruders:
            excluded.append((pid, core, f"run folder not contiguous ({len(intruders)} foreign members)"))
            continue
        spes = [e for e in members if e["name"].endswith(".spe")]
        uas = sorted({m["ua"] for m in metas})
        kept.append({
            "pangaea_id": pid, "core": core, "zip_url": url, "zip_size": size,
            "last_modified": lm[-1] if lm else "", "cd_offset": cdoff, "cd_size": cdsz, "cd_entries": n,
            "cd_sha256": hashlib.sha256(cd).hexdigest(), "run_folder": folder, "n_spectra": len(spes),
            "n_members": len(members), "span_start": start, "span_end": end,
            "tube_ua": "/".join(map(str, uas)), "license": j["license"],
        })
    cols = ["pangaea_id", "core", "zip_url", "zip_size", "last_modified", "cd_offset", "cd_size", "cd_entries",
            "cd_sha256", "run_folder", "n_spectra", "n_members", "span_start", "span_end", "tube_ua"]
    with open(os.path.join(out_dir, "cores.tsv"), "w", encoding="utf-8") as f:
        f.write("\t".join(cols) + "\n")
        for r in kept:
            f.write("\t".join(str(r[c]) for c in cols) + "\n")
    with open(os.path.join(out_dir, "excluded.tsv"), "w", encoding="utf-8") as f:
        f.write("pangaea_id\tcore\treason\n")
        for r in excluded:
            f.write("\t".join(r) + "\n")
    span = sum(r["span_end"] - r["span_start"] + 1 for r in kept)
    cds = sum(r["cd_size"] for r in kept)
    spectra = sum(r["n_spectra"] for r in kept)
    print(f"kept {len(kept)} cores, {spectra} spectra ({spectra * 4096} output bytes); "
          f"download spans {span} + central directories {cds} bytes; excluded {len(excluded)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
