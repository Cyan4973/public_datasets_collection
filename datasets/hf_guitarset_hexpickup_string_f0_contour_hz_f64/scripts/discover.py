"""Resolve the pinned byte ranges of the GuitarSet HF repack (used by discover.sh).

Input: the HF tree listing JSON of data/train at the pinned revision and a
directory of trailing byte ranges (`NNNN.tail`, >= footer length + 8) of each
parquet file. Output (stdout): resources.tsv with, per file,
  * the exact footer range  [size - 8 - footer_len, size)   (+ sha256)
  * per row group, the `track_id` column chunk range
  * per row group, the `f0_by_string.list.element.list.element.hz` column chunk
    range [min(dictionary_page_offset, data_page_offset), + total_compressed_size)
"""

from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gsparquet as g  # noqa: E402

HZ = "f0_by_string.list.element.list.element.hz"


def main():
    tree_json, tails_dir = sys.argv[1], sys.argv[2]
    tree = json.load(open(tree_json, encoding="utf-8"))
    files = sorted((x["path"], x["size"], x["lfs"]["oid"]) for x in tree if x["path"].endswith(".parquet"))
    print("#local_name\tfile\tstart\tend_excl\tsize\tkind\trow_group\tnum_values\tsha256")
    tot = {"footer": 0, "track_id": 0, "hz": 0}
    nvals = 0
    for path, size, oid in files:
        stem = os.path.basename(path)[:-len(".parquet")]
        tail = open(os.path.join(tails_dir, stem + ".tail"), "rb").read()
        meta, meta_len = g.read_footer(tail)
        fstart = size - 8 - meta_len
        footer = tail[len(tail) - 8 - meta_len :]
        print(f"footers/{stem}.footer.bin\t{path}\t{fstart}\t{size}\t{len(footer)}\tfooter\t-\t-\t{hashlib.sha256(footer).hexdigest()}")
        tot["footer"] += len(footer)
        for kind, col in (("track_id", "track_id"), ("hz", HZ)):
            for cc in g.column_chunks(meta, col):
                if cc["end"] > fstart:
                    raise SystemExit(f"{path}: column chunk overlaps footer")
                n = cc["end"] - cc["start"]
                print(f"chunks/{stem}_rg{cc['row_group']}.{kind}.bin\t{path}\t{cc['start']}\t{cc['end']}\t{n}\t{kind}\t{cc['row_group']}\t{cc['num_values']}\t-")
                tot[kind] += n
                if kind == "hz":
                    nvals += cc["num_values"]
    print(f"# totals bytes footer={tot['footer']} track_id={tot['track_id']} hz={tot['hz']} hz_level_slots={nvals}", file=sys.stderr)


if __name__ == "__main__":
    main()
