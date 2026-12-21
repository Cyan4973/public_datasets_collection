#!/usr/bin/env python3
"""Resolve the pinned R/V Endeavor Gyro1 bag selection (used by discover.sh).

list:   print cruise, fileset, download_url for every Endeavor Sperry MK-37
        raw gyrocompass fileset (format 100167) of the pinned CRUISES in the
        R2R gyro fileset API listing (each cruise has two filesets: Gyro1 and
        Gyro2).
select: read the 64 KB bag heads and bag sizes, keep per cruise the one bag
        whose bag-info.txt passes r2r_bag.check_bag_info (PDM 1.0 / CC0 1.0,
        Sperry MK-37, format 100167, raw) and whose payload members are all
        data/Gyro1-HDT_*.Raw, then write sources.tsv and files.tsv.

CRUISES is a hand-pinned spread over 2017-2024 (one to three cruises per
year), chosen from the 134 Endeavor cruises with MK-37 filesets to favour
transits and surveys with turns over in-port days. That means few logged days
outside the depart..arrive dates, and it skips format-100052 bags (EN591,
EN593) and bags dominated by port days (e.g. EN724, which logs 5 of its 8 days
before departure). The total stays near 0.5 GB of tar.gz.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402

CRUISES = (
    "EN599", "EN613", "EN619", "EN637", "EN643", "EN650", "EN659", "EN662",
    "EN664", "EN675", "EN682", "EN696", "EN703", "EN707", "EN726",
)


def cmd_list(disc: Path) -> None:
    rows = json.loads((disc / "gyro_filesets.json").read_text())["data"]
    keep = [
        r for r in rows
        if r.get("vessel_name") == "Endeavor" and r.get("cruise_id") in CRUISES
        and r.get("format_id") == 100167 and r.get("make_model_name") == "Sperry MK-37"
        and r.get("proclevel") == "raw"
    ]
    for r in sorted(keep, key=lambda r: (r["cruise_id"], r["fileset_id"])):
        print(f"{r['cruise_id']}\t{r['fileset_id']}\t{r['download_url']}\t"
              f"{r.get('depart_date') or ''}\t{r.get('arrive_date') or ''}")


def cmd_select(disc: Path, sources_out: Path, files_out: Path) -> None:
    sizes = {}
    for line in (disc / "bag_sizes.tsv").read_text().splitlines():
        parts = line.split("\t")
        if len(parts) == 4:
            sizes[parts[1]] = (parts[2], parts[3])
    chosen: dict[str, dict] = {}
    skipped = []
    for line in (disc / "candidates.tsv").read_text().splitlines():
        cruise, fileset, url, depart, arrive = line.split("\t")
        head = disc / "heads" / f"{fileset}.head.gz"
        try:
            members = r2r_bag.tar_prefix_members(head.read_bytes())
        except Exception as exc:
            skipped.append((cruise, fileset, f"head_unreadable:{type(exc).__name__}"))
            continue
        bag_info = members.get("bag-info.txt")
        file_info = members.get("file-info.txt")
        manifest = members.get("manifest-md5.txt")
        if not bag_info or not file_info or not manifest:
            skipped.append((cruise, fileset, "tag_files_incomplete"))
            continue
        info = r2r_bag.parse_bag_info(bag_info.decode("utf-8"))
        problems = r2r_bag.check_bag_info(info, cruise, fileset)
        if problems:
            skipped.append((cruise, fileset, ";".join(problems)))
            continue
        files = r2r_bag.parse_file_info(file_info.decode("utf-8"))
        man = {}
        for mline in manifest.decode("utf-8").splitlines():
            if mline.strip():
                md5, path = mline.split(None, 1)
                man[path.strip()] = md5.lower()
        if {p: m for p, m, _ in files} != man:
            skipped.append((cruise, fileset, "file_info_manifest_mismatch"))
            continue
        if not all(r2r_bag.DATA_MEMBER_RE.fullmatch(p) for p, _, _ in files):
            skipped.append((cruise, fileset, "not_gyro1_hdt"))
            continue
        final_url, length = sizes.get(fileset, ("", ""))
        if not length.isdigit() or not final_url.endswith(r2r_bag.bag_name(cruise, fileset)):
            skipped.append((cruise, fileset, "size_or_url_unresolved"))
            continue
        if cruise in chosen:
            raise SystemExit(f"two Gyro1 bags for {cruise}")
        days = sorted({p.split("_")[1][:8] for p, _, _ in files})
        d0, d1 = depart.replace("-", ""), arrive.replace("-", "")
        outside = sum(1 for d in days if d < d0 or d > d1)
        chosen[cruise] = dict(cruise=cruise, fileset=fileset, url=url, final_url=final_url,
                              tar_bytes=int(length), license=info["R2R-License"],
                              oxum=info.get("Payload-Oxum", ""), files=sorted(files),
                              depart=depart, arrive=arrive, outside=outside)
    missing = [c for c in CRUISES if c not in chosen]
    if missing:
        raise SystemExit(f"no eligible Gyro1 bag for {missing}")
    selected = [chosen[c] for c in sorted(chosen)]
    with sources_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tservice_url\tresolved_url\ttar_bytes\tpayload_oxum\t"
                 "data_files\tdata_bytes\tdepart_date\tarrive_date\tdays_outside_cruise\tlicense\n")
        for e in selected:
            fh.write(f"{e['cruise']}\t{e['fileset']}\t{e['url']}\t{e['final_url']}\t{e['tar_bytes']}\t"
                     f"{e['oxum']}\t{len(e['files'])}\t{sum(f[2] for f in e['files'])}\t"
                     f"{e['depart']}\t{e['arrive']}\t{e['outside']}\t{e['license']}\n")
    with files_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tsize_bytes\tmd5\n")
        for e in selected:
            for path, md5, size in e["files"]:
                fh.write(f"{e['cruise']}\t{e['fileset']}\t{path}\t{size}\t{md5}\n")
    for s in skipped:
        print("skipped\t" + "\t".join(s), file=sys.stderr)
    print(f"selected={len(selected)} tar_bytes={sum(e['tar_bytes'] for e in selected)} "
          f"data_files={sum(len(e['files']) for e in selected)} "
          f"data_bytes={sum(sum(f[2] for f in e['files']) for e in selected)}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["list", "select"])
    ap.add_argument("--disc-dir", type=Path, required=True)
    ap.add_argument("--sources-out", type=Path)
    ap.add_argument("--files-out", type=Path)
    a = ap.parse_args()
    if a.command == "list":
        cmd_list(a.disc_dir)
    else:
        cmd_select(a.disc_dir, a.sources_out, a.files_out)


if __name__ == "__main__":
    main()
