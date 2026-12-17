#!/usr/bin/env python3
"""Discovery (author-time) for stockfish_nnue_halfkav2hm_psqt_weights_i32.

Documents how scripts/nets.tsv was resolved. NOT run by download/build/verify.

Input: a two-column TSV (git blob sha1, file name) of every *.nnue in the
official-stockfish/networks tree at the pinned commit, obtained with
  git clone --filter=blob:none --no-checkout https://github.com/official-stockfish/networks.git
  git -C networks ls-tree <commit> | awk '{print $3"\t"$4}' | grep nnue

For each net, small curl range GETs only (never the whole file):
  1. raw.githubusercontent.com/<org>/<repo>/<commit>/<net> bytes 0-8191.
     If it is a 133-byte Git LFS pointer, read oid/size and repeat the GET on
     media.githubusercontent.com/media/<org>/<repo>/<commit>/<net>.
  2. Parse u32 version, u32 arch hash, u32 desc length, desc, u32 FT hash.
  3. Keep only version 0x7AF32F20 and FT hash == 0x7F234CB8 ^ (2*L1)
     (HalfKAv2_hm, 22528 features); infer L1 from the hash.
  4. LEB128 nets: blocks are b'COMPRESSED_LEB128' + u32 byte count + payload
     (biases, weights, PSQT). Decode the biases (must give L1 values), range-GET
     the 21-byte headers of the weights and PSQT blocks, and the 4 bytes after
     the PSQT block, which must equal arch_hash ^ ft_hash (the layer-stack hash).
     Uncompressed nets: PSQT at 12+desc+4+2*L1+2*22528*L1, 720,896 bytes,
     same trailing-hash check.
Output TSV columns are documented in the header row.

Usage: python3 -I discover.py <names.tsv> <commit> <out.tsv>
"""
import struct
import subprocess
import sys

ORG = "official-stockfish/networks"
VERSION = 0x7AF32F20
FT_BASE = 0x7F234CB8
NFEAT = 22528
NPSQT = 8
MAGIC = b"COMPRESSED_LEB128"


def get(url, start, end):
    """Inclusive byte range GET, returns (bytes, total_size or None)."""
    for _ in range(4):
        p = subprocess.run(
            ["curl", "-sfL", "--max-time", "60", "-r", f"{start}-{end}",
             "-D", "/dev/stderr", url], capture_output=True)
        if p.returncode == 0:
            total = None
            for line in p.stderr.decode("latin1").splitlines():
                if line.lower().startswith("content-range:") and "/" in line:
                    t = line.rsplit("/", 1)[1].strip()
                    if t.isdigit():
                        total = int(t)
            return p.stdout, total
    raise RuntimeError(f"GET failed {url} {start}-{end}")


def leb_decode(buf, count):
    out = []
    i = 0
    n = len(buf)
    for _ in range(count):
        result = 0
        shift = 0
        while True:
            if i >= n:
                raise ValueError("LEB128 payload truncated")
            b = buf[i]
            i += 1
            result |= (b & 0x7F) << shift
            shift += 7
            if not b & 0x80:
                if b & 0x40:
                    result -= 1 << shift
                break
        out.append(result)
    if i != n:
        raise ValueError(f"LEB128 payload has {n - i} trailing bytes")
    return out


def main():
    names_path, commit, out_path = sys.argv[1:4]
    rows = []
    for line in open(names_path):
        blob, name = line.split()
        raw = f"https://raw.githubusercontent.com/{ORG}/{commit}/{name}"
        media = f"https://media.githubusercontent.com/media/{ORG}/{commit}/{name}"
        head, total = get(raw, 0, 8191)
        host, url, lfs_oid, lfs_size = "raw", raw, "", ""
        if head.startswith(b"version https://git-lfs"):
            for ln in head.decode().splitlines():
                if ln.startswith("oid sha256:"):
                    lfs_oid = ln.split(":", 1)[1]
                elif ln.startswith("size "):
                    lfs_size = ln.split()[1]
            host, url = "media", media
            head, total = get(media, 0, 8191)
        ver, arch, dlen = struct.unpack_from("<III", head, 0)
        ft = struct.unpack_from("<I", head, 12 + dlen)[0] if 16 + dlen <= len(head) else 0
        rec = dict(name=name, blob=blob, host=host, total=total or "", lfs_oid=lfs_oid,
                   lfs_size=lfs_size, version=f"0x{ver:08x}", arch=f"0x{arch:08x}",
                   desc_len=dlen, ft=f"0x{ft:08x}", l1="", fmt="", psqt_hdr="",
                   psqt_bytes="", keep="0", reason="")
        x = ft ^ FT_BASE
        if ver != VERSION:
            rec["reason"] = "version_not_halfka_era"
        elif x == 0 or x % 2 or x // 2 > 8192 or (x // 2) % 16:
            rec["reason"] = "ft_hash_not_halfkav2_hm"
        else:
            l1 = x // 2
            rec["l1"] = l1
            p = 12 + dlen + 4
            stack_expect = arch ^ ft
            if head[p:p + 17] == MAGIC:
                rec["fmt"] = "leb128"
                (bn,) = struct.unpack_from("<I", head, p + 17)
                if p + 21 + bn <= len(head):
                    bias = leb_decode(head[p + 21:p + 21 + bn], l1)
                    assert len(bias) == l1
                else:
                    b2, _ = get(url, p + 21, p + 21 + bn - 1)
                    leb_decode(b2, l1)
                w = p + 21 + bn
                wh, _ = get(url, w, w + 20)
                assert wh[:17] == MAGIC, name
                (wn,) = struct.unpack_from("<I", wh, 17)
                q = w + 21 + wn
                qh, _ = get(url, q, q + 20)
                assert qh[:17] == MAGIC, name
                (qn,) = struct.unpack_from("<I", qh, 17)
                end = q + 21 + qn
                rec["psqt_hdr"] = q
                rec["psqt_bytes"] = qn
            else:
                rec["fmt"] = "int32le"
                q = p + 2 * l1 + 2 * NFEAT * l1
                end = q + 4 * NFEAT * NPSQT
                rec["psqt_hdr"] = q
                rec["psqt_bytes"] = 4 * NFEAT * NPSQT
            th, _ = get(url, end, end + 3)
            (stack,) = struct.unpack("<I", th)
            if stack != stack_expect:
                rec["reason"] = f"stack_hash_mismatch_0x{stack:08x}"
            else:
                rec["keep"] = "1"
                rec["reason"] = "halfkav2_hm"
        rows.append(rec)
        print("\t".join(str(rec[k]) for k in ("name", "host", "version", "ft", "l1", "fmt",
                                              "psqt_hdr", "psqt_bytes", "keep", "reason")),
              flush=True)
    cols = list(rows[0].keys())
    with open(out_path, "w") as f:
        f.write("\t".join(cols) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) for c in cols) + "\n")


if __name__ == "__main__":
    main()
