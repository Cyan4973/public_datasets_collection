"""Streaming parser for a truncated gzip FASTQ prefix (pure standard library).

Used by build.sh. verify.sh carries its own independent one-shot parser.

The input is a fixed byte prefix of a gzip FASTQ file, so the deflate stream
ends mid-block. zlib.decompressobj(31) (gzip wrapper) yields every byte that
can be decoded from the prefix; the trailing partial FASTQ record is dropped.
Multi-member gzip files are handled (a new decompressor is started on the
unused data after each member's end).
"""

import zlib

CHUNK = 1 << 20


class FastqError(Exception):
    pass


def iter_text(path):
    """Yield decompressed byte chunks of a (possibly truncated) gzip file."""
    d = zlib.decompressobj(31)
    with open(path, "rb") as fh:
        while True:
            raw = fh.read(CHUNK)
            if not raw:
                break
            while raw:
                out = d.decompress(raw)
                if out:
                    yield out
                if d.eof:
                    raw = d.unused_data
                    d = zlib.decompressobj(31)
                else:
                    raw = b""


def iter_records(path):
    """Yield (ordinal, header, seq, plus, qual) for every complete 4-line record.

    A record is complete only when all four lines are newline-terminated.
    Structural violations inside complete records raise FastqError (a corrupt
    or non-FASTQ payload is fatal, not skipped). The incomplete tail is
    returned through the generator's StopIteration value as its byte length.
    """
    buf = b""
    pos = 0
    ordinal = 0
    for chunk in iter_text(path):
        if pos:
            buf = buf[pos:]
            pos = 0
        buf += chunk
        while True:
            e1 = buf.find(b"\n", pos)
            if e1 < 0:
                break
            e2 = buf.find(b"\n", e1 + 1)
            if e2 < 0:
                break
            e3 = buf.find(b"\n", e2 + 1)
            if e3 < 0:
                break
            e4 = buf.find(b"\n", e3 + 1)
            if e4 < 0:
                break
            header = buf[pos:e1]
            seq = buf[e1 + 1:e2]
            plus = buf[e2 + 1:e3]
            qual = buf[e3 + 1:e4]
            ordinal += 1
            if header.endswith(b"\r") or qual.endswith(b"\r"):
                raise FastqError(f"record {ordinal}: CR line endings")
            if not header.startswith(b"@"):
                raise FastqError(f"record {ordinal}: header does not start with '@': {header[:60]!r}")
            if not plus.startswith(b"+"):
                raise FastqError(f"record {ordinal}: third line does not start with '+': {plus[:60]!r}")
            if len(seq) != len(qual):
                raise FastqError(f"record {ordinal}: len(seq)={len(seq)} != len(qual)={len(qual)}")
            yield ordinal, header, seq, plus, qual
            pos = e4 + 1
    return len(buf) - pos


def header_fields(header):
    """Parse 'key=value' tokens of an ONT/Guppy FASTQ header line."""
    out = {}
    for tok in header[1:].split(b" ")[1:]:
        if b"=" in tok:
            k, v = tok.split(b"=", 1)
            out[k.decode("ascii", "replace")] = v.decode("ascii", "replace")
    return out
