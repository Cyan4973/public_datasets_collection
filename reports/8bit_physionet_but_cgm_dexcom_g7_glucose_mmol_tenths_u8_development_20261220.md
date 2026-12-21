# BUT CGM Dexcom G7 interstitial glucose uint8 development

## Outcome

I accepted `physionet_but_cgm_dexcom_g7_glucose_mmol_tenths_u8` from the PhysioNet BUT CGM database, version 1.0.0.

It is the corpus's first continuous-glucose-monitoring family at any width. It holds Dexcom G7 interstitial glucose readings at a 5-minute cadence, collected from healthy, mostly physically active adults in free living. Each upstream measurement period that has a CGM file becomes one natural sample.

## Source and rights

- Source: https://physionet.org/files/but-cgm/1.0.0/ (project page https://physionet.org/content/but-cgm/1.0.0/, DOI 10.13026/hv8f-3w60)
- Access: open. The page says "Anyone can access the files, as long as they conform to the terms of the specified license." There is no data use agreement and no credentialing.
- License: Creative Commons Attribution 4.0 International. The project page states it, and the release root ships `LICENSE.txt`, the full CC BY 4.0 legal code (sha256 `9a78e7f22742dde9f66ae235ec793ba2212019dc4d0ced75c4da09ced0b35fb2`, pinned and checked).
- Pinned metadata:
  - `SHA256SUMS.txt` (240,780 B, sha256 `e340391f…a86c1`)
  - `data_completness.csv` (2,504 B, sha256 `fc7e5af5…ce14f`)
- Pinned CGM files: the 63 `<id>_CGM.csv` files, 4,413,185 B in total, each pinned by size, sha256 and row count in `sources.tsv`. Each sha256 equals the upstream `SHA256SUMS.txt` entry.
- Safety: upstream de-identified the data. Dates are shifted into 2100–2199 by a whole-week offset specific to each participant, and participants are known only by numeric IDs. The study had IRB approval (EK:1/2025) and written informed consent. Only the glucose column is emitted. Timestamps are used only for ordering and validation.

## Shape and conversion

- **Folder selection.** The release has 65 measurement folders, `<subject:3><period:3>`. Folders 150001 and 158001 have no CGM file; the completeness table marks them CGM=0, and SHA256SUMS.txt has no file for either. The recipe cross-checks the folder set three ways: the root listing, SHA256SUMS.txt and the completeness table.
- **Samples.** Every remaining folder's `<id>_CGM.csv` is one sample, 63 in all. This includes the repeat periods 154001–154004 and 155001–155003.
- **Parsing.** The header must be exactly `Timestamp;Glycemia`. A BOM and either CRLF or LF are accepted. Each row must have two `;`-separated fields and a value with exactly one decimal.
- **Value code.** `code = int(integer part)*10 + int(tenths)`, computed exactly on the text. This is the decimal fixed-point x10 of the device-reported 0.1 mmol/L value. It is declared `derived_operational_numeric` (it is not raw sensor current). The Dexcom G7 reporting range of 2.2–22.2 mmol/L maps to codes 22–222, so it always fits uint8.
- **Fatal conditions.** Low, High or blank tokens, values outside 22..222, wrong field counts and duplicate timestamps all stop the build. Release 1.0.0 contains none of them.
- **Order and gaps.** Rows are stable-sorted by timestamp; the source is already strictly increasing. There is no interpolation or gap filling. The 1,568 gaps over 330 s just shorten the stream; 1,103 of them are 11 minutes or less and 10 exceed 6 hours.
- **Off-cadence rows.** 77 intervals under 270 s (0.04%) are upstream's own rows: an off-lattice reading, then a regular reading, then a re-read a few seconds later, probably calibration-related. They are kept exactly as published.

## Accepted output

- Measurement folders listed: 65; with CGM: 63; participants represented: 58
- Primary samples: 63
- Primary values: 176,539
- Primary bytes: 176,539 (uint8)
- Sample size in values: minimum 1,239 (151001), median 2,866, maximum 3,815 (149001)
- Code range realized: 22–170, i.e. 2.2–17.0 mmol/L
- Percentiles (1st / 50th / 99th): 33 / 58 / 95
- Distinct codes: 128; mode share: 4.4%
- Aggregate decoded SHA-256 (samples concatenated in index order): `e2bc29eccdd38d2f85617c0747139625395fc395fce467bff29fa83326ef96b9`
- Strict v2: OK, best_bf 1.95, top op `zl.delta_int`. The nearest family is local `safecast_bgeigie_nano_cpm_u8` (fdist 0.267, d_bf 0.175, c_top3 0.187), which is not a clone. There are no redundant-series, sibling-clone, fill or interleave flags.

## Judge checks

- **gate.py.** I ran `python3 tools/autocollect/gate.py staging/physionet_but_cgm_dexcom_g7_glucose_mmol_tenths_u8`: PASS, no warnings.
- **verify.sh.** I ran `bash staging/.../verify.sh`: `verify ok samples=63 values=176539 bytes=176539 median=2866`. I confirmed that build.sh and verify.sh read only `.data/` and that all network I/O is curl in download.sh. There are no credentials in any script.
- **Bytes.** I read all 63 `.bin` files with stdlib Python:
  - Per-sample means are 52–64 codes and H0 is 4.7–5.5 bits.
  - Consecutive repeats are 16–35% of steps and the maximum step is 31 codes.
  - Raw `155001_CGM.csv` rows match the bytes (5.5 → 55, …).
  - A 40-byte run index found no content shared between any two samples.
- **Gaps.** I checked the gap distribution and the off-cadence rows directly from the source CSVs.
- **Rights.** I fetched the PhysioNet project page and confirmed the CC BY 4.0 licence line, the open-access policy, the de-identification statement and the ethics statement. I checked that `LICENSE.txt` begins with the CC BY 4.0 legal code.
- **Novelty.**
  - `novelty.py --url physionet.org/files/but-cgm --terms glucose glycemia glycaemia dexcom but-cgm cgm diabetes` returns no matches outside this candidate. The only other hit is an unrelated DCGM GPU recipe.
  - `--vocabulary` has no glucose or CGM type.
  - `--type continuous_glucose_monitoring --instrument dexcom_g7_cgm_upper_arm_5min_mmol_l_tenths --archive physionet:but-cgm` returns 0/0/0.
- **Representation.** The x10 code follows the same pattern as the accepted `physionet_tappy_keystroke_hold_time_u16`, which converts 'dddd.d' text exactly. It is unlike the screened-out GFZ Kp x3 case, which was a float remap of a single global series.
- **Volume.** At 177 KB this is a small family, but it is the entire release: 63 natural records from 58 people, a median of 2,866 values each. Both protocol floors are cleared. Comparable accepted whole-population precedents are `uci_parking_birmingham_occupancy_i16` (71 KB), `physionet_mitbih_annotation_codes_u8` (112 KB) and `zenodo_lora24_indoor_rssi_i8` (215 KB).
