"""Resolve the pinned resources of solarchive_solana_tx_account_pre_balance_lamports_u64
from metadata fetched by discover.sh (no network here).

Input directory layout (written by discover.sh):
  pidx/<day>.json                 partition index (file list, size, sha256)
  footers/<day>.<file>.tail       last footer_len+8 bytes of each part file
  etags.tsv                       <day>/<file> <cdn etag> <content-range total>

Selection rule: candidate days are the 14 UTC days 2020-10-07..2020-10-20.
For each day the number of balance_changes.list.element.before level slots is
summed over every row group of every part file. Days are taken smallest first
while the cumulative output (8 bytes per slot, an upper bound on the realized
u64 output) stays within 1,000,000,000 bytes; the first day that does not fit
ends the selection. Output: files.tsv and chunks.tsv in the recipe directory.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import solpq  # noqa: E402

PATH = ("balance_changes", "list", "element", "before")
CAP = 1_000_000_000
DAYS = [f"2020-10-{d:02d}" for d in range(7, 21)]


def main():
    src, recipe = sys.argv[1], sys.argv[2]
    etags = {}
    with open(os.path.join(src, "etags.tsv")) as fh:
        for line in fh:
            key, etag, total = line.split()
            etags[key] = (etag, int(total))
    per_day = {}
    for day in DAYS:
        idx = json.load(open(os.path.join(src, "pidx", f"{day}.json")))
        if idx["partition"] != day:
            raise SystemExit(f"{day}: partition index names {idx['partition']}")
        files = []
        slots = 0
        for f in sorted(idx["files"], key=lambda x: x["name"]):
            stem = f["name"].removesuffix(".parquet")
            tail = open(os.path.join(src, "footers", f"{day}.{stem}.tail"), "rb").read()
            meta = solpq.read_footer(tail)
            el, max_rep, max_def = solpq.leaf_info(meta, PATH)
            if (el.get(1), el.get(2), el.get(6), el.get(7), el.get(8), max_rep, max_def) != (7, 16, 5, 9, 38, 1, 4):
                raise SystemExit(f"{day}/{stem}: unexpected before-column schema {el} rep={max_rep} def={max_def}")
            chunks = solpq.column_chunks(meta, PATH)
            if sum(n for n, _ in chunks) != meta[3]:
                raise SystemExit(f"{day}/{stem}: row-group rows do not sum to num_rows")
            flen = solpq.footer_length(tail[-8:])
            files.append((stem, f, flen, hashlib.sha256(tail).hexdigest(), meta[3], chunks))
            slots += sum(c["num_values"] for _, c in chunks)
        per_day[day] = (slots, files)
    chosen = []
    total = 0
    for day in sorted(DAYS, key=lambda d: (per_day[d][0], d)):
        need = per_day[day][0] * 8
        if total + need > CAP:
            print(f"stop at {day}: slots={per_day[day][0]} would bring output to {total + need}")
            break
        chosen.append(day)
        total += need
    chosen.sort()
    print("chosen", chosen, "output_upper_bound", total)
    with open(os.path.join(recipe, "files.tsv"), "w") as fo, open(os.path.join(recipe, "chunks.tsv"), "w") as co:
        fo.write("# day\tfile\tsize_bytes\tsha256\tcdn_etag\tfooter_len\tfooter_sha256\tnum_rows\tnum_row_groups\tbefore_slots\tbefore_chunk_bytes\n")
        co.write("# day\tfile\trow_group\tstart\tlength\tnum_values\tnum_rows\tuncompressed\n")
        for day in chosen:
            for stem, f, flen, fsha, nrows, chunks in per_day[day][1]:
                etag, size = etags[f"{day}/{stem}"]
                if size != f["size_bytes"]:
                    raise SystemExit(f"{day}/{stem}: CDN size {size} != partition index {f['size_bytes']}")
                nv = sum(c["num_values"] for _, c in chunks)
                cb = sum(c["length"] for _, c in chunks)
                fo.write(f"{day}\t{stem}\t{size}\t{f['sha256']}\t{etag}\t{flen}\t{fsha}\t{nrows}\t{len(chunks)}\t{nv}\t{cb}\n")
                for i, (n, c) in enumerate(chunks):
                    if c["codec"] != 1 or c["encodings"] != [0]:
                        print(f"note: {day}/{stem} rg{i} codec={c['codec']} encodings={c['encodings']}")
                    co.write(f"{day}\t{stem}\t{i}\t{c['start']}\t{c['length']}\t{c['num_values']}\t{n}\t{c['uncompressed']}\n")


if __name__ == "__main__":
    main()
