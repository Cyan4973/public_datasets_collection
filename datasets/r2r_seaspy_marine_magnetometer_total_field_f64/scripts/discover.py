#!/usr/bin/env python3
"""Resolve the pinned SeaSPY bag selection (used by discover.sh).

list:   print cruise, fileset, download_url for every raw Marine Magnetics
        SeaSPY / SeaSPY2 fileset in the R2R magnetometer fileset API listing.
select: read the 64 KB bag heads and bag sizes; keep a bag when
          * bag-info.txt declares Public Domain Mark 1.0 or CC0 1.0, a SeaSPY
            model, one of the transceiver-ASCII formats (100040, 100050,
            100062, 100145), raw processing, and matching cruise/fileset ids;
          * file-info.txt equals manifest-md5.txt and every payload member is
            a daily SeaSPY raw log name;
          * the decompressed head holds at least 500 complete transceiver
            readings (r2r_bag.RECORD_RE) and they make up at least half of the
            ' F:' occurrences (this rejects BOB/CSV exports and the 2019-2020
            Falkor logger that truncates most readings to 'F:0dd X:...');
          * no non-empty payload md5 repeats one already selected;
        then write sources.tsv and files.tsv (all eligible bags are kept).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r2r_bag  # noqa: E402

EMPTY_MD5 = "d41d8cd98f00b204e9800998ecf8427e"
MIN_HEAD_RECORDS = 500


def cmd_list(disc: Path) -> None:
    rows = json.loads((disc / "magnetometer_filesets.json").read_text())["data"]
    keep = [
        r for r in rows
        if "SeaSPY" in (r.get("make_model_name") or "") and r.get("proclevel") == "raw"
        and r.get("total_bytes")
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
    seen_md5: dict[str, str] = {}
    for line in (disc / "candidates.tsv").read_text().splitlines():
        cruise, fileset, url = line.split("\t")
        head_bytes = (disc / "heads" / f"{fileset}.head.gz").read_bytes()
        try:
            members = r2r_bag.tar_prefix_members(head_bytes)
            raw = r2r_bag.tar_prefix_raw(head_bytes)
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
        man = {}
        for mline in manifest.decode("utf-8").splitlines():
            if mline.strip():
                md5, path = mline.split(None, 1)
                man[path.strip()] = md5.lower()
        if {p: m for p, m, _ in files} != man:
            skipped.append((cruise, fileset, "file_info_manifest_mismatch"))
            continue
        if not all(r2r_bag.DATA_MEMBER_RE.fullmatch(p) for p, _, _ in files):
            skipped.append((cruise, fileset, "unexpected_data_member"))
            continue
        n_rec = len(r2r_bag.RECORD_RE.findall(raw))
        n_f = raw.count(b" F:")
        if n_rec < MIN_HEAD_RECORDS or 2 * n_rec < n_f:
            skipped.append((cruise, fileset, f"head_records:{n_rec}/{n_f}"))
            continue
        dup = [m for _, m, _ in files if m != EMPTY_MD5 and m in seen_md5]
        if dup:
            skipped.append((cruise, fileset, f"duplicate_payload_of:{seen_md5[dup[0]]}"))
            continue
        final_url, length = sizes.get(fileset, ("", ""))
        if not length.isdigit() or not final_url.endswith(f"{cruise}_{fileset}_magnetometer.tar.gz"):
            skipped.append((cruise, fileset, "size_or_url_unresolved"))
            continue
        for _, m, _ in files:
            if m != EMPTY_MD5:
                seen_md5[m] = f"{cruise}/{fileset}"
        eligible.append(dict(cruise=cruise, fileset=fileset, url=url, final_url=final_url,
                             tar_bytes=int(length), license=info["R2R-License"],
                             model=info["R2R-DeviceModel"], format_id=info["R2R-FormatID"],
                             oxum=info.get("Payload-Oxum", ""), files=sorted(files),
                             head_records=n_rec, head_f=n_f))
    eligible.sort(key=lambda e: (e["format_id"], e["cruise"]))
    with sources_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tformat_id\tdevice_model\tservice_url\tresolved_url\ttar_bytes\t"
                 "payload_oxum\tdata_files\tdata_bytes\tlicense\n")
        for e in eligible:
            fh.write(f"{e['cruise']}\t{e['fileset']}\t{e['format_id']}\t{e['model']}\t{e['url']}\t"
                     f"{e['final_url']}\t{e['tar_bytes']}\t{e['oxum']}\t{len(e['files'])}\t"
                     f"{sum(f[2] for f in e['files'])}\t{e['license']}\n")
    with files_out.open("w") as fh:
        fh.write("cruise_id\tfileset_id\tmember\tsize_bytes\tmd5\n")
        for e in eligible:
            for path, md5, size in e["files"]:
                fh.write(f"{e['cruise']}\t{e['fileset']}\t{path}\t{size}\t{md5}\n")
    for s in skipped:
        print("skipped\t" + "\t".join(s), file=sys.stderr)
    for e in eligible:
        print(f"selected\t{e['cruise']}\t{e['fileset']}\t{e['format_id']}\thead_records={e['head_records']}/"
              f"{e['head_f']}\t{e['tar_bytes']}", file=sys.stderr)
    print(f"candidates={len(eligible) + len(skipped)} selected={len(eligible)} skipped={len(skipped)} "
          f"tar_bytes={sum(e['tar_bytes'] for e in eligible)} "
          f"data_files={sum(len(e['files']) for e in eligible)} "
          f"data_bytes={sum(sum(f[2] for f in e['files']) for e in eligible)}", file=sys.stderr)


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
