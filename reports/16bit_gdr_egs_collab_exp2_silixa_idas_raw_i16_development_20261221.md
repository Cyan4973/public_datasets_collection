# EGS Collab Experiment 2 Silixa iDAS raw int16 development

## Outcome

Accepted `gdr_egs_collab_exp2_silixa_idas_raw_i16`. It holds native signed 16-bit distributed acoustic sensing (DAS) output from the Silixa iDAS interrogator that monitored EGS Collab Experiment 2 at SURF (4100 level, Lead SD). One sample is one complete 30 s TDMS acquisition file.

This is the corpus's first DAS family at 16 bits. It is not a new modality: DAS already exists at 32 bits as `zenodo_spica_urban_das_f32`. That recipe is a different source: nine float32 MiniSEED virtual-station traces from an urban telecom fibre. This recipe keeps the full raw interrogator array (960 gauge-smoothed channels per time step) as the instrument's integer codes. Strict v2 measured it as OK. The nearest family is `tr_ood:chopin_solo_piano_pcm_s16_stereo`, at fdist 0.2586 and d_bf 0.298.

## Source and rights

- Source: DOE Geothermal Data Repository submission 1606, "EGS Collab Experiment 2: Distributed Fiber Optic Acoustic Data (DAS)" (Rodriguez Tribaldos & Hopp, 2024), <https://gdr.openei.org/submissions/1606>
- Data: `s3://gdr-data-lake/egs_collab/experiment_2/DAS/iDAS/` (AWS Open Data), fetched anonymously over HTTPS
- Pinned objects: 30 keys in `sources.tsv`, each 28,853,248 bytes, with S3 multipart ETags (4 x 8 MiB parts), LastModified 2024-04-25/26; SHA-256 recorded at download
- Download: 865,597,440 bytes
- License: CC BY 4.0. The submission is marked "Publicly accessible" and its License badge links to creativecommons.org/licenses/by/4.0/. The site footer reads "Content is available under Creative Commons Attribution 4.0 unless otherwise noted". The page names the Silixa iDAS unit and the S3 prefix used.

Excluded: `Terra15/` (float velocity HDF5), `Optasense/` (different interrogator and rate), `iDAS/preConfigMarch19/`, and truncated restart files.

## Shape and conversion

Each file holds one TDMS 2.0 segment (version 4713, ToC 0x2E, interleaved) with 962 objects: root, `/'Measurement'`, and channels `'0'..'959'`. Every channel is `tdsTypeI16`, dim 1, with 546 values per chunk. The header is 53,248 bytes and the raw data is 28,800,000 bytes. The raw size is 27.47 chunks, not a whole number, so the row count is taken from the raw size: 15,000 rows. Files from the 2022-05-17/18 epoch carry the TDMS incomplete-segment marker. They are read to EOF and must still hold exactly 15,000 rows.

Every file is checked against one fixed set of root properties: Differential output, 500 Hz, MeasureLength 960 m, GaugeLength 10 m, 1 m spacing, Unit Calibration 116 nm, Receiver Gain 73;73;73, Norm Offset -7500, Time Decimation 20, Start Distance -215.63 m, iDAS 2.6.1.4. Any drift is fatal.

The raw region is written unchanged as little-endian int16, with `value[t*960 + c]` = time step `t`, channel `c`. Nothing is scaled, transposed, dropped or tiled. Physical units are undocumented upstream, so the series is declared as native interrogator codes.

Selection: 30 target dates spread across 2022-03-21..2022-09-07, alternating 06:00 and 18:00 UTC (local midnight and noon). For each target, the first complete file at or after the target time is taken; the rule skips forward through acquisition gaps, which put two files on 2022-07-27. The selection covers all four acquisition epochs (`.964`, `.148`, `.669`, `.849`).

## Accepted output

- Primary series: `idas_differential_i16` (int, 16-bit, little-endian, native_numeric)
- Samples: 30
- Values: 432,000,000
- Bytes: 864,000,000
- Values per sample: 14,400,000 (15,000 x 960), so median = min = max
- Global minimum: -25,736 (in every sample, rare: 12 occurrences in the 2022-03-21 sample)
- Per-sample maximum: 20,873–25,380
- Distinct values per sample: 30,792–35,150
- Top value: 0, filling 0.83%–1.12% of each sample
- Channel std per sample: min 11.0–20.0, median 26.7–34.7, max 4,737–9,104
- Strict v2: best_bf 2.0102, top op `zl.delta_int`, gap_pct 0.0, nearest fdist 0.2586. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` passed with no warnings. I ran `verify.sh` myself: exit 0, 30 samples, 864,000,000 bytes.
- **Independent byte check.** I parsed the TDMS lead-in myself with `struct`, without the recipe's reader, for 20220321, 20220517 (incomplete-lead-in marker) and 20220906. In each, ToC is 0x2E, raw offset is 53,220, and the 28,800,000-byte region to EOF equals the sample bytes.
- **Value lattice.** In the 20220321 sample every integer in ±5000 is present, so these are not widened codes. 66.6% of values lie within ±100 and 4% beyond ±5000. The odd-value fraction is 0.509.
- **Channel structure.** Adjacent-channel correlation is about 0.92–1.00, as expected for a 10 m gauge sampled every 1 m. Quiet channels have time lag-1 correlation of about -0.4 to -0.55, as expected for differential output, and some channels carry low-frequency signal (lag-1 +0.5 to +0.7). Channels 0–120 (negative distance, lead-in) and 880–959 (fibre end) are white in time but gauge-smoothed in space, with std of about 2–4.5k. That is native DAS lead-in output, not padding.
- **Homogeneity.** The 40-channel-block std profile is the same in all 30 files across all four epochs, and zlib-6 ratios are 1.46–1.50. I dumped the root properties of two files and they match the enforced configuration.
- **Rights.** I opened the GDR 1606 page myself and confirmed the CC BY 4.0 badge, the "Publicly accessible" status, the iDAS mention and the S3 prefix. The scripts contain no credentials. The samples hold no personal data; the instrument hostname and serial properties are not emitted.
- **Novelty.** `novelty.py --terms` found no match beyond 'midas' substrings and the rejected Experiment 1 CASSM f32 recipe. `--url` crashes with "Invalid IPv6 URL" (a tool bug), so I grepped manifests instead: no other recipe uses gdr-data-lake, egs_collab or submission 1606. `--type`, `--instrument` and `--archive` all return 0, and `--list-width 16` shows no 16-bit DAS locally or downstream.
- **Volume.** 99.8% of the downloaded bytes are kept. 30 records is close to the 34-file limit that the 1 GB cap allows for 28.8 MB records.
