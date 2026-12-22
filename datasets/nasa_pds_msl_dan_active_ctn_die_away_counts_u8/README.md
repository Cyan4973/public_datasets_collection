# MSL Curiosity DAN active-mode die-away spectra: CTN counts (uint8)

Native per-cell neutron counts from the bare ³He proportional counter **CTN**
of the Dynamic Albedo of Neutrons instrument (DAN, IKI Moscow) on NASA's
Curiosity rover. Each sample comes from one **active-mode** EDR product. In an
active-mode session, DAN's onboard D-T pulsed neutron generator fires 14 MeV
neutron pulses at about 10 Hz. Neutrons coming back from the subsurface are binned
into **64 log-spaced time-after-pulse bins × 16 pulse-height channels** and
accumulated for about 20 s per row.

- Source: NASA PDS Geosciences Node, volume `MSL-M-DAN-2-EDR-V1.0`
  (`msldan_0xxx`), <https://pds-geosciences.wustl.edu/msl/msl-m-dan-2-edr-v1/msldan_0xxx/>
- License: NASA SMD Open Scientific Data Policy (public NASA PDS data; see
  `manifest.toml`)
- Scope: all 1,706 active products in the volume (PRODUCT_ID type code `EAC`;
  1,571 `DNB`, 135 `DNA`, the rover B/A compute strings), covering sols
  11–4028. Products that fail the rules below are excluded, so the kept
  samples cover sols 11–4014. 21,084 passive `EPA` products are not used.
- Download: 424,896,492 bytes in total (414 MB of `.dat` files plus about
  11 MB of labels).
- Realized output: 1,689 samples, 97,839,104 bytes of uint8 (95,546 kept
  rows; kept rows per product 62 × 1,257, 47 × 309, 17 × 99, plus a few of
  8/32/46/60/61/92/93). 17 products are excluded (listed in
  `excluded_products.jsonl`):
  - 8 with a different time lattice (4 × 14/71, 4 × 4/70), all 9-row DNA
    checkout sessions on sol 12;
  - 3 with non-standard detector settings (LEVELS 245, 160, 165), also 9-row
    DNA checkout sessions on sol 12;
  - 3 whose size is not `ROWS × 4240` (sols 1499, 4017, 4020);
  - 3 in which the generator never fired (sols 4017, 4020, 4028).

  Global max 204; 47.7% zeros.

## Format and conversion

`DAN_EDR_ACTIV.FMT` describes 4240-byte big-endian rows. The recipe uses
these fields (0-based offsets):

| field | offset | type |
|---|---|---|
| FRAME_TYPE | 90 | u8 (2 = active) |
| PNG_CHARGE_TIME | 97 | u8, ms (documentation only) |
| NUM_NORM_PULSES | 122 | >u16, generator pulses in the row (about 198 per 20 s) |
| ACCUM_TIME | 126 | >u16, 0.1 s |
| PNG_FREQUENCY | 128 | u8 (0 in every row; tallied only) |
| LEVELS | 129 | u8 (240 = HV1 low, HV2 low, both discriminators low) |
| BIN_TIME / BIN_SCALING | 130 / 131 | u8 / u8 (10 / 71) |
| PULSE_TIME / MAX_PULSES | 132 / 134 | >u16 / >u16 (tallied only) |
| CTN_SPECTRUM | 138 | 1024 × >u16 (64 time bins × 16 channels, channel fastest) |
| CETN_SPECTRUM | 2186 | 1024 × >u16 (not emitted) |

For every row with `ACCUM_TIME >= 100`, the build unpacks the 1024 CTN values
and writes them as bytes. Sample = one product, shape
`[rows_kept, 64, 16]`, stored order, raw little-endian uint8 (1 byte, so
endianness does not matter). The axis order was checked on real data: every
16-value group has the same pulse-height profile.

Width: the PDS container is 2 bytes, but the values are small counts
(realized over all 1,689 kept products: max 204, 47.7% zeros). A product
with any value > 255 is excluded, so the narrowing is lossless; in the
realized build no product was excluded for this reason (the only values above
255, max 340, occur in two 4/70-lattice products already excluded for their
binning). LEND STN1 makes the same
choice.

## Rules

- **Rows:** drop rows with `ACCUM_TIME < 100`. This removes the trailing
  stub row of each session, which has ACCUM_TIME 0 or 1 and at most 6 counts.
  Keep all other rows as stored, including partial accumulations
  (kept ACCUM_TIME range 200–346 in the full build).
- **Products** are excluded whole and listed with their reason in
  `index/<id>/excluded_products.jsonl` when any of these holds:
  - file size ≠ label `ROWS × 4240` (3 known products);
  - no kept row;
  - a kept row has `FRAME_TYPE != 2`;
  - a kept row has `(BIN_TIME, BIN_SCALING) != (10, 71)`, because a different
    time lattice is a different regime. The build fails if 10/71 is not the
    dominant configuration;
  - a kept row has `LEVELS != 240` (`detector_levels_not_240`): a different
    HV/discriminator setting shifts the pulse-height scale (in the 3 sol-12
    scans, channel 15 holds 25–31% of counts or channels 0–2 are empty);
  - no kept row has `NUM_NORM_PULSES >= 10` (`png_not_pulsing`): the generator
    never fired, so the rows are passive background in the active format. In
    the 3 such products (sols 4017, 4020, 4028), every row has
    PNG_CHARGE_TIME 0, an all-0xFF PNG HV history and NUM_NORM_PULSES ≤ 1;
  - a CTN value is > 255;
  - CTN is all zero.

  The checks run in this order, so the sol-12 time-lattice scans keep the
  binning reason.
- **Low-pulse rows are not dropped individually.** Sessions are collected
  whole. 1,740 of the 95,546 kept rows (1.8%) have NUM_NORM_PULSES < 10:
  - in 1,678 products it is exactly the last kept row, a natural post-pulse
    background row (9 products have none);
  - in the two partial sessions `dnb_541229956` (sol 1619) and
    `dnb_753854046` (sol 4014), the generator stopped mid-session. After 29
    and 33 pulsing rows respectively, the other 33 and 29 rows hold
    background-only counts. These products stay as natural records.
- `build_summary.json` tabulates the binning, LEVELS, PNG_FREQUENCY and
  PULSE_TIME/MAX_PULSES configurations, NUM_NORM_PULSES histograms, the
  global max, kept and dropped row counts, and the exclusions. Index rows
  carry per-product `levels_min/max` and `num_norm_pulses_min/max`.

## Physical notes

- **Energy labels.** `DAN_EDR_ACTIV.FMT` describes CTN as "Epithermal
  neutrons from 0.4 eV…" and CETN as "Epithermal and thermal…". That looks
  swapped relative to the DAN instrument literature. The recipe follows the
  literature: the bare CTN counts thermal and epithermal neutrons, and the
  Cd-shielded CETN counts epithermal neutrons only. The much higher CTN
  counts support this reading.
- **Pulse rate.** PNG_FREQUENCY is 0 in every row of every product. The
  about-10 Hz rate comes from the literature and from PULSE_TIME/MAX_PULSES,
  not from that field. The dominant setting is 12,000 pulses per 1,273 s;
  other sessions program 1,200–18,000 pulses at 1.06–1.13 s per 10 pulses.
  About 198 NUM_NORM_PULSES per 20 s row also fits 10 Hz.
- **Generator ageing.** The die-away component fades smoothly over the
  mission. The share of counts in time bins 2–30, measured on the realized
  samples, falls as follows:

  | sols | samples | share in time bins 2–30 |
  |---|---|---|
  | 0–499 | 277 | 0.448 |
  | 500–999 | 190 | 0.322 |
  | 1000–1499 | 171 | 0.207 |
  | 1500–1999 | 183 | 0.139 |
  | 2000–2499 | 176 | 0.125 |
  | 2500–2999 | 176 | 0.085 |
  | 3000–3499 | 259 | 0.056 |
  | 3500–3999 | 248 | 0.041 |
  | 4000–4014 | 9 | 0.027 |

  Every kept product has the same unit, detector setting (LEVELS 240),
  frame type and time lattice. Only the signal mix shifts, so this is one
  regime with a slow drift, not a mix of regimes.

## Series choice

There is one primary series, `ctn_die_away_counts_u8`. CETN (the Cd-shielded
epithermal counter, same layout) is omitted: in an early probe its mode value
0 had an 83% share, which triggers the Strict v2 fill warning.

Strict v2 on the full realized output (1,689 samples, `strict_v2.py gate`,
re-run after this repair) gives verdict `OK`, with no redundant series, sibling
clones, fill warnings or interleave warnings. CTN results: best_bf 3.62, top
op `zl.sparse_num`, production gap −2.75%. The nearest neighbours are the POES
MEPED compressed count codes:

| neighbour | fdist | d_bf | c_top3 | gap |
|---|---|---|---|---|
| `tr_ood:meped_tel0_p2_codes_u8` | 0.19 | 0.10 | 0.22 | +9.0% |
| local `ncei_poes_sem2_meped_compressed_count_codes_u8:meped_tel0_p2_codes_u8` | 0.20 | 0.03 | 0.05 | +8.0% |

Against the local MEPED series, d_bf and c_top3 are under the clone
thresholds, so the codec response is similar. The pair is still not a clone:
fdist is 0.20 against the 0.15 threshold, and the gap differs by about 10.8
points against the 3 allowed. The earlier 1,695-sample run gave best_bf 3.61
and gap −2.16%; the 17 exclusions shift the evenly spaced sample selection.

## Files

- `sources.tsv`: one row per product: sol, rel_dir, product, dat_bytes,
  dat_md5, lbl_md5. It was generated by `scripts/discover.sh` from
  `index/index.tab`, the volume MD5 list `msldan_0xxx_261207.md5`, and HEAD
  `Content-Length`.
- `download.sh`: the FMT file (SHA-256 pinned) and every `.lbl`/`.dat`,
  fetched 4 at a time by `scripts/fetch_product.sh`. Each file is checked
  against its pinned MD5 (and size, for `.dat`), and every label is checked
  semantically.
- `build.sh` → `scripts/dan_edr.py build` (pure stdlib; includes a
  synthetic-data `self-test`).
- `verify.sh` → `scripts/verify_samples.py`: an independent re-derivation by
  byte slicing (the high byte must be zero), which re-applies the exclusion
  rules and checks the index, the manifest totals, the floors and degeneracy.
