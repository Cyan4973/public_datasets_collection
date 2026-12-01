#!/usr/bin/env python3
"""Select the pinned day files from fetched labels (used by discover.sh only).

usage: discover_select.py <scratch_dir> <sources.tsv>

Keeps every DATA/FULL1/T77xx..T81xx day product whose label MISSION_PHASE_NAME
is a Voyager 1 planetary-mission phase (anything except
"VOYAGER 1 INTERSTELLAR MISSION") and whose FILE_RECORDS >= MIN_FILE_RECORDS.
A day file with fewer records cannot hold the build's minimum number of 4-s
spectra, so it is not downloaded.
"""
import collections
import hashlib
import os
import re
import sys

MIN_FILE_RECORDS = 1000
EXCLUDED_PHASE = "VOYAGER 1 INTERSTELLAR MISSION"


def main():
    scratch, out = sys.argv[1], sys.argv[2]
    md5 = {}
    with open(os.path.join(scratch, "CHECKSUMS.TXT")) as fh:
        for line in fh:
            parts = line.split()
            if len(parts) == 2 and parts[1].startswith("./DATA/FULL1/"):
                md5[parts[1][len("./DATA/FULL1/"):]] = parts[0]
    with open(os.path.join(scratch, "lbl_paths.txt")) as fh:
        paths = [p.strip() for p in fh if p.strip()]
    rows = []
    phases = collections.Counter()
    kept_phases = collections.Counter()
    skipped_small = 0
    for p in sorted(paths, key=lambda s: s.split("/")[1]):
        lbl = os.path.join(scratch, "lbl", p.replace("/", "_"))
        raw = open(lbl, "rb").read()
        if hashlib.md5(raw).hexdigest() != md5[p]:
            raise SystemExit(f"label MD5 mismatch {p}")
        text = raw.decode("ascii")

        def field(name):
            m = re.search(r"^\s*" + re.escape(name) + r"\s*=\s*\"?([^\"\r\n]*?)\"?\s*$", text, re.M)
            if not m:
                raise SystemExit(f"{p}: no {name}")
            return m.group(1).strip()

        assert field("RECORD_BYTES") == "48", p
        assert field("DATA_SET_ID") == "VG1-J/S/SS-PWS-2-RDR-SAFULL-V1.0", p
        assert field("INSTRUMENT_HOST_ID") == "VG1", p
        assert field("^STRUCTURE") == "VGRPWSEL.FMT", p
        nrec = int(field("FILE_RECORDS"))
        assert int(field("ROWS")) == nrec, p
        phase = field("MISSION_PHASE_NAME")
        phases[phase] += 1
        stem = p[:-4]
        dat = stem + ".DAT"
        if dat not in md5:
            raise SystemExit(f"no MD5 for {dat}")
        if phase == EXCLUDED_PHASE:
            continue
        if nrec < MIN_FILE_RECORDS:
            skipped_small += 1
            continue
        kept_phases[phase] += 1
        rows.append([field("PRODUCT_ID"), stem, field("START_TIME"), field("STOP_TIME"),
                     phase, str(nrec), str(48 * nrec), md5[dat], str(len(raw)), md5[p]])
    with open(out, "w") as fh:
        fh.write("product_id\tpath_stem\tstart_time\tstop_time\tmission_phase\tfile_records"
                 "\tdat_size\tdat_md5\tlbl_size\tlbl_md5\n")
        for r in rows:
            fh.write("\t".join(r) + "\n")
    print("labels", len(paths), "phases", dict(phases))
    print("kept", len(rows), dict(kept_phases), "skipped_small", skipped_small,
          "dat_bytes", sum(int(r[6]) for r in rows), "lbl_bytes", sum(int(r[8]) for r in rows))


if __name__ == "__main__":
    main()
