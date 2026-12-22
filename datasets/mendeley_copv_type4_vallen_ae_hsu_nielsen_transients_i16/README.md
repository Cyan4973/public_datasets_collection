# COPV type-IV Hsu-Nielsen acoustic-emission hit transients (int16)

Raw Vallen AMSY-5 transient-recorder (TRA) waveforms from acoustic-emission
(AE) tests on a type-IV composite overwrapped pressure vessel (a hydrogen-tank
type), Mendeley Data **ndwr9vb53p v2**,
doi:[10.17632/ndwr9vb53p.2](https://doi.org/10.17632/ndwr9vb53p.2),
**CC BY 4.0**. University of Bologna and CTU Prague (Blaha, Bogomolov,
Zolfagharysarav, Testoni, Marzani).

The vessel surface was divided into 40 marked areas (A-D around the
circumference × 0-9 along the axis). About 110 Hsu-Nielsen pencil-lead breaks
(0.5 mm 2H) were made at random positions in each area. Four piezoelectric AE
sensors recorded every threshold crossing as one **hit**. The sensors were
2 × VS75-SIC (75 kHz), 1 × VS150-RIC and 1 × VS150-M (150 kHz), each with a
34 dB preamplifier. Each hit is 4096 samples at 2 MHz with a 500-sample
pretrigger and a 30.6 dB_AE threshold (Thr = 11 ADC codes). The hits are
stored in one Vallen `.tradb` file per area.

## What is collected

- One primary series, `ae_hit_voltage_adc_i16`: signed 16-bit ADC codes,
  little-endian. The scale is 1 code = 0.0030445 mV (`tr_params.TR_mV`,
  identical for all 4 channels in all 40 files).
- One sample per hit (one `tr_data` row, TRAI), 4096 values (8192 bytes).
  The path is `samples/<id>/ae_hit_voltage_adc_i16/<area>/<area>_trai<TRAI>.bin`.
- Realized scope: all 40 areas, **30,249 hits**, 123,899,904 values,
  247,799,808 bytes. Per-area counts range from 465 (B1) to 3,412 (D1).
  Channels: 2 → 12,371 hits, 4 → 6,270, 5 → 5,651, 6 → 5,957. Areas D1-D3
  have many extra channel-2 hits (low-amplitude secondary hits). They are real
  recorded hits and are kept.
- The auxiliary per-hit metadata lives only in `samples.jsonl`: area, SetID,
  TRAI, Chan, arrival time in s, pretrigger, threshold, rate, TR_mV, rail
  count, min/max and sha256.

## Decode path

1. `download.sh` range-fetches three things from the public-api whole-dataset
   zip (325,735,581 B; single-part S3 ETag = MD5 `f8f7b055…`):
   - the central directory (37,751 B);
   - one contiguous 51,278,539 B span that holds all 40 `Vallen files/*.tradb`
     deflate members, plus about 1.6 MB of interleaved `.pridb` members that
     are not used;
   - the API JSON, for licence and identity.

   The public-api URL redirects to a presigned S3 URL that expires after
   300 s, so each resumed range request re-resolves it. Pins: span SHA-256,
   central-directory SHA-256, ETag, and the per-member offset, CRC32, sizes,
   inflated SHA-256 and `tr_data` row count (`members.tsv`).
2. `build.sh` inflates the members, then opens each one with stdlib `sqlite3`
   (read-only, immutable) and reads `tr_data`. Any deviation from the
   acquisition constants is fatal:
   - DataFormat 2, Samples 4096, SampleRate 2,000,000;
   - Pretrigger 500, Thr 11, Status 32768;
   - Chan in {2,4,5,6} and consistent with `tr_params`;
   - TR_mV fixed.
3. Each `Data` BLOB is one complete mono 16-bit FLAC stream (a single
   4096-sample frame). `scripts/flacfull.py` is a copy of the repository's own
   pure-stdlib decoder from
   `datasets/ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16/scripts/flacfull.py`,
   with three relaxations for Vallen streams:
   - any frame-header rate code is accepted (Vallen writes code 9, a 44.1 kHz
     placeholder);
   - sample-size code 0 or 4 is accepted;
   - the MD5 check is skipped only when STREAMINFO MD5 is all zeros, which is
     always the case here.

   CRC-8, CRC-16, frame numbering and decoded total == 4096 are enforced.
   `scripts/selftest.py` encodes synthetic AE-like FLAC streams with every
   subframe type and checks bit-exact PCM plus the rejection of 4
   corruptions. It runs inside build.sh and verify.sh.
4. `verify.sh` works independently of build:
   - it re-inflates the members from the span and compares them with the
     extracted copies;
   - it re-reads every hit through the database's own `view_tr_data` view
     (the join with `tr_params`);
   - it re-decodes each hit and requires byte-identical sample files;
   - it checks index fields, min/max, file inventory and the manifest
     `sample_count`/`total_size_bytes`;
   - it rejects constant hits and degenerate series (fewer than 1000 distinct
     values, any value ≥ 80 %, or not all 40 areas and 4 channels).

## Observations / caveats

- **Amplitude-dependent low-bit quantization in the source.** Values with
  |x| < 64 use every LSB: the noise floor is about ±1-8 codes and half the
  values are odd. Values with |x| ≥ 4096 are never odd, and in the 512-4096
  band only about 5-20 % are odd. The stored codes therefore drop low-order bits
  at high amplitude. This is decided upstream, in the Vallen acquisition or
  its TR storage, not by this recipe: FLAC itself is lossless and the decoder
  is bit-exact on synthetic streams. The values are kept exactly as stored.
- ADC rail: one hit (C8 TRAI 288) reaches -32768. The rail count per hit is
  recorded (`rail_values`). The maximum over all hits is +32752. Most hits
  peak between about ±14 and ±10,000 codes.
- The Hsu-Nielsen lead break is an artificial, standardized AE source. The
  waveforms are nevertheless real sensor recordings, including propagation
  through the composite, reflections and sensor resonances.
- Sample boundary: the screener suggested one sample per area file (40
  samples of 2.5-14M values). This recipe emits one sample per hit instead,
  because hits are the independent natural records and already exceed the
  1,000-value median floor. Grouping by source file is not a valid reason to
  concatenate (protocol rule 8).
- Not used: `h5 files/` and `Matlab files/` (processed and filtered copies),
  `*.pridb` (hit-parameter tables) and the csv feature tables.

## Novelty

- No acoustic-emission family exists in `datasets/`, the registry or the
  pipeline ledger (`novelty.py --terms vallen hsu-nielsen ndwr9vb53p tradb`,
  `--type acoustic_emission_transient_waveform`: 0 hits).
- The nearest modalities by name are active ultrasonic A-scans
  (`dataverse_bam_ultrasonic_concrete_shear_ascan_i16`) and PCM audio.
- A pre-download Strict v2 run on a full local build gave verdict OK. The
  nearest family was `google_fonts_ofl_gvar_glyph_deltas_i16` (fdist 0.198,
  d_bf 0.27, so not a clone). Own best_bf was 4.95 with top op
  `zl.delta_int`.
