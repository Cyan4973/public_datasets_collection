# COPV type-IV Hsu-Nielsen acoustic-emission hit transients int16 development

## Outcome

Accepted `mendeley_copv_type4_vallen_ae_hsu_nielsen_transients_i16`. The recipe keeps every acoustic-emission hit that a Vallen AMSY-5 transient recorder captured during Hsu-Nielsen pencil-lead-break tests over 40 marked areas of a type-IV composite overwrapped pressure vessel. The values are native signed 16-bit ADC codes, with one sample per hit.

This is the first passive acoustic-emission family in the corpus at any width. Related triggered piezoelectric waveforms already exist: active ultrasonic A-scans (`dataverse_bam_ultrasonic_concrete_shear_ascan_i16`), impact-echo waveforms (i8) and partial-discharge signals (i8). So the novelty is a new quantity, not a new modality.

## Source and rights

- Source: Mendeley Data ndwr9vb53p v2, doi:10.17632/ndwr9vb53p.2 (Blaha, Bogomolov, Zolfagharysarav, Testoni, Marzani; University of Bologna), published 2026-11-19.
- Access: the anonymous public-api whole-dataset zip, 325,735,581 bytes, S3 ETag `f8f7b055bcb7cf8a180ecf6b41a076cd`. Only byte ranges are fetched:
  - the central directory: 37,751 B, SHA-256 `bf5f04ca…bac2`;
  - one span of 51,278,539 B, SHA-256 `fe97e517…edee`, holding all 40 `Vallen files/<area>.tradb` deflate members.
- Pins: per-member offset, CRC32, sizes, inflated SHA-256 and tr_data row count are in `members.tsv`.
- Not fetched: the h5/mat "processed and filtered" copies and the csv feature tables.
- License: CC BY 4.0. The API record's `data_licence` gives short_name 'CC BY 4.0', url creativecommons.org/licenses/by/4.0, and covers the whole dataset, whose description names the Vallen files as the raw AE data. download.sh re-checks this field on every run.

## Shape and conversion

- Natural record: one `tr_data` row (TRAI) of a Vallen `.tradb` SQLite file, i.e. one threshold-triggered single-channel hit.
- Hit format: 4,096 samples at 2 MHz with a 500-sample pretrigger, Thr 11 codes, Status 32768.
- Decoding: each `Data` BLOB (DataFormat 2) is a complete mono 16-bit FLAC stream. It is decoded by the repository's `flacfull.py`, copied from `ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16`, with three documented relaxations:
  - any frame rate code is accepted (Vallen writes a 44.1 kHz placeholder);
  - size code 0 or 4 is accepted;
  - the MD5 check is skipped only when the STREAMINFO MD5 is all zeros.
- Integrity checks kept: CRC-8, CRC-16, frame numbering and decoded total == 4,096.
- Output: int16 little-endian, unscaled. 1 code = `TR_mV` 0.003044528653845191 mV, identical for every tr_params row in all 40 files.
- Fatal checks: any deviation in DataFormat, Samples, SampleRate, Pretrigger, Thr, Status, Chan/ParamID or TR_mV stops the build.
- Auxiliary per-hit metadata, kept only in samples.jsonl: area, SetID, TRAI, channel, time, pretrigger, threshold, rate, TR_mV, rail count, min/max and sha256.

## Accepted output

- Primary series: `ae_hit_voltage_adc_i16` (int16, little-endian, native_numeric)
- Areas: 40 (A0–D9); hits per area range from 465 (B1) to 3,412 (D1)
- Samples: 30,249 (one per hit; nothing dropped)
- Channels: ch2 12,371 / ch4 6,270 / ch5 5,651 / ch6 5,957
- Values: 123,899,904; bytes: 247,799,808; every sample is 4,096 values (8,192 B)
- Range: −32,768 … 32,752; 6,891 distinct values; most common value (0) 19.52%
- Hits touching the ADC rail: 1 (C8 TRAI 288)
- Peak |code| per hit: p5 12, median 61, p95 2,428
- Download: 51.3 MB; build time about 2 min; verify time about 2 min
- Strict v2: OK. Nearest family is local `google_fonts_ofl_gvar_glyph_deltas_i16` x-deltas (fdist 0.198, d_bf 0.27, c_top3 0.27). best_bf 4.95, top op `zl.delta_int`, gap_pct 0.01. No redundant-series, sibling, fill or interleave flags.

Caveats carried in the README:
- Quantization depends on amplitude within each hit, and the source stores it that way. Pretrigger noise uses every LSB, values with |x| ≥ 4,096 are always multiples of 8, and about half of the 512–4,096 values are.
- Areas D1–D3 contain about 6,000 extra low-amplitude channel-2 hits (median peak 13 codes). They are kept as recorded.
- Hsu-Nielsen breaks are a standardized artificial source, but the recorded waveforms are real sensor data.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `verify.sh` run by the judge: exit 0, `verified_samples` 30,249, all byte-identical to fresh re-decodes, and the manifest counts match.
- Independent decoder: I wrote 140 BLOBs to `/tmp` and decoded them with ffmpeg (`-f s16le`). All 140 matched the recipe's sample files byte for byte. The set was 120 random hits, the rail hit C8/288 and the 20 highest-amplitude hits.
- Diff of `flacfull.py` against the accepted ia_hamilton copy: only the three relaxations plus the PCM return are changed.
- Byte statistics with `array('h')` on 1,500 random hits: noise floor dominated by 0 / ±1 / ±2 (64.9%), decaying bursts after sample 500, and the amplitude-dependent low-bit pattern confirmed per hit. No duplicate sha256 across all hits.
- Units: Thr 11 codes × 3.0445 µV = 33.5 µV, matching the documented 30.6 dB_AE threshold. Full scale is about 99.8 mV, about 100 dB_AE.
- Rights: read `data_licence` in the downloaded API JSON myself; CC BY 4.0 covers the Vallen files.
- Network use: build.sh and verify.sh use only local `.data` files and have no network calls. download.sh uses curl only and contains no credentials.
- Novelty:
  - term and type/instrument/archive queries found nothing outside this candidate;
  - `novelty.py --url` crashes on an existing URL (a tool bug), so I grepped `datasets/` and `attempts/` for `ndwr9vb53p`, `vallen` and `acoustic emission`: no hits;
  - the vocabulary has no AE type.
