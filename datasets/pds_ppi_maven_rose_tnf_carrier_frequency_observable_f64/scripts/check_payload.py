"""Semantic payload checks used by download.sh (pure stdlib).

  check_payload.py inventory <csv> <sources.tsv>
      every pinned product must be listed (version 1.0) in the collection inventory.
  check_payload.py label <label.xml> <product_id> <dat_bytes>
      parse the label, check identity, file size, table tiling and DT16 layout;
      print "<offset> <length> <records>" for the DT16 table.
  check_payload.py table <table.bin> <label.xml>
      validate every 220-byte DT16 record header (NJPL, CHDO types/lengths,
      format code 16) and the label record count; print a one-line summary.
  check_payload.py evidence <readme.txt> <bundle.xml>
      check the bundle readme/label identify the MAVEN ROSE raw bundle.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tnf  # noqa: E402


def die(msg):
    print(f"FATAL {msg}", file=sys.stderr)
    sys.exit(1)


def cmd_inventory(csv_path, sources):
    lids = set()
    with open(csv_path, "r", encoding="ascii") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            kind, lidvid = line.split(",", 1)
            if kind != "P":
                die(f"unexpected inventory row {line!r}")
            lid, ver = lidvid.split("::")
            prefix = "urn:nasa:pds:maven.rose.raw:data.tnf:"
            if not lid.startswith(prefix):
                die(f"unexpected LID {lid}")
            lids.add((lid[len(prefix):], ver))
    if len(lids) != 1167:
        die(f"inventory has {len(lids)} products, expected 1167")
    n = 0
    with open(sources) as fh:
        next(fh)
        for line in fh:
            pid = line.split("\t")[0]
            if (pid, "1.0") not in lids:
                die(f"pinned product {pid} not in inventory")
            n += 1
    print(f"inventory_ok products={len(lids)} pinned={n}")


def cmd_label(path, product_id, dat_bytes):
    try:
        lab = tnf.parse_label(path)
    except (tnf.LabelError, Exception) as exc:  # XML errors included
        die(f"label {path}: {exc}")
    want_lid = "urn:nasa:pds:maven.rose.raw:data.tnf:" + product_id
    if lab["lid"] != want_lid:
        die(f"label LID {lab['lid']} != {want_lid}")
    stem = os.path.basename(path)[:-4]
    if lab["file_name"] != stem + ".dat":
        die(f"label file_name {lab['file_name']} != {stem}.dat")
    if lab["file_size"] != int(dat_bytes):
        die(f"label file_size {lab['file_size']} != pinned .dat size {dat_bytes}")
    names = [t["name"] for t in lab["tables"]]
    if not any("Data Type 16" in n for n in names):
        die("no DT16 table")
    t = lab["dt16"]
    print(t["offset"], t["records"] * tnf.RECORD_LENGTH, t["records"])


def cmd_table(path, label_path):
    lab = tnf.parse_label(label_path)
    with open(path, "rb") as fh:
        blob = fh.read()
    n = 0
    prev = {}  # (dl_dss_id, dl_chan_num) -> last time tag; channels may interleave
    try:
        for r in tnf.iter_records(blob, lab):
            t = tnf.abs_time(r["year"], r["doy"], r["sec"])
            key = (r["dl_dss_id"], r["dl_chan_num"])
            if key in prev and t <= prev[key]:
                raise tnf.RecordError(f"record {r['i']}: time not increasing in stream dss={key[0]} chan={key[1]}")
            prev[key] = t
            n += 1
    except tnf.RecordError as exc:
        die(f"table {path}: {exc}")
    print(f"table_ok records={n} streams={len(prev)}")


def cmd_evidence(readme, bundle):
    with open(readme, "r", encoding="utf-8", errors="replace") as fh:
        txt = fh.read()
    if "MAVEN" not in txt or "ROSE" not in txt:
        die("readme does not mention MAVEN ROSE")
    with open(bundle, "r", encoding="utf-8") as fh:
        b = fh.read()
    for needle in ("urn:nasa:pds:maven.rose.raw", "10.17189/1517632",
                   "urn:nasa:pds:maven.rose.raw:data.tnf::1.33"):
        if needle not in b:
            die(f"bundle label lacks {needle}")
    print("evidence_ok")


def main():
    if len(sys.argv) < 2:
        die("usage")
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "inventory":
        cmd_inventory(*args)
    elif cmd == "label":
        cmd_label(*args)
    elif cmd == "table":
        cmd_table(*args)
    elif cmd == "evidence":
        cmd_evidence(*args)
    else:
        die(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
