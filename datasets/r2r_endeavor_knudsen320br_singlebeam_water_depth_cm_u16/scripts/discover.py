#!/usr/bin/env python3
"""Resolve the pinned R/V Endeavor Knudsen 320B/R singlebeam bag selection
(used by discover.sh; metadata only).

list:   print cruise, fileset, download_url, depart, arrive for every
        Endeavor 'Knudsen 320B/R' raw singlebeam fileset in format 100171
        ('NOAA SCS NMEA0183-style Knudsen $PKEL format') of the R2R singlebeam
        API listing. The one EN473 Knudsen 320B/R fileset in SounderSuite
        format 100034 and the Knudsen 3260 filesets are excluded by the
        model/format filter. Unbagged filesets (is_bagged false) are listed
        too; they are rejected later when no bag head can be read.
select: read the 64 KB bag heads and the resolved sizes, keep every bag whose
        bag-info.txt passes r2r_bag.check_bag_info (PDM 1.0 or CC0 1.0 only,
        Knudsen 320B/R, format 100171, raw, singlebeam) and whose payload
        members are all data/SingleBeam-Knudsen-PKEL99_*.Raw with
        file-info.txt equal to manifest-md5.txt, and in whose head most
        $PKEL99 lines carry the 12.0kHz / 5.00 / 1500 configuration in the
        12 kHz slot (r2r_bag.head_layout), then write sources.tsv, files.tsv
        and skipped.tsv.
        A payload member whose md5 already appeared in an earlier selected
        bag (in cruise order) is a cross-bag duplicate: it stays pinned (the
        bag is md5-checked whole) and files.tsv names the first copy in
        `duplicate_of` for documentation. Same-day members with different
        md5 (adjacent cruises sharing a turnaround day, logger restarts) are
        printed for review. The build does not trust this column: it applies
        its own timestamp-overlap rule to every group of members that share
        a file date (see sbes_build.py).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402


def cmd_list(disc: Path) -> None:
    rows = json.loads((disc / "singlebeam_filesets.json").read_text())["data"]
    keep = [
        r for r in rows
        if r.get("vessel_name") == "Endeavor" and r.get("format_id") == 100171
        and r.get("make_model_name") == "Knudsen 320B/R" and r.get("proclevel") == "raw"
    ]
    for r in sorted(keep, key=lambda r: (r["cruise_id"], r["fileset_id"])):
        print(f"{r['cruise_id']}\t{r['fileset_id']}\t{r['download_url']}\t"
              f"{r.get('depart_date') or ''}\t{r.get('arrive_date') or ''}\t"
              f"{'bagged' if r.get('is_bagged') else 'unbagged'}")


def cmd_select(disc: Path, sources_out: Path, files_out: Path, skipped_out: Path) -> None:
    sizes = {}
    for line in (disc / "bag_sizes.tsv").read_text().splitlines():
        parts = line.split("\t")
        if len(parts) == 4:
            sizes[parts[1]] = (parts[2], parts[3])
    chosen = []
    skipped = []
    seen_md5: dict[str, str] = {}
    seen_day: dict[str, tuple[str, str]] = {}
    same_day: list[tuple[str, str, str]] = []
    for line in (disc / "candidates.tsv").read_text().splitlines():
        cruise, fileset, url, depart, arrive, bagged = line.split("\t")
        head = disc / "heads" / f"{fileset}.head.gz"
        try:
            members = r2r_bag.tar_prefix_members(head.read_bytes())
        except Exception as exc:
            text = head.read_bytes()[:200].decode("utf-8", "replace").replace("\t", " ").replace("\n", " ") \
                if head.exists() else ""
            skipped.append((cruise, fileset, bagged, f"head_unreadable:{type(exc).__name__}:{text[:120]}"))
            continue
        bag_info = members.get("bag-info.txt")
        file_info = members.get("file-info.txt")
        manifest = members.get("manifest-md5.txt")
        if not bag_info or not file_info or not manifest:
            skipped.append((cruise, fileset, bagged, "tag_files_incomplete"))
            continue
        info = r2r_bag.parse_bag_info(bag_info.decode("utf-8"))
        problems = r2r_bag.check_bag_info(info, cruise, fileset)
        if problems:
            skipped.append((cruise, fileset, bagged, ";".join(problems)))
            continue
        files = r2r_bag.parse_file_info(file_info.decode("utf-8"))
        man = {}
        for mline in manifest.decode("utf-8").splitlines():
            if mline.strip():
                md5, path = mline.split(None, 1)
                man[path.strip()] = md5.lower()
        if {p: m for p, m, _ in files} != man:
            skipped.append((cruise, fileset, bagged, "file_info_manifest_mismatch"))
            continue
        if not files or not all(r2r_bag.DATA_MEMBER_RE.fullmatch(p) for p, _, _ in files):
            skipped.append((cruise, fileset, bagged, "not_pkel99_members"))
            continue
        layout = r2r_bag.head_layout(head.read_bytes())
        if layout != "lf12_v2":
            skipped.append((cruise, fileset, bagged, f"layout:{layout}"))
            continue
        final_url, length = sizes.get(fileset, ("", ""))
        if not length.isdigit() or not final_url.endswith(r2r_bag.bag_name(cruise, fileset)):
            skipped.append((cruise, fileset, bagged, f"size_or_url_unresolved:{final_url}"))
            continue
        dup = {}
        for p, m, size in files:
            if size == 0:
                pass  # empty logs share the empty md5; they are dropped by the build anyway
            elif m in seen_md5:
                dup[p] = seen_md5[m]
            else:
                seen_md5[m] = f"{cruise}/{p}"
            day = p.split("_")[1][:8]
            if day in seen_day and seen_day[day][1] != m:
                same_day.append((cruise, p, seen_day[day][0]))
            seen_day.setdefault(day, (f"{cruise}/{p}", m))
        days = sorted({p.split("_")[1][:8] for p, _, _ in files})
        d0, d1 = depart.replace("-", ""), arrive.replace("-", "")
        outside = sum(1 for d in days if d < d0 or d > d1)
        chosen.append(dict(cruise=cruise, fileset=fileset, url=url, final_url=final_url,
                           tar_bytes=int(length), license=info["R2R-License"],
                           oxum=info.get("Payload-Oxum", ""), files=sorted(files),
                           depart=depart, arrive=arrive, outside=outside, dup=dup))
    with sources_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tservice_url\tresolved_url\ttar_bytes\tpayload_oxum\t"
                 "data_files\tdata_bytes\tdepart_date\tarrive_date\tdays_outside_cruise\tlicense\n")
        for e in chosen:
            fh.write(f"{e['cruise']}\t{e['fileset']}\t{e['url']}\t{e['final_url']}\t{e['tar_bytes']}\t"
                     f"{e['oxum']}\t{len(e['files'])}\t{sum(f[2] for f in e['files'])}\t"
                     f"{e['depart']}\t{e['arrive']}\t{e['outside']}\t{e['license']}\n")
    with files_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tsize_bytes\tmd5\tduplicate_of\n")
        for e in chosen:
            for path, md5, size in e["files"]:
                fh.write(f"{e['cruise']}\t{e['fileset']}\t{path}\t{size}\t{md5}\t"
                         f"{e['dup'].get(path, '-')}\n")
    with skipped_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tapi_bagged\treason\n")
        for s in skipped:
            fh.write("\t".join(s) + "\n")
    for c, p, other in same_day:
        print(f"same_day_different_md5\t{c}/{p}\t{other}", file=sys.stderr)
    print(f"duplicates={sum(len(e['dup']) for e in chosen)} "
          f"same_day_different_md5={len(same_day)}", file=sys.stderr)
    print(f"selected={len(chosen)} skipped={len(skipped)} "
          f"tar_bytes={sum(e['tar_bytes'] for e in chosen)} "
          f"data_files={sum(len(e['files']) for e in chosen)} "
          f"data_bytes={sum(sum(f[2] for f in e['files']) for e in chosen)}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["list", "select"])
    ap.add_argument("--disc-dir", type=Path, required=True)
    ap.add_argument("--sources-out", type=Path)
    ap.add_argument("--files-out", type=Path)
    ap.add_argument("--skipped-out", type=Path)
    a = ap.parse_args()
    if a.command == "list":
        cmd_list(a.disc_dir)
    else:
        cmd_select(a.disc_dir, a.sources_out, a.files_out, a.skipped_out)


if __name__ == "__main__":
    main()
