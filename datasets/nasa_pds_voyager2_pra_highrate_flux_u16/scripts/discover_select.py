#!/usr/bin/env python3
"""Write sources.tsv from the labels/headers fetched by discover.sh.

usage: discover_select.py <scratch_dir> <sources.tsv>
"""
import hashlib
import os
import re
import struct
import sys

DAT_SIZE = 1280028
FREQS = (921600, 614400, 614400, 307200)


def label_value(text, key):
    m = re.search(r"^\s*" + key + r"\s*=\s*(.+?)\s*$", text, re.M)
    if not m:
        raise SystemExit(f"missing {key}")
    return m.group(1).strip().strip('"').strip()


def main():
    scratch, out = sys.argv[1], sys.argv[2]
    md5 = {}
    with open(os.path.join(scratch, "CHECKSUMS.TXT"), encoding="ascii") as fh:
        for line in fh:
            parts = line.split()
            if len(parts) == 2:
                md5[parts[1].lstrip(".").lstrip("/")] = parts[0]
    stems = [s.strip() for s in open(os.path.join(scratch, "stems.txt")) if s.strip()]
    rows = []
    for stem in stems:
        name = os.path.basename(stem)
        lbl_path = os.path.join(scratch, "lbl", name + ".LBL")
        raw = open(lbl_path, "rb").read()
        text = raw.decode("ascii")
        if hashlib.md5(raw).hexdigest() != md5[stem + ".LBL"]:
            raise SystemExit(f"{stem}.LBL MD5 differs from CHECKSUMS.TXT")
        assert label_value(text, "DATA_SET_ID") == "VG2-N-PRA-2-RDR-HIGHRATE-60MS-V1.0", stem
        assert label_value(text, "PRODUCT_ID") == name + ".DAT", stem
        phase = label_value(text, "MISSION_PHASE_NAME")
        assert phase == "NEPTUNE ENCOUNTER", (stem, phase)
        cf = label_value(text, "CENTER_FREQUENCY")
        assert tuple(int(float(x)) for x in cf.strip("()").split(",")) == FREQS, (stem, cf)
        assert float(label_value(text, "BANDWIDTH")) == 200.0, stem
        assert re.search(r'\^F1_F2_TIME_SERIES\s*=\s*\("' + name + r'\.DAT",\s*29 <BYTES>\)', text), stem
        assert re.search(r'\^F3_F4_TIME_SERIES\s*=\s*\("' + name + r'\.DAT",\s*640029 <BYTES>\)', text), stem
        hdr = open(os.path.join(scratch, "hdr", name + ".hdr"), "rb").read()
        assert len(hdr) == 28, stem
        year, doy, hh, mm, ss, sc, _fi, _ff = struct.unpack(">HHBBBBHB", hdr[:11])
        freqs = struct.unpack(">IIII", hdr[11:27])
        assert sc == 2 and freqs == FREQS and hdr[27] == 200, (stem, sc, freqs, hdr[27])
        start = label_value(text, "START_TIME")
        stop = label_value(text, "STOP_TIME")
        assert start.startswith(f"{year:04d}-"), (stem, start, year)
        rows.append((start, name, stem, stop, phase, md5[stem + ".DAT"], len(raw), md5[stem + ".LBL"]))
    rows.sort()
    with open(out, "w", encoding="ascii") as fh:
        fh.write("product_id\tpath_stem\tstart_time\tstop_time\tmission_phase\tdat_size\tdat_md5\tlbl_size\tlbl_md5\n")
        for start, name, stem, stop, phase, dmd5, lsize, lmd5 in rows:
            fh.write(f"{name}\t{stem}\t{start}\t{stop}\t{phase}\t{DAT_SIZE}\t{dmd5}\t{lsize}\t{lmd5}\n")
    print(f"wrote {len(rows)} frames; label bytes {sum(r[6] for r in rows)}; "
          f"DAT bytes {DAT_SIZE * len(rows)}; {rows[0][0]} .. {rows[-1][0]}")


if __name__ == "__main__":
    main()
