#!/usr/bin/env python3
"""Resolve exact whole-tile byte ranges at the start of each PRJEB2221 SRF file.

Documentation/discovery tool (not run by download.sh or build.sh). Network
I/O goes through curl subprocesses (ftp:// byte ranges); Python only parses.

For every SRF lane file listed in the ENA filereport (submitted_format=SRF):
  1. read the 16-byte SRF index footer ("Ihsh" "1.01" uint64 index size);
  2. read the index header plus the container and data-block-header (DBH)
     position arrays (io_lib srf.c srf_read_index_hdr layout);
  3. walk the DBH list from the start: every DBH ('H' block) carries the read
     id prefix "IL30_<run>:<lane>:<tile>:", so a tile is a maximal run of
     DBHs with the same prefix. A tile's last DBH is usually short (fewer
     reads), which gives candidate boundaries; every candidate is confirmed by
     reading the prefix string of the DBH on both sides.
  4. keep the leading complete tiles while the cumulative prefix stays within
     the per-file byte budget (at least one tile per file).

Output (stdout): tiles.tsv rows "run submitted_file file_size submitted_md5
ftp_url lane prefix_end tile:start:end[,...] n_dbh_total"; per-tile detail
on stderr.

usage: discover_tiles.py FILEREPORT_ROWS_TSV BUDGET_BYTES [MAX_TILES]
"""
import json
import statistics
import struct
import subprocess
import sys
import urllib.parse

UA = 'openzl-public-datasets-ena-srf-discovery/1.0'


def curl_range(url, start, end):
    for attempt in range(5):
        r = subprocess.run(['curl', '--fail', '--silent', '--show-error',
                            '--connect-timeout', '30', '--max-time', '180',
                            '--user-agent', UA, '-r', '%d-%d' % (start, end), url],
                           capture_output=True)
        if r.returncode == 0 and len(r.stdout) == end - start + 1:
            return r.stdout
        sys.stderr.write('retry %s %d-%d rc=%d len=%d\n' % (url, start, end, r.returncode, len(r.stdout)))
    raise SystemExit('range fetch failed: %s %d-%d' % (url, start, end))


def dbh_prefix(url, pos):
    b = curl_range(url, pos, pos + 63)
    if b[0:1] != b'H':
        raise SystemExit('no H block at %d in %s' % (pos, url))
    n = b[6]
    return b[7:7 + n].decode('ascii')


def tile_of(prefix):
    # IL30_5237:2:1:
    parts = prefix.rstrip(':').split(':')
    return int(parts[-1]), ':'.join(parts[:-1])


def main():
    report, budget = sys.argv[1], int(sys.argv[2])
    max_tiles = int(sys.argv[3]) if len(sys.argv) > 3 else 12
    for line in open(report):
        f = line.rstrip('\n').split('\t')
        if f[0] == 'run_accession' or 'SRF' not in f[3]:
            continue
        run, model, layout, fmt, size, md5, ftp = f[:7]
        size = int(size)
        url = 'ftp://' + urllib.parse.quote(ftp)
        foot = curl_range(url, size - 16, size - 1)
        if foot[:8] != b'Ihsh1.01':
            raise SystemExit('no SRF index footer in %s' % run)
        isize = struct.unpack('>Q', foot[8:16])[0]
        ipos = size - isize
        head = curl_range(url, ipos, ipos + 35)
        nc, nd = struct.unpack('>II', head[18:26])
        need = 36 + 2 + 255 * 2 + 8 * (nc + nd)
        blob = curl_range(url, ipos, ipos + need)
        p = 34
        p += 1 + blob[p]
        p += 1 + blob[p]
        cont = struct.unpack('>%dQ' % nc, blob[p:p + 8 * nc]); p += 8 * nc
        dbh = list(struct.unpack('>%dQ' % nd, blob[p:p + 8 * nd]))
        if dbh != sorted(dbh) or dbh[0] != 27:
            raise SystemExit('unexpected DBH list in %s' % run)
        gaps = [b - a for a, b in zip(dbh, dbh[1:])] + [ipos - dbh[-1]]
        med = statistics.median(gaps)
        # walk tiles
        cache = {}

        def pre(k):
            if k not in cache:
                cache[k] = dbh_prefix(url, dbh[k])
            return cache[k]

        tiles = []
        i = 0
        while len(tiles) < max_tiles and i < nd:
            cur = pre(i)
            end_k = None
            # fast path: tiles of one lane carry a near-constant number of
            # DBHs; try the previous tile's count and confirm both sides.
            for guess in ([tiles[-1]['n_dbh']] if tiles else []) + [16, 17, 22, 23]:
                if i + guess < nd and pre(i + guess - 1) == cur and pre(i + guess) != cur:
                    end_k = i + guess
                    break
            s0 = i
            while end_k is None:
                # candidate: first short DBH at or after s0
                j = s0
                while j < nd - 1 and gaps[j] >= 0.75 * med:
                    j += 1
                if j == nd - 1:
                    raise SystemExit('reached end of DBH list in %s' % run)
                if pre(j) != cur:
                    # boundary lies in (s0, j]: binary search (prefixes are
                    # monotone in file order)
                    lo, hi = s0, j
                    while hi - lo > 1:
                        mid = (lo + hi) // 2
                        if pre(mid) == cur:
                            lo = mid
                        else:
                            hi = mid
                    end_k = hi
                elif pre(j + 1) != cur:
                    end_k = j + 1
                else:
                    s0 = j + 1  # short DBH inside the tile; keep looking
            if pre(end_k - 1) != cur or pre(end_k) == cur:
                raise SystemExit('unconfirmed boundary in %s' % run)
            tnum, stem = tile_of(cur)
            tiles.append({'tile': tnum, 'prefix': cur, 'start': dbh[i],
                          'end': dbh[end_k], 'n_dbh': end_k - i})
            sys.stderr.write('%s tile %s dbh %d..%d bytes %d..%d (%d)\n' % (
                run, cur, i, end_k - 1, dbh[i], dbh[end_k], dbh[end_k] - dbh[i]))
            if dbh[end_k] > budget:
                break
            i = end_k
        keep = [t for t in tiles if t['end'] <= budget] or tiles[:1]
        lane = int(keep[0]['prefix'].rstrip(':').split(':')[1])
        # tiles.tsv row: run, submitted file, size, md5, url, lane,
        # prefix_end, tile:start:end list, total DBH count
        print('\t'.join([run, ftp.rsplit('/', 1)[1], str(size), md5, url, str(lane),
                         str(keep[-1]['end']),
                         ','.join('%d:%d:%d' % (t['tile'], t['start'], t['end']) for t in keep),
                         str(nd)]))
        sys.stderr.write('%s detail %s\n' % (run, json.dumps(tiles)))
        sys.stdout.flush()


if __name__ == '__main__':
    main()
