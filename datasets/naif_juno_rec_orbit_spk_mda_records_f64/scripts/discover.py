#!/usr/bin/env python3
"""Authoring-time helper for discover.sh: summary-chain stepping and pin tables.

  discover.py fward FILE_RECORD                 -> FWARD
  discover.py next FILE_RECORD SUMMARY_RECORD   -> NEXT
  discover.py tables WORK SOURCES_TSV SEGMENTS_TSV

Selection rule written to the tables:
  * files: every data/spk/juno_rec_YYMMDD_YYMMDD_YYMMDD.bsp listed in the PDS
    volume checksum table that contains at least one kept segment;
  * segments: SPK data type 1, target -61 (Juno), center 5 (Jupiter
    barycenter), frame 1 (J2000). Cruise/Earth-flyby arcs (center 10 or 399),
    satellite and planet segments (types 1/2/3 with other targets) are dropped
    and counted.
"""
from __future__ import annotations

import collections
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spk_type1 as spk  # noqa: E402

NAME_RE = re.compile(r"^juno_rec_\d{6}_\d{6}_\d{6}\.bsp$")


def keep(s: dict) -> bool:
    return s["type"] == 1 and s["target"] == -61 and s["center"] == 5 and s["frame"] == 1


def tables(work: Path, sources_out: Path, segments_out: Path) -> None:
    md5 = {}
    for line in (work / "checksum.tab").read_text(encoding="ascii").splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].startswith("data/spk/"):
            name = parts[1].rsplit("/", 1)[1]
            if NAME_RE.match(name):
                md5[name] = parts[0].lower()
    dropped = collections.Counter()
    file_rows, seg_rows = [], []
    for name in sorted(md5):
        fr_path = work / "hdr" / f"{name}.fr"
        fr_bytes = fr_path.read_bytes()
        header = (work / "hdr" / f"{name}.fr.h").read_text(encoding="latin-1")
        sizes = re.findall(r"(?im)^content-range: *bytes 0-1023/(\d+)", header)
        if not sizes:
            raise SystemExit(f"{name}: no Content-Range object size")
        size = int(sizes[-1])
        fr = spk.parse_file_record(fr_bytes)
        summaries = spk.walk_summaries(fr, lambda n, name=name: (work / "hdr" / f"{name}.s{n}").read_bytes())
        kept = [s for s in summaries if keep(s)]
        for s in summaries:
            if not keep(s):
                dropped[(s["type"], s["target"], s["center"], s["frame"])] += 1
        if not kept:
            print(f"skip {name}: no kept segment ({len(summaries)} summaries)")
            continue
        if fr["format"] != "BIG-IEEE":
            raise SystemExit(f"{name}: expected BIG-IEEE, got {fr['format']}")
        n_records = 0
        for s in kept:
            n = spk.type1_record_count(s["end"] - s["begin"] + 1)
            n_records += n
            seg_rows.append([name, s["ordinal"], s["summary_record"], s["target"], s["center"], s["frame"], s["type"],
                             s["begin"], s["end"], repr(s["et_begin"]), repr(s["et_end"]), n])
        file_rows.append([name, size, md5[name], fr["format"], fr["fward"], fr["bward"], fr["free"], len(summaries), len(kept), n_records])
    with sources_out.open("w", encoding="ascii") as fh:
        fh.write("file_name\tsize_bytes\tmd5\tformat\tfward\tbward\tfree\tn_summaries\tn_kept_segments\tn_kept_records\n")
        for r in file_rows:
            fh.write("\t".join(map(str, r)) + "\n")
    with segments_out.open("w", encoding="ascii") as fh:
        fh.write("file_name\tordinal\tsummary_record\ttarget\tcenter\tframe\ttype\tbegin_word\tend_word\tet_begin\tet_end\tn_records\n")
        for r in seg_rows:
            fh.write("\t".join(map(str, r)) + "\n")
    total_records = sum(r[-1] for r in seg_rows)
    print(f"archived={len(md5)} kept_files={len(file_rows)} kept_segments={len(seg_rows)} records={total_records} "
          f"primary_bytes={total_records * spk.MDA_WORDS * 8} download_bytes={sum(r[1] for r in file_rows)}")
    for key, count in sorted(dropped.items()):
        print(f"dropped type={key[0]} target={key[1]} center={key[2]} frame={key[3]}: {count}")


def main() -> None:
    cmd = sys.argv[1]
    if cmd == "fward":
        print(spk.parse_file_record(Path(sys.argv[2]).read_bytes())["fward"])
    elif cmd == "next":
        fr = spk.parse_file_record(Path(sys.argv[2]).read_bytes())
        nxt, _prv, _items = spk.parse_summary_record(Path(sys.argv[3]).read_bytes(), fr["endian"])
        print(nxt)
    elif cmd == "tables":
        tables(Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
