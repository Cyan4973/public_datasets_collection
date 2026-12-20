"""Expected Imspector 3-D MINFLUX MAT v5 export schema for S-BIAD3605 and the
structural walk shared by discovery, download validation and build.

verify_samples.py deliberately does NOT import this module: it carries its own
independent MAT tag reader.
"""
import struct

import mat5

# (field, class, rank) of the 1x1 struct 'itr'; every field is N x K (x 3).
ITR_FIELDS = [
    ("itr", "int32", 2), ("tic", "int64", 2), ("loc", "double", 3), ("lnc", "double", 3),
    ("eco", "int32", 2), ("ecc", "int32", 2), ("efo", "double", 2), ("efc", "double", 2),
    ("sta", "int32", 2), ("cfr", "double", 2), ("dcr", "double", 2), ("ext", "double", 3),
    ("gvy", "double", 2), ("gvx", "double", 2), ("eoy", "double", 2), ("eox", "double", 2),
    ("dmz", "double", 2), ("lcy", "double", 2), ("lcx", "double", 2), ("lcz", "double", 2),
    ("fbg", "double", 2),
]
# top-level 1 x N variables following 'itr', in file order
TOP_VARS = [("sqi", "int32"), ("gri", "int32"), ("tim", "double"), ("tid", "int32"),
            ("vld", "uint8"), ("act", "uint8"), ("dos", "int32"), ("sky", "int32")]
ALLOWED_K = (10, 11)


def walk(r, size):
    """Walk and validate the full element chain of one export.

    Returns dict with N, K, the structural header fragments [(offset, length)]
    and the byte ranges of the final-iteration itr and dcr columns and of vld.
    Raises mat5.MatError on any deviation from the pinned schema.
    """
    mat5.read_header(r)
    tops = list(mat5.top_level(r, size))
    names = [t["name"] for t in tops]
    if names != ["itr"] + [v for v, _ in TOP_VARS]:
        raise mat5.MatError(f"top-level variables {names} differ from the pinned schema")
    itr = tops[0]
    if itr["cls"] != "struct" or itr["dims"] != [1, 1]:
        raise mat5.MatError("itr is not a 1x1 struct")
    if itr["fields"] != [f for f, _, _ in ITR_FIELDS]:
        raise mat5.MatError(f"itr field order {itr['fields']} differs from the pinned schema")
    frags = []
    fields = {}
    n = k = None
    for (fname, cls, rank), foff in zip(ITR_FIELDS, itr["field_offsets"]):
        fi = mat5.parse_matrix(r, foff)
        if fi.get("cls") != cls or len(fi["dims"]) != rank:
            raise mat5.MatError(f"field {fname}: class {fi.get('cls')} dims {fi.get('dims')}")
        if n is None:
            n, k = fi["dims"][0], fi["dims"][1]
            if k not in ALLOWED_K or n < 1:
                raise mat5.MatError(f"unexpected itr dims {fi['dims']}")
        want = [n, k] + ([3] if rank == 3 else [])
        if fi["dims"] != want:
            raise mat5.MatError(f"field {fname}: dims {fi['dims']} != {want}")
        count = n * k * (3 if rank == 3 else 1)
        if fi["data_type"] != mat5.NATIVE_MI[cls] or fi["data_nbytes"] != count * mat5.MI_SIZE[fi["data_type"]]:
            raise mat5.MatError(f"field {fname}: data type {fi['data_type']} nbytes {fi['data_nbytes']} not native")
        fields[fname] = fi
        if not frags:
            frags.append((0, fi["data_offset"]))  # MAT header + itr struct header + first field header
        else:
            frags.append((foff, fi["data_offset"] - foff))
    for (vname, cls), ti in zip(TOP_VARS, tops[1:]):
        if ti.get("cls") != cls or ti["dims"] != [1, n]:
            raise mat5.MatError(f"top-level {vname}: class {ti.get('cls')} dims {ti['dims']}")
        if ti["data_type"] != mat5.NATIVE_MI[cls] or ti["data_nbytes"] != n * mat5.MI_SIZE[ti["data_type"]]:
            raise mat5.MatError(f"top-level {vname}: data type {ti['data_type']} not native")
        frags.append((ti["offset"], ti["data_offset"] - ti["offset"]))
    vld = tops[1 + [v for v, _ in TOP_VARS].index("vld")]
    return {
        "n": n,
        "k": k,
        "frags": frags,
        "itr_last": (fields["itr"]["data_offset"] + (k - 1) * n * 4, n * 4),
        "dcr_last": (fields["dcr"]["data_offset"] + (k - 1) * n * 8, n * 8),
        "vld": (vld["data_offset"], n),
    }


def unpack_le(fmt, data):
    size = struct.calcsize("<" + fmt)
    if len(data) % size:
        raise ValueError("length not a multiple of element size")
    return struct.unpack(f"<{len(data) // size}{fmt}", data)
