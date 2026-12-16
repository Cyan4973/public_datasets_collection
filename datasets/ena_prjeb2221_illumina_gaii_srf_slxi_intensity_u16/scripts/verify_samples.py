#!/usr/bin/env python3
"""Verify the built SLXI intensity samples.

usage: verify_samples.py DATA_ROOT DATASET_ID TILES_TSV MANIFEST [WORKERS]

1. index rows <-> sample files: required fields, sizes, sha256, value counts
   (= reads x 4 x 224), int16 min/max recomputed from the stored bytes;
2. scope: the set of samples equals the pinned whole tiles of tiles.tsv and
   every local prefix still walks to exactly those tiles;
3. re-derivation: every prefix is decoded again with indep_decoder.py, a
   separate bit-serial SRF/ZTR implementation that shares no code with the
   builder (same missing-value policy: none allowed, any anomaly fatal); each
   tile must equal its stored bytes;
4. plausibility / degeneracy, from the stored values only: not constant,
   >= 1000 distinct values, per-read argmax channel varies, background near
   zero (median of per-read-cycle minimum channel within [-200, 400]),
   signal decays along the forward read (mean max-channel intensity of
   cycles 0-9 > cycles 98-107);
5. manifest sample_count / total_size_bytes / value totals match realized.
"""
import array
import hashlib
import json
import multiprocessing
import os
import sys
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import indep_decoder  # noqa: E402  (shares no code with ztrdec/srf_tiles)

SERIES = 'slxi_intensity_i16'
REQ = ('dataset_id', 'series_id', 'sample_path', 'numeric_kind', 'bit_width', 'endianness',
       'element_size_bytes', 'sample_size_bytes', 'value_count')
C = 224
VPR = 4 * C


def load_tiles(path):
    rows = []
    for line in open(path):
        if line.startswith('#') or not line.strip():
            continue
        f = line.rstrip('\n').split('\t')
        rows.append({'run': f[0], 'lane': int(f[5]), 'prefix_end': int(f[6]),
                     'tiles': [tuple(int(x) for x in t.split(':')) for t in f[7].split(',')]})
    return rows


def rederive(job):
    """Decode the whole prefix with the independent decoder and compare every
    tile with its stored sample."""
    data_root, dataset_id, row, paths = job
    buf = open(os.path.join(data_root, 'downloads', dataset_id, 'prefixes',
                            row['run'] + '.srf.prefix'), 'rb').read()
    if len(buf) != row['prefix_end']:
        return [(row['run'], 'prefix length %d != %d' % (len(buf), row['prefix_end']))]
    errs = []
    decoded = list(indep_decoder.tiles(buf))
    want = ['IL30_5237:%d:%d:' % (row['lane'], t[0]) for t in row['tiles']]
    if [p for p, _ in decoded] != want:
        return [(row['run'], 'tile prefixes %r != %r' % ([p for p, _ in decoded], want))]
    for (prefix, reads), path in zip(decoded, paths):
        a = array.array('h')
        for r in reads:
            if len(r) != VPR:
                errs.append((path, 'read with %d values' % len(r)))
                break
            a.extend(r)
        if sys.byteorder != 'little':
            a.byteswap()
        if a.tobytes() != open(os.path.join(data_root, path), 'rb').read():
            errs.append((path, 'independent re-decode differs from stored bytes'))
    return errs


def plausibility(path, reads):
    a = array.array('h')
    with open(path, 'rb') as fh:
        a.frombytes(fh.read())
    if sys.byteorder != 'little':
        a.byteswap()
    if len(a) != reads * VPR:
        return 'value count %d != reads*%d' % (len(a), VPR)
    lo, hi = min(a), max(a)
    if lo == hi:
        return 'constant sample'
    distinct = len(set(a[:2_000_000]))
    if distinct < 1000:
        return 'only %d distinct values' % distinct
    step = max(1, reads // 2000)
    bg = []
    early = late = 0.0
    n = 0
    argmax_hist = [0, 0, 0, 0]
    for r in range(0, reads, step):
        base = r * VPR
        for i in (0, 5, 9, 98, 102, 107):
            col = (a[base + i], a[base + C + i], a[base + 2 * C + i], a[base + 3 * C + i])
            bg.append(min(col))
            m = max(col)
            argmax_hist[col.index(m)] += 1
            if i < 10:
                early += m
            else:
                late += m
        n += 1
    bg.sort()
    med_bg = bg[len(bg) // 2]
    if not (-200 <= med_bg <= 400):
        return 'background median %d outside [-200, 400]' % med_bg
    if not early > late:
        return 'no signal decay along the forward read (%.0f <= %.0f)' % (early, late)
    if min(argmax_hist) < 0.05 * sum(argmax_hist):
        return 'argmax channel histogram degenerate %r' % argmax_hist
    return None, lo, hi, distinct, med_bg, early / (3 * n), late / (3 * n), argmax_hist


def main():
    data_root, dataset_id, tiles_tsv, manifest = sys.argv[1:5]
    workers = int(sys.argv[5]) if len(sys.argv) > 5 else 16
    rows = load_tiles(tiles_tsv)
    idx_path = os.path.join(data_root, 'index', dataset_id, 'samples.jsonl')
    index = [json.loads(line) for line in open(idx_path)]
    errors = []
    by_path = {}
    for r in index:
        for k in REQ:
            if k not in r:
                errors.append('%s: missing %s' % (r.get('sample_path'), k))
        if (r['dataset_id'], r['series_id'], r['numeric_kind'], r['bit_width'], r['endianness'],
                r['element_size_bytes']) != (dataset_id, SERIES, 'int', 16, 'little', 2):
            errors.append('%s: wrong type fields' % r['sample_path'])
        by_path[r['sample_path']] = r
    # scope
    expect = {}
    jobs = []
    for row in rows:
        paths = []
        for i, (tile, s, e) in enumerate(row['tiles']):
            p = os.path.join('samples', dataset_id, SERIES, '%s_L%d_T%03d.bin' % (row['run'], row['lane'], tile))
            expect[p] = (row, i, s, e)
            paths.append(p)
        jobs.append((data_root, dataset_id, row, paths))
    if set(expect) != set(by_path):
        errors.append('sample set mismatch: missing %s extra %s' % (
            sorted(set(expect) - set(by_path)), sorted(set(by_path) - set(expect))))
    on_disk = set(os.path.join('samples', dataset_id, SERIES, n)
                  for n in os.listdir(os.path.join(data_root, 'samples', dataset_id, SERIES)))
    if on_disk != set(by_path):
        errors.append('files on disk differ from index')
    # per-sample file checks
    for p, r in sorted(by_path.items()):
        full = os.path.join(data_root, p)
        data = open(full, 'rb').read()
        if len(data) != r['sample_size_bytes'] or len(data) != 2 * r['value_count']:
            errors.append('%s: size mismatch' % p)
        if hashlib.sha256(data).hexdigest() != r['sha256']:
            errors.append('%s: sha256 mismatch' % p)
        if r['value_count'] != r['reads'] * VPR:
            errors.append('%s: value_count != reads*896' % p)
        if p in expect:
            row, i, s, e = expect[p]
            if r['srf_byte_range'] != [s, e] or r['run_accession'] != row['run']:
                errors.append('%s: provenance mismatch' % p)
        res = plausibility(full, r['reads'])
        if isinstance(res, str):
            errors.append('%s: %s' % (p, res))
        else:
            _, lo, hi, distinct, med_bg, e_m, l_m, hist = res
            if (lo, hi) != (r['min_value'], r['max_value']):
                errors.append('%s: min/max %d/%d != index %d/%d' % (p, lo, hi, r['min_value'], r['max_value']))
            print('  %s reads %6d range %5d..%5d distinct %5d bg %4d early %6.0f late %6.0f argmax %s' % (
                os.path.basename(p), r['reads'], lo, hi, distinct, med_bg, e_m, l_m, hist))
    # re-derivation
    with multiprocessing.Pool(min(workers, len(jobs))) as pool:
        for errs in pool.imap_unordered(rederive, jobs):
            for path, err in errs:
                errors.append('%s: %s' % (path, err))
    # manifest totals
    man = tomllib.load(open(manifest, 'rb'))
    ser = [s for s in man['series'] if s['id'] == SERIES]
    if len(ser) != 1:
        errors.append('manifest series %s missing' % SERIES)
    else:
        s = ser[0]
        tb = sum(r['sample_size_bytes'] for r in index)
        if s.get('sample_count') != len(index) or s.get('total_size_bytes') != tb:
            errors.append('manifest sample_count/total_size_bytes %s/%s != realized %d/%d' % (
                s.get('sample_count'), s.get('total_size_bytes'), len(index), tb))
    if errors:
        for e in errors:
            print('ERROR', e)
        raise SystemExit('verify FAILED (%d errors)' % len(errors))
    tv = sum(r['value_count'] for r in index)
    print('verify OK: %d samples, %d values, %d bytes, %d reads' % (
        len(index), tv, 2 * tv, sum(r['reads'] for r in index)))


if __name__ == '__main__':
    main()
