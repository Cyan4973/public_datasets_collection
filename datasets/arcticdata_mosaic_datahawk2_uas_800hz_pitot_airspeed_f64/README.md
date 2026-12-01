# MOSAiC DataHawk2 UAS 800 Hz pitot indicated airspeed (float64)

Whole-flight series of indicated airspeed from the pitot-static probe of the
CU Boulder DataHawk2 fixed-wing uncrewed aircraft. The flights were made over
central-Arctic sea ice during MOSAiC, March to July 2020. The source is the A1
(native-rate, synchronized) level of the Arctic Data Center package
[doi:10.18739/A2DR2P96F](https://arcticdata.io/catalog/view/doi:10.18739/A2DR2P96F).

- One sample per flight: the complete `Airspeed_Pitot(time_800hz)` variable of
  one `CU_DH2_<date>_<time>_A1.nc` file, written as raw little-endian float64.
- 40 of the 87 A1 flights, 54,354,895 values, 434,839,160 bytes. Samples hold
  between 454,364 and 2,459,988 values; the median is 1,097,584.5 (about 1.10 M).
- License: CC0 1.0. The EML `intellectualRights` reads "This work is dedicated
  to the public domain under the Creative Commons Universal 1.0 Public Domain
  Dedication". `download.sh` pins the EML by SHA-256 and checks this sentence.

## Source and access

- Package: the latest version, `doi:10.18739/A2DR2P96F`. Its system metadata
  has no `obsoletedBy`, and it obsoletes `urn:uuid:568d92af-...`. Older
  versions list the same file names, so only the pinned object ids are used.
  The EML document served under that identifier has an internal `packageId`
  attribute of `doi:10.18739/A22Z12Q8X`, which looks stale (the DOI appears
  nowhere else in the 5.4 MB EML). The DataONE identifier and the pinned
  SHA-256 are what identify the document.
- Listing: the Solr query on `resourceMap:"resource_map_doi:10.18739/A2DR2P96F"`
  returns 87 `*_A1.nc` NetCDF-3 objects (9.18 GB in total) plus `metadata.xml`.
- Selection: the files are sorted by name, which is chronological. The recipe
  keeps indices `round(i*86/39)` for i = 0..39. By month that gives Mar 3,
  Apr 14, May 4, Jun 3 and Jul 16 flights, which follows the campaign's own
  flight distribution. The result is pinned in `flights.tsv` (object id, object
  size, whole-object MD5, `Airspeed_Pitot` begin offset, byte count, value
  count). `discover.sh` regenerates it.
- Taking all 87 flights would be about 950 MB, close to the 1 GB cap. 40
  flights (435 MB) is plenty for downstream selection.

## Decode

- Every A1 file is NetCDF-3 classic (`CDF\x01`, big-endian, 32-bit offsets).
  `numrecs = 0`, and there is no unlimited dimension. All 87 headers were
  parsed during authoring and share one 46-variable layout. The header is
  7,728 bytes. `Airspeed_Pitot` is a fixed-dimension `double` on
  `time_800hz`, with attributes `Units = "m/s"`, `Missing Value = "NaN"` and
  `Description = "Aircraft indicated airspeed from Pitot sensor at 800 Hz"`.
  Because it is not a record variable, its payload is one contiguous block of
  `8 * len(time_800hz)` bytes at the header's `begin` offset. The offset
  differs per file.
- `download.sh` makes two HTTP range requests per object:
  1. bytes 0-16383, the header prefix. It is parsed by `scripts/cdf3.py`, a
     pure-stdlib NetCDF-3 header parser that is self-tested on synthetic
     CDF-1 and CDF-2 files on every run. The parsed begin offset, vsize,
     dimension length, attributes and the end of the last variable must match
     the pinned values and the object size.
  2. exactly the `Airspeed_Pitot` span. The response must be HTTP 206 with a
     matching `Content-Range` start and the exact byte count. Resume works by
     re-requesting the remaining range, because curl cannot combine `-r`
     with `-C -`.
  Each span is then decoded and checked: not all NaN, NaN fraction at most
  0.5, no infinities, values within -50..150 m/s, at least 1,000 distinct
  values.
- Whole-object MD5s cannot be checked from ranges. Instead, the header
  cross-check and the decoded-value checks above guard integrity, and the
  observed span SHA-256s are logged to `download_manifest.tsv`.
- `build.sh` re-parses every header, byte-swaps each span to little-endian
  float64 (bit-exact, so NaN payloads are preserved), writes one file per
  flight, and writes `samples.jsonl`. Each index row also carries the source
  file, object id, byte offset, flight base time, NaN count, min, max,
  sha256 and the linear-ramp fields described under "Source-side gap
  interpolation".
- `verify.sh` independently re-derives every sample. It unpacks the source
  per element with `struct` as big-endian, repacks it as little-endian and
  compares the bytes. It also recomputes NaN counts and min/max, rejects
  constant, low-distinct, NaN-dominated, implausible or float32-exact output,
  and checks the manifest `sample_count` and `total_size_bytes`. A separate
  streaming detector in verify recomputes the linear-ramp fields, which must
  equal the index values exactly. Verify fails if any flight's ramp fraction
  exceeds 0.20 or the corpus fraction exceeds 0.05.

## Missing values

The source declares `Missing Value = "NaN"`. NaNs are kept in place,
bit-exact, with no dropping or imputation, and each sample's NaN count is in
the index. The fully probed flight (`CU_DH2_20200629_134353_A1`, 454,364
values) had no NaN, and the scout's 100 KB probe of another flight had none
either. The whole build has exactly 1 NaN, in `CU_DH2_20200704_074756_A1`.
The source also represents gaps as exactly linear segments; see
"Source-side gap interpolation". A flight dominated by NaN (more than 50%) is a fatal error.

## Character of the signal (stated honestly)

- These are computed, full-mantissa doubles: in the probed flight all 454,364
  values were distinct and none was float32-exact. float64 is therefore the
  native width, not a widening.
- The series is **not** independent 800 Hz sensor sampling everywhere. Values
  come in short runs of 2 to 4 near-equal values. At the start of the probed
  flight they come in pairs (6.134188, 6.134180, then 6.285216, 6.285216). In
  mid-flight there are runs with constant first differences, for example
  12.296120, 12.296061, 12.296003, each step -5.84e-5. This looks like
  linear interpolation of a lower-rate (about 200-400 Hz) pitot reading onto
  the synchronized 800 Hz clock. Within-run steps are about 10x smaller than
  between-run steps (alternate mean absolute differences 0.019 and 0.195 m/s).
  Compressors will see this structure; it is part of the published A1
  product.
- The records are whole flights, including any taxi or pre/post-flight
  segments. The probed flight never dropped below 5.8 m/s, so on-ground
  near-zero stretches were not dominant there. Many other flights start on
  the ground at about 0.1-0.5 m/s. `Flght_Flag` (10 Hz) is not used to trim.
- At low speed the values sit on a lattice in v². Squared airspeed falls
  into tight clusters (the square root of quantized differential-pressure
  counts, scaled by a slowly varying air density). Coarse levels are about
  0.36-0.40 m²/s² apart, with alternating interpolated sub-levels between
  them, for example steps of 0.228/0.169 or 0.132/0.261 m²/s². Each cluster
  drifts slightly as density changes. Ground segments therefore take few
  distinct values: the first 40,000 values of `CU_DH2_20200713_075204_A1`
  below 3 m/s have 226 distinct values. Cruise values stay full-mantissa
  doubles, because the lattice spacing in v becomes small next to the signal
  variation.

## Source-side gap interpolation

The A1 product contains long, exactly linear segments where one would expect
missing data, not NaN. We infer that they come from the time synchronisation
bridging logger dropouts or resets. The EML says only that the 800 Hz
sensors were "time-synchronize[d] ... to GPS TOW in post-flight processing".
Its Step 3 ("Time synchronization and flight flag") mentions "a large
number of in-flight data logging resets" for `CU_DH2_20200721_113203_A1`,
which is not in this selection. The EML does not describe how gaps are
filled; the linear filling is observed in the data, not documented. These
segments are part of the published product. The
recipe keeps them bit-exact and does not trim them or turn them into NaN, but
it measures them.

- Detector (`linear_ramp_spans` in build; an independent streaming copy in
  verify). A ramp is a maximal run of more than 100 consecutive indices i,
  1 ≤ i ≤ n−2, with |a[i+1] − 2a[i] + a[i−1]| ≤ 1e-9·max(1, |a[i]|). NaN
  breaks a run. The value span of a run is indices [start−1, start+run],
  that is run+2 values.
- Index fields per sample: `linear_ramp_count`; `linear_ramp_values` (the
  sum of the spans); `linear_ramp_fraction`; `linear_ramp_max_len`;
  `linear_ramp_discontinuous_ends` (ramps whose next value differs from the
  last ramp value by more than 1.0 m/s); and `max_outside_linear_ramps`. The
  corpus totals are in `filtered/<id>/ingest_stats.json`.
- Measured:
  - 92 ramps in 37 of the 40 flights, covering 1,288,197 values, which is
    0.02370 of 54,354,895.
  - The largest flight is `CU_DH2_20200721_125626_A1` at 0.1398 (3 ramps).
    Its longest ramp is 326,546 values, about 408 s.
  - Next are `CU_DH2_20200415_080402_A1` (0.0836) and
    `CU_DH2_20200407_114536_A1` (0.0587).
  - No ramps were found in 3 flights: 20200408_111936, 20200629_134353 and
    20200704_074756.
- Many ramps join the neighbouring values continuously and look like a
  plausible bridge across a short gap. But 22 ramps end with a jump of more
  than 1 m/s. All 22 climb to 23.4-24.9 m/s and then drop when real data
  resumes: 20 of them by 8.5-12.0 m/s, and two by 5.7 and 7.6 m/s. Those
  values are interpolation artefacts, not airspeed.
- As a result, the per-flight `max` in the index lies inside a ramp for 15
  flights, at 23.39-24.94 m/s. For those flights the maximum outside ramps
  (`max_outside_linear_ramps`) is 18.03-23.49 m/s. Across all 40 flights the
  maximum outside ramps ranges from 17.69 to 23.91 m/s.
- The values are kept because they are the published A1 product and make up
  about 2.4% of all values. Users who need only measured airspeed can mask
  the spans with the detector above.

## Excluded on purpose

- `Air_Temp_Coldwire` is a linear regression of a quantized voltage (about
  3.3k distinct values per 12.5k), and `Volt_HW`/`Volt_CW` are float32-exact,
  so emitting them as float64 would be widening.
- The 100 Hz winds, attitude and pressure variables, the 10 Hz/5 Hz
  variables, and the B1 10 Hz interpolated package (doi:10.18739/A2Z60C34R)
  are left out to keep one quantity, unit, rate and generation process.

## Files

- `flights.tsv`: the pinned selection.
- `discover.sh`, `scripts/discover.py`: authoring-time listing, header
  parsing and selection.
- `scripts/cdf3.py`: NetCDF-3 header parser plus its synthetic self-test.
- `scripts/datahawk_pitot.py`: download checks, build and verify.

The expected download is about 441 MB: 434.8 MB of spans, 0.66 MB of header
prefixes and the 5.4 MB EML.
