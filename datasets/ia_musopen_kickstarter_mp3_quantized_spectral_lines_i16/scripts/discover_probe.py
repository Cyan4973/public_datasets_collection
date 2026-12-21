#!/usr/bin/env python3
"""discover.sh helpers (NOT part of download/build).

  discover_probe.py centraldir <zip_tail.bin> <zip_size>  -> JSON list of members
  discover_probe.py head <chunk.bin>                     -> JSON head profile of one member
  discover_probe.py select <members.json> <heads_dir> <sources.tsv> <max_bytes>

`head` takes a byte range of the item ZIP starting at a member's local file
header, inflates the (deflated) member prefix, and reports the ID3v2 TSSE tag,
the LAME Info tag and the first audio frame headers. If the prefix is too short
to reach the first frames it prints {"need": <inflated bytes required>}.
"""
from __future__ import annotations

import json
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mp3l3  # noqa: E402

BITRATES = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
RATES = [44100, 48000, 32000]


def central_dir(tail: bytes, zip_size: int) -> list[dict]:
    base = zip_size - len(tail)
    e = tail.rfind(b"PK\x05\x06")
    if e < 0:
        raise SystemExit("no end-of-central-directory record in the tail")
    _sig, _d, _cd, _n1, n, _cdsize, cdoff, _cl = struct.unpack("<IHHHHIIH", tail[e:e + 22])
    if cdoff == 0xFFFFFFFF:
        raise SystemExit("ZIP64 archive not expected")
    p = cdoff - base
    if p < 0:
        raise SystemExit("central directory not inside the fetched tail")
    out = []
    for idx in range(n):
        if tail[p:p + 4] != b"PK\x01\x02":
            raise SystemExit(f"bad central directory entry {idx}")
        f = struct.unpack("<IHHHHHHIIIHHHHHII", tail[p:p + 46])
        flag, meth, crc, cs, us, nl, el, cl, lho = f[3], f[4], f[7], f[8], f[9], f[10], f[11], f[12], f[16]
        name = tail[p + 46:p + 46 + nl].decode("utf-8" if flag & 0x800 else "cp437")
        out.append({"index": idx, "name": name, "method": meth, "crc32": crc, "compressed_size": cs,
                    "size": us, "local_header_offset": lho})
        p += 46 + nl + el + cl
    return out


def head(raw: bytes) -> dict:
    if raw[:4] != b"PK\x03\x04":
        return {"error": "not a local file header"}
    meth = struct.unpack("<H", raw[8:10])[0]
    nl, el = struct.unpack("<HH", raw[26:30])
    off = 30 + nl + el
    d = zlib.decompressobj(-15).decompress(raw[off:]) if meth == 8 else raw[off:]
    res: dict = {"inflated": len(d)}
    if d[:3] != b"ID3":
        res["error"] = "no ID3v2 tag"
        return res
    id3_end = mp3l3._syncsafe(d[6:10]) + 10
    if len(d) < id3_end + 4000:
        res["need"] = id3_end + 4000
        return res
    start, texts = mp3l3.parse_id3v2(d)
    res["tsse"] = texts.get("TSSE", "")
    res["audio_start"] = start
    frames = []
    pos = start
    for k in range(3):
        h = int.from_bytes(d[pos:pos + 4], "big")
        if h >> 21 != 0x7FF:
            res["error"] = f"no frame sync at {pos}"
            break
        br, sr = BITRATES[(h >> 12) & 15] * 1000, RATES[(h >> 10) & 3]
        fr = {"version": (h >> 19) & 3, "layer": (h >> 17) & 3, "bitrate": br, "sample_rate": sr,
              "mode": (h >> 6) & 3, "crc": ((h >> 16) & 1) == 0}
        frames.append(fr)
        if k == 0:
            res["lame"] = mp3l3.parse_lame_info(d[pos:pos + 600], fr["crc"])
        pos += 144 * br // sr + ((h >> 9) & 1)
    res["frames"] = frames
    return res


def profile_ok(h: dict) -> str:
    if "error" in h:
        return h["error"]
    lame = h.get("lame") or {}
    if lame.get("encoder") != "LAME3.99r" or lame.get("tag") != "Info" or lame.get("vbr_method") != 1:
        return f"LAME tag {lame.get('encoder')}/{lame.get('tag')}/{lame.get('vbr_method')}"
    if "3.99.5" not in h.get("tsse", ""):
        return f"TSSE {h.get('tsse')!r}"
    for fr in h["frames"]:
        if (fr["version"], fr["layer"], fr["bitrate"], fr["mode"], fr["crc"]) != (3, 1, 320000, 1, False):
            return f"frame {fr}"
        if fr["sample_rate"] != 48000:
            return f"sample_rate {fr['sample_rate']}"
    return ""


def select(members: list[dict], heads_dir: Path, out: Path, max_bytes: int) -> None:
    rows, reasons = [], {}
    for m in members:
        name = m["name"]
        if not name.lower().endswith(".mp3"):
            continue
        if "/Goldberg Variations/" in name:
            reasons.setdefault("goldberg (excluded)", []).append(name)
            continue
        if "(take 1)" in name:
            reasons.setdefault("alternate take 1 (take 2 kept)", []).append(name)
            continue
        h = json.loads((heads_dir / f"{m['index']}.json").read_text())
        why = profile_ok(h)
        if why:
            reasons.setdefault(why.split(" ")[0] + " " + why.split(" ")[-1], []).append(name)
            continue
        if m["method"] != 8:
            raise SystemExit(f"unexpected compression method for {name}")
        if m["size"] > max_bytes:
            reasons.setdefault(f"size > {max_bytes}", []).append(name)
            continue
        rows.append([str(m["index"]), name, str(m["size"]), f"{m['crc32']:08x}", str(m["compressed_size"]),
                     str(m["local_header_offset"]), str(h["lame"]["xing_frames"]), str(h["audio_start"]),
                     str(h["lame"]["lowpass_hz"])])
    hdr = ["zip_index", "member", "size_bytes", "crc32", "compressed_size", "local_header_offset",
           "info_frames", "audio_start", "lowpass_hz"]
    out.write_text("\t".join(hdr) + "\n" + "".join("\t".join(r) + "\n" for r in rows))
    tot = sum(int(r[2]) for r in rows)
    frames = sum(int(r[6]) for r in rows)
    print(f"selected={len(rows)} member_bytes={tot} audio_frames={frames} primary_bytes={frames * 2 * 576 * 2}")
    for k, v in sorted(reasons.items()):
        print(f"  dropped {len(v)}: {k}")


def main(argv: list[str]) -> None:
    cmd = argv[1]
    if cmd == "centraldir":
        print(json.dumps(central_dir(Path(argv[2]).read_bytes(), int(argv[3]))))
    elif cmd == "head":
        print(json.dumps(head(Path(argv[2]).read_bytes())))
    elif cmd == "select":
        select(json.loads(Path(argv[2]).read_text()), Path(argv[3]), Path(argv[4]), int(argv[5]))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main(sys.argv)
