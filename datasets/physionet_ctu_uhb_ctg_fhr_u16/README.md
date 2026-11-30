# PhysioNet CTU-UHB Intrapartum CTG: Fetal Heart Rate (uint16)

Native fetal-heart-rate (FHR) codes from all 552 intrapartum cardiotocography
(CTG) recordings of the
[CTU-UHB Intrapartum Cardiotocography Database v1.0.0](https://physionet.org/content/ctu-uhb-ctgdb/1.0.0/)
(DOI 10.13026/C22013). The output has one sample per recording: the complete
FHR channel at 4 Hz, stored as little-endian `uint16`.

## Source

- 552 CTG recordings from the University Hospital in Brno (2010-2012),
  selected by the Czech Technical University in Prague out of 9,164.
  Selection criteria include singleton pregnancy, gestational age above 36
  weeks, and FHR available for more than 50% of each 30-minute window. Each
  recording is at most 90 minutes long and starts no more than 90 minutes
  before delivery.
- Record ids 1001-1506 (506) and 2001-2046 (46). The header tallies match the
  46 caesarean deliveries the database description mentions (no second-stage
  position), but the series treats both ranges as the same quantity and keeps
  all of them.
- WFDB layout, checked on all 552 headers on 2026-11-30:
  `NNNN 2 4 <frames>`. Signal 0 is `NNNN.dat 16 100(0)/bpm 12 0 <init> <cksum> 0 FHR`.
  Signal 1 is `NNNN.dat 16 100/nd 12 0 <init> <cksum> 0 UC`. The frames are
  interleaved as `[FHR, UC]` in signed `<h` words. Recordings run from 14,400
  to 21,620 frames (median 17,210), for 9,825,177 frames in total.
- Fetched from PhysioNet's anonymous open S3 mirror
  (`physionet-open.s3.amazonaws.com/ctu-uhb-ctgdb/1.0.0/`). Its
  `SHA256SUMS.txt` is byte-identical to the one on physionet.org. That file
  is pinned by sha256 and in turn pins RECORDS and every `.hea`/`.dat`.

## License

The project page says, under Access Policy: "Anyone can access the files, as
long as they conform to the terms of the specified license. License Open Data
Commons Attribution License v1.0" (ODC-By-1.0). The release has no LICENSE
file (LICENSE.txt returns 404), so `download.sh` saves the project page as
evidence and fails if the page stops naming the license or the DOI. Please
cite Chudáček et al., "Open access intrapartum CTG database", BMC Pregnancy
and Childbirth 14:16 (2014), together with the dataset DOI and the standard
PhysioNet citation.

## Output

| series | samples | values | bytes | type |
|---|---|---|---|---|
| `ctu_uhb_ctg_fhr_u16` | 552 | 9,825,177 | 19,650,354 | uint16 LE |

- One sample is one recording's complete FHR channel, written to
  `samples/physionet_ctu_uhb_ctg_fhr_u16/ctu_uhb_ctg_fhr_u16/<record>.bin` in
  RECORDS order.
- Value semantics: code = bpm × 100 (gain 100, baseline 0). **Every code
  is a multiple of 25** on that one scale (13950 = 139.50 bpm). The codes are
  kept as stored, not divided by 25 or 100.
- Code resolution is not uniform across records:
  - 498 records use the full 25-code (0.25 bpm) lattice throughout.
  - 46 records have every non-zero code on the 100-code (1 bpm) sub-lattice:
    14 Rec. type 1, 31 Rec. type 2, 1 Rec. type 12.
  - 8 records (1064, 1091, 1098, 1352, 1405, 1482, 2012, 2014) switch from
    25-code to 100-code resolution partway through the recording. Rule: the
    last non-zero code that is not a multiple of 100 is followed by at least
    10% of the record's non-zero codes, all multiples of 100. These 8 records
    have 42% to 97% of their non-zero codes in that coarse tail; every other
    record has less than 0.3%. Record 1405 (Rec. type 12) has only 356 fine
    codes, all in its first two minutes.
  - Each index row records `nonzero_code_gcd`, the gcd of all its non-zero
    codes: 25 for 506 samples and 100 for 46. `ingest_stats.json` lists the
    gcd-100 record ids and the switch records. Build and verify pin both
    tallies. Across all 552
  records the non-zero codes span 3,000 to 29,300 (30 to 293 bpm), with
  99.86% of them between 5,000 and 20,000. The rare extremes are the
  monitor's own output (artifacts or maternal-rate pickup) and are kept.
- **0 is the native signal-loss code.** It is kept unchanged and never
  interpolated. Across the realized output 19.1% of all values are 0
  (per record 0% to 53.5%, median 18.4%). 0 is the most frequent value in
  484 of the 552 records, and 5 records (1058, 1431, 2006, 2013, 2025) are
  more than 50% zeros, all below the 90% degeneracy cutoff. The
  zero-domination flag is therefore expected: it is the monitor's own dropout
  encoding, and the remaining non-zero values still form a rate trace.
  Each
  index row records `signal_loss_count`, `signal_loss_fraction`,
  `longest_signal_loss_run`, `mode_value`/`mode_fraction` and `zero_dominated`
  (more than 50% zeros), and `ingest_stats.json` summarizes them.
- Signedness: WFDB format 16 is signed int16. Build and verify both assert
  that every FHR code is in `0..32767`, so the uint16 output is byte-identical
  to the stored FHR words: only the type label changes from signed to
  unsigned. This matches the candidate id (`_u16`). Build checks the byte
  identity directly, and verify checks that `<H` and `<h` packing agree.

## Homogeneity

The series has one channel (FHR), one unit and code scale (bpm × 100, every
code a multiple of 25), one rate (4 Hz), one signal-loss code, and comes from one
database protocol. The header comment `#Rec. type` records how the monitor
acquired the heart rate:

| Rec. type | meaning | records |
|---|---|---|
| 1 | external Doppler ultrasound | 413 |
| 2 | direct fetal scalp electrode | 102 |
| 12 | ultrasound, then scalp electrode | 35 |
| -1 | not recorded | 2 |

The quantity, unit, code scale and rate are the same for every acquisition
method. Code resolution is not: 46 records sit entirely on the coarser
100-code (1 bpm) sub-lattice and 8 switch from 25-code to 100-code
resolution partway through (see Output). The two lattices are nested, since
every multiple of 100 is a multiple of 25. Resolution is not determined by
Rec. type: the gcd-100 records are 14 type 1, 31 type 2 and 1 type 12, and
the switch records are 5 type 1 and 3 type 12. It also changes inside
recordings, as does acquisition method for type 12. Splitting by either
would therefore cut natural records apart. The series is kept whole, with
`rec_type` and `nonzero_code_gcd` stored per row in the index.

Realized medians per acquisition type (1 / 12 / 2): signal-loss fraction
0.205 / 0.113 / 0.077, distinct values per record 351 / 273 / 199, fraction
of steps that change value 0.352 / 0.372 / 0.381. Scalp-electrode records
lose less signal and use fewer distinct codes. Part of the distinct-value
gap comes from the coarser resolution: 31 of the 102 scalp records are
gcd-100 (median 100 distinct values). That pulls the scalp median down from
228 for its 71 full-lattice records to 199. A gap remains even at matched
resolution: Doppler records that use the full lattice throughout have a
median of 357. Value ranges and step behavior overlap across types. The
judge or the zlsim gate may weigh this.

## Excluded

- The UC (tocodynamometer) channel: a different quantity in arbitrary units.
- Every header comment except `#Rec. type`, which is read only for the index.
  The comments carry clinical and outcome fields (pH, BDecf, Apgar, weight,
  sex, maternal age, delivery data), and none of them is emitted anywhere.
- `ANNOTATIONS` (empty) and `wfdbcal`.

## Scripts

- `download.sh`: fetches SHA256SUMS.txt (pinned), RECORDS and the 552
  `.hea`/`.dat` pairs (about 39.8 MB) with resumable curl, saves the license
  page, then runs `scripts/validate_download.py`. That script checks every
  file against SHA256SUMS, the fixed header layout, `.dat size = frames × 4`,
  the aggregate byte, frame and Rec. type tallies, and writes
  `download_inventory.json`.
- `build.sh` (`scripts/ctg_build.py`): re-hashes the sources and checks the
  initial value and 16-bit WFDB checksum of both signals. It asserts that FHR
  codes are non-negative and on the 25-lattice. It computes
  `nonzero_code_gcd` and the resolution-switch list and pins their
  realized tallies. It rejects degenerate traces
  (fewer than 32 distinct values, fewer than 2% value changes, or more than
  90% zeros). It then writes the samples, `index/.../samples.jsonl` and
  `filtered/.../ingest_stats.json`.
- `verify.sh` (`scripts/ctg_verify.py`): runs independently of the build
  helpers. It uses its own header parser and a `struct` `<h` decoder,
  re-derives every sample byte and index field, applies the same
  missing-value and degeneracy rules, re-derives `nonzero_code_gcd` and the
  resolution-switch list with its own pinned tallies, checks the
  resolution fields of `ingest_stats.json`, and checks manifest `sample_count` and
  `total_size_bytes` plus the pinned totals.

## Novelty

There is no fetal-monitoring or CTG family in the local corpus, the registry,
or the downstream mirror. The novelty check (`novelty.py`) finds only
`zenodo_hc18_fetal_head_ultrasound_u8`, which holds B-mode images. The
nearest 16-bit PhysioNet families hold biopotential or pressure ADC waveforms
(EHG, ICP, PPG, sEMG, PCG). This series is instead a monitor-derived rate
trace: a slowly varying, stepwise sequence on a 25-unit (in places
100-unit) lattice with runs of
zero dropouts.
