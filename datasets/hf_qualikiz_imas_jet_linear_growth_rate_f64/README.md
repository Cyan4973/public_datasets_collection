# IMAS QuaLiKiz-v2.6.2 JET instability spectra: dominant-mode growth rate and frequency (float64)

This recipe collects native float64 outputs of the quasilinear gyrokinetic code
QuaLiKiz v2.6.2. The code was run about 33.4 million times on JET experimental
plasma profiles, and the outputs were renormalised to the IMAS gyrokinetics
standard (M. Lanzarone, 2025, Zenodo
[10.5281/zenodo.17512415](https://doi.org/10.5281/zenodo.17512415), CC BY 4.0).
Each evaluation scans a fixed vector of 18 binormal wavenumbers and reports,
per wavenumber, the linear eigenvalue of the most unstable mode:

| series | source column | meaning | stable-mode value |
|---|---|---|---|
| `growth_rate_norm_0_f64` | `growth_rate_norm_0` | normalised linear growth rate, >= 0 | `+0.0` |
| `frequency_norm_0_f64` | `frequency_norm_0` | normalised real frequency, signed (ion/electron drift direction) | `-0.0` |

This is a new modality for the corpus: turbulence-code eigenvalue spectra. The
existing plasma families are measured or reconstructed tokamak signals
(FAIR-MAST EFIT, soft X-ray, cameras) and stellarator equilibria.

## Source and access

- License: the DataCite rightsList for the DOI says `cc-by-4.0`, and
  `download.sh` checks it again. The Hugging Face mirror's YAML says
  `license: other`. Its body, which is hash-pinned, says
  `Original License: cc-by-4.0`.
- zenodo.org returns 403 to the collection network. The file is therefore read
  from the byte mirror `Zenodo-ML/IMAS-QuaLiKiz-v2.6.2-JET-Plasma-Profile-Instability-Spectra`
  at revision `f80b0c96028c2194695770327027451c95132815`.
  `output_IMAS_test.parquet` is 2,091,748,753 bytes, with LFS sha256 `9dadcf79…51d4`.
- The file is one table of 601,104,384 rows, written by parquet-cpp-arrow
  17.0.0 with ZSTD. It has 510 row groups: 509 of 1,179,936 rows and a final
  one of 516,960. Its 7 OPTIONAL columns are `index` (evaluation id),
  `binormal_component_norm`, `growth_rate_norm_0`, `frequency_norm_0`,
  `growth_rate_norm_1`, `frequency_norm_1` and `instability`.
- `download.sh` never fetches the whole file. It range-fetches the last
  457,331 bytes (the footer, sha256-pinned), then each column chunk listed in
  `chunks.tsv`: 128 chunks, 155,949,202 bytes. `chunks.tsv` was generated
  from the footer with `scripts/qlk.py plan`, and every download, build and
  verify run compares it against the footer again. Each chunk must come back as
  HTTP 206 with the exact length. A partial chunk resumes from its missing
  tail. Each chunk is then fully decoded: the page walk must reproduce the
  footer's compressed and uncompressed sizes and value count, with no nulls.

## Sample boundary

Each sample is one publisher Parquet row group of one column: 65,552 whole
evaluations × 18 wavenumbers = 1,179,936 values (9,439,488 bytes). Rows run
evaluation-major. The build checks that the `index` column of every selected
row group equals `r*65552 + row//18`, so every sample starts and ends on an
evaluation boundary. Row groups are the publisher's own storage units. They
are not regrouped or concatenated. The underlying single evaluation (18
values) is far below any useful size, and the publisher stores the table as
these row groups.

Selection (fixed and deterministic):
- `growth_rate_norm_0`: every 10th row group, 0, 10, …, 500 → 51 samples,
  481,413,888 bytes
- `frequency_norm_0`: every 20th row group, 0, 20, …, 500 → 26 samples,
  245,426,688 bytes

These row groups are spread evenly over the evaluation stream (about 10% and
5% of the source), so different JET-profile inputs are covered.

## Conversion

The decoded Parquet DOUBLEs are written bit-for-bit as little-endian IEEE 754
float64. There is no rescaling, rounding or filtering. Zeros make up roughly
75–85% of each series. They are not missing values: QuaLiKiz returns exactly
zero for modes that do not grow at that wavenumber, so the zeros are kept.
NaN, infinity, nulls, negative growth rates, constant samples, and samples with
at least 99.9% zeros are fatal.

Skipped columns:
- `growth_rate_norm_1` and `frequency_norm_1`: the second mode, almost
  entirely zero (about 22 MB raw in the whole file)
- `index`: an id, fetched only for the alignment check
- `instability`: a category code
- `binormal_component_norm`: one of three fixed 18-entry wavenumber vectors

`input_IMAS_test.parquet` and the parent Ho dataset (zenodo 7418107) are not
collected, and must not be added later as separate families.

## Parser

`scripts/qlkpq.py` is a verbatim copy of the accepted ORFEO pure-stdlib reader:
Thrift compact footer, ZSTD through Python 3.14 `compression.zstd`, a PLAIN
dictionary page, RLE_DICTIONARY v1 pages decoded through the RLE/bit-packed
hybrid, and PLAIN fallback pages. `scripts/selftest_pq.py` builds synthetic
ZSTD chunks with an independent encoder (dictionary page, mixed RLE and
bit-packed indices, PLAIN fallback, ±0.0, subnormals). It checks bit-exact
decoding, the alignment check, the value policy, and rejection of truncated or
size-inconsistent chunks. `build.sh` and `verify.sh` run it first.

## Run

```bash
bash staging/hf_qualikiz_imas_jet_linear_growth_rate_f64/download.sh   # ~156 MB of range requests
bash staging/hf_qualikiz_imas_jet_linear_growth_rate_f64/build.sh
bash staging/hf_qualikiz_imas_jet_linear_growth_rate_f64/verify.sh
```

Logs go to `.data/logs/hf_qualikiz_imas_jet_linear_growth_rate_f64/`. Samples
go to `.data/samples/<id>/<series>/rgNNN.bin`. The index is
`.data/index/<id>/samples.jsonl`, with extra fields: `row_group`,
`first_evaluation_index`, `evaluation_count`, `zero_fraction`,
`negative_zero_count`, `min`, `max` and `sha256`.

## Caveats

- The deposit says the QLK→IMAS conversion tools "were not fully validated at
  the time of conversion". Values are emitted as published.
- The two series share the same stability zero mask. `tools/autocollect/strict_v2.py gate`
  (2026-12-21) found no sibling clone between them, so both are kept. The two
  series differ: their top OpenZL operations are `zl.field_lz` and
  `zl.range_pack`, and their production gaps are −6.8% and −16.9%. Verdict:
  STRONG, with no redundant series. Nearest fdist: 0.62 (IBC z-maps) and 0.53
  (SOFIE extinction).
- The most common value (zero) takes up 0.799 of the sampled elements, just
  under the 0.80 fill-warning threshold.
- `verify_samples.py` re-checks alignment and every index field with its own
  code, but it decodes Parquet with the same `qlkpq.py` reader as the build.
  That reader is cross-checked by the synthetic self-test, which uses an
  independent encoder.
- No per-chunk hash is published. Integrity rests on the pinned footer, the
  exact lengths, and the full-decode size and count checks.
