# Juno FGM perijove passes: 1-s planetocentric BX (float64)

NASA Juno fluxgate magnetometer (FGM) calibrated level-3 data at Jupiter, from
the PDS PPI data set `JNO-J-3-FGM-CAL-V1.0` (volume JNOFGM_1001,
DOI 10.17189/1519711). One sample per **"PC 1 SECOND" perijove product**
(`DATA/JUPITER/PC/PERI-NN/fgm_jno_l3_<yyyyddd>pc_pjNN_r1s_v02.sts`): the
1-second planetocentric field over the ~10-11 h window around one closest
approach to Jupiter. There are 82 such products: PJ01 and PJ03-PJ83 (PJ02 has
no product), 2016-240 .. 2026-121.

Only `BX PLANETOCENTRIC` (nT, F12.2) is emitted, as little-endian IEEE-754
float64. BY/BZ are symmetric sibling components of the same vector. The range
code and the spacecraft position are auxiliary, so none of them are emitted.

## Material

- One quantity, one instrument, one product type, one coordinate system
  (Jupiter System III planetocentric) and one cadence (1 s) across all passes.
- Inside one pass |BX| goes from a few hundred nT (outer magnetosphere) to
  1e5-1.5e6 nT near closest approach, with sign flips. Realized extremes are
  -1,494,049.75 nT (PJ49) and +650,302.69 nT. Ten passes exceed 1e6 nT,
  which is within range 6 (±16 G). The instrument auto-ranges (codes 1-6).
  The 0.01 nT decimal lattice needs up to 9 significant digits. Realized
  shares over all 3,137,909 values: 4.01% float32-exact, 27.1% with
  |BX| >= 1e4 nT, 7.1% with |BX| >= 1e5 nT.
- No fill values exist. Gaps are missing rows: a median of 10 steps > 1.5 s
  per pass, and 5 passes with more than 50 such steps (max 337, PJ20). Long
  gaps: 1,839 s (PJ71) and 7,409 s (PJ79). They are left as gaps, and their
  count and maximum step (from the integer UTC columns) are in the index.
- Realized scope: 82 samples, 3,137,909 values, 25,103,272 bytes. The label
  ROWS counts sum to the same total. Per-sample length: 8,511 (PJ81) ..
  42,165 (PJ09); median 39,204.5.
- zlsim Strict v2 gate on the full build (82 samples): verdict OK. Own
  best_bf 5.07 (top op zl.delta_int). The nearest family is Movebank stork
  GPS longitude f64 (fdist 0.111, d_bf 0.44, c_top3 0.63, not a clone).
  Next is GDR FORGE downhole WOB f64 (fdist 0.113, d_bf 0.36). The GRACE-FO
  FGM f64 family is not among the nearest neighbours.

## Files

- `sources.tsv`: the 82 pinned products: perijove, path stem, label MD5
  (from INDEX.TAB), label bytes, .sts bytes, .sts MD5 (from the label),
  ^TABLE offset, ROWS.
- `scripts/discover.sh`: how `sources.tsv` was produced (INDEX.TAB
  selection, label fetch and MD5 check, HEAD for sizes). It is not called by
  `download.sh`.
- `download.sh`: fetches the volume readme and data set catalog (evidence,
  content-checked), then the 82 label/.sts pairs. Each file is pinned by size
  and MD5, and the label must agree with the pin. The table is decoded once
  as a payload check. The download is resumable and uses stall-based limits.
  Expected total: about 407 MB (405,524,064 .sts bytes + 1,327,360 label
  bytes + ~40 KB evidence).
- `scripts/fgm.py`: label validation (planetocentric statement, `-pc`
  CMD_LINE, BX column layout, geometry) and row decoding (129-byte CR LF rows,
  14 tokens, F12.2 lattice, strictly increasing time). It is shared by
  `download.sh` and `build.py`.
- `build.sh` / `scripts/build.py`: write one `.f64` per product, plus
  `samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh` / `scripts/verify.py`: an independent re-derivation with its own
  label reader. It slices by START_BYTE and orders time by the integer UTC
  columns. Every stored double must format back to the exact source text.
  It also re-checks the index fields, degeneracy, the floors and the manifest
  totals.

## Caveats

- The attached `.sts` header names the vector `OB_B` / `OUTBOARD_B_J2000`.
  This is a template quirk. The detached label (column names, DESCRIPTION
  "expressed in Planetocentric coordinates", and the `-pc` processing switch)
  is authoritative, and the recipe checks all three.
- The 1-s products are a MAG-team downsampling of the ~64 Hz data. They are a
  pinned PDS product, not a local resampling. The full-rate files
  (260-340 MB each) are deliberately not fetched.
- Partial passes, kept as published (one product = one sample, no
  selection on content):
  - PJ81 (2026-056) has only 8,511 rows (~2.4 h). It misses closest
    approach: |BX| stays between 1,281 and 2,000 nT, with 6,275 distinct
    values.
  - PJ79 has a 7,409 s gap that covers closest approach (max |BX| 44,190 nT).
  - PJ71 is short: 16,110 rows.
- The decimal-day column is occasionally inconsistent with the integer UTC
  stamp. In PJ25 row 12988 it is ~21 s ahead. Build and verify therefore
  both take time order and gaps from the integer `yr doy hh mm ss ms`
  columns. The BX values are not affected.
- INDEX.TAB grows with each delivery. Later perijoves are not picked up
  unless `scripts/discover.sh` is re-run and the pins are updated.

License: CC0 1.0 under the NASA science data license for NASA-led missions
(https://science.data.nasa.gov/about/license). No restrictive notice appears
in the volume.
