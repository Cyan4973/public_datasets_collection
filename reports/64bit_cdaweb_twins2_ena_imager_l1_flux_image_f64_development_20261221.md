# TWINS-2 L1 ENA imager `twins_image` float64 development

## Outcome

Accepted `cdaweb_twins2_ena_imager_l1_flux_image_f64` after one repair cycle.

The family is the first energetic-neutral-atom (ENA) imaging material in the corpus. It holds remotely imaged differential H-ENA flux of Earth's ring current and plasma sheet, from the TWINS-2 time-of-flight neutral-atom spectrometer in Molniya orbit. The nearest existing families are in-situ particle fluxes (`cdaweb_mms1_hpca_brst_hplus_flux_f64`, `cdaweb_rbspa_rbspice_tofxe_proton_flux_f64`), so this is a new quantity in a known zero-inflated float64 flux regime, not a new modality. Strict v2 measured verdict OK.

The repair cycle made four changes:
- It applied the file's own `VALIDMAX = 1e4`, which dropped 4 single-pixel records.
- It documented both unit strings and the `sw_version` 3.6/3.7 split.
- It corrected the always-zero pixel statistics.
- It replaced the stale pre-build breadth table and the wrong fill-warning prediction.

## Source and rights

- Source: NASA SPDF/CDAWeb `twins2_l1_imager` (PI D. McComas, SwRI), served through the NASA GSFC HelioCloud public bucket `gov-nasa-hdrl-data1` (anonymous, not requester-pays).
- Population: 2,897 daily v01 CDFs, 2008-05-02..2016-10-26, 97.2 GB in total.
- Selection: list positions `floor((2k+1)*2897/100)`, k = 0..49, giving 50 days (2008-06-08..2016-09-28).
- Pinning: each of the 50 keys is pinned in `sources.tsv` with its size, single-part S3 ETag (MD5) and LastModified. The list itself is pinned by SHA-256 `dedd8f78f9d47191ca1705ef4f4f20bdda37b725fb9a8172e9ec5f70177d3e00`.
- Download: only the 16 KiB blocks the CDF walk needs are range-fetched. Every 206 response must carry `Content-Range .../<pinned size>` and the pinned ETag. The realized download is about 217.6 MB, against 1.68 GB of whole files.
- Control: one small day (2009-05-07, 4,186,089 bytes) is fetched whole as a cross-check.
- License: CC0 1.0. The NASA Science Data license page states that "data that is provided from a NASA-led mission ... are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." Each file's TEXT attribute calls TWINS "a Mission of Opportunity under NASA's Small Explorer (SMEX) program" with "NASA-funded science instruments", whose data "are publicly available". The files carry no Rules_of_use, Copyright or License attribute, and the build enforces this per file.
- Caveat: the host spacecraft are unspecified non-NASA U.S. government vehicles, but the mission, the instruments and the data release are NASA's.

## Shape and conversion

- **Natural record:** one daily CDF file. A sample is all `twins_image` records of that day in stored order.
- **Record layout:** each record is one ~15-minute sweep image cube `[9 energy steps][90][22]`, row-major. The energy steps are 1, 4, 8, 12, 16, 20, 25, 30 and 50 keV. Each record holds 17,820 values, so it clears the floor on its own; the day grouping is a file boundary, not a concatenation.
- **Decode:** `CDR -> GDR -> zVDR(twins_image) -> nested VXR -> GZIP CVVR`, inflated, then byte-swapped from big-endian CDF_DOUBLE (NETWORK encoding) to little-endian. The IEEE-754 bit patterns are preserved, and the reader is pure stdlib.
- **Per-file checks:**
  - identity attributes;
  - type 45 and dims [9,90,22];
  - GZIP compression;
  - pad −1e30, FILLVAL −1e31, VALIDMIN 0, VALIDMAX 1e4;
  - the `UNITS` attribute `Flux (cm^2 sr s)^-1` and `units_of_twins_image` `(cm^2 sr s eV)^-1`;
  - `energy_kev` on every record;
  - `sw_version` must be one value per day, in {3.6, 3.7}.
- **Missing values:** a record holding FILLVAL or pad (none occur) is dropped whole, and so is a record holding any value above VALIDMAX. Nothing is substituted or clipped, and exact 0.0 (outside the field of view or no counts) is kept.
- **VALIDMAX drops:** exactly 4 of 2,685 records, each with one pixel above 1e4: 2010-03-11 r9 (14,790), 2012-06-06 r56 (26,066), 2015-04-19 r46 (987,110), 2015-06-17 r31 (128,220).
- **Excluded variables:** `twins_image_e1..e9` (per-energy copies of the same cube), `smooth_image*`, `error_image*`, `pixel_sweep_count`, ephemeris and support variables, and all of TWINS-1.

## Accepted output

- Pinned days: 50, all built, none skipped. All years 2008–2016 are present.
- Source records: 2,685. Kept: 2,681. Dropped above VALIDMAX: 4. Dropped for fill: 0.
- Primary samples: 50
- Primary values: 47,775,420
- Primary bytes: 382,203,360
- Records per day: 7–62
- Sample size: 997,920 to 8,838,720 bytes, median 8,553,600 bytes (1,069,200 values)
- Zero fraction: 0.372–0.814 per day, 0.544 overall
- Daily maximum after the VALIDMAX rule: 120.23–7,639.57
- Always-zero pixel positions per day: 4,886–9,559 (median 5,160.5). On the 39 full days of at least 55 records: 4,886–6,121.
- `sw_version`: Version 3.6 on 31 days (2008-06-08..2013-05-27), Version 3.7 on 19 days (2013-08-06..2016-09-28)
- Aggregate SHA-256 of the samples concatenated in index order: `99b08c6ae334ed55c82b91fc2ed884ad5cdf61da5549045cce7151fafa7d1165`
- Strict v2: OK.
  - Nearest family: `cdaweb_mms1_hpca_brst_hplus_flux_f64`, fdist 0.1666, d_bf 23.8%, c_top3 35.2%.
  - best_bf 3.32 (`zl.sparse_num`), gap −0.21%.
  - No redundant series, sibling clones, fill warnings (mode_share 0.72) or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings; median 1,069,200 values, width 64.
- **verify.sh:** I re-ran it (19.8 s) and it passed. It decodes every sample independently and byte-compares it; walks the attributes itself to read VALIDMAX = 1e4 and `sw_version`; recomputes every index field; and re-checks the year coverage, the manifest totals and the control day.
- **Local-only build:** build.sh runs only `selftest.py` and `twins.py build` on `.data/downloads`. No script uses urllib, socket or subprocess, and no script carries credentials.
- **Index against claims:** a stdlib script reproduced every number the builder claimed: totals, the 4 VALIDMAX drops, the `sw_version` split and medians, and the always-zero, zero-fraction and max ranges.
- **Bytes:** I unpacked samples from 10 days with `struct`, covering both software versions and every day that had a drop.
  - None of 200k non-zero values per day are float32-exact, and the low mantissa byte has 8.00 bits of entropy. This is genuine float64, not widened.
  - Index min/max equal the stored values.
  - The per-energy median flux falls monotonically from 1 to 50 keV every day.
  - No sampled record is duplicated.
  - The largest remaining values are isolated 1 keV single pixels inside VALIDMAX, kept as published.
- **Control day against the raw file:** I scanned the whole 2009-05-07 file for gzip members with my own code. All 7 sample records equal one-record members after a big-endian-to-little-endian swap, in order. Members 12–17 and 26 fit a layout in which each variable's 7th record was appended later.
- **Rights:** I read the fetched NASA license page and the control file's TEXT strings myself. The same CC0 basis is used by the accepted `cdaweb_mms1`, `cdaweb_rbspa`, `cdaweb_msl` and `cdaweb_maven` recipes.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` find no existing TWINS or ENA family locally, in the registry, the ledger or downstream. `--url` crashes on an unrelated corpus manifest URL (tooling bug).
- **Minor note, not blocking:** a stray `scripts/__pycache__/*.pyc` is present in staging. It is gitignored, so it will not be committed.
