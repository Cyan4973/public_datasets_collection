#!/usr/bin/env python3
"""SuiteSparse CFD matrices: stored-entry row-index streams as uint16. Validation, build, verification.

Pure standard library. Subcommands:
  list            print '<group> <name> <file> <tar_gz_bytes>' for every pinned tarball
  groups          print the pinned SuiteSparse group names (license evidence pages)
  check-download  validate downloaded tarballs (size, R2 ETag, member, banner, headers, size line)
  build           decode every pinned matrix, apply the duplicate rules, emit '<H' samples
  verify          independently re-derive every matrix, every decision, the samples, index and totals
  selftest        exercise both decoders and both rule implementations on synthetic tarballs

Scope. 84 matrices pinned from https://sparse.tamu.edu/files/ssstats.csv (dated 31-Oct-2023): kind
'computational fluid dynamics problem' or '... problem sequence' (the 'subsequent ...' and
'duplicate ...' kinds are excluded), nrows = ncols <= 65535, nnz >= 10,000; minus HB/bcsstk*,
Goodwin/Goodwin_0xx (already downloaded by the accepted suitesparse_goodwin_fem_navier_stokes_values_f64
recipe) and any Schenk* group. The selection is pinned in MATRICES and is not re-filtered at build time.

One record = one <Group>/<Name>.tar.gz; only its member <Name>/<Name>.mtx is read (auxiliary members
such as <Name>_b.mtx are ignored by exact-name selection). One sample = the first token (row index i)
of every stored entry line, in file order, as little-endian uint16, exactly as written (1-based).
Symmetric / skew-symmetric / hermitian files store the lower triangle only; nothing is expanded.

Rules, applied largest stored-entry count first (ties: lower SuiteSparse id first); build and verify
implement each one independently:
  1. identical: drop a record whose uint16 row-index stream is byte-identical to a kept record.
  2. relabeled: drop a record with the same (nrows, ncols, stored entries, multiset of per-row stored
     counts, multiset of per-column stored counts) as a kept record: the same pattern under a
     different row/column numbering (e.g. HB/lnsp3937 = permuted HB/lns_3937).
  3. contained: drop a record when >= CONTAIN_LIMIT of its canonical pattern keys
     (max(i,j), min(i,j)) are contained in the canonical key set of one kept record AND that kept
     record's canonical keys inside the candidate's index window (both indices <= candidate order) are
     >= CONTAIN_LIMIT covered by the candidate. The second (window-cover) condition stops a narrow-band
     matrix from being dropped merely because it sits inside the band of any larger, wider-band matrix
     (probe: Bai/rdb2048 is 71% contained in the unrelated GHS_indef/stokes64).
Column-major order (j non-decreasing, i strictly ascending within a column) and the lower-triangle
storage convention are checked and violations are counted (recorded, never re-sorted).
"""
from __future__ import annotations

import argparse
import array
import bisect
import collections
import hashlib
import io
import json
import random
import re
import statistics
import sys
import tarfile
import tempfile
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "suitesparse_cfd_matrix_mm_row_index_u16"
SERIES_ID = "cfd_matrix_stored_entry_row_index_u16"
R2_PART_BYTES = 8 * 1024 * 1024
MAX_ORDER = 65535
CONTAIN_LIMIT = 0.90
PREFILTER_LIMIT = 0.50
FILL_LIMIT = 0.80
MIN_DISTINCT = 100
EXPECTED_TARBALLS = 84
EXPECTED_TAR_BYTES = 257384260
KINDS = {
    "CFD": "computational fluid dynamics problem",
    "CFD sequence": "computational fluid dynamics problem sequence",
}
BANNER_RE = re.compile(
    r"%%MatrixMarket matrix coordinate (real|integer|pattern|complex) "
    r"(general|symmetric|skew-symmetric|hermitian)"
)
MIN_TOKENS = {"real": 3, "integer": 3, "pattern": 2, "complex": 4}

# Source: https://sparse.tamu.edu/files/ssstats.csv (31-Oct-2023; sha256
# 9bc797ab989331afbc9e0e51236d9145c2ac7f76c0913e9677ae07c4913a2aad, 254,328 bytes), filtered as in the
# module docstring. id = SuiteSparse id (ssstats data-row number), n = nrows = ncols, nnz and nentries as
# listed (nentries counts explicit zeros, which the .mtx files store). tar_bytes and ETag from HEAD on
# the R2 redirect target https://pub-1f9bd583e51348959c3322c3e515483d.r2.dev/MM/<Group>/<Name>.tar.gz
# (Last-Modified 2026-11-25), probed 2026-12-21. ETag: plain MD5, or for multipart objects the MD5 of the
# concatenated 8 MiB part MD5s with a -<parts> suffix.
# (group, name, id, n, nnz, nentries, kind, tar_bytes, etag)
MATRICES = [
    ("HB", "bcsstm13", 68, 2003, 21181, 21943, "CFD", 67791, "ed8008dc4cd3d230586e1a241f222611"),
    ("HB", "lns_3937", 189, 3937, 25407, 25407, "CFD", 163570, "ded0a271781df40e9319de730e6ff3ba"),
    ("HB", "lnsp3937", 191, 3937, 25407, 25407, "CFD", 150630, "941d86df823638195a0a147920657fe9"),
    ("HB", "orsreg_1", 227, 2205, 14133, 14133, "CFD", 52079, "08e8b74229d223efda6c81ab12cc2274"),
    ("HB", "saylr4", 241, 3564, 22316, 22316, "CFD", 52506, "676d259c1b88e691e35742552fea803a"),
    ("HB", "sherman2", 243, 1080, 23094, 23094, "CFD", 180525, "4a329715bb1b7d36aaaf6e7b3b59ab50"),
    ("HB", "sherman3", 244, 5005, 20033, 20033, "CFD", 137488, "798435a5942f0dd74d43c124ac11ebf9"),
    ("HB", "sherman5", 246, 3312, 20793, 20793, "CFD", 168368, "53d3c1c56a79b7e23c541e5683dfa589"),
    ("HB", "watt_1", 258, 1856, 11360, 11360, "CFD", 77436, "2389dc6fea7c15525e452957aeea5f4e"),
    ("HB", "watt_2", 259, 1856, 11550, 11550, "CFD", 78046, "a47a0fe74987c4d551c8cffa80092500"),
    ("Bai", "af23560", 291, 23560, 460598, 484256, "CFD", 3504689, "e89f39e7c63fa65f8a2e9cdf892f31f9"),
    ("Bai", "olm5000", 322, 5000, 19996, 19996, "CFD", 64572, "cabb1b0e2e732939fb7327e2217b9dc7"),
    ("Bai", "rdb2048", 331, 2048, 12032, 12032, "CFD", 41419, "85f484030e0f4e30fbc978f7c8d497c1"),
    ("Bai", "rdb5000", 332, 5000, 29600, 29600, "CFD", 92298, "5e0c708639e6066ff022b1cded2bd750"),
    ("Bova", "rma10", 374, 46835, 2329092, 2374001, "CFD", 19466055, "784241eac6ab044694ae50a22cc9a68f-3"),
    ("Brethour", "coater1", 375, 1348, 19457, 19457, "CFD", 98178, "3228180e16fe70723e20808d9597444c"),
    ("Brethour", "coater2", 376, 9540, 207308, 207308, "CFD", 1953208, "e7548d4bbf718e2b0593a8cb2013b8f2"),
    ("DRIVCAV", "cavity05", 384, 1182, 32632, 32747, "CFD sequence", 221641, "42fc4b1db3f12c2951521563c3a73890"),
    ("DRIVCAV", "cavity10", 389, 2597, 76171, 76367, "CFD sequence", 528741, "cf45c8767a9680eb1c5b084ada918a31"),
    ("DRIVCAV", "cavity16", 395, 4562, 137887, 138187, "CFD sequence", 982922, "230f06f332c453b05fea6c3f05802600"),
    ("FIDAP", "ex10", 407, 2410, 54840, 54840, "CFD", 281133, "d04f628c9c2cbe80140e846c49e628e2"),
    ("FIDAP", "ex10hs", 408, 2548, 57308, 57308, "CFD", 292290, "40319d1d59ba2915e890a818135f4615"),
    ("FIDAP", "ex11", 409, 16614, 1096948, 1096948, "CFD", 8887508, "37d1a2108354eaee764056e0e9febbe0-2"),
    ("FIDAP", "ex12", 410, 3973, 79077, 80211, "CFD", 342237, "b951ac0488310ffb3df1a4e156251280"),
    ("FIDAP", "ex13", 411, 2568, 75628, 75628, "CFD", 466191, "1fb42f4082c3d5ff8f41ab76246ffa4a"),
    ("FIDAP", "ex14", 412, 3251, 65875, 66775, "CFD", 372681, "8254c1a0e7dcaadb551e0fd18bdeb4e9"),
    ("FIDAP", "ex15", 413, 6867, 98671, 98671, "CFD", 485189, "0e1d94d7dd1368b5a92acba0b4f33ee1"),
    ("FIDAP", "ex18", 414, 5773, 71701, 71805, "CFD", 558502, "e1200b9a70ec8a53f3131026c10092fb"),
    ("FIDAP", "ex19", 415, 12005, 259577, 259879, "CFD", 2719019, "f39bd99211e902a04339fc81a2ace6ee"),
    ("FIDAP", "ex2", 416, 441, 26839, 26839, "CFD", 121622, "0879cc73dbc51eb985bab1de6c0e25bf"),
    ("FIDAP", "ex20", 417, 2203, 67830, 69981, "CFD", 454618, "9d8de72bdc58800f7f135274ff24cf2b"),
    ("FIDAP", "ex21", 418, 656, 18964, 19144, "CFD", 201322, "c0c7e7273685e0c1ae36d8d09f05cff3"),
    ("FIDAP", "ex22", 419, 839, 22460, 22715, "CFD", 180596, "954b8b6d7304a1970b70f2e6fe47c843"),
    ("FIDAP", "ex23", 420, 1409, 42760, 43703, "CFD", 354838, "711ac4420d7156f324f3d0ada6d72495"),
    ("FIDAP", "ex24", 421, 2283, 47901, 48737, "CFD", 418183, "b0a7d3dd2ccc668d64afaeaea2943285"),
    ("FIDAP", "ex25", 422, 848, 24369, 24612, "CFD", 221124, "c536a3cdb954a1d406fa4d9cec778f8d"),
    ("FIDAP", "ex26", 423, 2163, 74464, 94033, "CFD", 712854, "b443fdeefb3a8690f03f7c261d271155"),
    ("FIDAP", "ex27", 424, 974, 37652, 40782, "CFD", 370277, "a7711819d8b031ec41be4eded41cb037"),
    ("FIDAP", "ex28", 425, 2603, 77031, 77781, "CFD", 677338, "0641eca3da1b27479973dc91f211081e"),
    ("FIDAP", "ex29", 426, 2870, 23754, 23754, "CFD", 218266, "a174bf7a69e5bbda10564106fefe7872"),
    ("FIDAP", "ex3", 427, 1821, 52685, 52685, "CFD", 281648, "a5aeb8102ac3618f46d4dd648661a5af"),
    ("FIDAP", "ex31", 428, 3909, 91223, 115357, "CFD", 948197, "177b2c5d8c99bffb7403bd8a2cb10ef1"),
    ("FIDAP", "ex32", 429, 1159, 11047, 11343, "CFD", 32902, "60b145c786366da6f5875ee776de6b5d"),
    ("FIDAP", "ex33", 430, 1733, 22189, 22189, "CFD", 63940, "2b48f0cdccc0e125808179e392b5c8a4"),
    ("FIDAP", "ex35", 431, 19716, 227872, 228208, "CFD", 1564531, "5676950b519116ab3650244e9f5edfbd"),
    ("FIDAP", "ex36", 432, 3079, 53099, 53843, "CFD", 341797, "1ed2f35d2619bb498fc33c2eafcd98b1"),
    ("FIDAP", "ex37", 433, 3565, 67591, 67591, "CFD", 644640, "4156c6b4ecf3c32476a3fee35165308e"),
    ("FIDAP", "ex4", 434, 1601, 31849, 32299, "CFD", 149100, "789bd468a79e8f842ed289faa1e1f902"),
    ("FIDAP", "ex40", 435, 7740, 456188, 458012, "CFD", 3875617, "bf6f683a05310a190e79758b7cd3e8f1"),
    ("FIDAP", "ex6", 437, 1651, 49062, 49533, "CFD", 402269, "84e190c857920bfd98cd26f2d416cdb7"),
    ("FIDAP", "ex7", 438, 1633, 46626, 54543, "CFD", 407331, "de4fb220be88ddb919ab7e2841982eac"),
    ("FIDAP", "ex8", 439, 3096, 90841, 106344, "CFD", 806296, "6f22542e00e21dfe5898eaf4af6f0165"),
    ("FIDAP", "ex9", 440, 3363, 99471, 99471, "CFD", 509792, "e33913940ef9fcfda4994ea4764bd797"),
    ("Garon", "garon1", 444, 3175, 84723, 88927, "CFD", 401022, "74f584b2616d858f0a4e42c8a32cdd0a"),
    ("Garon", "garon2", 445, 13535, 373235, 390607, "CFD", 1743548, "fabf30d32d2747070df05cc798e9b130"),
    ("Goodwin", "goodwin", 446, 7320, 324772, 324784, "CFD", 1788821, "da57b2781c5130a69cd467070b039b00"),
    ("Goodwin", "rim", 447, 22560, 1014951, 1014951, "CFD", 12106400, "3466c12a8c3d0bd3a138abe959f1b6d3-2"),
    ("Graham", "graham1", 448, 9035, 335472, 335504, "CFD", 4049549, "c0430007bedb9d62033d8b4466d4e504"),
    ("Rothberg", "3dtube", 803, 45330, 3213618, 3213618, "CFD", 3329131, "dc37c76b45c832746eb73f8dee401d96"),
    ("Shyy", "shyy41", 810, 4720, 20042, 20042, "CFD", 136515, "adb714bc42a8a0e99e823cbd4bd8d7ce"),
    ("Simon", "bbmat", 812, 38744, 1771722, 1771722, "CFD", 19283593, "407083cff1f35ebbe6c07caf7449463b-3"),
    ("Simon", "raefsky1", 814, 3242, 293409, 294276, "CFD sequence", 3061220, "7fc64fabfdd027eab40f093f575700f7"),
    ("Simon", "raefsky3", 816, 21200, 1488768, 1488768, "CFD", 12019976, "646f807d451253258c793824fb0bab34-2"),
    ("Simon", "venkat01", 820, 62424, 1717792, 1717792, "CFD sequence", 19333789, "da1f377d518ae9c0a4ae34c94fae497a-3"),
    ("FEMLAB", "ns3Da", 925, 20414, 1679599, 1679599, "CFD", 22460968, "7f5d23bf5df15934e5470f8c55960019-3"),
    ("FEMLAB", "poisson3Da", 927, 13514, 352762, 352762, "CFD", 4626520, "e37b9dd446d0374291359fe6589e3ffb"),
    ("ACUSIM", "Pres_Poisson", 1184, 14822, 715804, 715804, "CFD", 3986512, "249c05fa299b44aa40ddab37e7dbc5d0"),
    ("GHS_indef", "copter2", 1230, 55476, 759952, 759952, "CFD", 4552536, "02a16da96b047121d7f63ee164a1a57c"),
    ("GHS_indef", "stokes128", 1246, 49666, 558594, 558594, "CFD", 1397184, "2c21a92585186592f067584913e5e560"),
    ("GHS_indef", "stokes64", 1247, 12546, 140034, 140034, "CFD", 343914, "93ec546a0188e4147f97a63b6a2d3b2f"),
    ("GHS_indef", "stokes64s", 1248, 12546, 140034, 140034, "CFD", 451380, "ad65735011c413f3752b7b505ca55ffb"),
    ("GHS_psdef", "copter1", 1255, 17222, 211064, 211064, "CFD", 224601, "41d09defb840e8c6795a779a7850431d"),
    ("GHS_psdef", "ramage02", 1274, 16830, 2866352, 2866352, "CFD", 3197757, "35d7423bbd9dfeb240d57b55f1211557"),
    ("Engwirda", "airfoil_2d", 1319, 14214, 259688, 259688, "CFD", 3802293, "044ef8803b3ea48ae61c6c716839ee29"),
    ("Bai", "rdb2048_noL", 1632, 2048, 12032, 12032, "CFD", 42424, "1f65ca562e6a0ddeeffc3dccceaab734"),
    ("Bai", "rdb3200l", 1633, 3200, 18880, 18880, "CFD", 65377, "d637a73a76db5a559aaec8c2bc655216"),
    ("POLYFLOW", "invextr1_new", 1642, 30412, 1793881, 1793881, "CFD", 21590689, "70e8fbf3ecabd286790461d4db1843c6-3"),
    ("POLYFLOW", "mixtank_new", 1643, 29957, 1990919, 1995041, "CFD", 16600313, "0974880309e32dccc26c562cbcfd999c-2"),
    ("Szczerba", "Ill_Stokes", 1862, 20896, 191368, 191368, "CFD", 1560844, "738452a08bc64a0cae3f5ced09859ca8"),
    ("Rudnyi", "water_tank", 1880, 60740, 2035281, 2035281, "CFD", 16290580, "e7cf13558ef53c20ac2def36702c9d50-2"),
    ("Fluorem", "DK01R", 2334, 903, 11766, 11766, "CFD", 139308, "540686e222b713a3521df985d388283d"),
    ("Fluorem", "GT01R", 2335, 7980, 430909, 430909, "CFD", 5467277, "4849ae7c2a77035ac0e9447e7d68a9d5"),
    ("Grueninger", "windtunnel_evap2d", 2814, 8256, 109368, 233468, "CFD", 1614103, "013e07e9e660349083e88b3b4d12f2df"),
    ("Grueninger", "windtunnel_evap3d", 2815, 40816, 803978, 2730600, "CFD", 15270106, "cd8b0eb7771ed9a7e8dc4ec9c2bf21b6-2"),
]


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def matrix_list(matrices=None) -> list[dict]:
    keys = ("group", "name", "id", "n", "nnz", "nentries", "kind", "tar_bytes", "etag")
    return [dict(zip(keys, m)) for m in (matrices if matrices is not None else MATRICES)]


def rule_order(metas: list[dict], sizes: dict) -> list[dict]:
    return sorted(metas, key=lambda m: (-sizes[m["id"]], m["id"]))


def tar_file_name(meta: dict) -> str:
    return f"{meta['group']}__{meta['name']}.tar.gz"


def sample_name(meta: dict) -> str:
    return f"{meta['id']:04d}_{meta['group']}__{meta['name']}.u16"


def stream_bytes(rows: array.array) -> bytes:
    if rows.itemsize != 2:
        fail("array('H') is not 2 bytes on this host")
    if sys.byteorder == "big":
        rows = array.array("H", rows)
        rows.byteswap()
    return rows.tobytes()


def load_u16(raw: bytes) -> array.array:
    a = array.array("H")
    a.frombytes(raw)
    if sys.byteorder == "big":
        a.byteswap()
    return a


# ----------------------------------------------------------------------------------------------
# download validation


def r2_etag(path: Path, parts_hint: str, part_bytes: int = R2_PART_BYTES) -> str:
    if "-" not in parts_hint:
        h = hashlib.md5()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()
    digests = []
    with path.open("rb") as f:
        while True:
            part = f.read(part_bytes)
            if not part:
                break
            digests.append(hashlib.md5(part).digest())
    return f"{hashlib.md5(b''.join(digests)).hexdigest()}-{len(digests)}"


def read_member(path: Path, meta: dict, header_only: bool = False) -> tuple[bytes, list[str]]:
    """Stream the tarball and return the bytes of exactly <name>/<name>.mtx (or its first 256 KiB when
    header_only) plus the names of the other members. Members outside '<name>/' are fatal."""
    name = meta["name"]
    want = f"{name}/{name}.mtx"
    data = None
    others = []
    with tarfile.open(path, "r|gz") as tf:
        for m in tf:
            mname = m.name[2:] if m.name.startswith("./") else m.name
            if mname.rstrip("/") == name and m.isdir():
                continue
            if not mname.startswith(f"{name}/"):
                fail(f"{meta['group']}/{name}: tar member {m.name!r} outside {name}/")
            if mname == want:
                if data is not None:
                    fail(f"{meta['group']}/{name}: duplicate member {want}")
                if not m.isfile():
                    fail(f"{meta['group']}/{name}: {want} is not a regular file")
                f = tf.extractfile(m)
                data = f.read(262144) if header_only else f.read()
            else:
                others.append(mname)
    if data is None:
        fail(f"{meta['group']}/{name}: tarball has no member {want}")
    return data, others


def parse_header(lines: list[str], meta: dict) -> dict:
    """lines: banner, '%' comment lines, then the size line last."""
    tag = f"{meta['group']}/{meta['name']}"
    mt = BANNER_RE.fullmatch(lines[0].rstrip())
    if not mt:
        fail(f"{tag}: unsupported banner {lines[0].rstrip()!r}")
    fields = {}
    for ln in lines[1:-1]:
        if not ln.startswith("%"):
            fail(f"{tag}: non-comment line inside header: {ln!r}")
        m2 = re.match(r"%\s*(name|id|kind):\s*(.*?)\s*$", ln)
        if m2 and m2.group(1) not in fields:
            fields[m2.group(1)] = m2.group(2)
    expect = {"name": tag, "id": str(meta["id"]), "kind": KINDS[meta["kind"]]}
    for k, v in expect.items():
        if fields.get(k) != v:
            fail(f"{tag}: header '% {k}:' is {fields.get(k)!r}, expected {v!r}")
    size = lines[-1].split()
    if len(size) != 3 or not all(s.isdigit() for s in size):
        fail(f"{tag}: malformed size line {lines[-1]!r}")
    M, N, E = (int(s) for s in size)
    if M != meta["n"] or N != meta["n"]:
        fail(f"{tag}: size line {M}x{N} != pinned order {meta['n']}")
    if M > MAX_ORDER or N > MAX_ORDER:
        fail(f"{tag}: order {M}x{N} exceeds uint16 range")
    if E <= 0 or E > meta["nentries"]:
        fail(f"{tag}: stored entries {E} outside 1..nentries={meta['nentries']}")
    return {"field": mt.group(1), "symmetry": mt.group(2), "M": M, "N": N, "E": E}


def split_header(data: bytes, meta: dict) -> tuple[dict, int]:
    """Return (header info, byte offset of the first entry line)."""
    pos = 0
    lines = []
    while True:
        nl = data.find(b"\n", pos)
        if nl < 0:
            fail(f"{meta['group']}/{meta['name']}: file ends inside header")
        ln = data[pos:nl].decode("ascii").rstrip("\r")
        lines.append(ln)
        pos = nl + 1
        if not ln.startswith("%"):
            break
        if len(lines) > 400:
            fail(f"{meta['group']}/{meta['name']}: header longer than 400 lines")
    return parse_header(lines, meta), pos


def check_one(downloads: Path, meta: dict) -> dict:
    tag = f"{meta['group']}/{meta['name']}"
    path = downloads / tar_file_name(meta)
    if not path.is_file():
        fail(f"missing {path}")
    size = path.stat().st_size
    if size != meta["tar_bytes"]:
        fail(f"{tag}: size {size} != pinned {meta['tar_bytes']}")
    etag = r2_etag(path, meta["etag"])
    if etag != meta["etag"]:
        fail(f"{tag}: R2 ETag {etag} != pinned {meta['etag']}")
    head, _others = read_member(path, meta, header_only=True)
    info, _pos = split_header(head, meta)
    return info


def cmd_check_download(args) -> int:
    downloads = Path(args.downloads)
    metas = matrix_list()
    if args.name:
        metas = [m for m in metas if f"{m['group']}/{m['name']}" == args.name]
        if len(metas) != 1:
            fail(f"unknown matrix {args.name}")
    for meta in metas:
        info = check_one(downloads, meta)
        print(f"check_ok {meta['group']}/{meta['name']} bytes={meta['tar_bytes']} etag={meta['etag']} "
              f"banner={info['field']}/{info['symmetry']} stored={info['E']}")
    if not args.name:
        total = sum(m["tar_bytes"] for m in matrix_list())
        if len(MATRICES) != EXPECTED_TARBALLS or total != EXPECTED_TAR_BYTES:
            fail("pinned table drifted from EXPECTED_TARBALLS / EXPECTED_TAR_BYTES")
        print(f"check_download_ok tarballs={len(MATRICES)} bytes={total}")
    return 0


# ----------------------------------------------------------------------------------------------
# primary decoder (build): bytes.split per line


def decode_build(data: bytes, meta: dict) -> dict:
    tag = f"{meta['group']}/{meta['name']}"
    info, pos = split_header(data, meta)
    M, N, E = info["M"], info["N"], info["E"]
    lines = data[pos:].split(b"\n")
    body = lines[:E]
    if len(body) != E:
        fail(f"{tag}: {len(body)} entry lines < declared {E}")
    for ln in lines[E:]:
        if ln.strip():
            fail(f"{tag}: trailing content after {E} entries: {ln[:60]!r}")
    lower = info["symmetry"] != "general"
    strict = info["symmetry"] == "skew-symmetric"
    min_tok = MIN_TOKENS[info["field"]]
    rows = array.array("H")
    rc = [0] * (M + 1)
    cc = [0] * (N + 1)
    keys = []
    order_viol = tri_viol = lower_count = 0
    pi = pj = 0
    for ln in body:
        t = ln.split()
        if len(t) < min_tok:
            fail(f"{tag}: entry line with {len(t)} tokens < {min_tok}: {ln[:60]!r}")
        i = int(t[0])
        j = int(t[1])
        if not (1 <= i <= M) or not (1 <= j <= N):
            fail(f"{tag}: entry ({i},{j}) outside {M}x{N}")
        if j < pj or (j == pj and i <= pi):
            order_viol += 1
        pi, pj = i, j
        if i >= j:
            lower_count += 1
            keys.append(((i - 1) << 16) | (j - 1))
        else:
            keys.append(((j - 1) << 16) | (i - 1))
        if lower and (i < j or (strict and i == j)):
            tri_viol += 1
        rows.append(i)
        rc[i] += 1
        cc[j] += 1
    canon = array.array("I", sorted(set(keys)))
    if canon.itemsize != 4:
        fail("array('I') is not 4 bytes on this host")
    raw = stream_bytes(rows)
    sig = hashlib.sha256(repr((M, N, E, sorted(rc[1:]), sorted(cc[1:]))).encode()).hexdigest()
    counts = collections.Counter(rows)
    return {
        "info": info,
        "rows": rows,
        "raw": raw,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "sig": sig,
        "canon": canon,
        "order_violations": order_viol,
        "triangle_violations": tri_viol,
        "lower_fraction": lower_count / E,
        "distinct": len(counts),
        "top_fill": counts.most_common(1)[0][1] / E,
        "min": min(rows),
        "max": max(rows),
        "zlib_ratio": len(raw) / len(zlib.compress(raw, 6)),
    }


def contain_estimate_build(a: array.array, b: array.array) -> float:
    step = max(1, len(a) // 1024)
    sample = a[::step]
    hit = 0
    nb = len(b)
    for x in sample:
        k = bisect.bisect_left(b, x)
        if k < nb and b[k] == x:
            hit += 1
    return hit / len(sample)


def contain_exact_build(a: array.array, b: array.array) -> float:
    nb = len(b)
    hit = 0
    for x in a:
        k = bisect.bisect_left(b, x)
        if k < nb and b[k] == x:
            hit += 1
    return hit / len(a)


def decide_build(rec: dict, kept: list[dict]) -> tuple[str, str | None, float, str]:
    """Return (decision, partner key, max containment, containment kind)."""
    for k in kept:
        if k["sha256"] == rec["sha256"]:
            return "identical", k["key"], 1.0, "exact"
    for k in kept:
        if k["sig"] == rec["sig"]:
            return "relabeled", k["key"], 0.0, "not_computed"
    best_ex, key_ex = -1.0, None
    best_est, key_est = 0.0, None
    hit_ex, hit_key, hit_cov = -1.0, None, 0.0
    window_end = rec["info"]["M"] << 16  # canonical keys of the candidate's index window are < this
    for k in kept:
        est = contain_estimate_build(rec["canon"], k["canon"])
        if est >= PREFILTER_LIMIT:
            ex = contain_exact_build(rec["canon"], k["canon"])
            if ex > best_ex:
                best_ex, key_ex = ex, k["key"]
            if ex >= CONTAIN_LIMIT:
                in_window = bisect.bisect_left(k["canon"], window_end)
                cov = round(ex * len(rec["canon"])) / in_window
                if cov >= CONTAIN_LIMIT and ex > hit_ex:
                    hit_ex, hit_key, hit_cov = ex, k["key"], cov
        elif est > best_est:
            best_est, key_est = est, k["key"]
    rec["window_cover"] = hit_cov
    if hit_key is not None:
        return "contained", hit_key, hit_ex, "exact"
    if best_ex >= 0.0:
        return "kept", key_ex, best_ex, "exact"
    return "kept", key_est, best_est, "sampled_estimate" if kept else "none"


def run_build_rules(recs_in_order, on_kept=None) -> dict:
    """recs_in_order yields (meta, rec). Returns {key: decision dict}."""
    kept = []
    out = {}
    for meta, rec in recs_in_order:
        key = f"{meta['group']}/{meta['name']}"
        rec["key"] = key
        decision, partner, cont, ckind = decide_build(rec, kept)
        out[key] = {"decision": decision, "partner": partner, "max_containment": round(cont, 6),
                    "containment_kind": ckind, "window_cover": round(rec.get("window_cover", 0.0), 6)}
        if decision == "kept":
            if on_kept:
                on_kept(meta, rec)
            rec.pop("rows", None)
            rec.pop("raw", None)
            kept.append(rec)
    return out


def iter_records(downloads: Path, metas: list[dict], decoder):
    for meta in metas:
        data, _others = read_member(downloads / tar_file_name(meta), meta)
        rec = decoder(data, meta)
        del data
        yield meta, rec


def stored_sizes(downloads: Path, metas: list[dict]) -> dict:
    sizes = {}
    for meta in metas:
        head, _ = read_member(downloads / tar_file_name(meta), meta, header_only=True)
        sizes[meta["id"]] = split_header(head, meta)[0]["E"]
    return sizes


def cmd_build(args) -> int:
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    data_root = Path(args.data_root)
    if samples_dir.exists():
        for p in samples_dir.iterdir():
            p.unlink()
    samples_dir.mkdir(parents=True, exist_ok=True)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    metas = matrix_list()
    sizes = stored_sizes(downloads, metas)
    order = rule_order(metas, sizes)
    per = {}
    index_rows = {}

    def on_kept(meta, rec):
        info = rec["info"]
        if rec["distinct"] < MIN_DISTINCT or rec["top_fill"] >= FILL_LIMIT:
            fail(f"{rec['key']}: degenerate stream (distinct={rec['distinct']} top_fill={rec['top_fill']:.3f})")
        out = samples_dir / sample_name(meta)
        out.write_bytes(rec["raw"])
        index_rows[meta["id"]] = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "uint",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(rec["raw"]),
            "value_count": info["E"],
            "min": rec["min"],
            "max": rec["max"],
            "sha256": rec["sha256"],
            "suitesparse_id": meta["id"],
            "suitesparse_group": meta["group"],
            "suitesparse_name": meta["name"],
            "mm_field": info["field"],
            "mm_symmetry": info["symmetry"],
            "storage": "general" if info["symmetry"] == "general" else "lower_triangle",
            "matrix_order": info["M"],
        }

    def gen():
        for meta, rec in iter_records(downloads, order, decode_build):
            info = rec["info"]
            per[f"{meta['group']}/{meta['name']}"] = {
                "suitesparse_id": meta["id"], "group": meta["group"], "name": meta["name"],
                "kind": KINDS[meta["kind"]], "order": info["M"], "ssstats_nnz": meta["nnz"],
                "ssstats_nentries": meta["nentries"], "mm_field": info["field"],
                "mm_symmetry": info["symmetry"],
                "storage": "general" if info["symmetry"] == "general" else "lower_triangle",
                "stored_entries": info["E"], "sha256": rec["sha256"],
                "relabel_signature": rec["sig"], "canonical_keys": len(rec["canon"]),
                "order_violations": rec["order_violations"],
                "triangle_violations": rec["triangle_violations"],
                "lower_fraction": round(rec["lower_fraction"], 6), "distinct": rec["distinct"],
                "top_fill": round(rec["top_fill"], 6), "min": rec["min"], "max": rec["max"],
                "zlib6_ratio": round(rec["zlib_ratio"], 4),
            }
            print(f"decoded {meta['group']}/{meta['name']} stored={info['E']} {info['symmetry']} "
                  f"order_viol={rec['order_violations']} tri_viol={rec['triangle_violations']} "
                  f"zlib={rec['zlib_ratio']:.2f}", flush=True)
            yield meta, rec

    decisions = run_build_rules(gen(), on_kept)
    for key, d in decisions.items():
        per[key].update(d)
        print(f"decision {key} {d['decision']} partner={d['partner']} "
              f"containment={d['max_containment']} ({d['containment_kind']})")

    rows = [index_rows[i] for i in sorted(index_rows)]
    with index_path.open("w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")

    summary = {}
    for storage in ("general", "lower_triangle"):
        ks = [p for p in per.values() if p["decision"] == "kept" and p["storage"] == storage]
        zr = [p["zlib6_ratio"] for p in ks]
        summary[storage] = {
            "kept": len(ks),
            "values": sum(p["stored_entries"] for p in ks),
            "zlib6_ratio_min": min(zr) if zr else None,
            "zlib6_ratio_median": statistics.median(zr) if zr else None,
            "zlib6_ratio_max": max(zr) if zr else None,
        }
    dropped = {k: {"decision": p["decision"], "partner": p["partner"]}
               for k, p in per.items() if p["decision"] != "kept"}
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "pinned_matrices": len(metas),
        "kept": len(rows),
        "dropped": dropped,
        "values": sum(r["value_count"] for r in rows),
        "bytes": sum(r["sample_size_bytes"] for r in rows),
        "rule_order": [f"{m['group']}/{m['name']}" for m in order],
        "storage_summary": summary,
        "contain_limit": CONTAIN_LIMIT,
        "matrices": [per[f"{m['group']}/{m['name']}"] for m in sorted(metas, key=lambda m: m["id"])],
    }
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"build_ok kept={stats['kept']} dropped={len(dropped)} values={stats['values']} bytes={stats['bytes']}")
    print("storage_summary " + json.dumps(summary, sort_keys=True))
    return 0


# ----------------------------------------------------------------------------------------------
# independent decoder and rules (verify): regex over the body, Counter-based relabel test,
# hash-sampled prefilter and two-pointer merge for containment

ENTRY_RE = re.compile(rb"^[ \t]*([0-9]+)[ \t]+([0-9]+)(?:[ \t][^\n]*)?\r?$", re.MULTILINE)
SIZE_RE = re.compile(rb"^[ \t]*([0-9]+)[ \t]+([0-9]+)[ \t]+([0-9]+)[ \t]*\r?$")


def decode_verify(data: bytes, meta: dict) -> dict:
    tag = f"{meta['group']}/{meta['name']}"
    # header: every line until the first line that does not start with '%'
    lines_iter = iter(data.split(b"\n", 400))
    banner = next(lines_iter).decode("ascii").strip()
    mb = BANNER_RE.fullmatch(banner)
    if not mb:
        fail(f"verify {tag}: banner {banner!r}")
    consumed = len(banner) + 1
    name_ok = id_ok = False
    for ln in lines_iter:
        consumed += len(ln) + 1
        if ln.startswith(b"%"):
            s = ln.decode("ascii").strip()
            name_ok |= s == f"% name: {meta['group']}/{meta['name']}"
            id_ok |= s == f"% id: {meta['id']}"
            continue
        ms = SIZE_RE.match(ln)
        if not ms:
            fail(f"verify {tag}: size line {ln[:60]!r}")
        M, N, E = (int(x) for x in ms.groups())
        break
    else:
        fail(f"verify {tag}: no size line")
    if not (name_ok and id_ok):
        fail(f"verify {tag}: name/id header lines missing")
    if M != meta["n"] or N != meta["n"] or M > MAX_ORDER:
        fail(f"verify {tag}: order {M}x{N}")
    body = data[consumed:]
    nonblank = sum(1 for ln in body.split(b"\n") if ln.strip())
    if nonblank != E:
        fail(f"verify {tag}: {nonblank} non-blank entry lines != declared {E}")
    rows = array.array("H")
    rowdeg = collections.Counter()
    coldeg = collections.Counter()
    canon = set()
    order_viol = 0
    last = (0, 0)
    sym = mb.group(2)
    tri_viol = 0
    n_match = 0
    for m in ENTRY_RE.finditer(body):
        i, j = int(m.group(1)), int(m.group(2))
        n_match += 1
        if i < 1 or i > M or j < 1 or j > N:
            fail(f"verify {tag}: entry ({i},{j}) out of bounds")
        if (j, i) <= last:
            order_viol += 1
        last = (j, i)
        if sym != "general" and (i < j or (sym == "skew-symmetric" and i == j)):
            tri_viol += 1
        rows.append(i)
        rowdeg[i] += 1
        coldeg[j] += 1
        canon.add((max(i, j) - 1) * 65536 + (min(i, j) - 1))
    if n_match != E:
        fail(f"verify {tag}: regex matched {n_match} entries != declared {E}")
    return {
        "M": M, "N": N, "E": E, "symmetry": sym, "field": mb.group(1),
        "rows": rows,
        "raw": stream_bytes(rows),
        "rowdeg_multiset": collections.Counter(rowdeg.values()) + collections.Counter({0: M - len(rowdeg)}),
        "coldeg_multiset": collections.Counter(coldeg.values()) + collections.Counter({0: N - len(coldeg)}),
        "canon": array.array("I", sorted(canon)),
        "order_violations": order_viol,
        "triangle_violations": tri_viol,
    }


def _hsel(x: int, mod: int) -> bool:
    return ((x * 2654435761) & 0xFFFFFFFF) % mod == 0


def contain_exact_merge(a: array.array, b: array.array) -> float:
    i = j = hit = 0
    na, nb = len(a), len(b)
    while i < na and j < nb:
        x, y = a[i], b[j]
        if x == y:
            hit += 1
            i += 1
            j += 1
        elif x < y:
            i += 1
        else:
            j += 1
    return hit / na


def contained_verify(a: array.array, b: array.array) -> float:
    """Exact containment of a in b when a plausible match; 0.0 when the hash-sampled estimate rules it out."""
    def member(x):
        k = bisect.bisect_left(b, x)
        return k < len(b) and b[k] == x
    if len(a) <= 4096:
        return sum(1 for x in a if member(x)) / len(a)
    mod = max(1, len(a) // 2048)
    sample = [x for x in a if _hsel(x, mod)]
    if not sample:
        sample = list(a[:: max(1, len(a) // 1024)])
    est = sum(1 for x in sample if member(x)) / len(sample)
    if est < PREFILTER_LIMIT:
        return 0.0
    return contain_exact_merge(a, b)


def run_verify_rules(recs_in_order) -> dict:
    kept = []
    for key, rec in recs_in_order:
        digest = hashlib.blake2b(rec["raw"], digest_size=32).digest()
        decision, partner = "kept", None
        for k in kept:
            if k["digest"] == digest and k["raw_len"] == len(rec["raw"]):
                decision, partner = "identical", k["key"]
                break
        if decision == "kept":
            for k in kept:
                if (k["M"], k["N"], k["E"]) == (rec["M"], rec["N"], rec["E"]) \
                        and k["rowdeg_multiset"] == rec["rowdeg_multiset"] \
                        and k["coldeg_multiset"] == rec["coldeg_multiset"]:
                    decision, partner = "relabeled", k["key"]
                    break
        if decision == "kept":
            best, bkey = 0.0, None
            for k in kept:
                c = contained_verify(rec["canon"], k["canon"])
                if c < CONTAIN_LIMIT or c <= best:
                    continue
                hits = round(c * len(rec["canon"]))
                window = sum(1 for x in k["canon"] if (x >> 16) < rec["M"])
                if hits / window >= CONTAIN_LIMIT:
                    best, bkey = c, k["key"]
            if bkey is not None:
                decision, partner = "contained", bkey
        res = {"decision": decision, "partner": partner}
        if decision == "kept":
            slim = {kk: rec[kk] for kk in ("M", "N", "E", "rowdeg_multiset", "coldeg_multiset", "canon")}
            slim.update(key=key, digest=digest, raw_len=len(rec["raw"]))
            kept.append(slim)
            res["raw"] = rec["raw"]
            res["rec"] = rec
        yield key, res


def cmd_verify(args) -> int:
    downloads = Path(args.downloads)
    samples_dir = Path(args.samples_dir) / SERIES_ID
    data_root = Path(args.data_root)
    stats = json.loads(Path(args.stats).read_text())
    index = [json.loads(l) for l in Path(args.index).read_text().splitlines() if l.strip()]
    manifest = tomllib.loads(Path(args.manifest).read_text())

    metas = matrix_list()
    if len(metas) != EXPECTED_TARBALLS or sum(m["tar_bytes"] for m in metas) != EXPECTED_TAR_BYTES:
        fail("pinned table drifted")
    by_key = {f"{m['group']}/{m['name']}": m for m in metas}
    # rule order from the size lines, recomputed independently of build
    sizes = {}
    for m in metas:
        head, _ = read_member(downloads / tar_file_name(m), m, header_only=True)
        for ln in head.split(b"\n"):
            if not ln.startswith(b"%"):
                sizes[m["id"]] = int(ln.split()[2])
                break
    order = sorted(metas, key=lambda m: (-sizes[m["id"]], m["id"]))
    if stats["rule_order"] != [f"{m['group']}/{m['name']}" for m in order]:
        fail("rule order differs from ingest_stats.json")
    stats_per = {f"{p['group']}/{p['name']}": p for p in stats["matrices"]}
    idx_by_key = {f"{r['suitesparse_group']}/{r['suitesparse_name']}": r for r in index}
    if len(idx_by_key) != len(index):
        fail("duplicate index rows")

    def gen():
        for m in order:
            data, _ = read_member(downloads / tar_file_name(m), m)
            rec = decode_verify(data, m)
            del data
            yield f"{m['group']}/{m['name']}", rec

    kept_keys = []
    hashes = set()
    total_values = total_bytes = 0
    for key, d in run_verify_rules(gen()):
        sp = stats_per[key]
        if d["decision"] != sp["decision"] or (d["decision"] != "kept" and d["partner"] != sp["partner"]):
            fail(f"{key}: verify decision {d['decision']}/{d['partner']} != build {sp['decision']}/{sp['partner']}")
        if d["decision"] != "kept":
            if key in idx_by_key:
                fail(f"{key}: dropped matrix present in index")
            print(f"verify_drop {key} {d['decision']} partner={d['partner']}")
            continue
        rec = d["rec"]
        for fld in ("order_violations", "triangle_violations"):
            if rec[fld] != sp[fld]:
                fail(f"{key}: {fld} {rec[fld]} != stats {sp[fld]}")
        if rec["E"] != sp["stored_entries"] or rec["symmetry"] != sp["mm_symmetry"]:
            fail(f"{key}: stored entries / symmetry mismatch")
        row = idx_by_key.get(key)
        if row is None:
            fail(f"{key}: kept matrix missing from index")
        meta = by_key[key]
        path = data_root / row["sample_path"]
        if path.parent != samples_dir or path.name != sample_name(meta):
            fail(f"{key}: unexpected sample path {row['sample_path']}")
        raw = path.read_bytes()
        if raw != d["raw"]:
            fail(f"{key}: sample bytes differ from re-derived stream")
        a = load_u16(raw)
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
            "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": len(raw),
            "value_count": len(a), "min": min(a), "max": max(a),
            "sha256": hashlib.sha256(raw).hexdigest(), "suitesparse_id": meta["id"],
            "mm_symmetry": rec["symmetry"], "mm_field": rec["field"], "matrix_order": rec["M"],
        }
        for k, v in expect.items():
            if row.get(k) != v:
                fail(f"{key}: index {k}={row.get(k)!r} != {v!r}")
        if len(a) != rec["E"] or min(a) < 1 or max(a) > rec["M"]:
            fail(f"{key}: value count / range")
        cnt = collections.Counter(a)
        if len(cnt) < MIN_DISTINCT:
            fail(f"{key}: only {len(cnt)} distinct values")
        if cnt.most_common(1)[0][1] / len(a) >= FILL_LIMIT:
            fail(f"{key}: top-value fill >= {FILL_LIMIT}")
        if row["sha256"] in hashes:
            fail(f"{key}: duplicate sample hash")
        hashes.add(row["sha256"])
        kept_keys.append(key)
        total_values += len(a)
        total_bytes += len(raw)
        print(f"verify_ok {key} values={len(a)} min={min(a)} max={max(a)} distinct={len(cnt)}")

    if sorted(kept_keys) != sorted(idx_by_key):
        fail("index rows do not match the re-derived kept set")
    on_disk = sorted(p.name for p in samples_dir.iterdir())
    if on_disk != sorted(sample_name(by_key[k]) for k in kept_keys):
        fail("sample directory holds unexpected files")
    if stats["kept"] != len(kept_keys) or stats["values"] != total_values or stats["bytes"] != total_bytes:
        fail("ingest_stats totals differ")
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != len(kept_keys) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != "
             f"realized {len(kept_keys)}/{total_bytes}")
    if s["bit_width"] != 16 or s["numeric_kind"] != "uint" or s["endianness"] != "little":
        fail("manifest series type fields")
    print(f"verify_ok samples={len(kept_keys)} values={total_values} bytes={total_bytes}")
    return 0


# ----------------------------------------------------------------------------------------------
# selftest


def _mtx_text(meta, field, sym, n, entries) -> bytes:
    out = [f"%%MatrixMarket matrix coordinate {field} {sym}",
           "%-------------------------------------------------------------------------------",
           f"% name: {meta['group']}/{meta['name']}", f"% id: {meta['id']}",
           f"% kind: {KINDS[meta['kind']]}",
           "%-------------------------------------------------------------------------------",
           f"{n} {n} {len(entries)}"]
    for i, j in entries:
        if field == "pattern":
            out.append(f"{i} {j}")
        else:
            out.append(f"{i} {j} {((i * 7 + j * 3) % 11) - 5}.25")
    return ("\n".join(out) + "\n").encode()


def _write_tar(path: Path, name: str, members: dict) -> None:
    with tarfile.open(path, "w:gz") as tf:
        for mname, data in members.items():
            ti = tarfile.TarInfo(f"{name}/{mname}")
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))


def cmd_selftest(_args) -> int:
    # endianness and ETag
    if stream_bytes(array.array("H", [1, 258, 65535])) != b"\x01\x00\x02\x01\xff\xff":
        fail("selftest: little-endian uint16 encoding")
    rnd = random.Random(12345)

    def band(n, bw, lower_only=False):
        ent = []
        for j in range(1, n + 1):
            lo = j if lower_only else max(1, j - bw)
            for i in range(lo, min(n, j + bw) + 1):
                ent.append((i, j))
        return ent

    def permute(ent, n):
        p = list(range(1, n + 1))
        rnd.shuffle(p)
        pe = [(p[i - 1], p[j - 1]) for i, j in ent]
        return sorted(pe, key=lambda e: (e[1], e[0]))

    n1 = 200
    big = band(n1, 4)
    randpat = sorted({(rnd.randint(1, 180), j) for j in range(1, 181) for _ in range(4)} |
                     {(j, j) for j in range(1, 181)}, key=lambda e: (e[1], e[0]))
    viol = list(band(150, 4))
    viol[10], viol[11] = viol[11], viol[10]
    specs = [  # (name, id, n, field, sym, entries, expected decision)
        ("big", 1, n1, "real", "general", big, "kept"),
        ("copy", 2, n1, "real", "general", list(big), "identical"),
        ("perm", 3, n1, "integer", "general", permute(big, n1), "relabeled"),
        ("lowsub", 4, 160, "real", "symmetric", band(160, 4, lower_only=True), "contained"),
        ("narrow", 8, 170, "real", "general", band(170, 1), "kept"),
        ("rand", 5, 180, "pattern", "general", randpat, "kept"),
        ("viol", 6, 150, "real", "general", viol, "contained"),
        ("skew", 7, 190, "real", "skew-symmetric",
         [(i, j) for i, j in band(190, 9, lower_only=True) if i != j and (i + j) % 3], "kept"),
    ]
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        table = []
        for name, mid, n, field, sym, ent, _exp in specs:
            meta = {"group": "Syn", "name": name, "id": mid, "n": n, "nnz": len(ent), "nentries": len(ent) * 2,
                    "kind": "CFD", "tar_bytes": 0, "etag": ""}
            members = {f"{name}.mtx": _mtx_text(meta, field, sym, n, ent)}
            if name == "big":
                members = {f"{name}_b.mtx": b"%%MatrixMarket matrix array real general\n1 1\n1\n", **members}
            path = tdp / tar_file_name(meta)
            _write_tar(path, name, members)
            meta["tar_bytes"] = path.stat().st_size
            meta["etag"] = r2_etag(path, "x")
            if meta["etag"] != hashlib.md5(path.read_bytes()).hexdigest():
                fail("selftest: single-part ETag")
            multi = r2_etag(path, "x-2", part_bytes=100)
            raw = path.read_bytes()
            parts = [hashlib.md5(raw[k:k + 100]).digest() for k in range(0, len(raw), 100)]
            if multi != f"{hashlib.md5(b''.join(parts)).hexdigest()}-{len(parts)}":
                fail("selftest: multipart ETag")
            table.append((meta["group"], name, mid, n, meta["nnz"], meta["nentries"], "CFD",
                          meta["tar_bytes"], meta["etag"]))
            check_one(tdp, meta)
        metas = matrix_list(table)
        sizes = {m["id"]: m["nnz"] for m in metas}
        order = rule_order(metas, sizes)
        recs_b = list(iter_records(tdp, order, decode_build))
        recs_v = list(iter_records(tdp, order, decode_verify))
        for (meta, rb), (_m, rv) in zip(recs_b, recs_v):
            if rb["raw"] != rv["raw"]:
                fail(f"selftest: decoders disagree on {meta['name']}")
            exp_rows = array.array("H", [i for i, _j in dict((s[0], s) for s in specs)[meta["name"]][5]])
            if rb["raw"] != stream_bytes(exp_rows):
                fail(f"selftest: wrong row stream for {meta['name']}")
            if rb["order_violations"] != rv["order_violations"] or rb["triangle_violations"] != rv["triangle_violations"]:
                fail(f"selftest: violation counts disagree on {meta['name']}")
        if [r for m, r in recs_b if m["name"] == "viol"][0]["order_violations"] != 1:
            fail("selftest: order violation not detected")
        dec_b = run_build_rules(iter(recs_b))
        dec_v = {k: v for k, v in run_verify_rules((f"{m['group']}/{m['name']}", r) for m, r in recs_v)}
        for name, _mid, _n, _f, _s, _e, exp in specs:
            key = f"Syn/{name}"
            if dec_b[key]["decision"] != exp or dec_v[key]["decision"] != exp:
                fail(f"selftest: {name} decision build={dec_b[key]['decision']} verify={dec_v[key]['decision']} expected={exp}")
            if exp != "kept" and dec_b[key]["partner"] != dec_v[key]["partner"]:
                fail(f"selftest: {name} partner mismatch")
    print("selftest_ok")
    return 0


def cmd_list(_args) -> int:
    for m in matrix_list():
        print(f"{m['group']} {m['name']} {tar_file_name(m)} {m['tar_bytes']}")
    return 0


def cmd_groups(_args) -> int:
    for g in sorted({m[0] for m in MATRICES}):
        print(g)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list").set_defaults(fn=cmd_list)
    sub.add_parser("groups").set_defaults(fn=cmd_groups)
    sub.add_parser("selftest").set_defaults(fn=cmd_selftest)
    p = sub.add_parser("check-download")
    p.add_argument("--downloads", required=True)
    p.add_argument("--name")
    p.set_defaults(fn=cmd_check_download)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
        p.set_defaults(fn=fn)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
