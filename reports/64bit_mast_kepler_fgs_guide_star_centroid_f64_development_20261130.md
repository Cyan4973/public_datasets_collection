# Kepler FGS guide-star centroid float64 development

## Outcome

Accepted `mast_kepler_fgs_guide_star_centroid_f64`. It collects the onboard column/row centroids of the 10 guide stars on each of the four Kepler Fine Guidance Sensor modules (01, 05, 21, 25), over two whole science quarters (Q5, Q10). There is one sample per (quarter, module, guide star): the star's interleaved `[CENTCOL, CENTROW]` pairs in file (time) order, stored as little-endian IEEE-754 float64.

This is the corpus's first guide-star centroid family. It is a new quantity, not a new modality. Spacecraft pointing and attitude telemetry already exists: `cxc_chandra_acis_aspect_solution_pointing_f64` holds ground-reconstructed RA/Dec/roll in degrees, and `naif_mro_sc_bus_attitude_ck_f64` holds attitude quaternions. This recipe instead keeps the raw onboard pixel centroids that feed the attitude control system. zlsim breadth: OK, with the nearest family at 0.0805 (`gwtc3_imrphenomxphm_posterior_samples_f64:final_spin`).

## Source and rights

- Directory: `https://archive.stsci.edu/missions/kepler/fgs/flc/` (FGS-README delivered 2017-05-01)
- `kplr-flc-q05-xx.txt.tar.gz`: 210,120,765 B, SHA-256 `75bc9a4b0848a42f47cf986cae91e11e390fb54838fdab656b72ed2462c931d2`
- `kplr-flc-q10-xx.txt.tar.gz`: 214,212,935 B, SHA-256 `6d5217cdab79d4793641febeea9f03db08a1877bd7d7e985d6f4208b36fc10f2`
- `kplr-anc-2017013163000.txt` (Ancillary FGS Reference catalogue): 45,607 B, SHA-256 `4b8bea39…f817b`. It is used for index metadata and to check that the POI size is 8.
- Format documentation: KSCI-19112-001 "Fine Guidance Sensor Data" (NTRS 20170009547). The README's MAST link to it returns 404.
- License: CC0 1.0. The NASA science data license page says that, "unless the data file is marked with a restrictive notice or license", data from NASA-led missions, "including observations, engineering, calibration, and auxiliary data", are CC0. Kepler is a NASA Discovery mission, and the FLC CSVs are engineering/auxiliary telemetry whose headers carry no notice. The MAST data-use policy agrees: CC0 or public domain, with exceptions only for DSS, GSC and HLSPs. `download.sh` re-fetches the NASA page and requires the key phrases on every run.

## Shape and conversion

Each tarball holds four CSV members, `kplr-flc-qNN-MM.txt`, one per module. Each has three `#` header lines, then `SPACECRAFT_DATETIME` and 10 × (`SIGMAG`, `CENTCOL`, `CENTROW`) columns. Flux and centroid lines mostly alternate. Columns are located by header name, and each member's module must match its file name.

For each star, every line with both centroid fields present contributes `float(col), float(row)`. Every value is a first-moment ratio of integer pixel sums printed to 14 significant digits; for example, 3.0941558441558 is 953/308. The nearest double is stored, with no rounding, rescaling, sorting or deduplication. Flux and timestamps are not emitted; timestamps only feed per-sample index statistics.

Value policy:

- Empty fields are skipped.
- Pairs with only one field present are dropped and counted: 0 occurred.
- Exact (0,0) pairs are the onboard no-centroid state, in which every star of the module reads 0. They are dropped and counted: 44,347 in total, at most 0.66% of a sample, against a 2% fatal cap.
- Pairs with a coordinate above 16 px lie beyond the largest POI block. They are dropped and counted: 698 in total, at most 0.047%, against a 1% fatal cap.
- Negative or non-finite values, malformed lines, fewer than 10,000 pairs, and fewer than 100 distinct values per coordinate are fatal.
- Block-switch excursions (8x8↔16x16) and held values are kept verbatim.

## Accepted output

- Primary samples: 80 (2 quarters × 4 modules × 10 stars)
- Primary values: 46,005,990
- Primary bytes: 368,047,920
- Minimum sample: 560,764 values (280,382 pairs)
- Median sample: 576,063 values (gate); the build log reports 587,860, the upper middle sample
- Maximum sample: 588,006 values (294,003 pairs)
- Distinct values per coordinate: 7,344 to 273,866
- Drops: 0 partial pairs, 44,347 (0,0) sentinel pairs, 698 out-of-block pairs
- Download: 424,379,307 B, plus the license page
- Distinct Kepler IDs: 40, the same stars in Q5 and Q10 on different modules

Build and the independent byte-for-byte verification both completed against the pinned archives.

## Judge checks

- `gate.py`: PASS with no warnings (values 46,005,990, bytes 368,047,920, 80 samples, median 576,063, width 64).
- `verify.sh` run by the judge: ok in 27.6 s. Its separate gzip+ustar reader re-derives all 80 samples and checks bytes, sha256, drop counts, index min/max and manifest totals.
- Independent re-derivation with the judge's own tarfile script: `q05_fgm01_star04` matches the sample byte-for-byte (564,266 values).
- Bytes, from six samples decoded with `struct` across both quarters and all modules:
  - Values lie in (0,16] px, concentrated at 2-5; values above 8 px make up 0-0.6% of a sample.
  - Consecutive repeated pairs are 0.79% overall and at most 1.19% per sample. The longest run (1,195 pairs) is a spacecraft-wide hold at the same index in every star.
  - Mode share is 0.0046, and there are no fill warnings.
- Width honesty: 1,500 random pairs from five samples are all exact rationals whose col and row share one denominator (the flux sum, ~5-2,445). About 1% of values are float32-representable. So the values are double-computed ratios, not widened float32.
- Drop placement:
  - The sentinel lines are all-zero for every star of the module at once.
  - Every out-of-block pair in Q5 modules 01 and 05 falls in the 2010-04-22 05-13 h and 2010-05-20 20-22 h loss-of-track intervals.
  - Values above 8 px that survive the filter cluster in those intervals and at block switches (acquisition phases).
- Rights: the NASA license page was read live and from the downloaded copy, and the MAST data-use policy was read live. Both cover NASA-led mission engineering and auxiliary data as CC0. No credentials appear in any script.
- Novelty: `novelty.py --url/--terms` shows no Kepler FGS recipe, registry, ledger or downstream entry. `--type/--instrument/--archive` returns 0/0/0. The novelty label is downgraded from the card's `new_modality` to `new_quantity` because pointing and attitude telemetry families already exist.
- Builder's open points:
  - DN vs pixel units: the manual says Pixel, and the 0-16 range only fits pixels.
  - The undocumented sentinel is evident in the raw lines.
  - Acquisition values and block-switch excursions are native onboard values under 1% of a sample.

None of these block acceptance.
