# Mars 2020 RIMFAX config-26 stepped-frequency GPR int16 development

## Outcome

`nasa_pds_m2020_rimfax_shallow_sweep_i16` is accepted. It collects raw Mars 2020 RIMFAX ground-penetrating-radar soundings from the NASA PDS Geosciences Node: the whole config-26 traverse population of `data_raw` v16.0 (sols up to 1859). Values are the label's native SignedMSB2 DN, stored as little-endian int16. There is one sample per EDR product, and each product holds every config-26 sounding of one drive.

This is a new source in a known radar modality, not a new modality. The corpus already holds:
- a 16-bit GPR radargram family: `zenodo_gpr_rd3_i16`;
- a 16-bit deramped FMCW radar family: `pangaea_79ng_apres3_fmcw_chirp_u16`;
- a 16-bit FMCW radar ADC family: `zenodo_m3d_iwr6843_radar_adc_i16`.

None of these is among the ten nearest zlsim neighbours of the RIMFAX bytes. The measured breadth verdict is OK.

## Source and rights

- Bundle: `urn:nasa:pds:mars2020_rimfax` (DOI 10.17189/1522644), collection `data_raw` v16.0, at https://pds-geosciences.wustl.edu/m2020/urn-nasa-pds-mars2020_rimfax/
- Collection inventory: 33,344 lines, sha256 `c9d0dc65bc434ee32215f3e9bf8e7fb9eeb0a4424f05b2abda63193edbc4cce6`. The judge re-fetched it and the hash matches the pin.
- Bundle MD5 manifest (2026-11-06): every DAT and label MD5 is pinned in `sources.tsv` (sha256 `2d7b6a58faf6ebe04e4c6086b0f9418759b6e9fadb17646d3646740f78b5c076`).
- Rights: LicenseRef-NASA-PDS. The NASA SMD science information policy says SMD-funded information is "made publicly available" and mission data are "released as soon as possible". The bundle readme and bundle label carry citation and DOI information only, with no restriction. This is the same basis as the accepted `nasa_pds_m2020_supercam_libs_mic_audio_i16` (also a foreign-partner instrument), `nasa_pds_m2020_sherloc_raman_spectra_u16` and `nasa_pds_mastcamz_raw_i16`.
- Access: anonymous HTTPS, with no credentials anywhere in the recipe.

## Shape and conversion

**Selection.** `discover.sh` read the label of each of the 2,728 traverse (XM*) EDR tables. It kept a product only when its own label gives every one of:
- config_id 26, gate 12.5 MHz, 305 samples, 32 sweeps, 150-1200 MHz, sweep time 3.125 ms;
- rx/tx attenuation 31/31 dB, zero delays;
- not calibration, not receive-only, lis_soundings 0, group_spacing > 0;
- one Table_Binary at offset 0, record_length 610, one group of 305 SignedMSB2 DN fields;
- records equal to number_of_soundings, and records × 610 equal to the DAT size;
- status COMPLETE_CHECKSUM_PASS.

That leaves 499 products, exactly the file-name code `1A` (0x1A = 26) traverse products, one per sol.

Excluded:
- configs 78 and 214 (different receive windows and record lengths);
- config 56 (different transmit attenuation);
- configs 27 and 151 (calibration soundings);
- config 28 (10 ns delays);
- two inconsistent sol-997 labels;
- EDM metadata CSVs;
- 5-sounding stationary XS products.

**Conversion.** Each DAT is a bare table of records × 305 big-endian int16 values. Build byte-swaps it to little-endian and writes it row-major (sounding, then frequency step). Nothing is scaled, transformed with an inverse FFT, cropped or concatenated. The quality rule (fewer than 64 distinct values, a value above 50%, or more than half the soundings constant) drops nothing.

**Homogeneity.** Every RIMFAX label parameter is identical across the 499 products, including the single sinetable. Only the decimation flag (325/174) and the onboard setup table (262/237) vary. For products with 20 or more soundings:
- all four flag/table groups share one per-frequency mean profile (pairwise correlation 0.9994-0.9998);
- the per-frequency std profiles are similar, with correlations of 0.84-0.98;
- frequency-step differences are about 1,300 DN and the value ranges are the same in all groups;
- the only shift is the along-track difference, 64-93 DN.

## Accepted output

- Pinned products: 499, all retained; 0 rejected by the quality rule
- Sols: 15-1859, 499 distinct
- Soundings: 417,801; soundings per product range from 1 to 4,041 (p10 84, median 495, p90 2,081)
- Primary samples: 499
- Primary values: 127,429,305
- Primary bytes: 254,858,610
- Median sample: 150,975 values
- Value range: -14,915 to 20,693; median 19,877 distinct values per product
- Largest single-value share: 0.98% (a one-sounding product); zlsim mode share 0.05%
- Download: 265,340,664 bytes (499 DATs plus 499 labels)
- zlsim on the full build: OK, own ratio 1.66
  - nearest neighbour: `hyg_star_absolute_mag_mmag_i16`, distance 0.039, loss 4.87% (limit 3%)
  - next: Chopin PCM (0.042 / 17.3%), GrabMyo sEMG (0.062 / 23.6%), ESC-50 (0.070 / 10.6%)

## Caveats

- The id says "shallow". Config 26 has the shortest receive window, so it may be the SIS "Surface" mode; the README says so. The id is an identifier only, and the manifest name says "Config 26 Traverse Mode".
- The SIS does not say what the decimation flag decimates. The bytes show one regime either way (above).
- The breadth margin rests on the compression axis: HYG is a feature neighbour, but its compressor loses 4.87%.

## Judge checks

- `gate.py staging/nasa_pds_m2020_rimfax_shallow_sweep_i16`: PASS, no warnings.
- `verify.sh` run by the judge: passed (499 verified samples, 254,858,610 bytes, 499 distinct sols, 0 rejected).
- Read `build.sh`, `verify.sh`, `scripts/rimfax.py` and `scripts/verify_rimfax.py`: build uses local files only, verify is an independent regex and struct path, and no script contains credentials.
- Decoded the DATs of samples 0, 250 and 498 with `struct '>h'`; all match the stored bytes byte for byte.
- Byte survey of all 499 samples:
  - uniform low 3 bits;
  - heavy-tailed histogram centred near 0;
  - an oscillating per-frequency mean profile, the expected frequency-domain coupling signature;
  - 0 duplicate samples and 3 exact-duplicate soundings out of 417,801.
- Label survey of all 499 labels: config parameters are constant; only decimation and setup_file vary, and the per-frequency profile correlation of 0.9994 or more shows they are one regime.
- Re-fetched the collection inventory (sha256 matches the pin): 2,728 XM EDR products, exactly 499 with code 1A on 499 sols, so the claimed whole-population scope is real.
- Rights: opened the NASA SMD policy page, the bundle `readme.txt` and `bundle_rimfax.xml` (no restriction), and compared with the license sections of three accepted Mars 2020 PDS recipes.
- Novelty:
  - `novelty.py --url/--terms/--type/--instrument/--archive/--vocabulary` run.
  - The modality exists (16-bit GPR, deramped FMCW), so `novelty_kind` is corrected from new_modality to new_source.
  - The zlsim record `zlsim_gate.20261130_134220.json` was read: verdict OK, no fill warnings.
