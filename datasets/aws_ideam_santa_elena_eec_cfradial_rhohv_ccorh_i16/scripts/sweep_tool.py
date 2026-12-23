"""Payload checks used by download.sh.

  sweep_tool.py check-range <headers_file> <first> <last> <total>
      the curl -D header dump must show HTTP 206 and Content-Range first-last/total
  sweep_tool.py check-sweep <sweep_dir> <row.tsv fields joined by TAB>
      meta.bin must pass cfradial_pin.check_prefix with exactly the meta_len and
      RHOHV/CCORH begin/vsize recorded in sources.tsv; RHOHV.be and CCORH.be
      must pass cfradial_pin.check_block. Prints one JSON line of stats.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfradial_pin as pin  # noqa: E402

COLS = ["target", "sweep_start_utc", "key", "size_bytes", "etag", "version_id", "meta_len",
        "rhohv_begin", "rhohv_vsize", "ccorh_begin", "ccorh_vsize", "url"]


def check_range(path, first, last, total):
    txt = open(path, "rb").read().decode("latin1").replace("\r", "")
    # with --location there may be several header blocks; the last one counts
    blocks = [b for b in re.split(r"\n\n+", txt) if b.strip().startswith("HTTP/")]
    blocks = [b for b in blocks if not re.match(r"HTTP/\S+ 200 Connection established", b)]
    if not blocks:
        raise SystemExit(f"no HTTP header block in {path}")
    last_blk = blocks[-1]
    status = last_blk.split("\n", 1)[0].split()
    if len(status) < 2 or status[1] != "206":
        raise SystemExit(f"HTTP status {status[1:2]} (want 206)")
    m = re.search(r"(?im)^content-range:\s*bytes\s+(\d+)-(\d+)/(\d+)\s*$", last_blk)
    if not m or (int(m.group(1)), int(m.group(2)), int(m.group(3))) != (first, last, total):
        raise SystemExit(f"Content-Range mismatch: {m.group(0) if m else None!r} want {first}-{last}/{total}")


def check_sweep(d, row):
    r = dict(zip(COLS, row.split("\t")))
    meta = open(os.path.join(d, "meta.bin"), "rb").read()
    if len(meta) != int(r["meta_len"]):
        raise SystemExit(f"meta.bin length {len(meta)} != {r['meta_len']}")
    info = pin.check_prefix(meta, int(r["size_bytes"]), r["key"])
    if info["meta_len"] != int(r["meta_len"]):
        raise SystemExit(f"meta_len {info['meta_len']} != pinned {r['meta_len']}")
    out = {"key": r["key"], "time_coverage_start": info["time_coverage_start"]}
    for name, col in (("RHOHV", "rhohv"), ("CCORH", "ccorh")):
        beg, vs = info["layout"][name]
        if (beg, vs) != (int(r[col + "_begin"]), int(r[col + "_vsize"])):
            raise SystemExit(f"{name} layout {(beg, vs)} != pinned {(r[col + '_begin'], r[col + '_vsize'])}")
        st = pin.check_block(name, open(os.path.join(d, name + ".be"), "rb").read())
        out[name] = {"fill": st["fill"], "distinct": st["distinct"]}
    print(json.dumps(out, sort_keys=True))


def main():
    cmd = sys.argv[1]
    try:
        if cmd == "check-range":
            check_range(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), int(sys.argv[5]))
        elif cmd == "check-sweep":
            check_sweep(sys.argv[2], sys.argv[3])
        else:
            raise SystemExit(f"unknown command {cmd}")
    except ValueError as e:
        raise SystemExit(f"invalid payload: {e}")


if __name__ == "__main__":
    main()
