#!/usr/bin/env python3
"""Build int16 SLXI intensity samples (one per whole flowcell tile).

usage: build_samples.py DATA_ROOT DATASET_ID TILES_TSV [WORKERS]

For every pinned prefix: walk the SRF block chain, decode every read's
SMP4 TYPE=SLXI chunk (STHUFF -> TSHIFT -> RAW big-endian uint16), subtract the
data block header's OFFS (io_lib's additive storage offset) to recover the
signed Bustard intensity, and write the tile's reads in file order as raw
little-endian int16 to samples/<id>/slxi_intensity_i16/<run>_L<lane>_T<tile>.bin.
Writes index/<id>/samples.jsonl. Any decode anomaly is fatal.
"""
import hashlib
import json
import multiprocessing
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import srf_tiles  # noqa: E402

SERIES = 'slxi_intensity_i16'


def load_tiles(path):
    rows = []
    for line in open(path):
        if line.startswith('#') or not line.strip():
            continue
        f = line.rstrip('\n').split('\t')
        rows.append({'run': f[0], 'file': f[1], 'size': int(f[2]), 'md5': f[3],
                     'url': f[4], 'lane': int(f[5]), 'prefix_end': int(f[6]),
                     'tiles': [tuple(int(x) for x in s.split(':')) for s in f[7].split(',')]})
    return rows


def work(job):
    data_root, dataset_id, row, tile_idx = job
    path = os.path.join(data_root, 'downloads', dataset_id, 'prefixes', row['run'] + '.srf.prefix')
    buf = open(path, 'rb').read()
    info, tiles = srf_tiles.walk(buf, row['prefix_end'])
    got = [(t['tile'], t['start'], t['end']) for t in tiles]
    if got != row['tiles']:
        raise SystemExit('%s: tiles %r != pinned %r' % (row['run'], got, row['tiles']))
    t = tiles[tile_idx]
    vals, st = srf_tiles.decode_tile(buf, t)
    if sys.byteorder != 'little':
        vals.byteswap()
    data = vals.tobytes()
    rel = os.path.join('samples', dataset_id, SERIES, '%s_L%d_T%03d.bin' % (row['run'], t['lane'], t['tile']))
    out = os.path.join(data_root, rel)
    with open(out + '.part', 'wb') as fh:
        fh.write(data)
    os.replace(out + '.part', out)
    return {
        'dataset_id': dataset_id, 'series_id': SERIES, 'sample_path': rel,
        'numeric_kind': 'int', 'bit_width': 16, 'endianness': 'little',
        'element_size_bytes': 2, 'sample_size_bytes': len(data),
        'value_count': len(vals),
        'min_value': min(vals), 'max_value': max(vals),
        'sha256': hashlib.sha256(data).hexdigest(),
        'run_accession': row['run'], 'submitted_file': row['file'],
        'read_prefix': t['prefix'], 'lane': t['lane'], 'tile': t['tile'],
        'srf_byte_range': [t['start'], t['end']], 'data_block_headers': len(t['dbh']),
        'reads': st['n_reads'], 'cycles_per_read': srf_tiles.CYCLES, 'channels': 4,
        'layout': 'reads in SRF order; per read channel-major A[224],C[224],G[224],T[224]; '
                  'cycles 0-107 forward, 108-115 index tag, 116-223 reverse',
        'offs_per_data_block_header': st['offs_per_dbh'], 'offs_subtracted': True,
        'reads_with_nonzero_flags': st['flags_nonzero'], 'ztr_chains': st['chains'],
        'read_chunk_sets': st['chunk_sets'],
        'called_base_argmax_agreement': round(st['argmax_agreement'], 4),
        'base_caller': '%s %s' % (info['base_caller'], info['base_caller_version']),
    }


def main():
    data_root, dataset_id, tiles_tsv = sys.argv[1], sys.argv[2], sys.argv[3]
    workers = int(sys.argv[4]) if len(sys.argv) > 4 else 16
    rows = load_tiles(tiles_tsv)
    sdir = os.path.join(data_root, 'samples', dataset_id, SERIES)
    idir = os.path.join(data_root, 'index', dataset_id)
    os.makedirs(sdir, exist_ok=True)
    os.makedirs(idir, exist_ok=True)
    for name in os.listdir(sdir):
        os.remove(os.path.join(sdir, name))
    jobs = [(data_root, dataset_id, row, i) for row in rows for i in range(len(row['tiles']))]
    with multiprocessing.Pool(min(workers, len(jobs))) as pool:
        results = pool.map(work, jobs, chunksize=1)
    results.sort(key=lambda r: (r['run_accession'], r['tile']))
    tmp = os.path.join(idir, 'samples.jsonl.part')
    with open(tmp, 'w') as fh:
        for r in results:
            fh.write(json.dumps(r, sort_keys=True) + '\n')
    os.replace(tmp, os.path.join(idir, 'samples.jsonl'))
    tot_v = sum(r['value_count'] for r in results)
    tot_b = sum(r['sample_size_bytes'] for r in results)
    sizes = sorted(r['value_count'] for r in results)
    print('built %d samples, %d values, %d bytes, median %d values, reads %d' % (
        len(results), tot_v, tot_b, sizes[len(sizes) // 2], sum(r['reads'] for r in results)))
    for r in results:
        print('  %s tile %3d reads %6d values %9d range %d..%d offs %s agree %.3f' % (
            r['run_accession'], r['tile'], r['reads'], r['value_count'], r['min_value'],
            r['max_value'], sorted(set(r['offs_per_data_block_header'])), r['called_base_argmax_agreement']))


if __name__ == '__main__':
    main()
