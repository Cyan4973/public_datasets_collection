"""Per-zip member planning and validation for download.sh.

usage:
  members.py plan <recipe_dir> <date> <zip_dir>
      Check zip_dir/cd_tail.bin against the pinned central-directory offset and
      sha256, parse it (EOCD / zip64-aware), select the 300
      'Rate Gyroscopes.txt' members and write zip_dir/members.tsv.
  members.py jobs <zip_dir> <slop>
      Print "<first_byte> <last_byte> <part_path>" for every member that has
      no validated gyro/<member_id>.deflate yet. The range covers the 30-byte
      local header, the name, <slop> bytes for a local extra field, and the
      compressed data.
  members.py validate <zip_dir> [--final]
      For every gyro/<member_id>.deflate.part: check the local header (signature,
      method, flags, name, extra length), slice the compressed data, inflate it
      with zlib.decompressobj(-15), check size and CRC32 against the central
      directory and check the first text line shape; then store only the raw
      deflate bytes as gyro/<member_id>.deflate. Bad parts are deleted so the
      next round refetches them. --final fails unless all 300 are present.
"""
import hashlib
import os
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gyro_common as gc  # noqa: E402
import zipcd  # noqa: E402


def plan(recipe_dir, date, zip_dir):
    src = {s["date"]: s for s in gc.load_sources(recipe_dir)}[date]
    tail = open(os.path.join(zip_dir, "cd_tail.bin"), "rb").read()
    if len(tail) != src["zip_size"] - src["cd_offset"]:
        raise SystemExit("FATAL: %s tail length %d != %d" % (date, len(tail), src["zip_size"] - src["cd_offset"]))
    if hashlib.sha256(tail).hexdigest() != src["cd_tail_sha256"]:
        raise SystemExit("FATAL: %s central-directory tail sha256 mismatch" % date)
    entries, info = zipcd.parse_tail(tail, src["zip_size"])
    if info["cd_off"] != src["cd_offset"]:
        raise SystemExit("FATAL: %s parsed cd offset %d != pinned %d" % (date, info["cd_off"], src["cd_offset"]))
    gyro = [e for e in entries if e["name"].endswith("Rate Gyroscopes.txt")]
    rows = {}
    anomalies = []
    for e in gyro:
        m = gc.MEMBER_RE.match(e["name"])
        if not m or m.group(1) != date:
            anomalies.append(e["name"])
            continue
        mid = gc.member_id(m.group(2), int(m.group(3)), m.group(4))
        if mid in rows:
            raise SystemExit("FATAL: duplicate member %r" % e["name"])
        if e["method"] != 8 or e["flags"] & 0x1:
            raise SystemExit("FATAL: unexpected method/flags for %r" % e["name"])
        rows[mid] = e
    if anomalies:
        raise SystemExit("FATAL: %s has gyro members outside the expected layout: %r" % (date, anomalies[:10]))
    expected = {gc.member_id(d, r, s) for d in gc.DIRECTIONS for r in gc.RUNS for s in gc.SPEEDS}
    if set(rows) != expected:
        raise SystemExit("FATAL: %s gyro member set differs: missing=%r extra=%r"
                         % (date, sorted(expected - set(rows))[:5], sorted(set(rows) - expected)[:5]))
    if sum(e["csize"] for e in rows.values()) != src["gyro_compressed_bytes"]:
        raise SystemExit("FATAL: %s gyro compressed bytes differ from sources.tsv" % date)
    lines = ["\t".join(gc.MEMBERS_HEADER)]
    for mid in sorted(rows, key=lambda k: rows[k]["lh_off"]):
        e = rows[mid]
        lines.append("\t".join(map(str, [mid, e["lh_off"], e["csize"], e["usize"], e["crc32"], e["name"]])))
    text = "\n".join(lines) + "\n"
    path = os.path.join(zip_dir, "members.tsv")
    if os.path.exists(path) and open(path, encoding="utf-8").read() != text:
        raise SystemExit("FATAL: existing %s differs from the parsed central directory" % path)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(path + ".tmp", path)
    print("plan %s: entries=%d zip64=%s gyro_members=%d compressed=%d raw=%d"
          % (date, info["entries"], info["zip64"], len(rows),
             sum(e["csize"] for e in rows.values()), sum(e["usize"] for e in rows.values())))


def jobs(zip_dir, slop):
    gdir = os.path.join(zip_dir, "gyro")
    os.makedirs(gdir, exist_ok=True)
    for m in gc.load_members(os.path.join(zip_dir, "members.tsv")):
        out = os.path.join(gdir, m["member_id"] + ".deflate")
        if os.path.exists(out) and os.path.getsize(out) == m["csize"]:
            continue
        nlen = len(m["name"].encode("utf-8"))
        first = m["lh_off"]
        last = first + zipcd.LOCAL_HEADER_FIXED + nlen + slop + m["csize"] - 1
        print(first, last, out + ".part")


def validate(zip_dir, final):
    gdir = os.path.join(zip_dir, "gyro")
    members = gc.load_members(os.path.join(zip_dir, "members.tsv"))
    ok = bad = 0
    for m in members:
        out = os.path.join(gdir, m["member_id"] + ".deflate")
        part = out + ".part"
        if os.path.exists(out) and os.path.getsize(out) == m["csize"]:
            ok += 1
            continue
        if not os.path.exists(part):
            continue
        ent = {"name": m["name"], "name_bytes": m["name"].encode("utf-8"), "method": 8,
               "csize": m["csize"], "usize": m["usize"], "crc32": m["crc32"]}
        try:
            buf = open(part, "rb").read()
            off = zipcd.local_data_offset(buf, ent)
            raw = buf[off:off + m["csize"]]
            text = zipcd.inflate_member(raw, ent)
            first = text[:text.find(b"\r\n")].split(b"\t")
            if len(first) != gc.N_COLUMNS or not gc.FULL_PRECISION_RE.match(first[gc.GYRO_COL]):
                raise zipcd.ZipError("unexpected first line %r" % first)
        except (zipcd.ZipError, zlib.error, OSError) as exc:
            print("bad part %s: %s" % (part, exc), file=sys.stderr)
            os.remove(part)
            bad += 1
            continue
        with open(out + ".tmp", "wb") as f:
            f.write(raw)
        os.replace(out + ".tmp", out)
        os.remove(part)
        ok += 1
    print("validate %s: ok=%d/%d bad=%d" % (os.path.basename(zip_dir), ok, len(members), bad))
    if final and ok != len(members):
        raise SystemExit("FATAL: %s has %d/%d validated members" % (zip_dir, ok, len(members)))


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "plan":
        plan(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "jobs":
        jobs(sys.argv[2], int(sys.argv[3]))
    elif cmd == "validate":
        validate(sys.argv[2], "--final" in sys.argv[3:])
    else:
        raise SystemExit("unknown command %r" % cmd)
