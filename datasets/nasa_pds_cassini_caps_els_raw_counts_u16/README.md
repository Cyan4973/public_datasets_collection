# Cassini CAPS ELS uncalibrated electron counts (uint16)

Raw electron counts of the Cassini Plasma Spectrometer Electron Spectrometer
(CAPS ELS) in Saturn orbit, from the NASA PDS PPI volume COCAPS_9001
(`CO-E/J/S/SW-CAPS-2-UNCALIBRATED-V1.0`).

## Material

- Source: 6-hour product files `ELS_<yyyydddhh>_U<n>.DAT`. These are PDS3 fixed-length binary
  tables with 40-byte records, described by a detached `.LBL` and by `ELS_U<n>.FMT`.
- Emitted field: `DATA` (bytes 25-40), 8 × MSB uint16 per record, the counts
  in elevation anodes 1..8 for one energy-step accumulation. Records are
  energy-sweep rows within 32 s A-cycles. The telemetry mode sets how many
  energy steps (1 or 2) and azimuth sectors (2 or 4) were summed onboard. As a
  result, A-cycles have 128, 252 or 504 rows. The mix is kept and recorded per
  sample in the index. The recipe does not split on it, because the counts keep
  the same meaning.
- Value lattice: onboard 16→8-bit semi-logarithmic compression, decompressed
  on the ground (data set catalog). Values are exact up to 41, then the steps
  widen (…, 2496, 2592, 2688, …). Probes saw 169-216 distinct values per file,
  with maxima from 3,552 to 17,760.
- Sample = one product, `[kept_rows × 8]` little-endian uint16, row-major
  with the anode index varying fastest. The 8 anodes stay interleaved as the
  native per-record block; splitting them would create sibling clones.

## Scope and selection

90 products, one per calendar month from 2004-05 to 2012-06. CAPS was off
from 2011-07 to 2012-02, and the archive has no Saturn ELS products for those
months. The products were resolved by `discover.sh`, which runs
`scripts/discover.py` on the pinned `INDEX/INDEX.TAB`:

- Only the SATURN directories are used (no CRUISE, JUPITER or EARTH).
- Each month's target time is day 15 at hour 6·(month_index mod 4).
- Candidates are ranked by distance from that target. The first one that passes
  these checks is chosen:
  - the label checks;
  - ≥ 50,000 rows;
  - Content-Length = rows × 40;
  - in the first 1,000 rows, COLLAPSE_FLAG = 3 for ≥ 95 %;
  - liveness: in five 1,000-row range probes spread over the file, fewer
    than 50 % of the kept rows have all 8 anodes = 0. This check was added
    after the first download run: the original 2005-01 pick, ELS_200501606_U1,
    turned out to be an idle-instrument product (every row 0 at a fixed energy
    step 31). The rule now picks ELS_200501612_U1 for that month. The other 89
    picks did not change.

The result is pinned in `products.tsv`: product id, directory, rows, size and MD5. Version mix:

| Version | Products | Months |
|---|---|---|
| U1 | 11 | 2004-05 .. 2005-03 |
| U2 | 51 | 2005-04 .. 2009-06 |
| U3 | 28 | 2009-07 .. 2012-06 |

All three FMT versions declare the same column layout. `download.sh` checks
the layout of every product's own FMT copy.

Downloads total 661,285,440 bytes of `.DAT` plus about 1.2 MB of labels, FMTs and
documents. Realized primary output: 263,838,800 bytes (131,919,400 uint16 values, 16,489,925
kept rows of 16,532,136; 38,592 rows dropped for COLLAPSE_FLAG != 3 and 3,619 fill rows).

## Row policy and missing values

- A row is kept iff COLLAPSE_FLAG == 3 (summed with in-flight dead-time
  correction) and no DATA item equals 65535.
- 65535 is the documented ELS fill (FMT `MISSING_CONSTANT`; CAPS SIS 5.3.1).
  It marks missing data, and also the non-lowest anodes of elevation-collapsed
  rows. In the probes it appeared only as whole all-fill rows: 0-4 rows per file.
- Rows with other flags, such as 131 (flag 3 with housekeeping missing), are
  dropped.
- Both kinds of dropped rows are counted per sample in the index.
- Values are never remapped.
- 65504 (FMT `VALID_MAXIMUM`) is the top of the decompression lattice, a saturated
  count rather than fill. The build keeps it: it occurs 37 times in total, 36 in
  ELS_200413606_U1 (Saturn approach, 2004-05) and 1 in ELS_200725912_U2. Only 4
  products exceed 20,000 counts at all.

## Scripts

- `discover.sh`: dev-time resolver; regenerates `products.tsv` using small
  metadata requests.
- `download.sh`: fetches each `.DAT` (resumable curl), its `.LBL` and its FMT,
  plus `AAREADME.TXT` and the data set catalog. It runs
  `scripts/validate_product.py`, which checks the pinned size and MD5, the
  label structure and the FMT layout, requires COLLAPSE_FLAG = 3 for ≥ 95 % of
  rows and ≥ 50,000 kept rows, rejects idle products (all-zero kept rows
  ≥ 50 %), and checks the value ranges.
- `build.sh` → `scripts/build.py`: decodes the products and writes the samples
  and `index/<id>/samples.jsonl`. The index includes the min/max of the stored
  values, sha256, and the row/mode statistics.
- `verify.sh` → `scripts/verify.py`: an independent re-decode that does not
  import the build code, compared byte-for-byte with the samples. It also
  checks the index fields, hashes and manifest totals, and runs degeneracy
  checks:
  - no anode is constant;
  - ≥ 30 distinct values;
  - top value share < 80 %;
  - zero share < 90 %;
  - the upper byte is used.

Self-tested on three real probe products (U1, U2, U3) plus a synthetic
product with injected flag-131 rows, all-fill rows and partial-fill rows.
The build and verify outputs agreed, and a one-byte tamper was caught.

`manifest.toml` `total_size_bytes` holds the realized build output.

## License

CC0-1.0, under the NASA Science Data license for data from NASA-led missions
(https://science.data.nasa.gov/about/license). Cassini and CAPS are NASA-led
and NASA-funded. The volume `AAREADME.TXT` states: "The data may be used for
research and publication." No file carries a restrictive notice.
