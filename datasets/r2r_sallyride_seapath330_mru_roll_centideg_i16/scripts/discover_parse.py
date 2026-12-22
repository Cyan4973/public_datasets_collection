#!/usr/bin/env python3
"""Parse discover.sh scratch output (API rows, HEADs, 64 KiB bag prefixes) and
write sources.tsv + members.tsv into the recipe directory."""
import re
import sys
import tarfile
import io
import zlib
from pathlib import Path

scratch, recipe = Path(sys.argv[1]), Path(sys.argv[2])
LICENSE = "Creative Commons - Public Domain Mark 1.0"

src_rows = []
mem_rows = []
for line in (scratch / "selected.tsv").read_text().splitlines():
    (cruise, fileset, files, total_bytes, model, fmt, cname, dep, arr, dport, aport, doi, url) = line.split("\t")
    head = (scratch / f"{cruise}.head").read_text(errors="replace")
    locs = re.findall(r"(?im)^location:\s*(\S+)", head)
    lens = re.findall(r"(?im)^content-length:\s*(\d+)", head)
    bag_url = locs[-1]
    gz_size = int(lens[-1])
    raw = (scratch / f"{cruise}.prefix").read_bytes()
    out = zlib.decompressobj(31).decompress(raw)
    # walk tar headers manually in the partial stream
    off, texts = 0, {}
    while off + 512 <= len(out):
        h = out[off:off + 512]
        if h == b"\0" * 512:
            break
        ti = tarfile.TarInfo.frombuf(h, "utf-8", "surrogateescape")
        body = out[off + 512: off + 512 + ti.size]
        if ti.name.endswith(".txt"):
            assert len(body) == ti.size, (cruise, ti.name, "prefix too short")
            texts[ti.name.rsplit("/", 1)[-1]] = body.decode("utf-8")
        if "/data/" in ti.name:
            break
        off += 512 + (ti.size + 511) // 512 * 512
    info = dict(l.split(": ", 1) for l in texts["bag-info.txt"].splitlines() if ": " in l)
    assert info["R2R-License"] == LICENSE, (cruise, info.get("R2R-License"))
    assert info["R2R-DeviceType"] == "ins" and info["R2R-DeviceModel"] == "Kongsberg Seapath 330+", (cruise, info)
    assert info["R2R-FormatID"] == "100185", (cruise, info["R2R-FormatID"])
    assert info["R2R-FilesetID"] == fileset and info["R2R-CruiseID"] == cruise
    members = []
    for l in texts["file-info.txt"].splitlines():
        if l.strip():
            _fid, md5, p, size = l.split("\t")
            members.append((p, int(size), md5))
    members.sort()
    oxum = info["Payload-Oxum"]
    assert sum(m[1] for m in members) == int(oxum.split(".")[0]) and len(members) == int(oxum.split(".")[1]), cruise
    assert all(re.fullmatch(r"data/seapath-mru_\d{14}\.raw", m[0]) for m in members), cruise
    src_rows.append([cruise, fileset, str(gz_size), oxum, str(len(members)), info["Bagging-Date"], model, fmt,
                     cname, dep, arr, dport, aport, doi, url, bag_url])
    for p, size, md5 in members:
        mem_rows.append([cruise, fileset, p, str(size), md5])
    print(cruise, fileset, gz_size, oxum, len(members), info["R2R-License"])

with open(recipe / "sources.tsv", "w") as fh:
    fh.write("\t".join(["cruise_id", "fileset_id", "gz_size_bytes", "payload_oxum", "member_count", "bagging_date",
                        "api_make_model", "api_format", "cruise_name", "depart_date", "arrive_date", "depart_port",
                        "arrive_port", "doi", "fileset_url", "bag_url"]) + "\n")
    for r in src_rows:
        fh.write("\t".join(r) + "\n")
with open(recipe / "members.tsv", "w") as fh:
    fh.write("cruise_id\tfileset_id\tmember_path\tsize_bytes\tmd5\n")
    for r in mem_rows:
        fh.write("\t".join(r) + "\n")
print("bags", len(src_rows), "gz_total", sum(int(r[2]) for r in src_rows),
      "payload_total", sum(int(r[3].split(".")[0]) for r in src_rows), "members", len(mem_rows))
