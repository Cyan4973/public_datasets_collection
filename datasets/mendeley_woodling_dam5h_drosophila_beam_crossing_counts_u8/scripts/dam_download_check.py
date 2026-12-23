"""Semantic checks used by download.sh.

  meta <dataset.json>      Mendeley record: id, version 1, DOI, title, CC BY 4.0
  zip  <8633hm46p5-1.zip>  size, CD-tail sha256, all 29 pinned members, CRC of
                           every monitor file + All_Monitor_Info.csv, and the
                           TriKinetics 42-field line shape of each monitor file
"""
import hashlib
import json
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dam_pins as P  # noqa: E402


def check_meta(path):
    with open(path, "rb") as f:
        d = json.load(f)
    if d.get("id") != P.MENDELEY_ID:
        sys.exit("meta: id %r" % d.get("id"))
    if d.get("version") != P.VERSION:
        sys.exit("meta: version %r" % d.get("version"))
    if (d.get("doi") or {}).get("id") != P.DOI:
        sys.exit("meta: doi %r" % d.get("doi"))
    if d.get("name") != P.TITLE:
        sys.exit("meta: name %r" % d.get("name"))
    lic = d.get("data_licence") or {}
    if lic.get("short_name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in (lic.get("url") or ""):
        sys.exit("meta: licence %r" % lic)
    if "DAM5H" not in (d.get("method") or ""):
        sys.exit("meta: method text no longer mentions DAM5H")
    print("meta ok: id=%s version=%s doi=%s licence=%s" % (d["id"], d["version"], P.DOI, lic["short_name"]))


def check_zip(path):
    size = os.path.getsize(path)
    if size != P.ZIP_SIZE:
        sys.exit("zip: size %d != %d" % (size, P.ZIP_SIZE))
    with open(path, "rb") as f:
        f.seek(P.CD_OFFSET)
        tail = f.read()
    if hashlib.sha256(tail).hexdigest() != P.CD_TAIL_SHA256:
        sys.exit("zip: CD tail sha256 %s" % hashlib.sha256(tail).hexdigest())
    with zipfile.ZipFile(path) as z:
        infos = {i.filename: i for i in z.infolist()}
        if len(infos) != P.ZIP_ENTRIES:
            sys.exit("zip: %d entries" % len(infos))
        for short, (crc, cs, us, off) in P.MEMBERS.items():
            i = infos.get(P.member_name(short))
            if i is None:
                sys.exit("zip: missing member " + short)
            got = (i.CRC, i.compress_size, i.file_size, i.header_offset, i.compress_type)
            if got != (crc, cs, us, off, zipfile.ZIP_DEFLATED):
                sys.exit("zip: member %s pins %r" % (short, got))
        for short in [m + ".txt" for m in P.MONITORS] + [P.MONITOR_INFO, "AnalysisScript1_DAM5H_CT_Woodling.R"]:
            data = z.read(P.member_name(short))  # zipfile verifies CRC32
            if short.endswith(".txt"):
                first = data[:4096].split(b"\n", 1)[0].rstrip(b"\r").split(b"\t")
                if len(first) != P.N_FIELDS:
                    sys.exit("zip: %s first line has %d fields" % (short, len(first)))
                if int(first[P.F_MONITOR]) != P.monitor_number(short[:-4]):
                    sys.exit("zip: %s monitor number field %r" % (short, first[P.F_MONITOR]))
                if data.count(b"\tCT\t") < 1000:
                    sys.exit("zip: %s has too few CT rows" % short)
            elif short == P.MONITOR_INFO:
                head = data.decode("utf-8-sig").splitlines()[0].split(",")
                if head != P.MONITOR_INFO_HEADER:
                    sys.exit("zip: monitor info header %r" % head)
            print("member ok: %s bytes=%d" % (short, len(data)))
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    print("zip ok: size=%d sha256=%s" % (size, h.hexdigest()))


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("meta", "zip"):
        sys.exit(__doc__)
    try:
        (check_meta if sys.argv[1] == "meta" else check_zip)(sys.argv[2])
    except (zipfile.BadZipFile, OSError, ValueError) as e:
        sys.exit("zip: %s" % e)


if __name__ == "__main__":
    main()
