"""Download validation helpers (stdlib only).

  dlcheck.py meta <view.json>
      require the CC BY-SA 3.0 licence and every pinned attachment
      (assetId + filename) in the Socrata view metadata.
  dlcheck.py zip <file.zip> <archive key>
      require the pinned size, a single-disk ZIP whose central directory lists
      exactly the pinned members (name, method, sizes, CRC-32, offset), and a
      matching local file header at every pinned member offset.
"""

import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pins  # noqa: E402


def fail(msg):
    print("dlcheck FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def check_meta(path):
    with open(path, "rb") as f:
        d = json.load(f)
    if d.get("id") != pins.VIEW_ID:
        fail("view id %r != %s" % (d.get("id"), pins.VIEW_ID))
    if d.get("licenseId") != pins.LICENSE_ID:
        fail("licenseId %r != %s" % (d.get("licenseId"), pins.LICENSE_ID))
    lic = d.get("license") or {}
    if lic.get("name") != pins.LICENSE_NAME:
        fail("license name %r" % lic.get("name"))
    if "by-sa/3.0" not in (lic.get("termsLink") or ""):
        fail("license termsLink %r" % lic.get("termsLink"))
    atts = {(a.get("assetId"), a.get("filename"))
            for a in (d.get("metadata") or {}).get("attachments") or []}
    for key, (asset, fname, _size, _sha) in pins.ARCHIVES.items():
        if (asset, fname) not in atts:
            fail("attachment %s (%s, %s) not listed in view metadata" % (key, asset, fname))
    print("meta ok view=%s license=%s attachments=%d" % (pins.VIEW_ID, d["licenseId"], len(atts)))


def read_central_directory(path):
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        tail_len = min(size, 65536 + 22)
        f.seek(size - tail_len)
        tail = f.read(tail_len)
        i = tail.rfind(b"PK\x05\x06")
        if i < 0:
            fail("%s: no end-of-central-directory record" % path)
        (_sig, disk, cd_disk, n_disk, n_total, cd_size, cd_off,
         _clen) = struct.unpack("<IHHHHIIH", tail[i:i + 22])
        if disk or cd_disk or n_disk != n_total:
            fail("%s: multi-disk ZIP" % path)
        if cd_off + cd_size > size:
            fail("%s: central directory outside file" % path)
        f.seek(cd_off)
        cd = f.read(cd_size)
        out = []
        j = 0
        for _ in range(n_total):
            if cd[j:j + 4] != b"PK\x01\x02":
                fail("%s: bad central directory entry" % path)
            (_s, _vm, _vn, flags, method, _t, _d, crc, csize, usize, nlen, elen,
             clen, _ds, _ia, _ea, lho) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[j:j + 46])
            name = cd[j + 46:j + 46 + nlen].decode("cp437")
            out.append((name, method, csize, usize, crc, lho, flags))
            j += 46 + nlen + elen + clen
        locals_ok = []
        for name, method, csize, usize, crc, lho, flags in out:
            f.seek(lho)
            lh = f.read(30)
            if lh[:4] != b"PK\x03\x04":
                fail("%s: no local header for %s" % (path, name))
            nlen, elen = struct.unpack("<HH", lh[26:30])
            lname = f.read(nlen).decode("cp437")
            if lname != name or struct.unpack("<H", lh[8:10])[0] != method:
                fail("%s: local header mismatch for %s" % (path, name))
            data_end = lho + 30 + nlen + elen + csize
            if data_end > size:
                fail("%s: member %s data runs past end of file" % (path, name))
            locals_ok.append(name)
    return out


def check_zip(path, key):
    asset, fname, size, _sha = pins.ARCHIVES[key]
    real = os.path.getsize(path)
    if real != size:
        fail("%s: size %d != pinned %d" % (path, real, size))
    with open(path, "rb") as f:
        if f.read(4) != b"PK\x03\x04":
            fail("%s: not a ZIP (no PK\\x03\\x04 at offset 0)" % path)
    got = read_central_directory(path)
    want = pins.MEMBERS[key]
    if len(got) != len(want):
        fail("%s: %d members, pinned %d" % (path, len(got), len(want)))
    for (name, method, csize, usize, crc, lho, flags), w in zip(got, want):
        wname, wmethod, wcsize, wusize, wcrc, wlho = w
        if (name, method, csize, usize, crc) != (wname, wmethod, wcsize, wusize, wcrc):
            fail("%s: member mismatch %r vs pinned %r" % (path, (name, method, csize, usize, hex(crc)), w))
        if wlho is not None and lho != wlho:
            fail("%s: %s local header offset %d != pinned %d" % (path, name, lho, wlho))
        if flags & 1:
            fail("%s: %s is encrypted" % (path, name))
    print("zip ok key=%s file=%s size=%d members=%d" % (key, fname, real, len(got)))


def main():
    if len(sys.argv) >= 3 and sys.argv[1] == "meta":
        check_meta(sys.argv[2])
    elif len(sys.argv) >= 4 and sys.argv[1] == "zip":
        check_zip(sys.argv[2], sys.argv[3])
    elif len(sys.argv) >= 2 and sys.argv[1] == "keys":
        for k, (asset, fname, size, sha) in pins.ARCHIVES.items():
            print("\t".join([k, pins.attachment_url(asset, fname), fname, str(size), sha or "-"]))
    else:
        fail("usage: dlcheck.py meta <json> | zip <file> <key> | keys")


if __name__ == "__main__":
    main()
