# MetaboLights MTBLS14653: LECO Pegasus IV GC-TOFMS centroided EI ion intensities (int32)

One sample per GC-TOFMS run. A sample is the complete ANDI-MS `intensity_values`
record variable of that run: the detector ion abundance of every reported
(scan, nominal m/z) point. The source stores it as big-endian `NC_INT` with
`raw_data_intensity_format = 'Long'`; it is emitted bit-exact as little-endian int32.

- Source: EMBL-EBI MetaboLights study [MTBLS14653](https://www.ebi.ac.uk/metabolights/MTBLS14653):
  an exometabolomics study of *E. coli* O157:H7 on the lettuce phyllosphere.
  The GC-MS assay (185 runs) is exported by LECO ChromaTOF as ANDI-MS netCDF
  under `FILES/DERIVED_FILES/<run>.cdf`.
- License: CC0 1.0. `i_Investigation.txt` contains `Comment[License]	CC0 1.0 Universal`,
  and `download.sh` re-checks that line on every run.
- Instrument: LECO Pegasus IV GC-TOFMS, electron ionization (EI) with a 250 °C
  source, centroided spectra with nominal m/z 85..500, about 14.7k scans per run,
  3.4-4.4M points per run. The assay table's MS block names "TripleTOF 6600 /
  quadrupole". That is a copy-paste error in the MetaboLights metadata. The
  `Chromatography Instrument` column (`Pegasus IV`) and the ANDI headers
  (Gas-Liquid Chromatography, Electron Impact, TOF-style 0.2 ms scan time) are
  consistent with the Pegasus IV.

## Selection (runs.tsv, reproducible with discover.sh)

- Keep only runs marked `experimental sample` in `s_MTBLS14653.txt` (168 runs).
  The 17 `study reference material` (pooled QC) injections are excluded. Batch
  `220427cmgsa` contains only QC runs, so it drops out entirely.
- Take 12 evenly spaced runs per acquisition batch in run-name order, using index
  `floor((k+0.5)*n/12)`:
  `220425cmgsa` (n=50), `220426cmgsa` (46), `220721cKCsa` (37), `220722cKCsa` (35).
  That gives 48 runs. They cover both sampling timepoints (day/week), both tissues
  (leaf / plant epidermis) and both treatments (control / inoculation).
- Download: 1,523,201,448 bytes (48 whole files). Primary output:
  181,717,497 int32 values, i.e. 726,869,988 bytes. The pull is deliberately
  under the 1 GB cap; downstream sub-samples about 100 MB per family.
- The pinned per-file SHA-256 equals the upstream `HASHES/data_sha256.json`.
  `download.sh` re-checks this, together with sample type, assay mapping and
  instrument.

## Decode

`scripts/andi_cdf.py` is a pure-stdlib netCDF classic reader with a synthetic
self-test. The self-test covers CDF-1 and CDF-2, the padded `NC_SHORT` record
variable, swapped record order, both pad conventions, and 11 negative cases. The decoder parses the
header of each file and hard-codes no offsets.

- There are exactly two record variables on the unlimited `point_number`:
  `mass_values` (`NC_SHORT`, vsize 4 = 2 bytes plus 2 pad bytes) and
  `intensity_values` (`NC_INT`, vsize 4). recsize = sum of vsizes = 8, and the
  begins are contiguous.
- file size == record start + numrecs × recsize
- sum(`point_count`) == numrecs, and `scan_index` is cumulative
- `scan_acquisition_time` is strictly increasing
- Within every scan, m/z is strictly ascending in 85..500, the pad pair after
  every mass short is one file-wide constant, either `0x0000` or the netCDF
  `NC_SHORT` default fill `0x8001` (-32767). The LECO ChromaTOF exporter writes
  `0x8001`: the first download attempt failed when the pad was required to be zero.
  The intensity words are unaffected, and every intensity is ≥ 1.
- Each scan's `total_intensity` (a double) equals the exact sum of its point
  intensities. Probing found exact equality, and the check catches any
  mis-strided decode.
- The globals must read `experiment_type = 'Centroided Mass Spectrum'`,
  `raw_data_mass_format = 'Short'`, `raw_data_intensity_format = 'Long'` and
  `test_ionization_mode = 'Electron Impact'`.

`verify.sh` (`scripts/verify_samples.py`) does not import the decoder. It walks
the header with its own minimal parser and unpacks each scan with
`struct.iter_unpack('>h2si')`, following the header's record order. It then
compares every value, SHA-256, index row and the manifest totals, and rejects
any sample that has fewer than 1000 values, fewer than 256 distinct values,
one value above 50% share, or a maximum that fits in 16 bits.

`mass_values` is a 16-bit nominal m/z sawtooth and is not emitted. Neither are
the per-scan arrays (`scan_index`, `point_count`, times, TIC).

## Width honesty

Most points are small: the median is around 50-70 counts. Abundant
metabolite, derivatization and column peaks, however, put per-point
intensities far above 2^16.
The author-phase probe fetched each selected run's per-scan TIC / index
arrays plus the records of the 61 scans around its strongest scan. Results:

- All 48/48 runs have point maxima in those windows between 4.4M and 20.4M, i.e.
  between 2^22 and 2^24.4. The full-run maxima are higher; see below.
- 6-26% of the points in those windows exceed 65535.
- 2.1k-12.3k scans per run have a TIC above 65535.

The build computes the full-run statistics and writes them to
`filtered/<id>/run_stats.json`. Realized (build of 2026-12-20, all 181,717,497 values):

- Values above 65535: 1,648,393, i.e. 0.907% overall. Per run the fraction is
  0.121%-2.639%, with a median of 0.60%. By batch: 220425cmgsa 0.12-0.80%,
  220426cmgsa 0.20-0.68%, 220721cKCsa 0.33-2.64%, 220722cKCsa 0.44-2.17%.
- Values above 255: 25.9%.
- Per-run maximum: 7,417,187 to 26,252,562. All 48/48 runs exceed 2^16, and
  18/48 reach at least 2^24.
- Every run decodes with the pad `0x8001`. The minimum distinct-value count per
  run is 23,621, and no single value takes more than 1.09% of a run.

The earlier estimate of about 0.05%, from a random range sample, was low.
Still, about 99.1% of the values would fit in u16. The int32 width comes from
the source's declared `Long` storage and from real peak abundances in the
2^16-2^24.6 range, not from the bulk of the values.

## Files

- `download.sh`: metadata gates, then resumable whole-file fetch with size,
  SHA-256 and strict ANDI-MS validation per file
- `build.sh` / `scripts/build_samples.py`: write the samples, the index and
  `run_stats.json`
- `verify.sh` / `scripts/verify_samples.py`: independent re-derivation
- `discover.sh`: re-derives `runs.tsv` (not part of the acceptance path)
- `runs.tsv`: pinned runs with size, SHA-256, numrecs, scans and sample metadata
