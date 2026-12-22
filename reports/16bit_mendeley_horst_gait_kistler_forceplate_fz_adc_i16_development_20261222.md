# Horst overground-walking Kistler force-plate Fz ADC int16 development

## Outcome

Accepted `mendeley_horst_gait_kistler_forceplate_fz_adc_i16`: the eight vertical (Fz1–Fz4) piezo channels of two Kistler 9287CA type-3 force plates, one sample per overground gait trial. They were recorded by a Qualisys Track Manager 2.7.808 16-bit ±10 V analog board at 1 kHz and are stored as native signed 16-bit ADC codes.

This is the first 16-bit force-platform family. It differs from the accepted `figshare_fukuchi_forceplate_c3d_f32` (another lab and dataset, full float32 force/moment matrices). It is also not a retry of the rejected `figshare_fukuchi_forceplate_c3d_i16`, which would have quantized float32 data with no integer lattice. Here every retained float32 volt value is exactly `code × 10/32768`.

## Source and rights

- Source: Mendeley Data `svx74xcrjr` v3, DOI `10.17632/svx74xcrjr.3` (Horst, Lapuschkin, Samek, Müller, Schöllhorn 2019), published 2019-06-27. Companion article: Horst et al. 2019, *Sci. Rep.* 9:2391.
- Whole-dataset zip: `svx74xcrjr-3.zip`, 717,134,623 bytes, ETag `"11ab4118f2a539ad8932ffe853cb3007-137"`. Only the first member, `Gait_rawdata_c3d.zip`, is range-fetched (bytes 0–339,154,413), plus the 361-byte central directory. The member has CRC32 `5e0cbf65` and inflates to 339,700,887 bytes. Prefix SHA-256: `c472dd371a6fa778b838c3a2954fa431053c5ed828e9e09878c699935aedaeb8`.
- Licence: CC BY 4.0, from the public API `data_licence` (short_name `CC BY 4.0`, url `http://creativecommons.org/licenses/by/4.0`). It covers the whole dataset and was re-checked live on 2026-12-22. `download.sh` re-validates it on every run.
- Subjects are coded S01–S57 only. The manifest flags gait biometric character (`contains_personal_data = true`), as the accepted Fukuchi f32 recipe does.

## Shape and conversion

- Each natural record is one `S??_????_Gait.c3d` trial (Intel, float storage).
- Fz channels come from `FORCE_PLATFORM:CHANNEL` (dims [8,2], TYPE [3,3]): positions 5–8 of each plate, which gives analog channels 5–8 and 13–16.
- Pinned per trial: processor byte 84, ANALOG:RATE 1000, POINT:RATE 250, 4 subsamples per frame, GEN_SCALE 1, OFFSET all 0, the 16-value scale vector (Fz −1017 to −1032 N/V), labels and unit `N`.
- The analog block is sample-major after the POINT:USED×4 float32 words.
- `code = v·32768/10` must equal `round(code)` exactly in float64. Output is channel-major `8 × analog_samples` little-endian int16.
- Excluded:
  - 109 static trials.
  - Fx/Fy channels, markers, TSV exports and the subject CSV.
  - The 318 gait trials of S42–S57. In these, every Fz channel equals an integer plus a constant per-trial fraction in tenths of a code (a baseline subtraction at export), so the true ADC code cannot be recovered.
- Every other non-conformance stops the build above 2%; none occurred.

## Accepted output

- Gait trials attempted: 1,142. Retained: 824, from 41 subjects (18–21 trials each).
- Excluded as `baseline_offset_export`: 318 trials (S42–S57). No other drops, no duplicates.
- Primary values: 10,102,560. Primary bytes: 20,205,120.
- Sample size: minimum 8,512, median 12,384, maximum 18,144 values.
- Codes −89..2,250, 2,300 distinct; top code share 3.42%; 33.4% of values within ±8 codes.
- Aggregate decoded SHA-256 (index order): `45a518f8cedb636bc23f7f0d927c619dd93fb82c142c005d2483fe3265ed10d3`.
- Strict v2: OK. Nearest neighbour is `tr_train:suitesparse_bcsstk18_gap` at fdist 0.258 (d_bf 0.36, c_top3 0.58). best_bf 4.08 with top operation `zl.delta_int`, gap −0.06%. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` PASS with no warnings. I ran `verify.sh` myself: OK, with byte-exact re-derivation of all 824 samples by an independent struct decoder.
- I wrote my own pure-struct C3D parameter and analog decoder (in `/tmp`):
  - S01_0002 and S30_0005 have 0 off-lattice Fz and Fx values.
  - S42_0002 and S57_0010 show constant tenth-of-a-code fractions (e.g. +0.3/+0.1/−0.1/+0.2/0/−0.1/−0.3/−0.2) with deviation ≤ 4e-5. Fx is off-lattice too, so the exclusion is justified.
  - Across all excluded trials, the fractions are spread evenly over −0.5..+0.5 in 0.1 steps.
- Layout: the sample-major decode gives mean |Δ| of 3.35 codes, against 390 for the wrong channel-major reading.
- Physical plausibility: plate Fz sum × 10/32768 × ~1025 N/V gives a median peak of 835 N (581–1213 N), about 1.25× the cohort's mean body weight. So the channels are vertical force and the code interpretation is right. Baseline noise is about 1.5 codes SD (about 3 codes for S35–S41), with smooth stance bumps, zlib 1.7–2.3.
- Rights: probed the Mendeley API live; CC BY 4.0. No credentials appear in the scripts.
- Novelty:
  - Term search and a grep for `svx74xcrjr` show no prior recipe, registry, ledger or downstream entry.
  - `novelty.py --url` crashed on an unrelated malformed URL elsewhere in the corpus, so URL novelty was checked by grep instead.
  - The only local force-plate family is Fukuchi f32. The downstream 16-bit corpus has no force-plate family.
