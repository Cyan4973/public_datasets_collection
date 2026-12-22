# XRISM Resolve cleaned-event ITYPE grade uint8 development

## Outcome

Accepted `heasarc_xrism_resolve_cleaned_event_itype_grade_u8`. Each sample is the onboard pulse grade ITYPE of every X-ray event in one public XRISM Resolve cleaned event list, one byte per event, in stored TIME order.

This family is distinct from the accepted `heasarc_xrism_resolve_pulse_record_adc_i16`:
- That recipe reads raw int16 pulse waveforms from a different product (`rsl_a0pxpr_uf.evt.gz`).
- This recipe reads the per-event grade from the screened science product (`rsl_p0px1000_cl.evt.gz`).

It is also distinct from the accepted `heasarc_swift_xrt_pc_unfiltered_event_grade_u8`:
- The Swift grade is a spatial CCD 3x3 split pattern, codes 0-32.
- ITYPE is a temporal resolution class set from the spacing between pulses on one TES pixel, codes 0-4 in practice.
- Strict v2 does not place the Swift family among the 10 nearest neighbours.

## Source and rights

- **Source:** HEASARC XRISM archive, `https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs/<d>/<obsid>/resolve/event_cl/xa<obsid>rsl_p0px1000_cl.evt.gz`. This is the NASA distribution of ISAS/JAXA DARTS `darts:xrism-data`.
- **Download:** 267 files, 1,678,517,669 bytes, pinned in `sources.tsv` by Content-Length and Last-Modified (2024-10-04 to 2026-12-19). A per-file SHA-256 goes to `SHA256SUMS` after semantic validation.
- **Licence:** ISAS/JAXA Data Policy, section 6. The DARTS page names ISAS/JAXA as copyright holder and links this policy as the licence. Open data "can be used free of charge, either for commercial or non-commercial purposes. They may be copied, forwarded or modified". Users credit ISAS/JAXA and state any modification. The policy follows Government of Japan Standard Terms of Use 2.0 and calls itself compatible with CC BY 4.0.
- **Modification statement:** only the ITYPE column is extracted. Values, row order and row count are unchanged. It is recorded in the README and manifest.

## Shape and conversion

- **Natural record:** one observation's complete cleaned EVENTS table.
- **Selection:**
  - 342 public `p0px1000_cl` files were listed on 2026-12-22.
  - 41 files under 0.2 MB (calibration or engineering slices with fewer than ~1000 events) are excluded.
  - 34 files over 40 MB (bright sources, 8.1 GB together, up to 1.2 GB each) are excluded.
  - All 267 remaining files are taken, sorted by obsid: dir 0: 50, 1: 29, 2: 136, 3: 47, 9: 5. Dir 4 is entirely proprietary.
- **Decode:**
  - Inflate the whole gzip; multi-member gzip is followed and truncation is fatal.
  - Walk the FITS HDUs to the single `EXTNAME='EVENTS'` PX_NORMAL BINTABLE.
  - Compute the ITYPE offset from TFORM1..n in number order. It is 45; the column widths must sum to NAXIS1 = 150, and ITYPE must be `1B` with no TZERO/TSCAL.
  - Slice `table[45::150]`. The result must hold exactly NAXIS2 values, NAXIS2 must be at least 1000, and every value must be ≤ 7.
- **No other processing:** no remap, no row filter, no reorder. uint8 is the native width.

## Accepted output

- **Series:** `xrism_resolve_itype_u8`, primary, native_numeric, uint8.
- **Size:** 267 samples, 24,640,648 values = 24,640,648 bytes.
- **Rows per sample:** min 1,812 (000153300 Abell2319_BS), median 40,307, max 624,668 (300041010 SS433). 193 distinct OBJECT names.
- **Pipeline versions (PROCVER):** 03.00 (187), 03.02 (46), 03.03 (34). Median Hp share is 0.827, 0.810 and 0.830 respectively.
- **Grade totals:** Hp 20,937,420 (85.0%), Mp 604,759, Ms 788,785, Lp 500,259, Ls 1,809,425. Codes 5-7 never occur.
- **Per-sample statistics:** modal share 0.32-0.97 (median 0.82). H0 0.23-2.10 bits (median 0.84). Order-1 conditional entropy median 0.60 bits. xz ratio 11.2x overall.
- **Strict v2: OK.**
  - Nearest is `tr_train:cms_LHE_Nglu` (fdist 0.235, d_bf 0.175, c_top3 0.187).
  - best_bf 9.21, top op `zl.sparse_num`, gap 0.0%.
  - No redundant series, sibling clones or interleave warnings.
  - The fill warning is justified because Hp is the real, design-dominant grade and not a sentinel; this follows the Swift XRT grade-0 precedent.
- **Aggregate SHA-256** of the samples concatenated in index order: `756e823354952a53c1fe4d6d630dfc9c5ccac37f1cddadc6a0308b0ec76b80e0`

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it passed: 267 samples, 24,640,648 values. It re-derives every sample independently and byte-compares it.
- **Own decoder:** I wrote one with a different header walker and ran it on 5 files (000107000, 000108000, 201036010, 300041010, 000153300).
  - Sample bytes equal the ITYPE column in all 5.
  - ITYPE agrees with the redundant ASCII `TYPE` column on every row, with 0 mismatches.
  - TFORM13 is `1B` with TLMIN 0 and TLMAX 7; the offset of 45 is correct; pixels run 0-35, with pixel 12 (the calibration pixel) absent.
- **All samples:** no exact duplicate, no shared 1000-byte prefix or suffix, no equal lengths, and no 2000-byte window of one sample inside another.
  - Order-1 entropy is more than 0.05 bits below H0 in 265 of 267 samples, so the series has real sequential structure.
  - Every file has FILTER OPEN, NAXIS1 150, offset 45 and TIME order.
- **Excluded large files:** I sized them from the builder's directory listings: 34 files, 8.1 GB. A size cap is a legitimate bound.
- **Licence:** I fetched the ISAS/JAXA policy and the DARTS dataset page myself.
- **Scripts:** I grepped them for credentials and network use. Only `download.sh` and `discover.sh` use curl.
- **Novelty:**
  - `novelty.py --url` crashes on an IPv6 URL parse error inside the tool, so I grepped by hand. No accepted recipe uses `rsl_p0px1000_cl`.
  - `--terms` matches only the XRISM i16 recipe.
  - `--type` returns 0 entries of the same type or instrument.
