# EcoSIS CABO leaf reflectance and transmittance float64 development

## Outcome

Accepted `ecosis_cabo_leaf_reflectance_transmittance_f64`. It contains every fresh-leaf
directional-hemispherical reflectance and transmittance spectrum in the EcoSIS
package *CABO 2018-2019 Leaf-Level Spectra v2* (Canadian Airborne Biodiversity
Observatory, doi:10.21232/58kApoRy). There are two primary series, one sample per leaf spectrum.

This is the corpus's first EcoSIS ingest and its first vegetation contact
VNIR-SWIR R/T spectra. The corpus already has 1-D fixed-axis spectra (soil MIR
absorbance f32, JWST NIRSpec flux f64, DESI flux f32, powder XRD), so this
counts as a new source and quantity, not a new modality. Measured breadth (zlsim) is OK.
The nearest family is `metabolights_mtbls12824_maxis_centroid_mz_f64`, at feature
distance 0.039 (R) and 0.033 (T) with compression loss 0.155 and 0.164, so the
two are not compression-equivalent.

## Source and rights

- Package: https://ecosis.org/package/cabo-2018-2019-leaf-level-spectra-v2
  (id `a12286ac-929f-4e3e-9b9c-517e10fe4087`, version 2, modified 2023-10-02)
- `ref_spec.csv`: 72,722,132 B, SHA-256 `1955178b2a1854eb21f49b28baf3674866128495079ca3bf93169c413588ee55`
- `trans_spec.csv`: 72,302,197 B, SHA-256 `830eb6c03e404cee3b45d202cb01d4bdcb710d70cf5ba867dabc6111e4bb7112`
- The publisher gives no checksums. Sizes match the CKAN resource records, and the SHA-256
  values were pinned from the first driver download.
- License: the EcoSIS record gives `"license": "Creative Commons Attribution"`. CKAN
  `package_show` gives `license_id: cc-by`, `isopen: true`, `private: false`.
  The grant is set at package level, so it covers both CSV resources. No CC
  version is stated; `CC-BY-4.0` in the manifest is a documented closest-match mapping.
  Attribution is carried in the manifest citation. `download.sh` re-checks both
  records on every run.

## Shape and conversion

- Natural record: one CSV row is one leaf sample, with 2001 band columns `400`..`2400`.
  The 59 (ref) and 39 (trans) leading metadata and trait columns are not emitted.
- `abs_spec.csv` is excluded because it is derived (1 − R − T).
- Conversion: `float(token)` on the published R `write.csv` decimals (all ≤15
  significant digits), then `struct.pack('<2001d')`. There is no rescaling and no float32
  step. Units are decimal fractions: the package README says "decimal terms", and the
  EcoSIS "%" facet is wrong.
- Missing-value policy: a row with any empty/NA/NaN/Inf band is skipped, and an
  exact-duplicate spectrum is skipped. Neither rule fired on the real data.
- Negative transmittance (6,885 values in 328 spectra, mostly about −0.01 at
  400–410 nm and >1900 nm; minimum −0.1687) is kept as published and documented.

## Accepted output

- Primary series: `leaf_reflectance_f64` (1,971 samples, 31,551,768 B) and
  `leaf_transmittance_f64` (1,971 samples, 31,551,768 B)
- Samples: 3,942; each sample has 2001 values (16,008 B)
- Primary values: 7,887,942
- Primary bytes: 63,103,536
- Rows skipped: 0; duplicate sample_ids: 0; duplicate spectra: 0
- Reflectance range: 0.0146087493717549 to 0.681772950634809
- Transmittance range: −0.168669136789548 to 0.576263913849503
- Decimal fidelity: 7,887,942 of 7,887,942 tokens exact; 0 float32-representable
- Diversity: 106 species, 11 projects, 47 sites, 130 measurement dates
  (2018: 681, 2019: 1,270, 2020: 20); 1,124 tree, 608 herb, 223 shrub, 16 vine
- Download: 145,024,329 B of CSVs plus two small JSON records

## Judge checks

- `gate.py`: PASS, no warnings (values 7,887,942, bytes 63,103,536, samples
  3,942, median 2001, width 64).
- `verify.sh` re-run by the judge: `verify_ok samples=3942 bytes=63103536`,
  fidelity 7,887,942/7,887,942, f32_representable=0. `build.sh` reads only
  local files. The download log shows `sha256_ok` for both CSVs.
- Bytes checked with struct on random samples. The spectral shape is real: green peak at
  550 nm, red minimum at 680 nm, NIR plateau about 0.40–0.51, water dips at
  1450/1940 nm. R and T rows are aligned by sample_id. R+T > 1 in only 3 spectra (max
  1.026). The low mantissa byte has 7.999 bits of entropy and no adjacent values
  are equal. Second differences are exactly zero only at 986–991 nm in every
  spectrum, the publisher's VNIR/SWIR splice segment (6 of 2001 values).
- Near-duplicate scan across all pairs (coarse bands, then a full check on the
  closest pairs): the closest pairs are distinct same-species leaves with max
  abs diff 0.0068 (R) and 0.0027 (T).
- Scope: the EcoSIS index reports `spectra_count` 7,821, so I probed the spectra
  search API. Entries come from the three resource IDs, three per row index, and
  the highest index is 1,971 (ref_spec.csv). The CSVs are complete; the higher
  total comes from duplicate index entries on the EcoSIS side.
- Rights: I opened both downloaded package records myself (CC-BY, isopen). There are no
  credentials in any script and no personal data is emitted.
- Novelty: `novelty.py` URL and term searches (ecosis, CABO, leaf
  reflectance/transmittance, integrating sphere, HR-1024i) found nothing outside
  this candidate. Type, instrument and archive lookups returned 0. The nearest
  vocabulary entries are `spectrum_1d` and `brdf_tensor`.
