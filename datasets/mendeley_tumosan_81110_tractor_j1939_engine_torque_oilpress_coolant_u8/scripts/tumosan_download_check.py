"""Semantic checks used by download.sh.

  meta <dataset.json>   Mendeley record: id, version 3, DOI, CC BY 4.0
  zip  <bbjtjrsxvx-3.zip>  size, CD-tail sha256, pinned members, CRC of
                           every FIELD .tab member, README and DBC, TSV header
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tumosan_pins as P  # noqa: E402
import tumosan_zip as Z  # noqa: E402


def check_meta(path):
    with open(path, "rb") as f:
        d = json.load(f)
    if d.get("id") != P.MENDELEY_ID:
        sys.exit("meta: id %r" % d.get("id"))
    if d.get("version") != P.VERSION:
        sys.exit("meta: version %r" % d.get("version"))
    if (d.get("doi") or {}).get("id") != P.DOI:
        sys.exit("meta: doi %r" % d.get("doi"))
    lic = d.get("data_licence") or {}
    if lic.get("short_name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in (lic.get("url") or ""):
        sys.exit("meta: licence %r" % lic)
    if "TUMOSAN 81.110" not in (d.get("name") or ""):
        sys.exit("meta: name %r" % d.get("name"))
    print("meta ok: id=%s version=%s doi=%s licence=%s" % (d["id"], d["version"], P.DOI, lic["short_name"]))


def check_zip(path):
    size = os.path.getsize(path)
    if size != P.ZIP_SIZE:
        sys.exit("zip: size %d != %d" % (size, P.ZIP_SIZE))
    with open(path, "rb") as f:
        buf = f.read()
    tail = hashlib.sha256(buf[P.CD_OFFSET:]).hexdigest()
    if tail != P.CD_TAIL_SHA256:
        sys.exit("zip: CD tail sha256 %s" % tail)
    entries, cd_off, cd_size = Z.read_central_directory(buf)
    if (len(entries), cd_off, cd_size) != (P.ZIP_ENTRIES, P.CD_OFFSET, P.CD_SIZE):
        sys.exit("zip: CD shape %r" % ((len(entries), cd_off, cd_size),))
    Z.check_pins(entries, P.all_members())
    for name in sorted(P.all_members()):
        data = Z.read_member(buf, entries[name], name)
        if name.endswith(".tab"):
            first = data[:4096].split(b"\n", 1)[0].decode("utf-8").rstrip("\r")
            if first.split("\t") != P.HEADER:
                sys.exit("zip: unexpected header in " + name)
        print("member ok: %s bytes=%d" % (name.rsplit("/", 1)[-1], len(data)))
    print("zip ok: size=%d sha256=%s" % (size, hashlib.sha256(buf).hexdigest()))


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("meta", "zip"):
        sys.exit(__doc__)
    try:
        (check_meta if sys.argv[1] == "meta" else check_zip)(sys.argv[2])
    except Z.ZipError as e:
        sys.exit("zip: %s" % e)


if __name__ == "__main__":
    main()
