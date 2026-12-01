# CoilStellaration coilset normalized field-error float64 development

## Outcome

Accepted `hf_coilstellaration_coilset_field_error_curvature_f64` from metrics/part-0.parquet of Proxima Fusion's
CoilStellaration Hugging Face dataset, pinned commit `518e95068887fb4a539f01cd5a319b42c27f355b`.

This family is distinct from the accepted `hf_constellaration_vmecpp_stellarator_equilibrium_fourier_f64`. That
recipe keeps VMEC++ ideal-MHD equilibrium Fourier spectra from the separate ConStellaration dataset. This one keeps
the evaluated field-error maps of optimized stellarator coilsets. Those maps come from REGCOIL, optionally refined
by DESC, and are evaluated by Biot-Savart on the plasma boundary. The quantity and the generation process are both
different.

The dataset id still contains `curvature`. The first build also emitted `coil_curvatures`, but zlsim measured
those series as redundant with `bkg_igs_galileo_broadcast_ephemeris_f64` (distance 0.037/0.040, <1% loss), so
they were dropped. README and manifest describe the realized scope accurately. The header comments of build.sh
and verify.sh still mention curvature; that is cosmetic only.

## Source and rights

- Source: `https://huggingface.co/datasets/proxima-fusion/coilstellaration`, commit `518e9506…`
- Primary file: `metrics/part-0.parquet`, 1,069,718,219 B, SHA-256 (LFS oid)
  `a5b0ca138842ad8f9a2b689067663c206ad7169ca29387b8c9d0c4e6ee8155da`
- Origin mapping: leading byte ranges and footers of the four `results` parquet files, 28.7 MB of 309 MB. Each
  range is SHA-256 pinned. They are used only for the `regcoil_metrics_id` and `desc_metrics_id` columns.
- Total pinned download: 1,098,390,819 B, including the 16,435 B dataset card
- License: MIT. The card front matter says `license: mit` and the body says
  "**Curated by:** Proxima Fusion **License:** MIT". This dataset-level grant covers all configs, including
  `metrics`. The card states the dataset contains no personally identifiable information. The repo is public
  and ungated.

## Shape and conversion

Each natural record is one coilset's full metrics object, which is one parquet row (`id`, `json`). A sample is
that object's `normalized_field_error` array:
- shape (81, 161), C order
- poloidal θ_k = (k+½)π/81 varies fastest; toroidal ζ_j = 2πj/(161·nfp) varies slowest
- written as raw little-endian IEEE-754 float64

The source uses two encodings for the arrays:
- **1,237 rows** hold base64 `.npy` blobs (`<f8`, not Fortran order). The payload after the header is written
  unchanged.
- **478 rows** hold JSON nested decimal lists. Every decimal must equal `repr(float(text))` as a Decimal, and the
  doubles are packed in C order.

The list rows are the source's documented `fixed_shape` batch: nfp=3 with 5 coils (416 rows), plus 55 nfp=3 rows
with a null `n_coils_per_half_period`. The surface lattice `surf_eval_coords` is checked on every row (tolerance
1e-12).

REGCOIL-only and DESC-refined coilsets go into separate series because their statistics differ. Median per-sample
max is about 0.04–0.05 for DESC and about 0.30 for REGCOIL. Origin is taken from the official results id
columns: all 343,272 ids map to exactly one origin.

Not emitted:
- `quadratic_flux` and `local_quadratic_flux`
- `coil_curvatures` and `coil_torsions`
- the coordinate arrays and the scalars

## Accepted output

| series | samples | values | bytes | npy blob / JSON list |
|---|---:|---:|---:|---:|
| `desc_normalized_field_error_f64` | 818 | 10,667,538 | 85,340,304 | 566 / 252 |
| `regcoil_normalized_field_error_f64` | 897 | 11,697,777 | 93,582,216 | 671 / 226 |
| total | 1,715 | 22,365,315 | 178,922,520 | 1,237 / 478 |

- Every sample has 13,041 values (104,328 B). 0 part-0 rows are rejected.
- DESC value range: 3.47e-11 to 0.999998. 81 maps reach ≥ 0.99.
- REGCOIL value range: 6.20e-9 to 0.999997. 73 maps reach ≥ 0.99.
- The ratio is bounded by 1, so these high values are poor coil designs, not corruption.
- nfp mix: 2–5, with nfp=3 over-represented (425 DESC, 428 REGCOIL). This follows the card's sampling design:
  about 56,600 `fixed_shape` samples against 6,000–14,000 for each other combination.
- zlsim (driver): verdict OK.
  - DESC: nearest `gmn_meteor_trajectory_orbit_summary_f64:inclination_deg_f64` at 0.0512, 18% loss.
  - REGCOIL: nearest `…:arg_perihelion_deg_f64` at 0.0516, 14% loss.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings (22,365,315 values, 178,922,520 B, median 13,041, width 64).
- **Reproducibility:**
  - I ran `verify.sh` myself: exit 0 in 104.6 s. Every sample was re-derived and byte-compared, and the index,
    sha256, min/max, ingest stats and manifest totals matched.
  - build.sh, verify.sh and the scripts have no network calls.
  - The current download.sh (modified 21:35) was run by the driver at 21:43, with all pinned SHA-256 values
    validated.
  - `minipq.py` differs from the accepted ConStellaration copy only in its docstring.
- **Independent decode:** I decoded row group 5 (44 rows, both encodings) with plain base64/npy slicing and list
  flattening. All 44 matched the stored files byte for byte.
- **Width and precision:** I sampled about 2.2M values over the four origin × encoding groups.
  - 0 values are float32-exact.
  - Significant digits are dominated by 15–17.
  - The JSON-list and .npy-blob rows have identical trailing-zero mantissa profiles, so the list rows are full
    f64 and not truncated.
- **Degeneracy:** Every inspected sample has 13,041 distinct values out of 13,041. There are no zeros, no values
  above 1, no non-finite values, and no fill warnings.
- **Near-duplicates:** I measured nearest-neighbour L∞ over 64 fixed log10 positions across all 1,715 samples.
  The minimum is 0.50 decades and the median 1.23, so there are no near-copies within or across series.
- **Lattice order:** Mean |Δlog10| at lag 1 (0.16 DESC / 0.08 REGCOIL) is below lag 81 (0.22 / 0.28), which is
  below lag 161 (0.33 / 0.40). This matches poloidal-fastest order.
- **Rights:** I read the downloaded card: MIT in both the front matter and the body, plus the no-PII statement.
  There are no credentials in any script.
- **Novelty:**
  - `novelty.py --url` matched only the sibling ConStellaration recipe.
  - `--type stellarator_coil_field_error_map` and `--instrument` returned 0 matches; `--archive huggingface`
    returned only the sibling.
  - The vocabulary has no coil or field-error map family, and the downstream term search found nothing.
  - Labelled `new_quantity`.
