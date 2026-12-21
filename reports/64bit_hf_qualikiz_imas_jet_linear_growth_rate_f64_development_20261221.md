# IMAS QuaLiKiz-v2.6.2 JET linear instability spectra float64 development

## Outcome

Accepted `hf_qualikiz_imas_jet_linear_growth_rate_f64`: native float64 linear eigenvalues of the dominant unstable mode from QuaLiKiz-v2.6.2. The quasilinear gyrokinetic code was run about 33.4 million times on JET experimental plasma profiles, and the outputs were renormalised to the IMAS gyrokinetics standard.

The corpus had no gyrokinetic or turbulence-code eigenvalue spectra. Its plasma families are measured tokamak signals (FAIR-MAST EFIT currents, soft X-ray, cameras) and stellarator equilibrium or coil code outputs (ConStellaration VMEC++, CoilStellaration). The novelty label is `new_quantity`. Strict v2 rates the family STRONG.

## Source and rights

- Original: M. Lanzarone (2025), Zenodo 10.5281/zenodo.17512415, derived from A. Ho's QuaLiKiz dataset (10.5281/zenodo.7418107, not collected).
- License: CC BY 4.0. The DataCite rightsList gives `cc-by-4.0` (SPDX) with the legalcode URI. `download.sh` re-checks this on every run.
- Access: zenodo.org returns 403 to the collection network. The file is read from the Hugging Face byte mirror `Zenodo-ML/IMAS-QuaLiKiz-v2.6.2-JET-Plasma-Profile-Instability-Spectra` at revision `f80b0c96028c2194695770327027451c95132815`.
- File: `output_IMAS_test.parquet`, 2,091,748,753 bytes, LFS sha256 `9dadcf79e6a354dcf233b9711f0a51551caac2b68d57712d852af79d3e4951d4` (confirmed via the HF tree API).
- Mirror card: hash-pinned (`685ee655…4d24`). Its YAML says `license: other`; its body states `Original License: cc-by-4.0`.
- Download: never the whole file.
  - The 457,331-byte footer tail, sha256 `c1a3caef…6785`.
  - 128 column chunks (155,949,202 bytes) by HTTP range request. Their offsets and lengths are pinned in `chunks.tsv` and re-derived from the footer on every run.

## Shape and conversion

- Source table: one table of 601,104,384 rows in 510 ZSTD row groups (509 × 1,179,936 rows plus one of 516,960), written by parquet-cpp-arrow 17.0.0.
- Row order: evaluation-major, 18 binormal wavenumbers per evaluation.
- Sample: one publisher row group of one column = 65,552 whole evaluations × 18 = 1,179,936 doubles.
  - The build checks `index == r*65552 + row//18` for every selected row group.
  - Row groups are neither regrouped nor concatenated.
- Decoding: pure-stdlib Parquet reader. It is identical, apart from the docstring, to the accepted ORFEO `orfeopq.py`: Thrift compact footer, `compression.zstd`, PLAIN dictionary page, RLE_DICTIONARY v1 pages and PLAIN fallback pages.
- Output: values are written bit-for-bit as LE float64.
- Zeros: exact zeros are QuaLiKiz's output for stable modes and are kept: `+0.0` in growth, `-0.0` in frequency.
- Fatal conditions: NaN, infinity, nulls, negative growth rates, constant samples, and samples with at least 99.9% zeros.
- Excluded columns: `index` (id, used only for the alignment check), `instability` (category), `binormal_component_norm` (wavenumber vector), and `growth_rate_norm_1` / `frequency_norm_1` (second mode, almost empty).

## Accepted output

| series | row groups | samples | values | bytes | zero fraction per sample | range |
|---|---|---|---|---|---|---|
| `growth_rate_norm_0_f64` | 0, 10, …, 500 | 51 | 60,176,736 | 481,413,888 | 0.700–0.887 (mean 0.770) | 0 to 211.334 |
| `frequency_norm_0_f64` | 0, 20, …, 500 | 26 | 30,678,336 | 245,426,688 | 0.700–0.821 (mean 0.764) | −701.754 to 126.897 |

- Total: 77 samples, 90,855,072 values, 726,840,576 bytes. Every sample has 1,179,936 values, so the median is 1,179,936.
- Strict v2 (driver):

| series | top op | best_bf | gap_pct | nearest family | fdist | mode share |
|---|---|---|---|---|---|---|
| growth rate | `zl.field_lz` | 6.62 | −6.84 | `tr_ood:ibc_zmap_f64` | 0.6185 | 0.7992 |
| frequency | `zl.range_pack` | 6.75 | −16.92 | SOFIE extinction (local) | 0.5346 | 0.7992 |

  No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`: re-ran it myself; exit 0 in 33 s, 77/77 samples ok, manifest totals matched.
- Reader provenance: `diff` against `datasets/orfeo_hpc_ipmi_processor_temperature_c_u8/scripts/orfeopq.py` shows only the docstring differs.
- Independent decode check: pyarrow is unavailable, so I parsed the footer Statistics (`min_value`/`max_value`) of the 77 selected chunks. They equal the decoded per-sample min/max for 77/77 (the writer reports −0.0 as the growth min, which equals 0.0).
- Bytes (struct, 8 samples):
  - Growth rates are never negative.
  - 0 of the about 250k non-zero values per sample are float32-exact, so these are honest doubles.
  - Spectra vary smoothly across wavenumbers.
  - Frequency is signed, with −0.0 for stable modes.
  - The two separately decoded columns have identical zero masks on all 26 shared row groups.
  - All 77 sha256 values are unique.
  - About 42% of evaluation blocks repeat the previous one and about 45% are entirely zero. This is real structure of a scan over stability, not concatenation.
- Wavenumber vectors: range-fetched the three `binormal_component_norm` chunks for rg 0, 250 and 500 (739, 512 and 354 bytes). There are three vectors, the standard QuaLiKiz k_y grid scaled by √2, 2 and √(4/3). My reading is a per-input QLK-to-IMAS rescaling (not documented by the deposit). The growth-rate convention stays the same, so the family is homogeneous.
- Rights: read the DataCite JSON (cc-by-4.0, creator Lanzarone, Dataset) and the pinned mirror README myself.
- Network use: no credentials; network access only in `download.sh`.
- Novelty:
  - `novelty.py --url` crashes on a malformed URL in another recipe (`Invalid IPv6 URL`).
  - The terms-only run (qualikiz, gyrokinetic, quasilinear, IMAS-QuaLiKiz, 17512415, 7418107) matches only this candidate.
  - `--type`/`--instrument`/`--archive`: 0 hits each.
  - A manual grep of `datasets/` and `attempts/dataset_status.tsv` finds no QuaLiKiz or gyrokinetic sources.
- Sample boundary: a single-table source with no file-level partition. The publisher's row group is the bounded unit needed to stay under the 1 GB cap, and alignment to whole evaluations is enforced. This is the column-over-partition pattern accepted for the taxi, mempool and Ethereum day-file recipes.
- Caveats carried forward:
  - The deposit says the QLK-to-IMAS tools were "not fully validated"; values are emitted as published.
  - There is no per-chunk upstream hash; integrity rests on the pinned footer, exact lengths, full-decode size/count checks, and the footer statistics match.
  - The parent Ho dataset and `input_IMAS_test.parquet` must not be added later as separate families.
