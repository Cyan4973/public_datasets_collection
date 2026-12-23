#!/usr/bin/env python3
"""Helpers for discover.sh: parse DARTS Apache listings of sxt_daily1/ and
derive the pinned every-7th-file selection (sources.tsv). Parses only files
fetched by curl in discover.sh; does no network I/O itself."""
import os
import re
import sys

YEARS = range(1991, 2002)
STEP = 7
NAME = re.compile(r"^sfd(\d{4})(\d{2})(\d{2})\.gif$")


def hrefs(path):
    with open(path, encoding="latin-1") as fh:
        return re.findall(r'href="([^"?/][^"]*)"', fh.read())


def months(work):
    for y in YEARS:
        for h in hrefs(os.path.join(work, "years", f"{y}.html")):
            m = re.fullmatch(r"(\d{2})/", h)
            if not m:
                print(f"note: unexpected entry {y}/{h}", file=sys.stderr)
                continue
            print(f"{y}/{m.group(1)}")


def select(work):
    files = []
    other = []
    for y in YEARS:
        for h in hrefs(os.path.join(work, "years", f"{y}.html")):
            if not re.fullmatch(r"\d{2}/", h):
                continue
            mm = h[:2]
            for f in hrefs(os.path.join(work, "months", f"{y}{mm}.html")):
                m = NAME.match(f)
                if not m:
                    other.append(f"{y}/{mm}/{f}")
                    continue
                if (m.group(1), m.group(2)) != (str(y), mm):
                    raise SystemExit(f"file {f} in wrong directory {y}/{mm}")
                files.append((f"{m.group(1)}{m.group(2)}{m.group(3)}", f"{y}/{mm}", f))
    files.sort()
    dates = [d for d, _, _ in files]
    if len(set(dates)) != len(dates):
        raise SystemExit("duplicate dates in listings")
    sel = files[::STEP]
    print(f"listed sfd files: {len(files)} ({files[0][0]}..{files[-1][0]}); "
          f"other entries: {len(other)} {other[:5]}; selected every {STEP}th: {len(sel)}",
          file=sys.stderr)
    with open(os.path.join(work, "selected.tsv"), "w") as fh:
        for d, ym, f in sel:
            fh.write(f"{d}\t{ym}\t{f}\n")
    with open(os.path.join(work, "all_listed.tsv"), "w") as fh:
        for d, ym, f in files:
            fh.write(f"{d}\t{ym}\t{f}\n")


def finalize(work, out):
    rows = []
    for line in open(os.path.join(work, "selected.tsv")):
        d, ym, f = line.rstrip("\n").split("\t")
        hdr = open(os.path.join(work, "heads", f + ".hdr"), encoding="latin-1").read()
        blocks = [b for b in re.split(r"\r?\n\r?\n", hdr) if b.strip()]
        last = blocks[-1]
        if not re.match(r"HTTP/\S+ 200", last):
            raise SystemExit(f"{f}: final HEAD status not 200: {last.splitlines()[0]}")
        cl = re.search(r"(?im)^content-length:\s*(\d+)", last)
        lm = re.search(r"(?im)^last-modified:\s*(.+?)\s*$", last)
        if not cl:
            raise SystemExit(f"{f}: no content-length")
        rows.append((d, ym, f, int(cl.group(1)), lm.group(1) if lm else ""))
    with open(out, "w") as fh:
        fh.write("date\tdir\tfile\tsize_bytes\tlast_modified\n")
        for r in rows:
            fh.write("\t".join(map(str, r)) + "\n")
    print(f"wrote {out}: {len(rows)} files, {sum(r[3] for r in rows)} bytes", file=sys.stderr)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "months":
        months(sys.argv[2])
    elif cmd == "select":
        select(sys.argv[2])
    elif cmd == "finalize":
        finalize(sys.argv[2], sys.argv[3])
    else:
        raise SystemExit(f"unknown command {cmd}")
