# Cremona elliptic-curve database: minimal Weierstrass coefficients a6 / a4 (int64)

Exact signed integer coefficients of the global minimal Weierstrass model

    y^2 + a1*x*y + a3*y = x^3 + a2*x^2 + a4*x + a6

for every elliptic curve over Q with conductor below 500,000, as published in
John Cremona's database (`JohnCremona/ecdata`, the source data behind the LMFDB
elliptic-curve pages; Zenodo doi:10.5281/zenodo.161341).

## Source

- Repository: https://github.com/JohnCremona/ecdata, pinned to commit
  `6fedd3ab463a70e52061ebc0b04832ad19fd2e01` (HEAD on 2026-11-23).
- Files: the 50 tables `allcurves/allcurves.00000-09999` through
  `allcurves/allcurves.490000-499999`, one per 10,000-conductor range, 118,184,327
  bytes in total. `resources.tsv` records each file's conductor range, exact size and
  git blob SHA-1 (from the GitHub contents API listing at the pinned commit) and its
  SHA-256 (computed from the first driver download of that commit).
- Row format: `N class num [a1,a2,a3,a4,a6] r t`, e.g. `11 a 2 [0,-1,1,-7820,-263580] 0 1`.
  The fields are conductor, isogeny-class letter code, curve number in the class,
  the minimal-model coefficients, rank and torsion order.

## License

Artistic License 2.0. The data repository's README states: "This is a repository of
the data files containing the Cremona Database of all elliptic curves over Q of
bounded conductor. The data is available under TheArtistic License 2.0: see the file
LICENSE for details." The grant names the data files themselves and sits in the data
repository, not in a separate code repository. `download.sh` fetches README.md and
LICENSE at the pinned commit, checks their SHA-256 values and greps for the grant.

## Output

| series | role | content |
| --- | --- | --- |
| `a6_i64` | primary | a6 of each curve, in table row order |
| `a4_i64` | primary | a4 of each curve, row-aligned with `a6_i64` |

- One sample per allcurves table per series, so 50 samples per series. Samples are
  named after the source table (`samples/<id>/<series>/allcurves.N0-N1.bin`) and
  indexed in conductor-range order. Values keep the source row order (conductor,
  isogeny class, curve number). Tables are never concatenated or reordered.
- Encoding: raw little-endian int64 (`struct.pack('<q')`) of the exact decimal integer.
  No scaling, offsets or delta coding.
- a1, a2 and a3 are excluded because they only ever take the values {-1, 0, 1} in the
  reduced model. Rank, torsion, conductor and class are not emitted.
- a4 is roughly |a6|^(2/3) in magnitude. It is a different scale regime, so it is kept
  as a separate series and never interleaved with a6.
- Index rows also carry `source_file`, `conductor_range`, `rows_in_source`,
  `rows_dropped_overflow`, plus `min`/`max` computed from the stored int64 values,
  and `sha256`.

## Overflow policy

A few curves at high conductor have |a6| of 2^63 or more (the head of the 490000-499999
table has 16 such rows in about 10,100). When a row's a4 or a6 falls outside
[-2^63, 2^63), the row is dropped from **both** series so the series stay row-aligned.
Values are never clamped or wrapped. The labels of dropped curves and the per-file
counts go into `filtered/<id>/build_stats.json` and the index. The total is declared in
`manifest.toml` (`processing.overflow_dropped_rows_total`, next to
`processing.source_rows_total`). `verify.sh` re-derives all of these independently and
fails if any table loses more than 1% of its rows.

## Validation

- `download.sh` checks each file's exact size and git blob SHA-1 (the content hash of
  the pinned tree), then checks that every row matches the row pattern, that the
  conductor lies inside the file's range and never decreases, and that a1 and a3 are
  in {0,1} and a2 in {-1,0,1}. It also checks each file's SHA-256 against the value
  pinned in `resources.tsv`, and writes a per-file record to `downloads/<id>/validation.json`.
- `verify.sh` re-parses every table with a separate regex-based code path and
  re-applies the overflow policy. It then compares the expected bytes with every
  sample, and checks index fields, stored-dtype min/max, the build stats and the
  manifest counts. It rejects samples with fewer than 1,000 values, fewer than 100
  distinct values, or no sign change, and it rejects a series in which fewer than 0.1%
  of values leave the int32 range.

## Scope

Conductors 0 to 499,999, which is the complete published allcurves range: 50 files.
Realized: 3,064,705 curve rows across the 50 tables (57,287 to 67,848 rows
per table). 1,220 rows (0.040%) were dropped by the overflow policy; every drop was
because a6 overflowed. The worst tables are 480000-489999 and 490000-499999, with
63 rows each (about 0.11%). The tables up to conductor 49,999 lose at most 2 rows.
That leaves 3,063,485 values per series: 50 samples and 24,507,880 bytes per series,
49,015,760 bytes of primary output in total. Values outside the int32 range: 15.4% of
a6 and 1.7% of a4.

## Caveats

- This is computed mathematics (deterministic output of the modular-symbols
  enumeration in Cremona's eclib), not a physical measurement. It is published source
  data with exact native integer semantics, and nothing is numericized locally.
- In the low-conductor tables a4 rarely leaves the int32 range; it reaches about 53
  bits at high conductor. a6 reaches about 63 bits.
