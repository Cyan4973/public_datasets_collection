# Mars 2020 RIMFAX Raw Stepped-Frequency GPR Soundings, Config 26 Traverse Mode (12.5 MHz gate, 305 steps), int16

Raw ground-penetrating-radar soundings recorded on Mars by RIMFAX (Radar
Imager for Mars' Subsurface Experiment) on the Perseverance rover, taken from
the NASA PDS Geosciences Node RIMFAX bundle (`urn:nasa:pds:mars2020_rimfax`,
collection `data_raw` v16.0). RIMFAX is a gated FMCW / stepped-frequency radar
(150-1200 MHz): each sounding is the receiver's digital number at 305 equal
frequency increments, from low to high frequency, before any inverse FFT to
the time/depth domain. Each sample is the complete science table of one EDR
product: every sounding of one drive (traverse) in one mode, in record order.

- 499 products (one sample each), sols 15-1859, 499 distinct sols
- 417,801 soundings, 127,429,305 int16 values, 254,858,610 bytes
- download: 265,340,664 bytes (499 DAT tables plus 499 PDS4 labels)

## Source and rights

- Bundle: <https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax/>
  (DOI 10.17189/1522644)
- Citation: Hamran, S.-E.; Paige, D. A. (2021), Mars 2020 RIMFAX Raw Data
  Collection (urn:nasa:pds:mars2020_rimfax:data_raw, v16.0), NASA PDS
  Geosciences Node. Instrument paper: Hamran et al. (2020), Space Sci. Rev.
  216:128, doi:10.1007/s11214-020-00740-4.
- Rights: NASA SMD open scientific data policy
  (<https://science.nasa.gov/researchers/science-data/science-information-policy/>):
  "It is Science Mission Directorate (SMD) policy, consistent with NASA and
  Federal policies, that information produced from SMD-funded scientific
  research activities be made publicly available." The products are archived
  anonymously in the NASA PDS. The bundle carries no explicit CC/PD licence
  text and no stated restriction. RIMFAX was built by FFI (Norway) as a NASA
  Mars 2020 payload; the rights basis is the NASA PDS public archive, the same
  as the accepted `nasa_pds_m2020_supercam_libs_mic_audio_i16` (LANL/CNES
  instrument) and `nasa_pds_mastcamz_raw_i16`.

## What the products are

`data_raw` holds two product types per observation (bundle readme, EDR SIS):
`EDR` = raw science data (`.DAT`, binary `Table_Binary`) and `EDM` = raw
metadata (`.CSV`). Only EDR science tables are used.

RIMFAX runs several modes ("config ids"); while driving, a group of one
sounding per nominal mode is commanded every ~10 cm (label `group_spacing`
10), and each mode's soundings of one drive go into one EDR product. Before
and after drives the rover is stationary and ~5 soundings per mode are
recorded into separate small products (`group_spacing` 0). The EDR SIS
describes the three nominal modes as Surface, Shallow and Deep, with shorter
receive windows (higher gate frequency) for the shallow modes; the labels
give only the numeric config id, so this recipe identifies the mode by its
label parameters, not by name.

Kept configuration (every keyword read from each product's own label):
`mars2020:config_id` 26, `gate_frequency` 12.5 MHz, `number_of_samples` 305,
32 sweeps per sounding, 150-1200 MHz, `sweep_time` 3.125 ms, rx/tx
attenuation 31/31 dB, `calibration` false, `receive_only` false,
`lis_soundings` 0, `group_spacing` > 0 (traverse). The table must be one
`Table_Binary` at offset 0, `record_length` 610, one group of 305
`SignedMSB2` DN fields, `records` == `number_of_soundings`, and
records x 610 == DAT size. `product_completion_status` must be
`COMPLETE_CHECKSUM_PASS`.

Excluded, by design:
- config 78 (3.1 MHz gate, 610 steps, 6.25 ms) and config 214 (735 kHz
  gate, 2,441 steps, 25 ms): different receive windows and record lengths,
  different regimes;
- config 56: same 305-step layout but tx attenuation 11 dB instead of 31 dB
  (a different amplitude scale);
- calibration, receive-only (passive) and long-integration soundings;
- stationary products (`XS*`, 5 soundings = 3,050 bytes each): tiny
  repeated soundings at one spot, a different acquisition pattern.

## Selection (`discover.sh`, metadata only)

1. Fetch the bundle MD5 manifest (MD5 of every file), the `data_raw`
   collection inventory and the 602 `sol_NNNNN/` listings (sizes).
2. Candidates: every traverse EDR table in `data_raw` (file names `XM*` with
   `EDR`), whatever its file-name config code: 2,728 products.
3. Fetch every candidate's label and keep the products matching the
   configuration above. Of the 2,728 candidates, 2,227 labels give another config id (by label: config 1 475, 214 316, 56 288, 78 228, 110 154, 240 147, 230 123, 10 108, 92 108, config 27 56 and 151 7 = calibration soundings with config-26 parameters, config 28 22 = rx/tx delay 10 ns, and smaller ones); 2 sol-997 labels say config_id 26 but carry other parameters (one 735.3 MHz gate / 2,441 steps, one tx attenuation 10 dB with calibration true) and are rejected by the parameter checks. The 499 kept products are exactly the file-name config code 1A traverse products (cross-check only), one per sol, all with group_spacing 10 and product_completion_status COMPLETE_CHECKSUM_PASS.
4. Pin, per product, the DAT and label URLs, the DAT size, both bundle MD5s,
   sol, SCLK, record count and LIDVID in `sources.tsv`, ordered by sol and
   SCLK.

This is the whole config-26 traverse population of the bundle as of release
16 (sols up to 1859), not a subset.

## Conversion

The DAT file is the bare table: `records` rows of 305 big-endian (MSB-first)
signed 16-bit DN values, no header and no padding. Rows are soundings in
acquisition order; columns are frequency increments from 150 to 1200 MHz.
`build.sh` byte-swaps each value to little-endian int16 and writes the whole
table, row-major, as one sample:
`samples/<id>/rimfax_config26_traverse_sweep_i16/<ordinal>_<product_id>.bin`.
No scaling, calibration, IFFT, cropping or concatenation.

Missing values: the format has no fill value; every value is emitted.
Quality policy (build and verify): a product with fewer than 64 distinct
values, one value above 50% of its samples, or more than half of its
soundings constant is dropped and listed in `build_summary.json`; none is
patched. Single-sounding products (305 values) are natural records and kept.

## Scripts

- `discover.sh` + `scripts/rimfax.py candidates|finalize`: produced `sources.tsv`.
- `download.sh`: fetches the pinned DATs and labels (curl, resumable), checks
  size and bundle MD5 of each file, re-checks every label against the
  configuration and the DAT size, rejects constant tables, and writes
  `downloads/<id>/download_inventory.json`.
- `build.sh` (`scripts/rimfax.py build`): local files only; writes samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/build_summary.json`.
- `verify.sh` (`scripts/verify_rimfax.py`): independent regex label reader and
  `struct` decoder; byte-compares every sample, re-checks index fields, the
  quality policy, the floors and the manifest totals.

## Notes and caveats

- Breadth (`zlsim gate` on the full 499-sample build, 2026-11-30): verdict
  OK, not redundant; own compressor ratio 1.66. The nearest feature neighbour
  is HYG star absolute magnitude (distance 0.039, below the 0.05 threshold),
  but its compressor loses 4.87% on RIMFAX (threshold 3%), so it is not
  redundant. The margin is thin and rests on the compression axis alone. Next
  neighbours: Chopin piano PCM (0.042, 17.3% loss), GrabMyo sEMG (0.062,
  23.6%), ESC-50 audio (0.070, 10.6%), SHERLOC Raman (0.084, 9.4%). Mode
  share 0.05%, no fill warning. (The 20-product pre-build spot check gave
  0.042 / 5.1%.)
- Full-build data health: values -14,915..20,693; median 19,877 distinct
  values per product; no constant or all-zero soundings; no product dropped
  by the quality rule. The largest single-value share is 0.98%, in a
  single-sounding product (3 of 305 values); the 490 multi-sounding products
  are at most 0.33%, and the 486 with 20 or more soundings at most 0.11%.
- Two onboard setup tables occur (`rfax_setups_485C82A8.bin` 262 products,
  `rfax_setups_C70E3743.bin` 237). Every label parameter of config 26 is the
  same under both. The label `decimation` flag is 1 for 325 products and 0
  for 174. The samples per sounding (305) and all radar parameters are the
  same either way; the SIS is not explicit about what the flag decimates.
  Measured on the build (products with 20 or more soundings, 171 vs 315):
  median per-product std 3,965 vs 3,933 DN, mean |frequency-step
  difference| 1,318 vs 1,307, distinct values 18.0k vs 21.5k, with
  overlapping ranges. The only visible shift is the mean |sounding-to-sounding
  difference|, 72 vs 87 DN, which fits along-track thinning. One regime, not
  two. The decimation=1 products fall in sols 248-1381; decimation=0 spans
  sols 15-1859.
- Product sizes follow drive length: 1 to 4,041 soundings (median 495).
  Nine products hold a single sounding (305 values); they are natural records
  and are kept.
- Name: the candidate id says "shallow" for the shortest receive window
  (12.5 MHz gate) of the nominal modes. The labels give no mode name, and
  config 26 may correspond to the SIS "Surface" mode, which keeps the antenna
  reflection in the receive window.
