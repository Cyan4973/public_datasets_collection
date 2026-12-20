"""CLI used by fetch_model.sh to parse a fetched GLB header.

  plan_spans.py need <head_file>
      print the number of bytes of the full header (12-byte GLB header,
      JSON chunk, 8-byte BIN chunk header); exit 2 if the bytes are not a GLB.
  plan_spans.py plan <head_file> <glb_size>
      validate the complete header against the remote glb size, then print
      "<status> <vertices>" and, when status is ok, one
      "<accessor> <absolute_offset> <length> <count> <stride>" line per
      WEIGHTS_0 accessor; exit 2 on a malformed header.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import glbskin  # noqa: E402


def main():
    mode, path = sys.argv[1], sys.argv[2]
    with open(path, "rb") as fh:
        buf = fh.read()
    try:
        if mode == "need":
            print(glbskin.head_length(buf))
            return 0
        size = int(sys.argv[3])
        if len(buf) != glbskin.head_length(buf):
            raise ValueError("header file is not exactly the GLB header")
        total, jlen, blen, doc = glbskin.parse_head(buf)
        if total != size:
            raise ValueError(f"GLB declares {total} bytes, remote object has {size}")
        status, spans, vertices = glbskin.plan(doc, total, jlen, blen)
    except (ValueError, KeyError, IndexError, TypeError, UnicodeDecodeError) as exc:
        print(f"malformed: {exc}", file=sys.stderr)
        return 2
    print(status, vertices)
    for s in spans:
        print(*s)
    return 0


if __name__ == "__main__":
    sys.exit(main())
