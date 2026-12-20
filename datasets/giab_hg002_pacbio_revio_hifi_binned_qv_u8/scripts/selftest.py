"""Self-test of revio_bam.py (build parser) and qual_walk.py (verify parser)
on synthetic BGZF BAMs: conforming header, all aux types, odd and even read
lengths, CIGAR ops, a 0xFF-filled QUAL, a constant QUAL, an off-lattice QUAL,
and truncated prefixes (mid-member and mid-record). Writes nothing."""
from __future__ import annotations

import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import qual_walk as qw  # noqa: E402
import revio_bam as rb  # noqa: E402

MOVIE = "m84039_230928_213653_s3"
HEADER = (
    "@HD\tVN:1.6\tSO:unknown\tpb:5.0.0\n"
    "@RG\tID:b0776b05/0--0\tPL:PACBIO\tDS:READTYPE=CCS;Ipd:Frames=ip;PulseWidth:Frames=pw;"
    "BINDINGKIT=102-739-100;SEQUENCINGKIT=102-118-800;BASECALLERVERSION=5.0;FRAMERATEHZ=100.000000\t"
    f"LB:NIST Hg002\tPU:{MOVIE}\tSM:Bio Sample 1\tPM:REVIO\tBC:AGAGAGAT\tCM:R/P1-C1/5.0-25M\n"
    "@PG\tID:ccs\tPN:ccs\tVN:7.0.0 (commit v7.0.0)\tCL:ccs --pbdc-model models/revio_v1.onnx\n"
    "@PG\tID:lima\tVN:2.7.1 (commit v2.7.1-1-gf067520)\tCL:lima\n"
    "@PG\tID:primrose\tVN:1.4.0 (commit v1.4.0)\tCL:primrose\n"
)


def main() -> None:
    rng = random.Random(1234)
    assert rb.header_problems(HEADER, MOVIE) == [], rb.header_problems(HEADER, MOVIE)
    assert rb.header_problems(HEADER.replace("CM:R/P1-C1", "CM:R/P2-C2"), MOVIE)
    assert rb.header_problems(HEADER.replace("VN:7.0.0", "VN:8.0.0"), MOVIE)
    assert rb.header_problems(HEADER, "m84039_231005_222902_s1")

    quals = []
    payload = bytearray(rb.encode_header(HEADER))
    for i in range(60):
        n = rng.randint(1, 3000) | (i & 1)  # mix odd/even lengths
        if i == 5:
            q = bytes([255]) * n
        elif i == 6:
            q = bytes([40]) * n
        else:
            q = bytes(rng.choice(rb.QV_LATTICE) for _ in range(n))
        aux = rb.encode_aux([
            ("MM", "Z", "C+m?,1,2;"), ("ML", "BC", [rng.randrange(256) for _ in range(5)]),
            ("ac", "Bi", [1, 2, 3, 4]), ("sn", "Bf", [1.5, 2.5, 3.5, 4.5]), ("ec", "f", 5.75),
            ("ma", "C", 0), ("np", "i", 7), ("rq", "f", 0.995 + i * 1e-5), ("bc", "BS", [1, 2]),
            ("bq", "C", 87), ("ws", "i", -3), ("x1", "c", -1), ("x2", "s", -300), ("x3", "S", 60000),
            ("x4", "I", 4000000000), ("x5", "A", "q"), ("x6", "H", "0AFF"), ("bl", "Z", "GAGA"),
            ("RG", "Z", "b0776b05/0--0"),
        ])
        payload += rb.encode_record(f"{MOVIE}/{1000 + i}/ccs", q, aux, n_cigar=(i % 3))
        quals.append(q)
    full = rb.bgzf_compress(bytes(payload), block=7001)
    full += rb.bgzf_compress(b"")  # BGZF EOF marker (empty member)

    # Full stream: both parsers return every QUAL exactly.
    rd = rb.BamPrefixReader(full)
    assert rd.read_header() == HEADER
    recs = list(rd.records())
    assert [r["qual"] for r in recs] == quals
    assert all(r["aux"]["RG"] == ("Z", "b0776b05/0--0") for r in recs)
    assert abs(recs[3]["aux"]["rq"][1] - (0.995 + 3e-5)) < 1e-6
    h, n_ref, wr = qw.walk(full)
    assert h == HEADER and n_ref == 0
    assert [r["qual"] for r in wr] == quals
    assert all(r["rg"] == "b0776b05/0--0" and r["flag"] == 4 and r["ref_id"] == -1 for r in wr)
    assert all(r["name"] == f"{MOVIE}/{1000 + k}/ccs" for k, r in enumerate(wr))

    # Lattice helper.
    assert rb.off_lattice_bytes(quals[0]) == b""
    assert rb.off_lattice_bytes(bytes([40, 41, 3, 0])) == bytes([41, 0])

    # Truncated prefixes: both parsers stop at the same last complete record.
    for cut in (len(full) // 3, len(full) // 2 + 17, len(full) - 40, len(full) - 29, len(full) - 27):
        pre = full[:cut]
        a = rb.BamPrefixReader(pre)
        a.read_header()
        qa = [r["qual"] for r in a.records()]
        _, _, wb = qw.walk(pre)
        qb = [r["qual"] for r in wb]
        assert qa == qb == quals[: len(qa)], cut
        # Cuts inside data members lose records; a cut inside the 28-byte EOF
        # member (len - 27) keeps every record.
        assert (len(qa) == len(quals)) == (cut == len(full) - 27), (cut, len(qa))
    print(f"selftest=ok records={len(quals)} bgzf_bytes={len(full)}")


if __name__ == "__main__":
    main()
