# LCLS correlated X-ray scattering q111 ring intensity float64 development

## Outcome

Accepted `dataverse_lcls_silver_cxs_q111_ring_intensity_f64`. It holds every single X-ray free-electron-laser shot of the LCLS correlated X-ray scattering (CXS) experiment on a silver nanoparticle solution (Mendez, Lane, Ratner, Doniach; Phil. Trans. R. Soc. B 369, 20130315, 2014). Each sample is one shot: the detector intensity interpolated onto 4320 azimuthal positions around the silver (111) Bragg ring, as native little-endian IEEE binary64.

The family is distinct from the only other local LCLS recipe, `dataverse_lcls_mec_ti_shock_visar_streak_u16`. That recipe holds MEC line-VISAR streak-camera frames from a different experiment, instrument and quantity. X-ray scattering intensities do exist at other widths: `spot_diffraction` u16 frames and `zenodo_powder_xrd_patterns_f32`. Single-shot XFEL ring profiles at 64 bits are new, so the novelty is a new source and quantity, not a new modality. Measured breadth (zlsim) is OK. The nearest family is `binance_ticker_24hr:binance_quote_volume`: its compressor does as well as this family's own (loss 0.004), and only the feature distance of 0.106 separates them.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/23244, version 2.0, RELEASED 2014-02-06
- Files: 11 HDF5 files `q111_silver_shots<a>-<b>_0-2PI.hdf5` (ten of 51,842,144 B, one of 17,143,904 B), plus an 883 B README, downloaded as documentation only
- Pinning: Dataverse file id, size and published MD5 for each file, in `sources.tsv`
- License: CC0 1.0. The dataset-version license is `{name: "CC0 1.0", rightsIdentifier: "CC0-1.0"}`, with no termsOfUse, and every file has `restricted=false`. `download.sh` re-checks all of this before fetching.

## Shape and conversion

Each file holds a single dataset `/data` of shape `(num_shot, 4320)`: superblock v0, an old-style root group with a single link, a v1 object header, IEEE LE binary64, a v3 contiguous layout at address 2144 and no filters. The data region ends exactly at the end of the file. `scripts/cxs_h5.py` is a pure-stdlib reader that asserts this subset; its self-test covers chunked, big-endian, extra-link and truncated files, which must all be rejected. It copies row `r` unchanged to `shot_<shot_start + r>.f64` (34,560 B). Shot numbers follow the file names; the datafile ids are not in shot order.

`-1.0` is the deposit's documented mask for inter-module gaps and is kept bit-exactly. There are six mask patterns, each a contiguous block of shots, from detector-distance changes: 516-519 sentinels (11.9-12.0%) in most shots, and 703-704 (16.3%) in shots 4000-5499 and 9298-9797. The values are the authors' polar-interpolated product ("Other than the interpolation, and some masking, these files are unprocessed"), not raw CSPAD pixels. 47 shots carry 1-4 negative values other than -1.0, down to -227,947, immediately after Bragg spots of 1-2e6 ADU. This is interpolation ringing; those shots are kept as published and flagged `other_negative`.

## Accepted output

- Shots in the source: 15,496; kept 15,496; dropped 0
- Primary samples: 15,496
- Primary values: 66,942,720
- Primary bytes: 535,541,760
- Sample size: 4320 values (34,560 B) for every sample
- Global stored range: -227,947 to 2,693,003 ADU; per-shot median intensity 12,352 to 84,780 (p50 28,178)
- Flagged `other_negative`: 47; mostly masked: 0
- Aggregate SHA-256 over the samples in shot order: `5ff244878d7efcee88868ea41db1eda2d1ed44008d48b658896a099dd85fcb50`
- zlsim: OK. The family's own compressor reaches a ratio of 1.443; the nearest family is binance_quote_volume (distance 0.106, loss 0.004); mode share 0.163.

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings.
- `verify.sh`, run by me: verify_ok, samples=15496, dropped=0, flagged=47, bytes=535541760. The verifier is an independent HDF5 walker that byte-compares every sample to its source row and rechecks every index field and the manifest totals.
- build.sh reads only `.data/downloads` and contains no network code. The download log confirms the driver ran download.sh: 11 files, all with the layout at 2144.
- Bytes, inspected with struct/array:
  - 11 shots across all files: 3616-3804 distinct valid values per shot, i.e. every valid value is distinct.
  - No integers, and no values with the low 24 mantissa bits all zero, so this is genuine f64, not widened f32.
  - The median adjacent-phi difference is about 2% of the level, so the signal is noisy, not smooth.
- Full pass over all shots:
  - Consecutive shots share 0 exact values, and their median |diff| is 3.9% of the level.
  - All 15,496 SHA-256s are distinct.
  - The mean ring profile explains under 10% of per-shot variance, so shots are not near-duplicates.
  - The six mask blocks match the deposit README.
  - The negative values occur only next to saturated Bragg spots.
- Rights: a live Dataverse API probe confirmed CC0 1.0, RELEASED v2.0, no terms and no restricted files. The scripts contain no credentials.
- Novelty:
  - `novelty.py --url` (DOI, DVN/23244, datafile URL) found no matches.
  - The terms matched only the unrelated LCLS VISAR u16 recipe.
  - `--type`, `--instrument` and `--archive` each return 0.
  - The vocabulary and the 372 downstream 64-bit families contain no XFEL or scattering material.
  - Labeled `new_source`, not the card's `new_modality`, because X-ray diffraction intensities exist at 16 and 32 bits.
