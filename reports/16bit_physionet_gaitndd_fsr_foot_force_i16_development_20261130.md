# PhysioNet gaitndd FSR foot-force int16 development

## Outcome

Accepted `physionet_gaitndd_fsr_foot_force_i16`. It holds the raw force-sensitive-resistor (FSR) insole signals of the PhysioNet Gait in Neurodegenerative Disease Database 1.0.0 (Hausdorff laboratory): one left-foot and one right-foot signal for each of 64 subjects. The subjects are 15 with Parkinson's disease, 20 with Huntington's disease, 13 with ALS, and 16 healthy controls. Each subject walked for 5 minutes, sampled at 300 Hz.

This is the corpus's first in-shoe plantar force family at any width. The only gait-force relatives are the 32-bit Fukuchi lab force-plate analog families (`figshare_fukuchi_forceplate_c3d_f32` locally and `walking_forceplate_strong_channels_f32` downstream). Those come from a different instrument, use calibrated floats, and cover short force-plate captures rather than continuous 5-minute footswitch walks.

## Source and rights

- Source: `https://physionet.org/files/gaitndd/1.0.0/` (versioned release, published 2000-12-21; signal files dated 2012-11-17).
- Pinned files:
  - `SHA256SUMS.txt`: 24,712 B, SHA-256 `7c3691a5…80aa`.
  - `RECORDS`: 447 B, 64 records.
  - 64 `.hea` headers: 7,586 B.
  - 128 `.let`/`.rit` signal files: 135,000 B each.
  - Each file is pinned by size and SHA-256 and cross-checked against the release `SHA256SUMS.txt`.
- Downloaded: 17,312,745 pinned bytes plus the 139,254 B landing page.
- License: Open Data Commons Attribution License v1.0 (ODC-By 1.0). The project page states: "Anyone can access the files, as long as they conform to the terms of the specified license. License Open Data Commons Attribution License v1.0".
- Citations in the manifest:
  - Hausdorff et al., J Appl Physiol 88:2045-2053 (2000);
  - Pollard et al., PhysioNet as a global platform for biomedical research, Nature Health (2026).
- Privacy: `subject-description.txt` (demographics) is never fetched. Headers carry only signal geometry.

## Shape and conversion

- Natural record: one foot-signal file. One sample per file, 90,000 values (300 Hz × 300 s).
- Conversion: WFDB format 212, two 12-bit two's-complement samples per 3 bytes:
  - `A = b0 | (b1 & 0x0F) << 8`
  - `B = b2 | (b1 & 0xF0) << 4`
  - each is sign-extended at 2048 and written as little-endian int16.
- No gain scaling, filtering, resampling or clipping.
- Per-file checks: file size; the 16-bit WFDB checksum; the header initial value (a header -32768 is accepted for a stored -2048).
- -2048 (the WFDB invalid code, here the bottom rail of the swing baseline) is kept in place and counted per file.
- Keep rule: a file is excluded whole if more than 50% of its values are -2048, one code holds more than 50%, or it has fewer than 256 distinct codes. No file was excluded.
- Header gains: 1000 on 38 records and 3000 on 26. The original 2000-era `.hea-` headers carry the same gains, which track the study campaign. Raw code distributions and dynamics are the same in both groups, so the family is one 12-bit code regime.
- Not collected: the `.ts` derived stride tables, example figures, `.hea-` backups.

## Accepted output

- Records: 64 of 64; signal files: 128 of 128 kept, 0 excluded.
- Primary samples: 128.
- Primary values: 11,520,000.
- Primary bytes: 23,040,000.
- Sample size: 90,000 values for every sample (min = median = max).
- Code range: -2048..1103. Distinct codes per file: 1,723..2,969.
- -2048 kept: 30,704 values in 13 files (0.27%):
  - als5 right: 29.5%, its mode;
  - hunt13 right: 2.5%;
  - park14 right: 2.1%;
  - the other 10 files: the first value only.
- Largest mode shares:
  - 29.5%: als5 right, bottom rail;
  - 21.0%: control13 right, 986 at top saturation;
  - 9.5%: park11 right, 987;
  - the other 125 files: at most 3.9%.
- Per-gain medians over files (p5/p50/p95):
  - gain 1000 (76 files): -1899/-176/404;
  - gain 3000 (52 files): -1894/-85/508.
- Aggregate SHA-256 of sample bytes in index order: `e5d8fc2917d8b3e71b1e9816ba9191062d1d935c7a2df0fad9c9a168fa6bfd0f`.
- Measured breadth (zlsim): OK. Nearest family is `downstream:mola_megdr_topography_i16` at distance 0.0933.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/physionet_gaitndd_fsr_foot_force_i16`: PASS, no warnings.
- **Verify:** `bash staging/physionet_gaitndd_fsr_foot_force_i16/verify.sh`: verify ok, 128 kept, 0 excluded, 11,520,000 values, 23,040,000 bytes. It re-derives every sample with its own 24-bit-word decoder and checks index rows, statistics, manifest totals and stray files.
- **Independent decode:** a third format-212 decoder I wrote with nibble arithmetic reproduced all 128 `.bin` files byte-for-byte, and every WFDB header checksum matched.
- **Waveform plausibility:**
  - Excerpts show a swing baseline (about -1500 to -2000), then stance plateaus with heel/toe humps.
  - Mean-crossings run 125-622 per 300 s, median 261 (about one stride per second). The maximum is hunt1 right, with choreic multi-hump strides.
  - Median per-file |delta| is 4; zero-delta share is 0.044-0.378.
- **Duplicates:** hashing every non-flat 32-value window (stride 7) across all files found no window shared between any two files. There are no duplicate or shifted copies.
- **Homogeneity of gain groups:** I probed five original `.hea-` headers (56-59 B each: als1, hunt1, control1, control13, park1), which confirmed the gains are original. Per-group statistics match:
  - p95-p5 (q10/med/q90): 1941/2289/2790 vs 1902/2254/2643;
  - median |delta|: 4 vs 4;
  - distinct codes: 2515 vs 2431.
- **Rights:** I read the saved landing page text: the ODC-By 1.0 access policy and the citation instructions match the manifest.
- **Novelty:**
  - `novelty.py --url`: same host only.
  - Terms gaitndd, footswitch, plantar, insole and force-sensitive: no matches. 'fsr' hits only CrIS full spectral resolution, which is unrelated.
  - `--type/--instrument/--archive`: 0 matches for each.
  - The downstream listing has gait force only as the 32-bit force plate.
- **Width:** 12-bit ADC codes in int16 are the native WFDB digital sample type, with precedent in `mitbih_arrhythmia_physionet`. Nothing is widened.
