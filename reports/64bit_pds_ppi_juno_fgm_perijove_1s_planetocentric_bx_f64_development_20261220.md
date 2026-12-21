# Juno FGM perijove 1-second planetocentric BX float64 development

## Outcome

Accepted `pds_ppi_juno_fgm_perijove_1s_planetocentric_bx_f64` from the NASA PDS
Planetary Plasma Interactions node data set `JNO-J-3-FGM-CAL-V1.0` (volume
JNOFGM_1001, DOI 10.17189/1519711).

This is the first Jupiter magnetometer family in the corpus. The
orbital-magnetometer modality already exists at 64 bits as
`gfz_gracefo_fgm_acal_bnec_f64` (Earth orbit, B_NEC, about 2e4–5e4 nT) and at
16 bits as `nasa_pds_messenger_mag_edr_raw_counts_i16`. The novelty kind is
therefore new content in a known modality. The byte-level breadth gate still
rates it OK: within one pass Juno sweeps the field over 3–4 decades (from about
1e2 nT to 1.5e6 nT), with sign flips and instrument auto-ranging, on a 0.01 nT
decimal lattice.

## Source and rights

- Source: `https://pds-ppi.igpp.ucla.edu/data/JNO-J-3-FGM-CAL-V1.0/`, products
  `DATA/JUPITER/PC/PERI-NN/fgm_jno_l3_<yyyyddd>pc_pjNN_r1s_v02.{lbl,sts}`
- Selection: every INDEX.TAB row with STANDARD_DATA_PRODUCT_ID `PC 1 SECOND`
  and a `_pjNN_r1s_` file name. That gives 82 products, PERI-01 (2016-240) to
  PERI-83 (2026-121); PJ02 has no product. The selection is frozen in
  `sources.tsv`.
- Pinning: each label is pinned by size and by the MD5 from INDEX.TAB. Each
  .sts is pinned by size (header + ROWS × 129) and by the label's
  MD5_CHECKSUM.
- Download: 406,913,074 bytes (405,524,064 .sts bytes + 1,327,360 label
  bytes + about 40 KB of evidence). The ~64 Hz full-rate products are never
  fetched.
- License: CC0 1.0 under the NASA science data license. The page
  `https://science.data.nasa.gov/about/license` states that data from
  NASA-led missions, including observations and calibration data, are CC0
  unless marked with a restrictive notice. Juno is a NASA New Frontiers
  mission and its MAG instrument was built by NASA GSFC. AAREADME.TXT only
  encourages acknowledgement, and neither the catalog nor any label carries a
  restrictive notice.

## Shape and conversion

- Natural record: one PDS 'PC 1 SECOND' perijove product, covering about 10–11
  hours of 1-second field data around one closest approach.
- Field: the label column `BX PLANETOCENTRIC` (column 3, START_BYTE 40,
  12 bytes, F12.2, NT). Each value is decoded with `float()` to the nearest
  IEEE-754 binary64 and written little-endian.
- Rows: all rows are kept, in file order, with no trimming, resampling or
  concatenation.
- Not emitted: BY, BZ, the instrument range code and the spacecraft position.
  Range-code counts are recorded in the index as metadata only.
- Missing values: the product has no fill or sentinel values. Data gaps are
  absent rows and stay as gaps. Gap counts and the maximum step, both computed
  from the integer UTC columns, are in the index.
- Timing: the decimal-day column is not used, because it is occasionally
  inconsistent with the UTC stamp (PJ25 row 12988 is about 21 s ahead).
- Partial passes are kept as published:
  - PJ81 has 8,511 rows and misses closest approach.
  - PJ79 has a 7,409 s gap over closest approach.
  - PJ71 has 16,110 rows.

## Accepted output

- Primary samples: 82
- Primary values: 3,137,909
- Primary bytes: 25,103,272
- Minimum sample: 8,511 values (PJ81)
- Median sample: 39,204.5 values
- Maximum sample: 42,165 values (PJ09)
- Value range: −1,494,049.75 nT (PJ49) to +650,302.69 nT (PJ46); ten passes
  go beyond −1e6 nT
- float32-exact share: 4.01%; 27.1% of values have |BX| ≥ 1e4 nT and 7.1% have
  |BX| ≥ 1e5 nT
- Strict v2 breadth: verdict OK. Own best_bf is 5.07 (top op `zl.delta_int`)
  and the gap is −1.65%. The nearest family is
  `movebank_lifetrack_white_stork_eobs_gps_lonlat_f64` at fdist 0.1105,
  d_bf 0.439 and c_top3 0.634, not a clone. No redundant series, sibling
  clones, fill warnings or interleave warnings were reported.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I re-ran it and it passes (82 samples, 3,137,909 values,
  25,103,272 bytes, float32-exact share 0.0401). build.sh and build.py read
  only local files and make no network calls.
- **Source layout:** a raw .sts header and rows, plus the PJ04 label, match
  the declared column layout and the planetocentric DESCRIPTION. The `-pc`
  CMD_LINE appears in both the label and the attached header.
- **Bytes:** a struct-based scan of 10 samples shows smooth 1 s traces:
  - median |Δ| is 0.4–1.9 nT and the zero-delta share is under 1%;
  - all values sit on the 0.01 lattice and distinct share is 93–98%.
- **Extremes and possible sentinels:** the minima beyond −1e6 nT sit inside
  smooth extrema. The values −9999.99, 19999.84 and −99999.99 lie on smooth
  ramps, so they are genuine measurements rather than sentinels.
- **Independent decode:** my own parse of PJ41 and PJ81 matches the stored
  doubles exactly, and BX differs from BY and BZ.
- **Per-sample index:** I listed time spans, min/max and gaps for all 82
  samples. Every product is a distinct perijove.
- **Rights:** I fetched the NASA licence page myself. I also checked
  AAREADME.TXT, the catalog and every label for restrictive notices, and
  grepped the scripts for credentials; none were found.
- **Novelty:** `novelty.py` crashes on a malformed stored corpus URL, so I ran
  it through a /tmp wrapper. It finds no Juno magnetometer family locally or
  downstream. Its vocabulary and breadth-key check shows orbital_magnetometer
  holds only GRACE-FO FGM f64 and MESSENGER MAG i16, with no shared instrument
  line or archive collection.

## Possible future extension

BY and BZ were dropped without measuring them, on the grounds that they are
symmetric siblings of BX. A later recipe could test BZ (the spin-axis
component) with the Strict v2 gate. This is not needed for this acceptance.
