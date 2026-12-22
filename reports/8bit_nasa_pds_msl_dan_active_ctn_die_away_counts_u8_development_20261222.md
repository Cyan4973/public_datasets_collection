# MSL DAN active-mode CTN die-away counts uint8 development

## Outcome

Accepted `nasa_pds_msl_dan_active_ctn_die_away_counts_u8` after one repair cycle.

The family holds native per-cell neutron counts from the bare ³He counter CTN of the Dynamic Albedo of Neutrons instrument (DAN, IKI) on NASA's Curiosity rover, recorded in active mode. After each 14 MeV pulse of DAN's onboard D-T neutron generator (about 10 Hz), detected neutrons are binned into 64 log-spaced time-after-pulse bins × 16 pulse-height channels and accumulated for about 20 s per row. One sample is one active EDR product, which is one pulsing session.

This is a new quantity for the corpus. The nearest local neutron families are LEND STN1 (passive 16-channel spectra, 8-bit) and the MESSENGER NS event list (16-bit). Neither has a time-after-pulse die-away axis.

The repair added two homogeneity exclusions that the first build missed:
- `detector_levels_not_240`: 3 sol-12 HV/discriminator scans.
- `png_not_pulsing`: 3 sessions on sols 4017, 4020 and 4028 in which the generator never fired.

The repair also refreshed the documentation with measured values.

## Source and rights

- Source: NASA PDS Geosciences Node, volume `MSL-M-DAN-2-EDR-V1.0` (`msldan_0xxx`).
- Products: all 1,706 active products (PRODUCT_ID type `EAC`, sols 11–4028), with `.dat` and `.lbl`.
- Pins: each file's MD5 is pinned from `msldan_0xxx_261207.md5`, each `.dat` size from HEAD, and `DAN_EDR_ACTIV.FMT` by SHA-256 (`37c33e9f…`).
- Download: 424,797,376 bytes. All 1,706 labels report `COMPLETE_CHECKSUM_PASS`.
- License: NASA SMD Open Scientific Data Policy. Mission data are publicly released, and the files are served anonymously. This is the same basis as the accepted LEND STN1 recipe and seven accepted MSL CheMin, ChemCam and SAM recipes on the same host.
- No credentials are used and the data contain no personal data.

## Shape and conversion

Each 4240-byte PDS3 row is read as follows:
- **Values:** CTN_SPECTRUM, 1024 × MSB uint16 at offset 138, is unpacked.
- **Rows kept:** only rows with ACCUM_TIME ≥ 100. This drops the trailing stub row of each session, which has ACCUM_TIME 0 or 1 and at most 6 counts.
- **Storage:** the counts are written unchanged as uint8, shape `[rows_kept, 64, 16]`, channel fastest.
- **Width:** any value above 255 excludes the whole product. None of the kept products needed this; the only values above 255 (up to 340) occur in two 4/70-lattice scans that are already excluded.
- **Not emitted:** CETN and the header fields. Header fields only drive the exclusion rules.

A whole product is excluded on any of these, checked in this order:
1. size ≠ ROWS × 4240;
2. no kept row;
3. frame type ≠ 2;
4. time lattice (BIN_TIME, BIN_SCALING) ≠ 10/71;
5. LEVELS ≠ 240;
6. no row with NUM_NORM_PULSES ≥ 10;
7. a value above 255;
8. all zero.

Low-pulse rows inside a pulsing session are kept as natural records:
- In 1,678 products this is the single post-pulse background row at the end of the session.
- In two partial sessions (sols 1619 and 4014) the generator stopped mid-session and the remaining rows hold background counts.

## Accepted output

- Source products: 1,706. Samples: 1,689. Excluded: 17.
  - 8 `binning_not_10_71` (sol 12)
  - 3 `detector_levels_not_240` (sol 12)
  - 3 `size_not_rows_x_4240` (sols 1499, 4017, 4020)
  - 3 `png_not_pulsing` (sols 4017, 4020, 4028)
- Kept sols: 11–4014. Prefixes: 1,565 DNB and 124 DNA.
- Kept rows: 95,546. Rows per product: 62 × 1,257, 47 × 309, 17 × 99, and 32/46/60/61/92/93/8 for the rest.
- Primary values = bytes: 97,839,104 (uint8).
- Sample size: minimum 8,192 values, median 63,488, maximum 95,232.
- Global value range 0–204, 186 distinct values, 47.7% zeros.
- Per-sample zero fraction 0.20–0.66; per-sample max 60–204.
- Aggregate SHA-256 over the samples in index order: `ae6f11451062c55745be809c6a5ed59abf6bf841e5cdb4aaa299fed5057c4cd8`.
- Strict v2: OK.
  - Production: best_bf 3.62, top op `zl.sparse_num`, gap −2.75%.
  - Nearest: `tr_ood:meped_tel0_p2_codes_u8`, fdist 0.192, d_bf 0.098, c_top3 0.216.
  - Local MEPED tel0_p2: fdist 0.201, d_bf 0.029, c_top3 0.048, gap +8.0%. This is not a clone because fdist is above 0.15 and the gap difference is about 10.8 points.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Mechanics.** `gate.py` PASS with no warnings. I re-ran `verify.sh` myself and it passed; it re-derives every sample by independent byte slicing and re-applies all the rules.
- **Independent decode.** I decoded 12 samples across sols 11–4014 with `struct`. All 12 match byte for byte, and every kept row has frame type 2, LEVELS 240 and lattice 10/71.
- **Structure.** Early and late aggregates show a stable 16-channel pulse-height profile and the 64-bin die-away envelope (prompt spike, thermal hump, bin-63 pile-up). Row totals are about 1,700–3,400 counts and are not cumulative. There are 0 duplicate samples and 0 duplicate rows.
- **Exclusions.** The 6 newly excluded products are exactly the ones named in the repair. On the sol-4017 product, every row has PNG_CHARGE_TIME 0 and NUM_NORM_PULSES ≤ 1. In the two partial sessions, NUM_NORM_PULSES drops from about 197 to 1 partway through.
- **Drift.** The share of counts in time bins 2–30 falls from about 0.45 to about 0.04 over the mission as the generator ages, at constant settings and lattice. I judge this to be one regime with slow drift, and the README tabulates it.
- **Rights.** I opened the NASA SMD policy page and the volume `aareadme.txt` myself; neither states a use restriction.
- **Novelty.** `novelty.py --terms` matched only this recipe in the corpus. `--url` crashes with `Invalid IPv6 URL` from a corpus entry, so I grepped all manifests by hand for `msldan` and `msl-m-dan`. `--type`, `--instrument` and `--archive` report 0 entries with the same type or instrument line.
- **Novelty label.** The card's claim of `new_modality` is too strong. I recorded `new_quantity`, because the corpus already has planetary neutron counting (LEND STN1) but not an active die-away time axis.
