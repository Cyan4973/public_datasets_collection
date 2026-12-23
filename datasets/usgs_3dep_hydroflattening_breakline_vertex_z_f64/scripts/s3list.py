#!/usr/bin/env python3
"""Parse anonymous S3 ListObjectsV2 XML pages (stdlib only).

  s3list.py prefixes PAGE.xml...   -> one CommonPrefix per line
  s3list.py keys PAGE.xml...       -> key<TAB>size<TAB>etag<TAB>last_modified
  s3list.py next PAGE.xml          -> NextContinuationToken or empty
  s3list.py children LISTDIR TAG PREFIXFILE
      -> CommonPrefixes of every LISTDIR/<TAG>_<md5(prefix)[:16]>.NNN.xml
  s3list.py children-keys LISTDIR TAG PREFIXFILE -> keys of the same pages
"""
import glob
import hashlib
import os
import sys
import xml.etree.ElementTree as ET

NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"


def load(path):
    return ET.parse(path).getroot()


def main():
    cmd, paths = sys.argv[1], sys.argv[2:]
    if cmd in ("children", "children-keys"):
        listdir, tag, pfile = paths
        paths = []
        for line in open(pfile):
            pre = line.rstrip("\n")
            if not pre:
                continue
            stem = hashlib.md5(pre.encode()).hexdigest()[:16]
            pages = sorted(glob.glob(os.path.join(listdir, f"{tag}_{stem}.*.xml")))
            if not pages:
                raise SystemExit(f"missing listing for {pre}")
            paths.extend(pages)
        cmd = "prefixes" if cmd == "children" else "keys"
    for p in paths:
        root = load(p)
        if cmd == "prefixes":
            for cp in root.iter(NS + "CommonPrefixes"):
                print(cp.find(NS + "Prefix").text)
        elif cmd == "keys":
            for c in root.iter(NS + "Contents"):
                key = c.find(NS + "Key").text
                size = c.find(NS + "Size").text
                etag = c.find(NS + "ETag").text.strip('"')
                lm = c.find(NS + "LastModified").text
                print(f"{key}\t{size}\t{etag}\t{lm}")
        elif cmd == "next":
            t = root.find(NS + "NextContinuationToken")
            trunc = root.find(NS + "IsTruncated")
            if trunc is not None and trunc.text == "true" and t is not None:
                print(t.text)
        else:
            raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
