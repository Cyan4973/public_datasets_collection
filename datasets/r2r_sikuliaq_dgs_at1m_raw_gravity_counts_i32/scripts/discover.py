#!/usr/bin/env python3
"""Resolve the pinned R/V Sikuliaq DgS AT1M raw bag selection (used by discover.sh).

list:   print cruise, fileset, download_url for every Sikuliaq 'DgS AT1M [raw]'
        fileset (format 100558, proclevel raw, bagged) in the R2R gravimeter
        fileset API listing. '[processed]' filesets (format 100569) and other
        ships are excluded.
select: read the 64 KB bag heads and bag sizes, keep bags whose bag-info.txt
        declares Public Domain Mark 1.0 or CC0 1.0 (plus model/format/raw/
        identity checks, file-info == manifest-md5, only grav_dgs_33_raw
        members), order them by cruise id and keep every second eligible bag
        (indices 0, 2, 4, ...), then write sources.tsv and files.tsv.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402

SELECT_STEP = 2


def cmd_list(disc: Path) -> None:
    rows = json.loads((disc / "gravimeter_filesets.json").read_text())["data"]
    keep = [
        r for r in rows
        if r.get("vessel_name") == "Sikuliaq" and r.get("format_id") == 100558
        and r.get("make_model_name") == "DgS AT1M [raw]" and r.get("proclevel") == "raw"
        and r.get("is_bagged") and r.get("download_url")
    ]
    for r in sorted(keep, key=lambda r: (r["cruise_id"], r["fileset_id"])):
        print(f"{r['cruise_id']}\t{r['fileset_id']}\t{r['download_url']}")


def cmd_select(disc: Path, sources_out: Path, files_out: Path) -> None:
    sizes = {}
    for line in (disc / "bag_sizes.tsv").read_text().splitlines():
        parts = line.split("\t")
        if len(parts) == 4:
            sizes[parts[1]] = (parts[2], parts[3])
    eligible = []
    skipped = []
    for line in (disc / "candidates.tsv").read_text().splitlines():
        cruise, fileset, url = line.split("\t")
        head = disc / "heads" / f"{fileset}.head.gz"
        try:
            members = r2r_bag.tar_prefix_members(head.read_bytes())
        except Exception as exc:  # unreachable bag (e.g. HTML error page)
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
        man = r2r_bag.parse_manifest_md5(manifest.decode("utf-8"))
        if {p: m for p, m, _ in files} != man:
            skipped.append((cruise, fileset, "file_info_manifest_mismatch"))
            continue
        if not all(r2r_bag.DATA_MEMBER_RE.fullmatch(p) for p, _, _ in files):
            skipped.append((cruise, fileset, "unexpected_data_member"))
            continue
        final_url, length = sizes.get(fileset, ("", ""))
        if not length.isdigit() or not final_url.endswith(f"{cruise}_{fileset}_gravimeter.tar.gz"):
            skipped.append((cruise, fileset, "size_or_url_unresolved"))
            continue
        eligible.append(dict(cruise=cruise, fileset=fileset, url=url, final_url=final_url,
                             tar_bytes=int(length), license=info["R2R-License"],
                             oxum=info.get("Payload-Oxum", ""), files=sorted(files)))
    selected = eligible[::SELECT_STEP]
    with sources_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tservice_url\tresolved_url\ttar_bytes\tpayload_oxum\t"
                 "data_files\tdata_bytes\tlicense\n")
        for e in selected:
            fh.write(f"{e['cruise']}\t{e['fileset']}\t{e['url']}\t{e['final_url']}\t{e['tar_bytes']}\t"
                     f"{e['oxum']}\t{len(e['files'])}\t{sum(f[2] for f in e['files'])}\t{e['license']}\n")
    with files_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tsize_bytes\tmd5\n")
        for e in selected:
            for path, md5, size in e["files"]:
                fh.write(f"{e['cruise']}\t{e['fileset']}\t{path}\t{size}\t{md5}\n")
    for s in skipped:
        print("skipped\t" + "\t".join(s), file=sys.stderr)
    print(f"candidates={len(eligible) + len(skipped)} eligible={len(eligible)} skipped={len(skipped)} "
          f"eligible_tar_bytes={sum(e['tar_bytes'] for e in eligible)} "
          f"eligible_files={sum(len(e['files']) for e in eligible)} "
          f"selected={len(selected)} tar_bytes={sum(e['tar_bytes'] for e in selected)} "
          f"data_files={sum(len(e['files']) for e in selected)} "
          f"data_bytes={sum(f[2] for e in selected for f in e['files'])}", file=sys.stderr)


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
