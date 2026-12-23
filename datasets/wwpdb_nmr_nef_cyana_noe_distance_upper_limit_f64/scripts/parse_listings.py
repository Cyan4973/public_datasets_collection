"""Parse wwPDB directory listings into the pinned file_list.tsv."""
import os
import re
import sys

PAT = re.compile(
    r'<a href="([0-9a-z]{4})_nmr-data\.nef\.gz">[^<]*</a></td><td>([^<]*)</td>'
    r'<td class="text-end">([^<]*)</td>'
)
UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2}
BASE = "https://files.wwpdb.org/pub/pdb/data/structures/divided/nmr_chemical_shifts"


def main():
    dirs_file, listing_dir, out = sys.argv[1:4]
    dirs = [d.strip() for d in open(dirs_file) if d.strip()]
    rows = []
    for d in dirs:
        text = open(os.path.join(listing_dir, d + ".html"), encoding="utf-8").read()
        if "</html>" not in text:
            raise SystemExit("truncated listing %s" % d)
        for m in PAT.finditer(text):
            pdb_id, modified, size_text = m.groups()
            if pdb_id[1:3] != d:
                raise SystemExit("entry %s in wrong subdirectory %s" % (pdb_id, d))
            num, unit = size_text.split()
            approx = int(round(float(num) * UNITS[unit]))
            rows.append((pdb_id, d, "%s/%s/%s_nmr-data.nef.gz" % (BASE, d, pdb_id), modified, size_text, approx))
    rows.sort()
    if len({r[0] for r in rows}) != len(rows):
        raise SystemExit("duplicate pdb ids")
    with open(out, "w") as fh:
        fh.write("pdb_id\tsubdir\turl\tlisted_modified\tlisted_size\tlisted_size_bytes_approx\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    print("files=%d approx_bytes=%d" % (len(rows), sum(r[5] for r in rows)))


if __name__ == "__main__":
    main()
