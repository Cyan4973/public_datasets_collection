"""Tile-level walking and SLXI decoding of PRJEB2221 SRF byte-range prefixes.

A prefix is bytes [0, end) of one SRF lane/tag file, where `end` is the
offset of the first data block header (DBH, SRF 'H' block) of the first tile
that is NOT kept. A tile is the maximal run of DBHs sharing the read-id prefix
"IL30_<run>:<lane>:<tile>:" together with their read ('R') blocks.
"""
import array
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ztrdec  # noqa: E402

EXPECTED_CONTAINER = {'version': '1.3', 'container_type': 'Z',
                      'base_caller': 'Bustard', 'base_caller_version': '1.8.1'}
EXPECTED_REGION = ('forward:P;index:T;reverse:P', (108, 116))
CYCLES = 224            # 108 forward + 8 index + 108 reverse
CHANNELS = 4            # A, C, G, T
VALUES_PER_READ = CHANNELS * CYCLES
INT16_MIN, INT16_MAX = -32768, 32767


class TileError(Exception):
    pass


def parse_region(region):
    meta, raw = region
    if raw[:1] != b'\x00' or (len(raw) - 1) % 4:
        raise TileError('bad REGN payload')
    import struct
    bounds = struct.unpack('>%dI' % ((len(raw) - 1) // 4), raw[1:])
    return meta.get('NAME'), tuple(bounds)


def walk(buf, expected_end=None):
    """Validate the SRF block chain of a prefix and group it into tiles.
    Returns (container_info, tiles); each tile is a dict with prefix, tile,
    lane, run, start, end, dbh (list of offsets), n_reads."""
    info = ztrdec.read_container(buf)
    for k, v in EXPECTED_CONTAINER.items():
        if info[k] != v:
            raise TileError('container %s=%r, expected %r' % (k, info[k], v))
    if info['size'] != 27:
        raise TileError('unexpected container header size %d' % info['size'])
    end = info['size']
    tiles = []
    cur = None
    for kind, off, size in ztrdec.iter_blocks(buf, info['size']):
        if off != end:
            raise TileError('block chain gap at %d' % off)
        end = off + size
        if kind == 'H':
            pre, _ = ztrdec.pstring(buf, off + 6)
            pre = pre.decode('ascii')
            parts = pre.rstrip(':').split(':')
            if len(parts) != 3 or not parts[0].startswith('IL30_') or not pre.endswith(':'):
                raise TileError('unexpected read prefix %r' % pre)
            if cur is None or cur['prefix'] != pre:
                if cur is not None and int(parts[2]) <= cur['tile']:
                    raise TileError('tile order not increasing at %d' % off)
                cur = {'prefix': pre, 'run': parts[0][5:], 'lane': int(parts[1]),
                       'tile': int(parts[2]), 'start': off, 'dbh': [], 'n_reads': 0}
                tiles.append(cur)
            cur['dbh'].append(off)
            cur['end'] = end
        elif kind == 'R':
            if cur is None:
                raise TileError('read block before any data block header')
            cur['n_reads'] += 1
            cur['end'] = end
        else:
            raise TileError('unexpected SRF block %r at %d' % (kind, off))
    if end != len(buf):
        raise TileError('prefix does not end on a block boundary (%d of %d)' % (end, len(buf)))
    if expected_end is not None and end != expected_end:
        raise TileError('prefix end %d != expected %d' % (end, expected_end))
    return info, tiles


def decode_tile(buf, tile):
    """Decode every read of a tile. Returns (array('h') little-endian-ready,
    stats). Values are SLXI stored codes minus the DBH's OFFS, in io_lib's
    channel-major per-read order: A[0..223], C[0..223], G[0..223], T[0..223]."""
    out = array.array('h')
    hdr = None
    n_reads = 0
    offs_per_dbh = []
    flags_nonzero = 0
    agree = called = 0
    chains = set()
    chunk_sets = set()
    for kind, off, size in ztrdec.iter_blocks(buf[:tile['end']], tile['start']):
        if kind == 'H':
            pre, q = ztrdec.pstring(buf, off + 6)
            hdr = ztrdec.DataBlockHeader(pre, buf[off + 5], buf[q:off + size])
            if hdr.ztr_version != (1, 2):
                raise TileError('ZTR version %r' % (hdr.ztr_version,))
            if hdr.region is None:
                raise TileError('DBH without REGN chunk')
            name, bounds = parse_region(hdr.region)
            if (name, bounds) != EXPECTED_REGION:
                raise TileError('unexpected REGN %r %r' % (name, bounds))
            offs_per_dbh.append(None)
            continue
        r = ztrdec.decode_read(hdr, buf, off, size)
        codes = r['codes']
        if len(codes) != VALUES_PER_READ or r['bases'] is None or len(r['bases']) != CYCLES:
            raise TileError('read %r: %d SLXI values, %s bases' % (
                r['read_id'], len(codes), None if r['bases'] is None else len(r['bases'])))
        offs = r['offs']
        if offs_per_dbh[-1] is None:
            offs_per_dbh[-1] = offs
        elif offs_per_dbh[-1] != offs:
            raise TileError('OFFS changes inside one data block header')
        vals = [c - offs for c in codes]
        lo, hi = min(vals), max(vals)
        if lo < INT16_MIN or hi > INT16_MAX:
            raise TileError('intensity outside int16: %d..%d' % (lo, hi))
        out.extend(vals)
        n_reads += 1
        if r['flags']:
            flags_nonzero += 1
        chains.add(r['chain'])
        chunk_sets.add(r['chunk_types'])
        bases = r['bases']
        for i in range(0, CYCLES, 4):  # every 4th cycle: called channel vs argmax
            b = bases[i]
            if b in b'ACGT':
                col = (codes[i], codes[CYCLES + i], codes[2 * CYCLES + i], codes[3 * CYCLES + i])
                called += 1
                if b'ACGT'[col.index(max(col))] == b:
                    agree += 1
    if n_reads != tile['n_reads']:
        raise TileError('decoded %d reads, walked %d' % (n_reads, tile['n_reads']))
    if None in offs_per_dbh:
        raise TileError('DBH without reads')
    stats = {'n_reads': n_reads, 'offs_per_dbh': offs_per_dbh,
             'flags_nonzero': flags_nonzero,
             'chains': sorted('+'.join(ztrdec.FORMAT_NAMES.get(f, str(f)) for f in c) for c in chains),
             'chunk_sets': sorted(','.join(t.decode() + ('=' + s if s else '') for t, s in cs)
                                  for cs in chunk_sets),
             'argmax_agreement': agree / called if called else 0.0}
    return out, stats
