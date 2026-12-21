# NEOWISE-R single-exposure W1 profile-fit flux float64 development

## Outcome

Accepted `irsa_neowiser_single_exposure_w1_profile_flux_f64`. The recipe decodes the native Parquet DOUBLE `w1flux` column of IRSA's HEALPix-partitioned Parquet copy of the NEOWISE-R Single-exposure (L1b) Source Table. `w1flux` is the W1 (3.4 µm) PSF-fit source flux in DN for every detection on every single exposure.

This is the first WISE/NEOWISE material in the corpus. It is also the first per-detection survey photometry catalog column at 64-bit, locally or downstream. The nearest local astronomy catalogs are `gaia_dr3_astrometry_f32` (astrometry, 32-bit) and `hyg_star_photometry_i16` (compiled integer magnitudes). Strict v2 measured the family as OK: nearest fdist 0.237 against `tcia_vs_seg_gammaplan_rtstruct_contour_xyz_f64`, best_bf 3.10 (`zl.tokenize_numeric_sorted`), Transformer gap 2.22%.

## Source and rights

- Source: public AWS bucket `nasa-irsa-wise` (us-west-2), `wise/neowiser/catalogs/p1bs_psd/healpix_k5/year{1..11}/neowiser-healpix_k5-yearN.parquet/healpix_k0=K/healpix_k5=P/part0.snappy.parquet`. The files were written by parquet-cpp-arrow 12.0.0 with a single row group, SNAPPY compression, and a PLAIN_DICTIONARY page falling back to PLAIN v1 data pages.
- Pinning: 66 objects are pinned in `resources.tsv` by key, size, S3 multipart ETag, footer length and SHA-256, num_rows, w1flux chunk offset/length/uncompressed size, and null_count. Every range response must carry the pinned ETag and Content-Range object size. Every footer's num_rows must equal IRSA's published `row-counts-per-partition.csv`.
- Downloaded: 266,752,064 pinned range bytes (263,833,552 w1flux chunk bytes + 2,918,512 footer bytes) out of about 10.6 GB of objects. The `_metadata`/`_common_metadata` sidecars and the `addendum/` release are never touched.
- License: CC0-1.0 under the NASA Science Mission Directorate data policy. Quote: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." The NEOWISE explanatory supplement sec. I.6.b states the NEOWISE Reactivation mission is funded by the NASA SMD Planetary Science Division (JPL/Caltech). The IRSA year READMEs contain only citation (DOI 10.26131/IRSA144) and acknowledgement requests, with no restrictive notice. Accepted IRSA recipes `irsa_spherex_qr3_l2_spectral_image_f32` and `sofia_hawc_plus_raw_sq1_feedback_i32` use the same basis. `download.sh` re-validates both pages by content.

## Shape and conversion

- Natural record: one leaf Parquet file, i.e. one HEALPix order-5 pixel (about 3.36 deg²) during one NEOWISE-R survey year. The output has one sample per file.
- Scope: 6 fixed pixels × years 1–11 = 66 samples. The pixels are 6559, 6960 and 2218 in the north galactic cap and 4273, 4403 and 9132 in the south. All lie at |b| ≥ 66° and |β| < 30°, and each exists as a single `part0` file in all 11 years. Year 11 is a partial survey year.
- Conversion: a pure-stdlib reader (`scripts/neopq.py`, adapted from the accepted `ethpq.py`/`minipq.py` readers) handles Snappy, Thrift compact, the PLAIN double dictionary, RLE/bit-packed dictionary indices, the PLAIN fallback pages and the RLE definition levels. Non-null values keep their published row order and are written as exact 8-byte IEEE-754 little-endian float64. There is no sort, rounding, cast or text round trip.
- Missing values: 60,430 null rows (0.12%) are dropped. Each file's count must equal both the pinned and the footer `null_count`. Non-finite values are fatal (none occur).
- Validation: the page walk must consume the chunk exactly, matching total_compressed_size and total_uncompressed_size. Decoded min/max must equal the footer Statistics. Each sample needs ≥ 100k values and ≥ 10k distinct values, and no two samples may share a SHA-256. Index min/max are computed from the stored float64 values.
- Only `w1flux` is emitted. `w1mpro` (log view), W2 (sibling band) and `mjd` (staircase) are excluded.

## Accepted output

- Source rows scanned: 51,967,933
- Null rows dropped: 60,430
- Primary samples: 66
- Primary values: 51,907,503
- Primary bytes: 415,260,024
- Minimum sample: 311,809 values (year11_k5_04273, partial year)
- Median sample: 769,237 values (gate; verify reports the upper-middle count 779,493)
- Maximum sample: 1,069,970 values (year01_k5_09132)
- Distinct values per sample: 126,323–271,754
- Value range across the set: −10,459,000 to 126,590,000 DN. The 1–99% band is roughly −35 to 6,000 DN, and 4.8–7.1% of values are negative.
- Aggregate SHA-256 of samples in index order: `321a4d67a25fd6909cdd47aaba0eb89319c0ed0f1ff9bee6e71707f722ab0e58`

Note: the manifest `semantic_meaning` and the README say values "span about −2e6 to 2.5e7". That describes the bulk of the values; the realized extremes are about −1.05e7 to 1.27e8. This is descriptive only and does not affect the bytes.

## Judge checks

- `gate.py staging/irsa_neowiser_single_exposure_w1_profile_flux_f64`: PASS with no warnings (66 samples, 51,907,503 values, 415,260,024 bytes, median 769,237, width 64).
- I ran `verify.sh` myself: rc=0. All 66 files were re-decoded and compared byte for byte, and footer statistics, index fields and manifest totals matched. build/verify read only local files and contain no network calls.
- Independent decode: I wrote my own page walker with its own RLE/bit-pack hybrid decoder, reusing only the length-checked Snappy and Thrift readers. It reproduced `year05_k5_04273` (dictionary page plus 5 PLAIN fallback pages), `year11_k5_04273` (dictionary only) and `year02_k5_06960` byte for byte.
- Bytes (struct, 5 samples across years and pixels):
  - 74.8–78.6% of values are exact 5-significant-digit doubles and the remainder are exactly ±1 ulp from one. Nothing else occurs.
  - 2.3–3.5% of values are float32-exact, so float64 is the native width.
  - There are no zeros or fill values; the most common value appears about 60 times in roughly 800k.
  - The order is not sorted: there are descending in-frame runs and frame-boundary jumps.
  - Same-pixel consecutive years and same-year different pixels share 0 value 3-grams, so the samples are not near-duplicates.
- Homogeneity across all 66 files (ingest_stats): 5-sig-exact fraction 0.748–0.786, negative fraction 0.048–0.071, one unit, band and pipeline product.
- Rights: I read the downloaded NASA SMD license page, the NEOWISE sec. I.6.b page and the year README myself. A grep for credentials found nothing.
- Novelty:
  - `novelty.py` crashes on a Python 3.14 `urlparse` ValueError caused by a bracketed URL in some other recipe. I ran it through a `/tmp` wrapper that skips unparseable URLs; the tool itself should be hardened.
  - URL and term checks (neowise, allwise, w1flux, w1mpro, unwise) match only this candidate.
  - The `--type/--instrument/--archive` lookups return 0, and `--list-width 64` shows no photometry catalog family locally or downstream.
- Strict v2 (driver): OK. No redundant series, sibling clones, fill warnings or interleave warnings.
