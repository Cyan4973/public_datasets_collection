#!/usr/bin/env python3
"""Check the ENA filereport (read_run, PRJEB2221) against tiles.tsv pins.

usage: check_filereport.py FILEREPORT_TSV TILES_TSV
Every pinned run must still be listed as an 'Illumina Genome Analyzer II'
PAIRED run whose single submitted file is the pinned SRF path with the pinned
byte size and MD5 (so the byte ranges still address the same file).
"""
import sys


def main():
    rep, tiles = sys.argv[1], sys.argv[2]
    rows = {}
    header = None
    for line in open(rep):
        f = line.rstrip('\n').split('\t')
        if header is None:
            header = f
            continue
        rows[f[header.index('run_accession')]] = dict(zip(header, f))
    need = ('run_accession', 'instrument_model', 'library_layout', 'submitted_format',
            'submitted_bytes', 'submitted_md5', 'submitted_ftp')
    for k in need:
        if k not in (header or []):
            raise SystemExit('filereport lacks column %s' % k)
    n = 0
    for line in open(tiles):
        if line.startswith('#') or not line.strip():
            continue
        f = line.rstrip('\n').split('\t')
        run, sfile, size, md5, url = f[0], f[1], f[2], f[3], f[4]
        r = rows.get(run)
        if r is None:
            raise SystemExit('run %s missing from filereport' % run)
        if r['instrument_model'] != 'Illumina Genome Analyzer II':
            raise SystemExit('%s instrument %r' % (run, r['instrument_model']))
        if r['library_layout'] != 'PAIRED' or r['submitted_format'] != 'SRF':
            raise SystemExit('%s layout/format %s/%s' % (run, r['library_layout'], r['submitted_format']))
        if r['submitted_bytes'] != size or r['submitted_md5'] != md5:
            raise SystemExit('%s size/md5 changed: %s %s' % (run, r['submitted_bytes'], r['submitted_md5']))
        if not url.endswith(r['submitted_ftp'].replace('#', '%23')):
            raise SystemExit('%s ftp path changed: %s' % (run, r['submitted_ftp']))
        if not r['submitted_ftp'].endswith('/' + sfile):
            raise SystemExit('%s file name mismatch' % run)
        n += 1
    srf_runs = [k for k, v in rows.items() if v.get('submitted_format') == 'SRF']
    print('filereport ok: %d pinned runs verified; %d SRF runs listed in project' % (n, len(srf_runs)))


if __name__ == '__main__':
    main()
