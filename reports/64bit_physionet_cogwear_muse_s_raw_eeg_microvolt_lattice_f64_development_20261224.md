# PhysioNet CogWear Muse S raw EEG float64: development report

## Outcome

Accepted `physionet_cogwear_muse_s_raw_eeg_microvolt_lattice_f64` from the pinned PhysioNet CogWear 1.0.0 release (`consumer-grade-wearables`).

This is the second recipe built on the CogWear release. The first, `physionet_cogwear_galaxy_watch4_ppg_green_raw_u32`, emits Samsung Galaxy Watch4 wrist PPG counts from `samsung_bvp.csv`. This recipe emits the raw scalp potentials of the four dry electrodes on the InteraXon Muse S (Gen 2) consumer headband, taken from the Mind Monitor `muse_eeg.csv` exports. The two recipes share no file, device or quantity.

It is the first 64-bit EEG family in the corpus. Scalp EEG already exists at 16 bits (`eeg_physionet`, `chbmit_physionet`, ds002336) and at 32 bits (ds002778, ds004584), so the novelty is new content in a known modality.

## Source and rights

- Source: `https://physionet-open.s3.amazonaws.com/consumer-grade-wearables/consumer-grade-wearables-1.0.0.zip`. This is PhysioNet's official open-data mirror, and the `get-zip/1.0.0` link redirects to it.
- Archive bytes: 187,856,113. PhysioNet publishes no hash for the zip itself, so the recipe pins:
  - the archive size;
  - the central-directory SHA-256 `fed6b155…8b4c`;
  - an 85-row member table (compressed size, size, CRC-32, offset, SHA-256);
  - `SHA256SUMS.txt` `9d1911da…a9510`, the same file the PPG sibling pins;
  - `LICENSE.txt` `bcdfcd4f…2017`.
- License: Open Data Commons Open Database License v1.0. The landing page says "Anyone can access the files, as long as they conform to the terms of the specified license." `LICENSE.txt` in the archive is the ODbL text. ODbL requires attribution and share-alike; the README carries the notice and the citation (Grzeszczyk et al. 2023, doi:10.13026/5f6t-b637).
- Ethics: approved under AGH IRB 3/2022, and only subjects who gave written consent to public release are included (subject 19 is omitted). The data is de-identified, with numeric ids only.

## Shape and conversion

- Natural record: one `muse_eeg.csv` file, i.e. one volunteer × session × condition:
  - pilot: 10 subjects × baseline/Stroop;
  - survey gamification: 13 subjects × pre/post × baseline/Stroop/survey, as present.
- The four channels `RAW_TP9`, `RAW_AF7`, `RAW_AF8` and `RAW_TP10` are located by header name. All 85 files share one 40-column header.
- Each kept field is stored as `float(text)` with no recomputation and written as a little-endian float64 `[4, T]` channel-major matrix: all TP9 values, then AF7, AF8, TP10.
- The values are integer 12-bit ADC codes times 110/273 µV, printed with 16 significant digits:
  - 0 values fall off the lattice;
  - 80% are 0 ulp and 20% are 1 ulp from the correctly rounded lattice double, and 16k are 2–5 ulp;
  - only 0.13% survive a float32 round trip.

  Float64 is therefore the published width. The precedent is the accepted KAIST 1/40960 Pa f64 family.
- Rows with blank RAW fields are dropped from all four channels together. There are 6,917 Mind Monitor `Elements` event rows (blink, jaw clench, marker, disconnect) and 24 partially blank rows.
- Kept and reported as source material:
  - 5,928 rows with `HeadBandOn=0` (12 reconnect blocks of 494 rows, with real potentials);
  - 3,569 code-0 values;
  - 3 backward time steps shorter than 1 s;
  - about 11.5 s reconnect gaps.
- Not emitted: band powers, AUX, accelerometer, gyroscope, HSI, battery, HeadBandOn, Elements and time.

## Accepted output

- Source members validated: 85 of 85 `muse_eeg.csv` files. 1.0.0 is the only version.
- Data rows read: 4,949,517. Kept: 4,942,576.
- Exclusions: none (checks for duplicates, spliced streams, 5% window overlap and degenerate recordings).
- Primary samples: 85
- Primary values: 19,770,304
- Primary bytes: 158,162,432
- Minimum sample: 33,248 values (`survey_gamification/11/post/cognitive_load`, about 32 s)
- Median sample: 230,592 values
- Maximum sample: 423,024 values
- Aggregate decoded SHA-256: `fcebd0caafae1d362513bb6380835b5543fd89f9359ed773a06b9ffd61331f50`
- Strict v2: OK.
  - best_bf 9.68 (top op `zl.range_pack`), gap_pct +0.14.
  - Nearest family: `cloudnet_cabauw_wls200s_stare_relative_beta_spectral_width_f64` at fdist 0.3215 (d_bf 0.167, c_top3 0.170), not a clone.
  - No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Reproducibility:** I ran `verify.sh` myself. It exits 0, the selftest passes, and it reproduces the aggregate SHA-256.
- **Recipe review:**
  - `build.sh` reads only the local zip.
  - `download.sh` is anonymous curl with stall-based resume and no credentials.
  - `cogwear_muse.py` uses two independent parsers (the csv module, and manual CRLF/comma splitting with exact rational lattice classification).
- **Byte inspection:** stdlib `struct`, scripts under `/tmp/autocollect/<id>/`.
  - 6 samples × 4 channels: means 793–799 µV, sd 4.6–64 µV.
  - 111 to about 1,600 distinct codes per channel per file, codes 0–4,052.
  - 0 off-lattice values, 0.13% float32-exact, mode share at most 3.8%.
  - The channels are distinct (TP9/TP10 r=0.82, AF7/AF8 r=−0.24).
- **Independent re-parse:** I re-parsed 2 zip members with my own code and compared them with their `.bin` files: 0 mismatches over 222k and 206k values.
- **Duplicates:** none of 77,180 non-overlapping 64-value TP9 windows appears in more than one file.
- **Rights:**
  - I fetched the PhysioNet landing page myself: ODbL v1.0, open access, consent statement, only version 1.0.0.
  - `LICENSE.txt` in the zip begins with the ODbL heading.
  - Pilot id 3 has only Empatica files; I confirmed this from the zip listing.
- **Novelty:** `novelty.py --url` crashes on a tool urlparse bug unrelated to this recipe, so I used `--terms` and grep. The only CogWear match is the PPG sibling. There is no 64-bit EEG locally or downstream, and the breadth-key query returns 0 matches.
