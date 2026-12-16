#!/usr/bin/env python3
"""Semantic validation of one downloaded SRF byte-range prefix (download.sh).

usage: check_prefix.py PREFIX_FILE RUN TILES_TSV [PINS_TSV]

Checks, against the pinned row of TILES_TSV for RUN:
  * exact byte length == prefix_end;
  * SRF container 'SSRF' v1.3, ZTR container type, Bustard 1.8.1;
  * an unbroken chain of complete 'H'/'R' blocks ending exactly at prefix_end;
  * the read-id prefixes form exactly the pinned whole tiles
    (IL30_5237:<lane>:<tile>:) with the pinned start/end offsets, each tile
    opened by a data block header;
  * the first read of every data block header decodes to a 4 x 224 SLXI
    trace (spot check; build.sh decodes everything);
  * sha256 equals the pin in PINS_TSV when a pin exists.
Prints "sha256 <hex>" on success; exits non-zero on any failure.
"""
import hashlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srf_tiles  # noqa: E402
import ztrdec  # noqa: E402


def load_tiles(path, run):
    for line in open(path):
        if line.startswith('#') or not line.strip():
            continue
        f = line.rstrip('\n').split('\t')
        if f[0] == run:
            tiles = []
            for spec in f[7].split(','):
                t, s, e = spec.split(':')
                tiles.append((int(t), int(s), int(e)))
            return {'run': f[0], 'file': f[1], 'size': int(f[2]), 'md5': f[3],
                    'lane': int(f[5]), 'prefix_end': int(f[6]), 'tiles': tiles}
    raise SystemExit('run %s not in %s' % (run, path))


def load_pin(path, run):
    if not path or not os.path.exists(path):
        return None
    for line in open(path):
        if line.startswith('#') or not line.strip():
            continue
        f = line.split()
        if f[0] == run:
            return int(f[1]), f[2]
    return None


def main():
    pfile, run, tiles_tsv = sys.argv[1], sys.argv[2], sys.argv[3]
    pins = sys.argv[4] if len(sys.argv) > 4 else None
    row = load_tiles(tiles_tsv, run)
    buf = open(pfile, 'rb').read()
    if len(buf) != row['prefix_end']:
        raise SystemExit('%s: %d bytes, expected %d' % (pfile, len(buf), row['prefix_end']))
    info, tiles = srf_tiles.walk(buf, row['prefix_end'])
    got = [(t['tile'], t['start'], t['end']) for t in tiles]
    if got != row['tiles']:
        raise SystemExit('%s: tiles %r != pinned %r' % (run, got, row['tiles']))
    for t in tiles:
        if t['lane'] != row['lane'] or t['run'] != '5237':
            raise SystemExit('%s: unexpected run/lane in %s' % (run, t['prefix']))
        if t['n_reads'] < 100:
            raise SystemExit('%s: tile %d has only %d reads' % (run, t['tile'], t['n_reads']))
    # spot-decode the first read after every data block header
    hdr = None
    want = False
    checked = 0
    for kind, off, size in ztrdec.iter_blocks(buf, info['size']):
        if kind == 'H':
            pre, q = ztrdec.pstring(buf, off + 6)
            hdr = ztrdec.DataBlockHeader(pre, buf[off + 5], buf[q:off + size])
            want = True
        elif want:
            r = ztrdec.decode_read(hdr, buf, off, size)
            if len(r['codes']) != srf_tiles.VALUES_PER_READ or len(r['bases']) != srf_tiles.CYCLES:
                raise SystemExit('%s: bad SLXI read at %d' % (run, off))
            want = False
            checked += 1
    digest = hashlib.sha256(buf).hexdigest()
    pin = load_pin(pins, run)
    if pin is not None and (pin[0] != len(buf) or pin[1] != digest):
        raise SystemExit('%s: sha256 %s != pinned %s' % (run, digest, pin[1]))
    print('ok %s tiles=%s reads=%d dbh_checked=%d pinned=%s' % (
        run, ','.join(str(t['tile']) for t in tiles), sum(t['n_reads'] for t in tiles),
        checked, 'yes' if pin else 'no'))
    print('sha256 %s' % digest)


if __name__ == '__main__':
    main()
