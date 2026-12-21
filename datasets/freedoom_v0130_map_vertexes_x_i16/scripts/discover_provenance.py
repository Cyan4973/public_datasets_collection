#!/usr/bin/env python3
"""Documentation tool: how scripts/map_provenance_v0.13.0.tsv was reviewed.

NOT run by download/build/verify (they only read the pinned TSV). Needs a
blob-less clone of https://github.com/freedoom/freedoom made outside the
repository, e.g.

  git clone --filter=blob:none --no-checkout https://github.com/freedoom/freedoom.git /tmp/fdrepo
  python3 discover_provenance.py /tmp/fdrepo 'blastfrog|sodaholic|cwolf|jenesis|jimmy|weasel'

It walks every commit touching levels/ up to tag v0.13.0 (--no-renames, raw
blob ids) and gives each tag-time level file a content lineage: a blob that
already existed elsewhere is a move/copy (lineage carried over), otherwise
the commit is appended to the lineage of the path's previous blob (an edit;
over-inclusive for wholesale replacements). It prints the lineage entries
whose author, subject or path matches the pattern (or all lineages when no
pattern is given).

Known blind spot, handled by manual review: slot swaps that also rename the
map marker (e.g. 0f9fbb6, 2022, E1M5<->E1M9; 9ec0188, 2022, episode 2) change
the blob, so they look like edits. Those commits were inspected by file size
(`git show --stat`): CWolfRu's C1M9 (139,279 bytes) moved into the E1M5 slot
in 0f9fbb6 and is still there at the tag (excluded); his C2M6 (135,132 bytes)
and C2M7 (120,275 bytes) left the game in 9ec0188.
"""
import re
import subprocess
import sys

TAG = "v0.13.0"
Z = "0" * 40


def main():
    repo = sys.argv[1]
    flag = re.compile(sys.argv[2], re.I) if len(sys.argv) > 2 else None
    out = subprocess.run(
        ["git", "-C", repo, "log", "--reverse", "--raw", "--no-renames", "--no-abbrev",
         "--format=@@%H|%an|%ad|%s", "--date=short", TAG, "--", "levels"],
        capture_output=True, text=True, check=True).stdout
    commits, cur = [], None
    for line in out.splitlines():
        if line.startswith("@@"):
            h, a, d, s = line[2:].split("|", 3)
            cur = {"h": h[:8], "a": a, "d": d, "s": s, "ch": []}
            commits.append(cur)
        elif line.startswith(":"):
            meta, path = line.split("\t", 1)
            p = meta.split()
            cur["ch"].append((p[2], p[3], path))
    chain = {}
    for c in commits:
        snap = {}
        for old, new, path in c["ch"]:
            if new == Z:
                continue
            if new in chain:
                snap[new] = chain[new]
            else:
                prev = chain.get(old, ()) if old != Z else ()
                snap[new] = prev + ((c["h"], c["d"], c["a"], c["s"], path),)
        chain.update(snap)
    tree = subprocess.run(["git", "-C", repo, "ls-tree", TAG, "levels/"],
                          capture_output=True, text=True, check=True).stdout
    for line in tree.splitlines():
        meta, path = line.split("\t")
        blob = meta.split()[2]
        if not re.search(r"/(e\dm\d|map\d\d|dm\d\d)\.wad$", path):
            continue
        ch = chain.get(blob, ())
        hits = [x for x in ch if flag is None or flag.search(" ".join(x[2:]))]
        if hits:
            print(path, blob)
            for x in hits:
                print("   ", x[0], x[1], x[2] + ":", x[3][:70], f"[{x[4]}]")


if __name__ == "__main__":
    main()
