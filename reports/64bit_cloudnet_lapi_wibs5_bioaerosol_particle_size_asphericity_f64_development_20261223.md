# ACTRIS Cloudnet LAPI WIBS-5/NEO per-particle size and asphericity float64 development

## Outcome

Accepted `cloudnet_lapi_wibs5_bioaerosol_particle_size_asphericity_f64`.

The source is the raw single-particle acquisition files of the EPFL LAPI WIBS-5/NEO Wideband Integrated Bioaerosol Sensor (Droplet Measurement Technologies), as archived by ACTRIS Cloudnet. The recipe emits two separate, particle-aligned native float64 series:

- the instrument's calibrated optical equivalent diameter, `Size_um`;
- its quadrant-detector asphericity factor, `Asphericity`.

This is the first per-particle aerosol event material in the corpus. The nearest local relative is `ebas_actris_smps_aerosol_number_size_distribution_f64`, which holds time-binned, inverted size distributions. The other `cloudnet_*` recipes hold remote-sensing profiles. The novelty kind is `new_quantity`: an existing archive and an existing broad domain, but a new measured quantity. The card's `new_modality` label overclaims.

## Source and rights

- Listing: `https://cloudnet.fmi.fi/api/raw-files?instrument=wibs-5`, 9,501 records as of 2026-12-23. They all come from one instrument, uuid `43291806-c31c-4a99-8316-9ae7f410ca28`, PID `https://hdl.handle.net/21.12132/3.43291806c31c4a99`:
  - villum: 6,228 files over 130 days;
  - mt-helmos: 3,273 files over 71 days;
  - 12.64 GB in total.
- Pinned subset: all files of every 6th measurement day per site.
  - Villum: 22 days, 1,060 files.
  - Mt Helmos: 12 days, 554 files.
  - Total: 1,614 files, 1,766,213,144 bytes.
- Pinning: `sources.tsv` lists the uuid, size and API MD5 of every file. Its SHA-256 `c6dae324…a21c` is pinned in `scripts/wibs.py`. The listing is re-checked against the pins on every download.
- License: CC BY 4.0. The License section of `https://docs.cloudnet.fmi.fi/` reads: "Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence." The statement is portal-wide. The raw-files API serves these files anonymously and publishes no separate terms. Seven accepted Cloudnet raw-file recipes rely on the same basis.

## Shape and conversion

- Natural record: one raw WIBS-5/NEO HDF5 acquisition file, about 30 minutes and about 48 files per day. Each file yields one sample per series, with every particle in stored arrival order.
- Decode: the repository reader `datasets/dandi_001076_zebrafish_calcium_fluorescence_f32/scripts/nwb_hdf5.py` is imported, not copied. Each emitted dataset must be exactly H5T_IEEE_F64LE, with no filter pipeline. It must have rank-1 chunks covering `shape[0]` exactly, each with `stored_bytes == 8c` and filter mask 0. Chunks are sorted by offset, concatenated and cut to `shape[0]`. The bytes are written unchanged.
- `Size_um` is native: the WIBS acquisition software writes it as full-mantissa f64, a deterministic piecewise power-law calibration of the integer sizer peak. The recipe applies no calibration of its own.
- Calibration is enforced on every emitted file:
  - the pinned `/NEO` sizing and shape calibration attributes must be present;
  - the sizer-peak → `Size_um` mapping must have zero conflicts within and across sites.
- Excluded columns:
  - integer-valued f64 fluorescence, sizer-peak and transit-time columns (they would be widened integers);
  - `Seconds` (a timestamp);
  - `Density_g_cm3` (constant 1.0);
  - `Mass_ug` (a recomputation of `Size_um`).
- Missing values are kept in place so the two series stay aligned:
  - the instrument's no-shape NaN, `0xfff8000000000000`, occurs in Asphericity only;
  - null particle records, `0x7fffffffffffffff`, are allowed only when Size_um, Asphericity and the sizer peak of the same row all carry the pattern;
  - anything else (another NaN payload, infinity, an out-of-range value, a partly null row) is fatal in download, build and verify.
- Files with fewer than 1,000 particles are skipped and listed in `ingest_stats.json`.

## Accepted output

| Measure | Value |
|---|---|
| Pinned files validated (size, MD5, full decode) | 1,614 (7,882,758 particles) |
| Files emitted | 1,371 (947 villum, 424 mt-helmos) |
| Files skipped below 1,000 particles | 243 (141,426 particles); degenerate: 0 |
| Particles emitted | 7,741,332 |
| Primary samples | 2,742 (1,371 per series) |
| Primary values | 15,482,664 |
| Primary bytes | 123,861,312 (61,930,656 per series) |
| Sample size, min / median / p90 / max | 1,002 / 3,312 / 10,992 / 55,937 values |
| Size_um range | 0.4668609 to 44.488122 µm |
| Size_um distinct values | 72,291 |
| Size_um NaN (null records only) | 229 in 50 files (0.00296%) |
| Asphericity range | 0 to 100 |
| Asphericity distinct values | 3,418 |
| Asphericity NaN | 441,569 (5.704%): 441,340 instrument NaN plus 229 null records |
| Calibration sets | 1 |
| Sizer-peak entries | 72,291 (43,234 shared between sites, 0 conflicts) |

Strict v2 verdict: OK.

| Series | best_bf | top op | gap_pct | Nearest family (fdist, d_bf) |
|---|---|---|---|---|
| Size_um | 1.6231 | `zl.range_pack` | −1.49% | local `cfpb_hmda2023_lar_closing_costs_f64:hmda2023_discount_points_f64` (0.1548, 58%) |
| Asphericity | 6.4691 | `zl.tokenize_numeric_sorted` | −7.39% | `tr_train:pglib_opf_branch_f64_interleaved` (0.3584) |

There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics:** I re-ran `tools/autocollect/gate.py`. It passes with no warnings and the totals above.
- **Reproducibility:**
  - I ran `verify.sh` myself (about 11 s). Every sample was re-derived on an independent chunk-placement path and matched byte for byte. The manifest totals and the ingest NaN and null-record totals also match.
  - `build.sh` and `verify.sh` contain no network calls.
  - `download.latest.log` shows all 1,614 files passed MD5 and full-decode checks.
- **Bytes:** I inspected 7 samples spanning both sites and all months with `struct`.
  - Size_um has 0 f32-exact values in the inspected samples, a heavy right tail, unsorted arrival order and very few adjacent repeats.
  - Asphericity is a dictionary of irrational values (100/√3, 100/√2, 100/√6, …) with a 100.0 cap at 19.65% globally.
  - Per day, the 100.0 share (2–32%) and the NaN share (0.1–11.5%) move smoothly with median particle size. That is a population effect, not a regime change.
  - All 2,742 sample hashes are unique.
  - For 6 samples, every 8,000-byte chunk occurs verbatim in the source `.h5`.
  - Bytes per particle (131 for the largest files, up to 518 for small files because of fixed overhead) match the file sizes, so nothing is truncated.
- **Conversion:** there are no remaps or helper overlays, and only decoded typed values are emitted. The skipped files account for the realized scope: Mt Helmos 2024-12-02 has all 49 files below 1,000 particles, so 33 of the 34 pinned days produce samples.
- **Rights:**
  - I fetched `https://docs.cloudnet.fmi.fi/` and confirmed the CC BY 4.0 quote verbatim.
  - The API docs describe anonymous raw-file download with no extra terms, and `/api/instruments` marks `wibs-5` as downloadable.
  - No credentials appear in any script, and the data contain no personal content.
- **Novelty:** `novelty.py` was run from a /tmp copy patched only so that one malformed corpus URL no longer crashes the parser.
  - Only the cloudnet.fmi.fi raw-files host is shared, with other instrument types.
  - There are no WIBS, bioaerosol or asphericity matches locally, in the registry, the ledger or downstream.
  - `--type`, `--instrument` and `--archive` each return 0.
- **Homogeneity:** one instrument, one calibration (enforced) and one quantity and unit per series. The two sites differ only in ambient population.

## Notes for the future

- The licence evidence URL `https://docs.cloudnet.fmi.fi/license.html` in the manifest notes, the README and the card returns 404. The statement itself lives in the License section of `https://docs.cloudnet.fmi.fi/`, which is the citation used by the other Cloudnet recipes.
- The manifest resource note "File sizes 45,216 (empty file) to about 25 MB" is wrong for the pinned set: the largest pinned file is 7,376,448 bytes. The 25 MB figure comes from an unpinned probe file.
- The output is skewed toward a few high-concentration days: Mt Helmos 2024-10-13 contributes 1.43 M of the 7.74 M particles. Samples remain per-file natural records.
- The population supports up to about 730 MB at full coverage. A denser day stride is possible if more volume is ever wanted, but each extra sample costs its whole file, because the endpoint ignores Range.
