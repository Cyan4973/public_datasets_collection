# EcoSIS CABO 2018-2019 Leaf-Level Spectra v2: leaf reflectance and transmittance (float64)

Fresh-leaf directional-hemispherical **reflectance** and **transmittance**
spectra from the Canadian Airborne Biodiversity Observatory (CABO), published
on EcoSIS as *CABO 2018-2019 Leaf-Level Spectra v2* (doi:10.21232/58kApoRy).
Each CSV row is one leaf sample measured with a Spectra Vista HR-1024i
spectroradiometer and an integrating sphere. The publisher averaged,
interpolated and resampled each spectrum to 2001 bands (400-2400 nm, 1 nm).

## Source and license

- Package: https://ecosis.org/package/cabo-2018-2019-leaf-level-spectra-v2
  (EcoSIS id `a12286ac-929f-4e3e-9b9c-517e10fe4087`, version 2, modified 2023-10-02).
- License: EcoSIS record `"license": "Creative Commons Attribution"`. The CKAN
  `package_show` record gives `license_id: "cc-by"` and `isopen: true`.
  `download.sh` re-checks both records on every run. Attribution is required
  (see `manifest.toml` citation).
- Resources used:
  - `ref_spec.csv`: 72,722,132 bytes, 59 metadata/trait columns followed by bands `400`..`2400`.
  - `trans_spec.csv`: 72,302,197 bytes, 39 metadata/trait columns followed by bands `400`..`2400`.
- Excluded: `abs_spec.csv`, because absorptance = 1 - R - T is derived. The
  v1 package (doi:10.21232/44vxHorW) holds identical spectra and is also excluded.
- Checksums: EcoSIS/CKAN publish none (the resource `hash` field is empty). The
  size is pinned from CKAN. The SHA-256 was pinned from the first driver
  download (2026-11-30): ref `1955178b...88ee55`, trans `830eb6c0...bb7112`.

## Units

The EcoSIS facet says `Measurement Units: %`, but the package README.pdf
says "The spectral data are always in units of reflectance in decimal terms".
Probe rows agree: reflectance runs about 0.04-0.48 and transmittance about
0.003-0.48. Values are stored **as published, without rescaling**. A value
with |x| > 1.5 is fatal in build, so a percent-scaled block would be caught,
not mixed in.

## Output

- Two primary series, both little-endian IEEE-754 float64 with 2001 values
  (16,008 bytes) per sample:
  - `leaf_reflectance_f64/r<row>_<sample_id>.bin`, one per row of `ref_spec.csv`
  - `leaf_transmittance_f64/r<row>_<sample_id>.bin`, one per row of `trans_spec.csv`
- Conversion: `float(token)` on the exact published decimal string, then
  `struct.pack('<2001d')`. The tokens come from R `write.csv` and have at most
  15 significant digits, so the stored double reproduces the published decimal
  exactly. `verify.sh` checks this for every token, and also checks that
  essentially no value is float32-representable (no f32 round trip).
- Missing values: a row with any empty/NA/NaN/Inf band cell is **skipped**,
  never filled. A row whose spectrum exactly duplicates an earlier emitted row
  is skipped too. Both lists, plus duplicate `sample_id`s and consecutive
  near-copies (max abs diff < 1e-4), are recorded in
  `filtered/<id>/ingest_stats.json`.
- Not emitted: sample metadata and the trait columns (LMA, N, pigments,
  elements, ...).
- Realized scope (build 2026-11-30): 1,971 rows in each CSV, all emitted
  (0 rows with missing cells, 0 duplicate spectra, 0 duplicate `sample_id`s,
  0 consecutive near-copies). That gives 3,942 samples and 63,103,536 bytes
  (31,551,768 per series).
- Value ranges as published: reflectance 0.0146 to 0.6818. Transmittance
  -0.1687 to 0.5763, with 6,885 negative values in 328 of 1,971 spectra. Most
  are small (about -0.01) and fall in the noisy low-signal ends: 400-410 nm,
  where transmittance is near 0, and the >1900 nm water bands. One spectrum
  (`r01338_12013260`) reaches -0.17 at 2400 nm. These are instrument and
  correction artifacts in the published data; they are kept unmodified and are
  not clipped.
- Decimal fidelity (verify): all 7,887,942 tokens have at most 15
  significant digits and round-trip exactly. None is float32-representable.
- Compressibility check: concatenated per series, zstd -19 gives a ratio of
  about 0.91-0.93 and xz -6 about 0.78-0.79. The full binary64 mantissa
  carries little redundancy, so smoothness is visible only to a numeric model.

## Scripts

- `download.sh`: package records (license check), then the two CSVs with
  resumable curl, exact size, SHA-256 (once pinned) and structural validation
  (`scripts/cabo_spectra.py validate`).
- `build.sh`: `scripts/cabo_spectra.py build`. Local files only. Writes the
  samples, `index/<id>/samples.jsonl` and `ingest_stats.json`.
- `verify.sh`: `scripts/verify_cabo.py`. Independently re-parses the CSVs,
  re-applies the policy, compares every stored double to its source token,
  and checks the index, per-sample SHA-256, min/max, degeneracy, range and
  the manifest totals.

## Caveats

- These are smooth, publisher-resampled spectra at full binary64 mantissa.
  Leaves within a species are similar, though leaf-to-leaf variation is far
  above near-duplicate level.
- The sites include Canadian (Quebec/Ontario) and some south-west Australian
  (Warren) projects. All were measured under the same CABO leaf-spectra
  protocol and package.
