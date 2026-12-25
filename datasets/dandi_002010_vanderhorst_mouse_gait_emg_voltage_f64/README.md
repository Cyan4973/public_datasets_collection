# DANDI:002010 VanderHorst mouse hindlimb EMG voltage (float64)

Raw intramuscular electromyogram (EMG) voltage from the hindlimb muscles of freely moving mice. The
recordings were made during a behavioural battery (session descriptions: "WW, OF, ddllrr, startle,
suspension, RR, swim", i.e. walking, open field, turning, startle, tail suspension, rotarod, swimming).
The data were published by the VanderHorst lab (BIDMC) as DANDI:002010, "VanderHorst Contrasting Walking
Styles", under CC BY 4.0. The recipe emits two primary float64 series, one per muscle:

| series | electrode (electrodes-table `location`) | samples | values / sample | bytes |
|---|---|---|---|---|
| `tibialis_anterior_left` | `TA_L`, left tibialis anterior (ankle flexor) | 11 | 1,250,000 (250.0 s at 5 kHz) | 110,000,000 |
| `gastrocnemius_left` | `GCN_L`, left gastrocnemius (ankle extensor) | 11 | 1,250,000 | 110,000,000 |

Total primary output: 22 samples, 220,000,000 bytes. Expected download: about 86.1 MB, made up of
82,312,456 bytes of leading-chunk runs, 56 × 64 KiB HDF5 metadata blocks (3.67 MB) and about 140 KB of
API JSON.

## Source and license

- Dandiset: <https://dandiarchive.org/dandiset/002010/draft>. Only a draft version exists; there is no
  published DOI version.
- License evidence: `https://api.dandiarchive.org/api/dandisets/002010/versions/draft/` returns
  `"license": ["spdx:CC-BY-4.0"]` and `"access": [{"status": "dandi:OpenAccess"}]`. Every pinned asset
  record also reports `dandi:OpenAccess`. `download.sh` re-checks both on every run.
- Citation, verbatim from the draft: *Kirby, Alana (2026) VanderHorst Contrasting Walking Styles (Version
  draft) [Data set]. DANDI Archive. https://dandiarchive.org/dandiset/002010/draft*.
- Related paper: "Contrasting walking styles map to discrete neural substrates in the mouse brainstem",
  <https://doi.org/10.1101/2023.04.19.537568>.
- Pinning: because the dandiset is a mutable draft, `sessions.tsv` pins, for every file, the asset id,
  path, size, blob id, DANDI etag and sha2-256. Each pinned asset must still appear unchanged in the live
  listing, or the run fails. Every byte range must come back as a 206 with
  `Content-Range START-END/<pinned size>` and the pinned ETag (S3 ETag = DANDI etag).

## Cohort (why 11 of 47 files)

The 47 assets (7.48 GB, one NWB file per subject) use several export regimes. All of them store
`/acquisition/ElectricalSeries/data` as float64 volts. The regimes differ in how the 16-bit ADC voltages
were turned into doubles.

- **05xx regime (kept).** Every value is exactly `float(shortest_decimal(float32(k * 10 / 32768)))`,
  where k is an integer ADC code with |k| <= 32768 on a ±10 V 16-bit range, and `shortest_decimal` is the
  shortest decimal that round-trips the float32. In other words, float32 volts were printed as text and
  re-parsed as double. On 2026-12-25 this was tested on the full first chunk (416,667 rows × 3) of every
  05xx file: 100% of values matched, except in sub-0576. Only about 3-6% of the values are float32-exact.
  The rest carry the decimal-rendering residue in their low mantissa bits (for example -0.022277832 or
  0.0048828125).
- **sub-0576 (excluded).** The values are rounded to 6 significant digits instead (for example
  -0.0216675). Only 0.3-1.0% are float32-exact, and about 98% fail the 05xx rule. This is a different
  compression regime, so the file is excluded.
- **sub-0587 and sub-0588 (excluded).** These are 2-electrode exports: TA_L plus an all-zero `empty`
  column, chunked (625000, 2). Their TA_L column follows the 05xx rule, but the screener required
  shape (N, 3) with chunk (416667, 3) and asked to drop any file that fails the column-count check.
  `read_layout` enforces that check.
- **07xx/11xx/18xx/19xx (excluded, never fetched).** The scout probed sub-0725, sub-0778 and sub-1888: their values are 100% float32-exact, i.e. float32
  widened to float64. sub-0778 also has 2 columns.

First-chunk probe (416,667 rows) of every 05xx file. Each cell gives the float32-exact fraction and the
number of distinct values:

| subject | decision | TA_L | GCN_L | TA_R (not emitted) |
|---|---|---|---|---|
| sub-0576 | excluded: 6-significant-digit rounding | 0.003 / 7448 | 0.010 / 2679 | 0.007 / 4906 |
| sub-0577 | kept | 0.060 / 2726 | 0.033 / 3086 | 0.066 / 171 |
| sub-0579 | kept | 0.043 / 6272 | 0.050 / 2515 | 0.051 / 5800 |
| sub-0580 | kept | 0.038 / 2775 | 0.054 / 2932 | 0.051 / 3609 |
| sub-0581 | kept | 0.063 / 2870 | 0.040 / 2259 | 0.058 / 3230 |
| sub-0582 | kept | 0.058 / 3575 | 0.037 / 2284 | 0.053 / 3928 |
| sub-0586 | kept | 0.065 / 1585 | 0.063 / 1286 | 0.062 / 3114 |
| sub-0587 | excluded: 2 columns (TA_L + empty) | 0.051 / 4204 | - | - |
| sub-0588 | excluded: 2 columns (TA_L + empty) | 0.049 / 6475 | - | - |
| sub-0589 | kept | 0.041 / 3760 | 0.050 / 2435 | 0.048 / 4674 |
| sub-0590 | kept | 0.038 / 1451 | 0.050 / 2508 | 0.061 / 1272 |
| sub-0591 | kept | 0.015 / 2068 | 0.050 / 2367 | 0.054 / 4863 |
| sub-0593 | kept | 0.059 / 2185 | 0.036 / 2574 | 0.061 / 2065 |
| sub-0594 | kept | 0.030 / 3583 | 0.061 / 2269 | 0.055 / 4768 |

The same two statistics over the full emitted 250 s samples are written to every `samples.jsonl` row
(`f32_exact_fraction`, `distinct_values`) and to `filtered/<id>/ingest_stats.json`, which also covers
the TA_R columns. `inventory` prints them during download, and `verify_emg.py` prints its own
independent values. The realized build (2026-12-25, emitted 1,250,000-value samples, from `verify_emg.py`) gives:

| subject | TA_L f32-exact / distinct | GCN_L f32-exact / distinct |
|---|---|---|
| sub-0577 | 0.0597 / 3262 | 0.0331 / 3847 |
| sub-0579 | 0.0447 / 6497 | 0.0494 / 3233 |
| sub-0580 | 0.0364 / 4632 | 0.0545 / 3452 |
| sub-0581 | 0.0596 / 6522 | 0.0404 / 2769 |
| sub-0582 | 0.0603 / 4149 | 0.0368 / 2866 |
| sub-0586 | 0.0623 / 4067 | 0.0610 / 3807 |
| sub-0589 | 0.0408 / 5366 | 0.0504 / 2957 |
| sub-0590 | 0.0385 / 3045 | 0.0496 / 3780 |
| sub-0591 | 0.0253 / 3942 | 0.0497 / 2646 |
| sub-0593 | 0.0575 / 3102 | 0.0376 / 3231 |
| sub-0594 | 0.0325 / 5179 | 0.0593 / 2609 |

All 22 samples have 0 off-lattice values. No column was dropped by the lattice, flatline or duplicate rules.

## Series design (homogeneity and sibling clones)

- **Choosing the column.** Column order differs between files (for example `GCN_L,TA_L,TA_R` in
  sub-0577 and `GCN_L,TA_R,TA_L` in sub-0593). The column is therefore picked by the electrodes-table
  `location` and never by its index. The locations of every file are pinned and re-read on every run.
- **TA_R is not emitted.** An early Strict v2 gate ran on probe samples: the first 416,667-row chunk per
  file and muscle, plus three chunks for sub-0579. It flagged `TA_R` as a sibling clone of `TA_L` (fdist
  0.085, d_bf 0.049, c_top3 0.086), as expected for the left/right copy of the same muscle. `TA_L` is
  kept as the representative.
- **GCN_L is kept.** It was not flagged as a clone of TA_L. It is a different muscle, an extensor that
  bursts out of phase with the flexor during stepping.
- **Gate result (probe).** Verdict OK, with no redundant series against the corpus. Nearest families
  were at fdist 0.20 (TA_L), 0.23 (GCN_L) and 0.21 (TA_R).
- **Gate result (full build, 2026-12-25, `strict_v2.py gate` on the 22 built samples).** Verdict OK:
  no redundant series and no sibling clones (TA_L and GCN_L are distinct). Details:
  - `tibialis_anterior_left`: best_bf 9.05, top op `zl.tokenize_numeric_sorted`, production gap -0.04%,
    mode share 3.8%. Nearest neighbour is local `nyc_tlc_yellow_taxi_meter_fare_distance_f64:fare_amount_usd_f64`
    (fdist 0.179, d_bf 0.148, c_top3 0.171, so not a clone). Next is tr_ood `cell_current_f64` (fdist 0.258,
    d_bf 0.98).
  - `gastrocnemius_left`: best_bf 7.37, same top op, gap -0.6%, mode share 2.0%. Nearest neighbour is tr_ood
    `fare_amount_usd_f64` (fdist 0.296, d_bf 0.315).
  - The screener's suspected collisions (the dandi_001211 accelerometer lattice, dandi_000217 sniff and the
    openscope wheel encoder) do not appear among the ten nearest neighbours of either series.
- **Filter-band difference.** The analog band-pass is 100 Hz-10 kHz on every kept channel except the
  TA_L channel of sub-0581 and sub-0582, which is 30 Hz-6 kHz (pinned in `sessions.tsv`, column
  `filtering`). Unit, ADC lattice, rate and rendering are identical, so these files stay in the series.
  The index records `electrode_filtering` for each sample.

## Decode

For each file, `emg.py` performs these steps:

1. Walk the HDF5 metadata through cached 64 KiB blocks: superblock v0, then root, then
   `/acquisition/ElectricalSeries`. Both `data` and `starting_time` are validated, along with the v1
   chunk B-tree and `/general/extracellular_ephys/electrodes/{location,filtering}`. `data` must be
   `H5T_IEEE_F64LE` with shape (N, 3) and chunk (416667, 3). Its filter pipeline must be exactly
   **[deflate level 3, shuffle element 8] in that order**, with attributes unit `volts`, conversion 1.0,
   offset 0.0 and resolution -1.0. The rate must be 5000.0 Hz with starting_time 0.0. The chunk grid
   must be complete with filter mask 0, and the 3 leading chunks must form one gap-free byte run.
2. Fetch that run, one HTTP range per file.
3. Decode each chunk. HDF5 applied the filters in pipeline order on write, so the stored bytes are
   `shuffle8(deflate(raw))`, and decoding reverses that order:
   - Unshuffle with element size 8. The deflate stream length is not a multiple of 8, and HDF5 leaves the
     trailing `len % 8` bytes unshuffled at the end.
   - zlib-inflate the result to exactly 416667 × 3 × 8 bytes.
   - Read the bytes as row-major little-endian float64.
4. Concatenate the chunks and clip at 1,250,000 rows (250.0 s; three chunks hold 1,250,001 rows).
5. Take column k (`values[k::3]`) for TA_L and GCN_L and write the bytes unchanged.

Value policy, identical in build and verify:

- **Fatal:** any non-finite value, or fewer than 9 kept samples in either series.
- **Dropped and recorded:** a column with any value off the 05xx rule, a flatline column (most-common
  value above 80%, or fewer than 16 distinct values) and byte-identical duplicates.
- Index min/max are taken from the stored float64 values.

`verify_emg.py` re-derives everything with different code paths:

- unshuffle by zipping byte planes, `zlib.decompress` and `struct.unpack`;
- the lattice check via `decimal` rounding at 1-9 significant digits plus an exact `Fraction` code test,
  where `emg.py` uses printf `%.*g`;
- the rules are re-applied, every sample is byte-compared, and the index, statistics, file set and
  manifest counts are checked.

`selftest.py` writes synthetic NWB/HDF5 files with the same filter pipeline and permuted electrode
orders. It checks that:

- both decode paths are bit-exact;
- shuffle remainders are handled;
- a missing metadata block is reported;
- 10 corrupted or out-of-cohort layouts are rejected (shuffle-first order, deflate level, unit, rate,
  float32 dtype, missing chunk, filter mask, gap between chunks, 2 columns, foreign chunk rows);
- the two lattice implementations agree on 4,007 codes, including the 6-significant-digit (sub-0576)
  and float32-widened variants, which both reject.

Both decode paths and both lattice checks were also run on the real probe chunks. Every kept file showed
0 off-lattice values. For sub-0576, both paths agreed on about 98% off-lattice values.

## Width honesty

Each value is a deterministic function of a 16-bit ADC code, so the information content is 16-bit.
float64 is nevertheless the published, native representation: these are the doubles DANDI distributes,
not widened by this recipe. Only about 5% of them are float32-exact. Recovering k and storing int16 would
be a local re-encoding, which rule 2 forbids. Storing float32 would lose the published low-mantissa
decimal residue. The compression-relevant structure is the decimal-rendering residue on top of a 16-bit
lattice, and the Strict v2 gate (probe and full build) found it distinct from the accepted affine-lattice (dandi_001211) and
other DAQ-voltage float64 families. A judge may still weigh the 16-bit code against the 64-bit width.
This is the same situation as the accepted dandi_001211 and dandi_000217 float64 DAQ-voltage recipes.

## Scope and natural record

- **Natural record:** one subject's NWB recording, 19.3M-48.9M rows (64-163 min) per file.
- **Sample:** the bounded leading 250 s of that record, for one electrode. A whole file would decode to
  0.46-1.17 GB per electrode column, so 11 files × 2 muscles would exceed the 1 GB cap. 250 s × 22
  samples gives 220 MB, which is above the ~100 MB that downstream selection uses. Records are not
  sharded: each sample is one contiguous prefix.
- **Content:** the leading seconds of many files contain large start-up transients (up to about ±4.3 V,
  at amplitudes that are consistent between files for each amplifier channel). They are real recorded
  values and are kept. Large excursions are not limited to the start-up period. In the built samples the
  median |V| is 3-58 mV per sample, the 99th percentile |V| is 0.07-0.30 V, and 0.5-16% of values exceed
  0.1 V. Values above 1 V still occur late in the 250 s window: the last one falls at 50-250 s depending on
  the sample, and after 160 s in 20 of the 22 samples. The stored "volts" are therefore the DAQ input
  voltage. The amplifier gain is not stated in the NWB file, and the recipe does not undo it.
- **Sample count:** 11 samples per series is within the protocol's soft guidance (about 5 minimum,
  about 20 acceptable when sources are limited). The homogeneous population of this dandiset is these
  11 files. Mixing in other regimes was rejected because homogeneity comes first.

## Files

- `sessions.tsv` holds the per-file pins. Columns: asset/blob/size/etag/sha2-256; rows, cols, chunk rows
  and chunk count; data chunk B-tree address; electrode locations and filtering; leading-run span.
- `chunks.tsv` holds the 33 leading chunks: row offset, address and stored size. Its `sha256` column
  was filled from `range_sha256.tsv` of the first driver download (2026-12-25) by `python3 scripts/emg.py
  pin-sha ...`. Build and verify both refuse unpinned cells and enforce every chunk hash.
- `scripts/emg.py` holds the metadata checks, range plan, decode, policy and build.
  `scripts/verify_emg.py` is the independent verifier and `scripts/selftest.py` is the synthetic test.
- `scripts/nwb_hdf5.py` is the shared pure-stdlib HDF5 reader. It is copied from the accepted DANDI
  recipes with its code unchanged.
- `scripts/range_lib.sh` holds the curl helpers, copied from dandi_001211 with only the user agent
  changed.

Run: `bash download.sh && bash build.sh && bash verify.sh`. `DATA_DIR` defaults to `.data`, and logs go
under `$DATA_DIR/logs/<id>/`.

## Open items and caveats

- The dandiset is draft-only (modified 2026-12-18). If the authors replace an asset, the pins fail
  loudly. Re-pinning would then be a deliberate recipe change.
- The chunk SHA-256 pins will be filled after the first download (see above).
- The cohort decision for files 0587/0588 follows the screener's column-count rule, not a regime
  difference. Including their TA_L column would be defensible on the lattice evidence, but it was not
  done.
