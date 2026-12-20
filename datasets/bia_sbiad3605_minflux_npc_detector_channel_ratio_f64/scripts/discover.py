"""Resolve scripts/selection.tsv from metadata-only range probes (curl).

For every .mat listed in Files/File_list.json: HEAD for the ETag, then walk
the MAT v5 element chain with 4 KiB range reads (never touching bulk data
beyond those blocks), validate the pinned 21-field schema, and record the
structural header fragments, their SHA-256, and the byte offsets of the
final-iteration itr and dcr columns and of vld.

Usage: discover.py <File_list.json> > selection.tsv
"""
import hashlib
import json
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mat5  # noqa: E402
import schema  # noqa: E402

BASE = "https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/605/S-BIAD3605/Files/"
BLK = 4096
CURL = ["curl", "-fsS", "-L", "--max-time", "120", "--retry", "5", "--retry-delay", "3", "--retry-all-errors"]


class RemoteReader:
    def __init__(self, url, size):
        self.url, self.size, self.cache = url, size, {}

    def _blk(self, i):
        if i not in self.cache:
            s = i * BLK
            e = min(self.size, s + BLK) - 1
            for _ in range(6):
                p = subprocess.run(CURL + ["-r", f"{s}-{e}", self.url], capture_output=True)
                if p.returncode == 0 and len(p.stdout) == e - s + 1:
                    break
            else:
                raise RuntimeError(f"range fetch failed: {self.url} {s}-{e}")
            self.cache[i] = p.stdout
        return self.cache[i]

    def read(self, off, n):
        out = b""
        while n > 0:
            i = off // BLK
            o = off - i * BLK
            b = self._blk(i)[o:o + n]
            out += b
            off += len(b)
            n -= len(b)
        return out


def etag_of(url):
    p = subprocess.run(CURL + ["-I", url], capture_output=True, text=True, check=True)
    tags = [ln.split(":", 1)[1].strip().strip('"') for ln in p.stdout.splitlines() if ln.lower().startswith("etag:")]
    if not tags:
        raise RuntimeError(f"no ETag for {url}")
    return tags[-1]


def main():
    entries = json.load(open(sys.argv[1], encoding="utf-8"))
    mats = [e for e in entries if e["path"].endswith(".mat")]
    cols = ["file_name", "treatment", "rel_path", "file_size", "etag", "n", "k", "hdr_spec", "hdr_bytes",
            "hdr_sha256", "itr_last_offset", "dcr_last_offset", "vld_offset"]
    print("\t".join(cols))
    for e in mats:
        attrs = {a["name"]: a["value"] for a in e.get("attributes", [])}
        url = BASE + e["path"]
        r = RemoteReader(url, e["size"])
        w = schema.walk(r, e["size"])
        h = hashlib.sha256()
        for o, ln in w["frags"]:
            h.update(r.read(o, ln))
        row = [e["path"].split("/")[-1], attrs["Treatment"], e["path"], str(e["size"]), etag_of(url),
               str(w["n"]), str(w["k"]), ",".join(f"{o}:{ln}" for o, ln in w["frags"]),
               str(sum(ln for _, ln in w["frags"])), h.hexdigest(), str(w["itr_last"][0]),
               str(w["dcr_last"][0]), str(w["vld"][0])]
        print("\t".join(row), flush=True)
        print(f"discovered {row[1]} {row[0]} N={w['n']} K={w['k']}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    main()
