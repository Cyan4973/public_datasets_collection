# NEOWISE-R single-exposure W1 profile-fit flux (`w1flux`), float64

Native float64 **W1 (3.4 µm) profile-fit source flux** (`w1flux`, DN) of every
source detection on NEOWISE-Reactivation single exposures. The values are decoded
bit-exactly from the `w1flux` column of IRSA's HEALPix-partitioned Parquet copy of
the *NEOWISE-R Single-exposure (L1b) Source Table* in the public AWS bucket
`nasa-irsa-wise`.

- **One sample** = one leaf Parquet file
  `neowiser-healpix_k5-yearN.parquet/healpix_k0=K/healpix_k5=P/part0.snappy.parquet`,
  which holds every detection in one HEALPix order-5 sky pixel (~3.36 deg²)
  during one survey year. Rows stay in published order: grouped by exposure, and
  in detection order within each frame. Rows with a null `w1flux` are dropped.
- **Scope**: 6 fixed pixels × survey years 1–11 = **66 samples**,
  51,907,503 values, 415,260,024 bytes (median 779,493 values per sample, range 311,809–1,069,970).

| pixel (k5, NESTED, ICRS) | RA, Dec of centre | galactic b | ecliptic β |
|---|---|---|---|
| 6559 | 196.9, +3.6 | +66.1 | +9.9 |
| 6960 | 180.0, +10.8 | +69.7 | +9.9 |
| 2218 | 203.9, +19.5 | +77.3 | +27.2 |
| 4273 | 350.2, −17.0 | −66.7 | −11.7 |
| 4403 | 22.5, −6.0 | −66.9 | −14.3 |
| 9132 | 28.1, −18.2 | −73.4 | −27.7 |

The pixels were chosen once from IRSA's `row-counts-per-partition.csv` files.
Criteria: pixel centre at |b| ≥ 65° (away from the crowded galactic plane) and
|β| < 30° (the survey cadence depends on ecliptic latitude); present as a single
`part0` file in all 11 years; most uniform year-to-year row counts. Three pixels
lie in each galactic cap. Year 11 (2024) is a partial survey year: pixel 4273
has only 312k rows that year. The separate `addendum/` release is excluded.

## Material

`w1flux` is the single-exposure pipeline's PSF-fit flux for each source extracted
from a W1 frame:

- Values are rounded upstream to 5 significant digits (136320.0, 8628.5,
  966.63, …).
- In a probed file (year 5, pixel 6559), 76% of values are the nearest double
  to such a decimal and the rest are exactly ±1 ulp away. This is an upstream
  conversion artefact, and it is kept as stored.
- Only ~2.6% of values are float32-exact, so float64 is the native width, not
  a widening.
- Values span about −2e6 to +2.5e7, with a heavy bright tail and ~6% negative
  fluxes (faint or spurious detections).
- Within a frame, detection order roughly descends in brightness, which gives
  a sawtooth over exposures.

One unit, one instrument band, one pipeline product and one rounding rule apply
across all samples. The samples differ only by sky pixel and epoch.

Only `w1flux` is emitted. `w1mpro` is a magnitude (log) view of the same
measurement, `mjd` is a per-frame staircase, and W2 would be a sibling band.
None of them is included.

## Pipeline

1. `scripts/discover.py` (run manually, metadata only) lists each leaf
   partition and records the key, size and S3 ETag of its single object. It
   range-fetches the Parquet footer and pins the following in `resources.tsv`:
   footer length and SHA-256, `num_rows` (which must equal IRSA's published
   row count), the offset, length and uncompressed size of the `w1flux` chunk,
   and the `w1flux` null count.
2. `download.sh` does all network I/O with curl.
   - It fetches the NASA SMD license page and the NEOWISE acknowledgement page,
     and validates both by content.
   - It fetches the 11 yearly `README.txt` files and checks their content.
   - It fetches the 11 yearly `row-counts-per-partition.csv` files and checks
     that the pinned row counts match.
   - Per file it range-fetches the footer, then only the `w1flux` column chunk
     (~3.5–5.8 MB of a 120–200 MB object). Each response must carry the pinned
     ETag and object size (`Content-Range`), and each footer must match its
     pinned SHA-256.
   - Each file is then fully decoded and checked (`neowise.py check`) before it
     is marked complete.
   - The 300+ MB `_metadata`/`_common_metadata` sidecars are never touched.
     Total ≈ 268.9 MB.
3. `build.sh` reads only local files.
   - It runs the synthetic self-test, then decodes each chunk with the
     pure-stdlib reader `scripts/neopq.py`: Snappy, Thrift compact,
     dictionary page with PLAIN double values, and RLE/bit-packed dictionary
     indices.
   - The real files fall back from dictionary to PLAIN data pages part-way
     through the chunk, and the reader handles both page kinds. It also
     handles DATA_PAGE_V2 and the optional column's definition levels.
   - It drops nulls and writes `samples/<id>/w1flux/yearYY_k5_PPPPP.bin` as
     little-endian float64, the index `samples.jsonl` (min/max from the stored
     float64, SHA-256), and `filtered/<id>/ingest_stats.json` with per-file
     rows, nulls, distinct values, negatives, the 5-significant-digit-exact
     fraction and page/encoding counts.
4. `verify.sh` re-decodes every chunk and checks:
   - non-null rows re-selected through the definition levels, then compared
     byte for byte with the stored sample;
   - decoded null count, min and max equal to the Parquet writer's own footer
     Statistics (`null_count`, `min_value`, `max_value`);
   - index fields, manifest totals, the 1 GB cap and the acceptance floors;
   - no constant, duplicate or degenerate samples (each needs ≥ 100,000 values
     and ≥ 10,000 distinct values).

`scripts/selftest_neopq.py` exercises the following on synthetic data:

- every Snappy tag type, including overlapping copies, plus round trips;
- RLE/bit-packed hybrid runs with a truncated final group;
- Thrift footers, including column Statistics;
- DOUBLE chunks with dictionary pages, PLAIN fallback, v1/v2 pages,
  uncompressed v2 bodies and nulls, compared bit-exactly;
- corrupted-input negative cases.

The reader is adapted from the accepted `awsbc_eth_tx_eip1559_fee_bids_wei_i64`
(`ethpq.py`, INT64).

## Missing values

Null `w1flux` rows (definition level 0) are dropped. They are about 0.12% of
rows, 60,430 in total. The count for each file must equal both the pinned value
and the footer `null_count`. A NaN or infinite value is fatal.

## License

The NASA SMD science-data license page gives CC0-1.0 for data from NASA-led
missions: "Unless the data file is marked with a restrictive notice or license,
data that is provided from a NASA-led mission including observations,
engineering, calibration, and auxiliary data are licensed as Creative Commons
Zero … There are no restrictions on the usage of these data."

NEOWISE is a NASA/JPL mission, funded by the NASA SMD Planetary Science
Division. Please cite DOI 10.26131/IRSA144 and use the NEOWISE acknowledgement;
these are requests, not conditions.
