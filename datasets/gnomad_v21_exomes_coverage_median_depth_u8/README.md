# gnomAD v2.1 exomes per-base median coverage, autosomes chr1-chr22 (uint8)

The `median` column of the gnomAD v2.1 exomes coverage summary. For each covered
GRCh37 base it gives the median read depth across 125,748 exomes, as an integer
from 0 to 100 (gnomAD capped depth at 100). The recipe emits one uint8 vector per
autosome, in file (coordinate) order.

- Source: `https://gnomad-public-us-east-1.s3.amazonaws.com/release/2.1/coverage/exomes/gnomad.exomes.coverage.summary.tsv.bgz`
  (AWS Open Data, anonymous, 1,688,344,712 B, ETag `"2b1e7c859a3b220de421a4b59f12e839-101"`).
  The assembly is GRCh37.
- License: CC0-1.0 for gnomAD primary data. The quote and the hash of the terms
  page are in `manifest.toml`.
- Header (exact): `chrom pos mean median over_1 over_5 over_10 over_15 over_20 over_25 over_30 over_50 over_100`.
  Chromosomes appear in the order `1..22, X, Y, MT`.

## Output

| series | role | per sample | samples |
|---|---|---|---|
| `gnomad_v21_exomes_coverage_median_depth_u8` | primary | `chr<N>.u8`: one byte per listed base | 22 (chr1..chr22) |
| `gnomad_v21_exomes_coverage_contig_runs_u32` | auxiliary | `chr<N>.u32`: interleaved `(start_pos, run_length)` pairs | 22 |

The auxiliary run table maps each primary element back to its position. Expand
the runs in order to get that.

## Scope decisions

- **Autosomes only.** chrX/chrY depth is roughly halved by male hemizygosity: a
  probe at chrX ~69.5 Mb gave a median of about 11, against 35-70 on the
  autosomes. That is a different regime. MT is a tiny high-copy contig. The
  rows of all three are parsed and validated, and their presence proves the
  file was read to the end, but they are not emitted.
- **Whole chromosomes are the natural record.** They are not split into
  per-capture-target pieces.
- `mean` and the `over_N` fractions are not emitted. They have a different
  type and scale, and would only add sibling series. `pos` is kept only as the
  auxiliary run table.

## Scripts

- `download.sh`: checks the remote size and ETag, then fetches the object with
  resumable curl (`-C -`, stall-based abort). It then checks the local size, the
  BGZF EOF block, the exact header, `gzip -t` (the CRC of every member) and,
  once pinned, the sha256.
- `build.sh`: `scripts/gnomad_cov.py:build_tracks` reads the file through
  Python's multi-member `gzip` reader and splits rows on tabs. Each row must have
  13 fields. Positions must strictly increase within a chromosome. Medians must
  be integers from 0 to 100. The chromosome order must be exactly 1..22,X,Y,MT.
  Any violation is fatal.
- `verify.sh`: `verify_tracks` re-decodes the file a second, independent way. It
  walks the BGZF blocks itself, checks CRC32 and ISIZE for each block, and
  parses rows with a regex. It compares every sample and run table byte for byte
  with the build output, checks the index against the manifest, and rejects
  degenerate tracks:
  - fewer than 50 distinct values
  - one value covering 50% or more of the track
  - zero fraction of 20% or more
  - order-0 entropy below 4 bits
  - step fraction below 5%
  - duplicate tracks

## Probe facts (2026-12-16, 1 MB range GETs)

Rows are about 29.4 compressed bytes each, so the full file holds about
57 million rows. About 96% of them are autosomal, giving an expected primary
output of about 55 MB. In every probed window the median was an integer from 0
to 100; 4-24% of values sat at the cap of 100 and 0.4-3.6% were zero. One
window at chr9 had an order-0 entropy of 6.46 bits; 68% of its steps were 0 and
28% were ±1.

## Realized build (2026-12-16)

- Object sha256 `8fe82dba142d11efa42c63876c0f0bf6d44c1b569f52de5135bbdb8fa50755cd`,
  pinned in `download.sh` and `manifest.toml`.
- Primary series: 22 samples, 57,517,693 bytes. Track sizes run from 602,380
  values (chr21) to 6,008,665 (chr1); the median is 2,519,772. Every track
  uses all 101 values 0..100, with order-0 entropy 6.16-6.34 bits, 1.0-6.7%
  zeros, 8.9-14.3% at the cap of 100, and a step fraction of about 0.30-0.32.
- Auxiliary run tables: 1,600,384 bytes.
- Excluded rows: X 2,178,142, Y 184,704, MT 12,143.
