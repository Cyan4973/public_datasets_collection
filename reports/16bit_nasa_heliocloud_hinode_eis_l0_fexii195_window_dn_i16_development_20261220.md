# Hinode EIS level-0 Fe XII 195.12 Å window int16 development

## Outcome

Accepted `nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16`. It holds raw Hinode EUV Imaging Spectrometer (EIS) short-wave CCD counts in the Fe XII 195.12 Å line window, one sample per level-0 study file. The data come from the anonymous NASA GSFC HelioCloud bucket (`sdac/hinode/eis/level0/`).

This is the first EIS family in the corpus. It is distinct from the accepted `nasa_heliocloud_hinode_sotsp_stokes_iquv_i16` recipe, which holds calibrated visible-light Fe I 630 nm Stokes spectra from a different instrument and prefix (`sdac/hinode/sot/`). It is also distinct from `nasa_heliocloud_iris_l1_fuv_frames_i16`, which has FUV full frames, a ~100-170 DN pedestal and no companding.

## Source and rights

- **Source:** 125 pinned objects `sdac/hinode/eis/level0/YYYY/MM/DD/eis_l0_*.fits.gz` (783,975,716 bytes). `sources.tsv` pins size, ETag/MD5, SHA-1, DATE_OBS, study, window TTYPE/TDIM/offset and NAXIS1/2 for each object. The inventory sha256 is `c370e00718a4af0ccd3a88234cf89555d4378ac9fe34465220f3b5a6c26c60ea`.
- **Selection:** `discover.py` (authoring only) listed 96,330 objects on six days per month for 2007-2023 and range-read 4,618 headers. 416 qualified for the regime. From those it picked round robin over studies: at most 10 per year, 2 per study per year and 6 per study overall.
- **Rights basis:** Hinode open-data policy (`LicenseRef-Hinode-Open-Data-Policy`), the same basis as the accepted SOT-SP recipe.
  - The Hinode European data centre page (sha256 `9b03223c…769d`) says: "All Hinode data became publicly available on May 27, 2007. There is no restriction on the use of the observations, but the Hinode Team has some requests. Papers based on Hinode data should include an appropriate acknowledgement." It also says the archives "store Level 0 (i.e., raw) data only".
  - The NAOJ user instructions (sha256 `a53f720f…fea7d`, byte-identical to the SOT-SP pin) cover papers only: acknowledgement, instrument papers and a thesis courtesy. They say "there is no way of enforcing them".
- **Access:** anonymous HTTPS, not requester-pays, no credentials.
- **Content:** solar EUV counts only. Observer-name headers are not emitted.

## Shape and conversion

- **Natural record:** one EIS level-0 FITS file, i.e. one raster or sit-and-stare study execution.
- **Decoding:**
  1. Stream-gunzip the file (CRC and single member checked).
  2. Parse the primary header (NAXIS 0) and the BINTABLE `DATA` header.
  3. Select the single column matching `^FE XII 195\.\d{2,3}$` (case-insensitive). It must be TFORM nI with no TZERO/TSCAL, TUNIT ADC, band B and TWMIN < 195.12 < TWMAX.
  4. Read every row's window as big-endian int16 and write it little-endian, unchanged.
- **Sample layout:** `[exposure][slit pixel][wavelength pixel]`.
- **Not applied:** dark subtraction, calibration and cropping. The ~490-620 DN pedestal, cosmic-ray hits and 16383 saturation are kept.
- **Regime:** pinned and checked on every file by download, build and verify:
  - Science datatype
  - 2" slit
  - COMPMOD 3 (lossless DPCM)
  - BITC_VER 7 (14-to-12-bit companding)
  - XOCB = YOCB = 1 (no on-chip binning)
  - not RESCUED
- **Excluded:** lossy-DCT files, the 1" slit, the 40"/266" slot images, binned readouts, cal/engineering files and other line windows.
- **Missing values:** level-0 writes missing exposures as 0 DN, so any file whose window contains a 0 is dropped whole. 12 of 125 files were dropped this way: 11 with 1-2 all-zero rows, plus `eis_l0_20180713_084927` with 7,424 partial-row zeros.

## Accepted output

| Item | Value |
|---|---|
| Pinned files | 125 |
| Dropped (zero dropout) | 12 |
| Primary samples | 113 |
| Primary values | 37,774,144 |
| Primary bytes | 75,548,288 |
| Minimum sample | 36,288 values |
| Median sample | 161,280 values |
| Maximum sample | 1,920,000 values |
| Years / studies | 16 (2007-01-18 to 2022-06-23) / 50 |
| Targets | quiet Sun 48, active region 41, coronal hole 13, flare 9, other 2 |
| Window sizes | 16-72 wavelength x 104-512 slit px; 5-120 exposures per file |
| Saturated (16383) values | 1,480 (3.9e-5) |
| Aggregate decoded SHA-256 (sorted sample paths) | `d15dcf1369126002f8ce1d399cf601c753c1c4ffa0d73a8f3716f90a9a11836c` |

**Strict v2 (driver):** verdict OK.
- best_bf 2.10, top op `zl.tokenize_numeric_sorted`, gap -2.5%, mode_share 0.045.
- Nearest family is `usgs_grandbay_klein3900_sidescan_xtf_u16` at fdist 0.217; it is not a clone.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** I re-ran `gate.py`: PASS, widths=[16], no warnings.
- **Verify:** I re-ran `verify.sh`: `verify ok samples=113 dropped=12 bytes=75548288 years=16 studies=50 median_values=161280`. `verify.py` has its own gzip, card-regex and struct decoder and does not import `eis_fits.py`. It re-checks size and SHA-1 of every pinned download, byte-compares every sample and re-applies the drop and degeneracy policy.
- **Build:** `build.sh` touches only local files: a synthetic selftest (10 negative cases), then `build.py`.
- **Bytes, all 113 samples via struct:**
  - Every wavelength profile shows the Fe XII line peak on the pedestal.
  - The odd-value fraction below 700 DN is 0.395-0.444 in every sample, so the companding lattice is the same in every file, consistent with one regime.
  - Values are dense from 700 to 2,000 DN and coarser above, as companding predicts.
  - None of the 3,716 exposure rows is duplicated within or across samples.
- **Anomalies (natural level-0 content, accepted):**
  - A 125-value constant run of 259 DN in one exposure of `eis_l0_20180108_100408`.
  - Two low-signal studies, `DHB_010` ("QS short exposure test", max 687) and `qub_hi-cad_flare_v1` 2020 (max 611). Both show a faint line and are not degenerate.
  - `calib_slit_slot_v2` (2018) observes quiet Sun with DATATYPE Science and a normal line profile.
- **Rights:** I opened the pinned evidence HTML. The quoted statements are present and the hashes match the manifest.
- **Novelty:**
  - `novelty.py --terms` matches only this candidate.
  - The `--type/--instrument/--archive` lookups return 0 families each.
  - `--url` crashed inside the tool on an unrelated manifest URL, so I grepped manifests for `sdac/hinode` instead. The only other hit is SOT-SP under `sdac/hinode/sot/`.
- **Volume:**
  - 75.5 MB primary from a 784 MB download. The ~10% extraction ratio is intrinsic: there are many line windows per file and no partial gzip reads.
  - The output is about 750x the floor, with 113 samples across 50 studies.
  - It is smaller than sibling HelioCloud families. Raising the per-year quota later would be a straightforward expansion if more volume is wanted.
