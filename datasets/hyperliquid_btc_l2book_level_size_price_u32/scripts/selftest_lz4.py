"""Synthetic self-test of scripts/lz4frame.py (pure stdlib, no network, no lz4 CLI).

Golden frames were produced once with the reference lz4 CLI (v1.9.x) on the
deterministic inputs regenerated below and are embedded as base64:
  A: `lz4 -c`                                  independent blocks, content checksum
  B: `lz4 -c -BD -B4 --content-size -BX`        linked 64 KiB blocks (5 blocks),
                                                block checksums, content size, content checksum
  C: `lz4 -c --no-frame-crc` on incompressible  one uncompressed block (size high bit);
     data: header bytes embedded, frame body rebuilt from the documented layout
  E: `lz4 -c -9 -BX`                            overlapping matches (offset < length)
Plus: concatenated frames with a skippable frame, xxHash32 reference vectors,
and corruption cases that must raise LZ4Error.
"""
import base64
import hashlib
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lz4frame  # noqa: E402

FRAME_A = (
    "BCJNGGRAp/0EAACQeyJweCI6IjEwAQDALjAiLCJzeiI6IjAuEAAADwBobiI6MH0sJwAWMScAcjEuMDc5MTknABoxJwAWMicA"
    "cjIuMTU4MzgnABoyJwAWMycAcjMuMjM3NTcnABozJwAWNCcAcjQuMzE2NzYnABo0JwAWNScAcjUuMzk1OTUnABo1JwAWNicA"
    "cjYuNDc1MTQnABo2JwAWNycAcjAuNTU0MzMnABo3JwAWOCcAcjEuNjMzNTInABo4JwAWOScAcjIuNzEyNzEnABk5JwAmMTAn"
    "ACAzLl4BA4YBGjGHARcxhwFkNC44NzEwhwEKiAEXMYgBYzUuOTUwMogBGjGJARcxiQFjNi4wMjk0iQELdwAHiQFjMC4xMDg2"
    "iQELdgAHiQFjMS4xODc4iQELdQAHiQFjMi4yNjcwiQEK/gEXMYkBYzMuMzQ2MokBCv4BFzGJAWM0LjQyNTSJAQr+ARcxiQFj"
    "NS41MDQ2iQEK/gEXMokBIDYuwAIDiQEK/gEXMogBYzAuNjYyOYgBCv4BFzKHAWMxLjc0MjGHAQr+ARcyhgFjMi44MjEzhgEL"
    "/gEXMocBZDMuOTAwNYcBCogBFzKIAWM0Ljk3OTeIAQv+ARcyiQFjNS4wNTg5iQEK/gEXMokBYzYuMTM4MYkBC3YAB4kBYzAu"
    "MjE3M4kBCv4BFzKJAWMxLjI5NjWJAQr+ARcziQEgMi4iBAOJAQr+ARcziQFjMy40NTQ4iQEK/gEXM4kBYzQuNTM0MIkBCv4B"
    "FzOJAWM1LjYxMzKJAQr+ARcziAFjNi42OTI0iAEK/gEXM4cBYzAuNzcxNocBCv4BFzOGAWMxLjg1MDiGAQv+AQiqBWQyLjkz"
    "MDCHAQqIARkwEwFDMDA5MogBC/4BGTAUAUMwODg0iQEK/gEZMBQBAIQFA4kBC3YACRQBQzI0NjeJAQr+ARkwFAFDMzI1OYkB"
    "Cv4BGTAUAUM0MDUxiQEK/gEXMJoCYzIuNDg0M4kBCv4BFzCaAmMzLjU2MzWJAQr+ARcwmgJjNC42NDI3iQEK/gEIrAVjNS43"
    "MjE5iAEK/gEIqwVjNi44MDExhwEK/gEIqgVjMC44ODAzhgEL/gEIqgUgMS7kBgSHAQqIARcxiAFjMi4wMzg2iAEL/gEXMYkB"
    "YzMuMTE3OIkBCv4BFzGJAWM0LjE5NzCJAQt2AAeJAWM1LjI3NjKJAQr+AQisBWM2LjM1NTSJAQr+AQisBWMwLjQzNDaJAQr+"
    "AQisBWMxLjUxMziJAQr+AQisBWMyLjU5MzCJAQr+AQisBWMzLjY3MjKJAQr+AQisBSA0LkUIA4gBCv4BCKsFYzUuODMwNYcB"
    "Cv4BCKoFYzYuOTA5N4YBC/4BCKoFZDAuOTg4OYcBCogBCKsFYzEuMDY4MYgBC/4BFzISA2MyLjE0NzOJAQr+AQisBWMzLjIy"
    "NjWJAQp2AAisBWM0LjMwNTeJAQr+AQisBWM1LjM4NDmJAQr+AQisBWM2LjQ2NDGJAQr+AQisBSAwLqcJA4kBCv4BCKwFYzEu"
    "NjIyNIkBCv4BCKwFYzIuNzAxNokBCv4BCKwFYzMuNzgwOIgBCv4BCKsFYzQuODYwMIcBCvYJCKoFYzUuOTM5MoYBC/4BCKoF"
    "ZDYuMDE4NIcBCogBCKsFYzAuMDk3NogBC/4BFzAkBGMxLjE3NjiJAQr+AQisBfABMi4yNTYwMSIsIm4iOjF9LAAAAACRidOy"
)
FRAME_B = (
    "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"
)
FRAME_E = (
    "BCJNGHRAvTAAAAAvYWICAP/////////CH3gBAP//qj9hYmMDAP///3F/MDEyMzQ1NgcA/0BQMjM0NTby2XhVAAAAAKGqLbQ="
)
HEADER_C = bytes.fromhex("04224d18604082")

SHA = {
    "A": "34b2e0d6eeae9409d4352415ec117cc2190618632d96bad2d55563e463bacf17",
    "B": "fa0e841d3b09284c1d832e1ae7c65665a8b6f037bb40975d8da6546b9cdabf28",
    "C": "be6f32da071e1341fcdad115b0997a221a8cfca8c71d556516594080db24174a",
    "E": "7d71bfb7aa05af4035320f29b77f1ff6b96c2c3b4d1a406a3ba373f204bdf840",
}


def lcg_bytes(n, seed):
    x = seed
    out = bytearray()
    for _ in range(n):
        x = (x * 1103515245 + 12345) & 0x7FFFFFFF
        out.append((x >> 16) & 0xFF)
    return bytes(out)


def synth(kind):
    if kind == "A":
        return b"".join(b'{"px":"%d.0","sz":"%d.%05d","n":%d},' % (100000 + i % 37, i % 7, (i * 7919) % 100000, i % 13) for i in range(80))
    if kind == "B":
        base = lcg_bytes(700, 1)
        out = bytearray()
        for i in range(430):
            seg = bytearray(base)
            seg[(i * 37) % 700] = (i * 11) & 255
            seg[(i * 91) % 700] = (i * 3) & 255
            out += seg
        return bytes(out)
    if kind == "C":
        return lcg_bytes(5000, 7)
    if kind == "E":
        return b"ab" * 1000 + b"x" * 700 + b"abc" * 300 + b"0123456" * 50
    raise KeyError(kind)


def expect_error(blob, what):
    try:
        lz4frame.decompress(blob)
    except lz4frame.LZ4Error:
        return
    raise SystemExit("selftest_lz4: corruption not detected: " + what)


def main():
    # xxHash32 reference vectors (seed 0)
    assert lz4frame.xxh32(b"") == 0x02CC5D05
    assert lz4frame.xxh32(b"a") == 0x550D7456
    assert lz4frame.xxh32(b"Nobody inspects the spammish repetition") == 0xE2293B2F
    data = {k: synth(k) for k in "ABCE"}
    for k, v in data.items():
        if hashlib.sha256(v).hexdigest() != SHA[k]:
            raise SystemExit("selftest_lz4: synthetic generator drift for case " + k)
    fa = base64.b64decode("".join(FRAME_A))
    fb = base64.b64decode("".join(FRAME_B))
    fe = base64.b64decode("".join(FRAME_E))
    fc = HEADER_C + struct.pack("<I", 5000 | 0x80000000) + data["C"] + b"\0\0\0\0"
    assert fb[4] == 0x5C and fa[4] == 0x64 and fe[4] == 0x74 and fc[4] == 0x60
    for k, f in (("A", fa), ("B", fb), ("C", fc), ("E", fe)):
        if lz4frame.decompress(f) != data[k]:
            raise SystemExit("selftest_lz4: decode mismatch for case " + k)
    skip = struct.pack("<II", 0x184D2A53, 5) + b"hello"
    if lz4frame.decompress(skip + fa + fc + skip + fe) != data["A"] + data["C"] + data["E"]:
        raise SystemExit("selftest_lz4: multi-frame decode mismatch")
    # corruption cases
    bad = bytearray(fa); bad[-1] ^= 1
    expect_error(bytes(bad), "content checksum")
    bad = bytearray(fa); bad[6] ^= 1
    expect_error(bytes(bad), "header checksum")
    bad = bytearray(fb); bad[len(fb) // 2] ^= 0x40
    expect_error(bytes(bad), "block checksum")
    bad = bytearray(fc); struct.pack_into("<I", bad, 7, 6000 | 0x80000000)
    expect_error(bytes(bad), "raw block size past end of frame")
    expect_error(fa[:-9], "truncation")
    expect_error(fa + b"\x01\x02", "trailing garbage")
    expect_error(b"\x00" * 16, "bad magic")
    print("selftest_lz4=ok cases=A,B,C,E,multi,corruption")


if __name__ == "__main__":
    main()
