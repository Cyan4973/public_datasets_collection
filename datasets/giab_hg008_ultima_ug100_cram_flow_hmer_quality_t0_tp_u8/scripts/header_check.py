"""Check the CRAM file definition + SAM header container of one pinned CRAM
against the regime contract (CRAM 3.0, Ultima UG100 run 038266_1, V136 flow
chemistry, tp output in reference order, GRCh38-GIABv3 contig order)."""

import struct

import cram30 as c

CHROMS = [f"chr{i}" for i in range(1, 23)] + ["chrX"]
NEEDLES = (
    "PL:ULTIMA",
    "PM:V136",
    "PU:038266_1.",
    "tp:reference",
    "vn:5.1.0.19",
)
PG_NEEDLES = ("PN:UA\tVN:5.2.0", "--tp-output reference", "PN:samtools\tPP:samtools.1\tVN:1.18")


def check_header_file(path, cram_row):
    buf = open(path, "rb").read()
    if len(buf) != int(cram_row["header_bytes"]):
        raise SystemExit(f"{path}: {len(buf)} bytes != pinned header_bytes {cram_row['header_bytes']}")
    try:
        c.parse_file_definition(buf)
        h = c.parse_container_header(buf, 26)
        if 26 + h["header_size"] + h["length"] != len(buf):
            raise c.CramError("header container does not end where the first data container starts")
        blk = c.parse_block(buf, 26 + h["header_size"])
        payload = c.block_payload(blk)
    except c.CramError as exc:
        raise SystemExit(f"{path}: invalid CRAM header ({exc})")
    (n,) = struct.unpack_from("<i", payload, 0)
    text = payload[4:4 + n].decode("utf-8")
    lines = text.splitlines()
    if not lines or not lines[0].startswith("@HD") or "SO:coordinate" not in lines[0]:
        raise SystemExit(f"{path}: not a coordinate-sorted CRAM")
    rg = [ln for ln in lines if ln.startswith("@RG")]
    if len(rg) != 1:
        raise SystemExit(f"{path}: {len(rg)} read groups, expected 1")
    want = NEEDLES + (f"ID:{cram_row['read_group']}", f"SM:{cram_row['sample_tag']}")
    missing = [nd for nd in want if nd not in rg[0]]
    if missing:
        raise SystemExit(f"{path}: @RG outside the contract, missing {missing}")
    missing = [nd for nd in PG_NEEDLES if nd not in text]
    if missing:
        raise SystemExit(f"{path}: @PG outside the contract, missing {missing}")
    sq = [ln.split("\t")[1][3:] for ln in lines if ln.startswith("@SQ")]
    if sq[:23] != CHROMS:
        raise SystemExit(f"{path}: @SQ order is not chr1..chr22,chrX")
    return text
