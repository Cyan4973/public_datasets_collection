# PhenoCam DB ROI per-image gcc float64 development

## Outcome

Accepted `phenocam_db_roistats_per_image_gcc_f64` from the live PhenoCam Network archive at Northern Arizona University.

Each sample is a per-image record of canopy greenness, the green chromatic coordinate `gcc = G/(R+G+B)`. It is taken from the deciduous-broadleaf region of interest of one near-surface repeat-photography camera and covers the camera's whole record up to 2026-11-30. The corpus has no PhenoCam, near-surface camera greenness or vegetation-colour-index family at any width, locally or downstream. The closest existing types are satellite vegetation-index rasters and CESM leaf-area index.

## Source and rights

- Source: `https://phenocam.nau.edu/data/archive/<site>/ROI/<site>_DB_<seq>_roistats.csv` (131 pinned files, 3,099,058,214 bytes at authoring), selected through the public roilists API (`/api/roilists/?format=json&limit=2000`, 1,663 ROIs, `next` null).
- Selection (pinned in `selection.tsv`): `roitype == DB`, `site_years >= 5`, then one ROI per site, the one with the most site-years, ties broken by lowest sequence number. That gives 131 sites; on the downloaded API page the rule re-derives exactly the same 131.
- License: CC BY 4.0. The PhenoCam Fair Use Data Policy (updated 3 March 2026) says: "imagery and data from the PhenoCam archive are made publicly available, without restriction, following the CC BY 4.0 license". `download.sh` and `build.sh` fetch and check the page. Anonymous HTTPS, no credentials.
- Live files: active roistats files are appended daily, so they cannot be sha-pinned. Reproducibility therefore rests on three things: the date cutoff (2026-11-30), per-ROI value counts and sample sha256 in `pinned_output.tsv`, and drift detection in verify. `PHENOCAM_ALLOW_DRIFT=1` is the explicit override.

## Shape and conversion

- Natural record: one ROI colour-statistics timeseries file, i.e. one camera site, with one row per processed image.
- `gcc` is found by header name, parsed with `float(token)` and packed as `<d` in stored row order, with no sorting and no dedupe.
- Values print on an exact 1e-5 lattice: 0 off-lattice tokens in any file.
- NA and empty gcc tokens are dropped and counted: 503,523, mostly in woodshole and bbc1/2/5/7.
- 51,492 rows dated after the cutoff are not used.
- Whole-file exclusion rule (identical in build and verify): a file is excluded if more than 1% of its used rows repeat an image filename. This removed `NEON.D05.STEI.DP1.00033_DB_1000` (83,829 of 179,814 rows) and `caryinstitute_DB_1000` (48,471 of 223,064). In those files every image was processed with two masks written as alternating rows, so each file was two series.
- Native irregularities kept as stored:
  - 542 mask_index changes over 69 files (mask redraws);
  - 58 duplicate-image rows over 5 files, from mask-transition days;
  - 36 black or saturated frames outside 0.05 to 0.8.
- Width: decimal text parsed to the nearest double, the same convention as the accepted Qualisys, NADAC, GRAV-D, fastText and SeaSPY recipes.

## Accepted output

- Selected ROIs: 131; emitted samples: 129; excluded: 2
- Primary values: 12,296,118
- Primary bytes: 98,368,944
- Minimum sample: 2,534 values (marcell, one image per day)
- Median sample: 88,527 values
- Maximum sample: 351,690 values (proctor)
- Observed range: 0.0 to 0.99812; typical per-site range is 0.11 to 0.52
- Strict v2: OK. Own best_bf 5.281 (top op `zl.tokenize_numeric_sorted`), gap_pct 0.72. Nearest family is `tr_ood:jpl_cad_h` at fdist 0.1158, with d_bf 22.7% and c_top3 51.7%, so it is not a clone. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` re-run: PASS, no warnings.
- `verify.sh` re-run: verify OK (samples=129, excluded=2, bytes=98368944, median=88527). Verify uses an independent split parser and an integer lattice test, compares sample bytes, re-derives index rows, recomputes min/max, rejects degenerate or duplicate samples, and checks the manifest counts and the pinned per-ROI count/sha256.
- `build.sh` reads only local files under `.data/`. No network calls and no credentials in any script.
- Bytes, inspected with `struct` on 8 samples:
  - every value is exactly on the 1e-5 lattice;
  - about 0.03% of values have the low 29 mantissa bits zero, so these are true nearest doubles and not widened float32;
  - mode share 0.24%, and 0.22% of values repeat their predecessor; the longest run is 62 values at the start of shenandoah.
- A 6-gram shingle test over all 129 samples found no shared subsequences between sites, so there are no duplicate cameras. Multi-view sites (swisscanopycrane2 e/n/s/w, bbc1/2/5/7) give independent series.
- Sylvania's 50 mask changes come from a single mask-transition day (about 46 of 142k rows); negligible.
- Cadence: median 29 images per day; 5 low-cadence files hold 0.4% of values. Same per-image product throughout.
- Rights: I read the downloaded fair-use page and quoted the CC BY 4.0 grant above. It covers archive data products.
- Novelty:
  - `novelty.py --url` crashes on an existing recipe URL (urlparse IPv6 error, a tool bug), so I grepped by hand: no phenocam or nau.edu matches outside this recipe.
  - Term, type, instrument and archive queries are all clean.
  - Labelled `new_source` rather than `new_modality`, because f64 environmental-sensor time series already exist in the corpus.
