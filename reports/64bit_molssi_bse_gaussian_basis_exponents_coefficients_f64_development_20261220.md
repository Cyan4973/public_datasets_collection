# MolSSI Basis Set Exchange Gaussian basis exponents and contraction coefficients float64 development

## Outcome

Accepted `molssi_bse_gaussian_basis_exponents_coefficients_f64` from the pinned
MolSSI Basis Set Exchange (BSE) 0.12 PyPI wheel. It took one repair cycle. The
first review found that the exact-value 90% near-duplicate rule missed
re-transcribed and sibling components, such as Sapporo original vs 2012,
DGauss vs deMon2k DZVP, DK vs non-DK, and the dunning_sf PT vs FI twins. It
also found that some kept `bse_v0` components were mostly superseded data. The
repair added three things, all reimplemented independently in `verify.sh`:

- a superseded-component filter;
- a rounded near-duplicate rule (4 significant digits, 80% containment);
- a symmetric subset pass.

This is the first basis-set material locally or downstream, at any width. It
is labelled `new_quantity` because tabulated fitted scientific parameters
already exist: ephemeris coefficients, gravity harmonics, WMP multipoles and
DESI template coefficients.

## Source and rights

- Source: `basis_set_exchange-0.12-py3-none-any.whl` (PyPI, uploaded 2026-02-19)
- Bytes: 40,139,376
- SHA-256: `8d20ea9075fa100bff28f7562333c1fc75c9723215ba4d498e05e6fa8e1594a8`
- License: BSD-3-Clause

The BSD-3-Clause LICENSE (Copyright (c) 2020 The Molecular Sciences Software
Institute, Virginia Tech) ships at
`basis_set_exchange-0.12.dist-info/licenses/LICENSE` inside the same wheel as
the `basis_set_exchange/data` JSON files. The v0.12 README states "This project
is released under the BSD 3-Clause license." The wheel contains no other
license or terms file.

## Shape and conversion

The natural record is one BSE component data file,
`basis_set_exchange/data/<family>/<name>.<ver>.json` with schema_type
`component`. BSE assembles user-facing basis sets from these files, so the
component is the deduplicated unit.

`METADATA.json` lists 776 basis sets. Resolving the 678 `role="orbital"` sets
at their latest version through their table and element files gives 686
referenced components, of which 674 have electron shells.

Each decimal token is parsed once with `float()` to IEEE binary64 and written
raw as little-endian `<d`. The two series are never interleaved:

- exponents in element, shell, primitive order;
- coefficients in element, shell, contraction row, primitive order.

Selection runs per series:

1. Superseded filter: drop a component when less than 50% of its values sit on
   elements that a latest-version orbital set takes from it.
2. Every sample needs at least 1,000 values.
3. Exponents need a distinct share of at least 0.5. Coefficients need a 0.0/±1.0
   share of at most 0.5 and a distinct share of at least 0.25.
4. Exact near-duplicate rule: skip when 90% of the multiset is inside one kept
   component.
5. Rounded near-duplicate rule: skip when 80% of the non-placeholder values,
   rounded to 4 significant digits, are inside one kept component.
6. Subset pass: drop kept components whose rounded multiset is 80% or more
   inside another kept component.
7. Keep at most 1 Lehtola HGBS component.

ECP sections and fitting roles are excluded.

## Accepted output

| series | samples | values | bytes | min / median / max values | families |
| --- | ---: | ---: | ---: | --- | ---: |
| `bse_gto_exponents_f64` | 63 | 202,358 | 1,618,864 | 1,049 / 1,949 / 22,876 | 25 |
| `bse_gto_contraction_coefficients_f64` | 84 | 631,155 | 5,049,240 | 1,014 / 2,568 / 58,516 | 23 |

- Total: 147 samples, 833,513 values, 6,668,104 bytes.
- Exponents:
  - range 8.2991764019e-05 to 3.9674449e12;
  - 2.1% f32-exact;
  - 64% of tokens have more than 7 significant digits;
  - cross-sample exact-repeat share 0.197;
  - aggregate SHA-256 `a0e6442f2c0672bedaa91376fe8064899dfc8d9a58bbc92eaf1b267a45732c65`.
- Coefficients:
  - range -639.70 to 638.17;
  - placeholders 23.0% (0.0 17.1%, 1.0 5.6%, -1.0 0.3%; at most 47.7% in any sample);
  - 5.4% have |c|>1;
  - cross-sample exact-repeat share 0.125;
  - aggregate SHA-256 `4ed333fe64ee06d69258dde1e56924771f7bbf186e32cbeb062d5235211fd9ea`.
- Skip reasons:
  - exponents: below_min_values 465, near_duplicate_of 89, replicated_exponent_set 19, near_duplicate_rounded_of 16, family_cap 16, superseded_component 6;
  - coefficients: below_min_values 340, placeholder_dominated 163, near_duplicate_of 61, near_duplicate_rounded_of 12, superseded_component 6, replicated_contraction_set 5, near_duplicate_rounded_subset_of 3.
- Strict v2: OK.
  - Exponents: best_bf 1.211, top op `zl.range_pack`, gap -7.84%, nearest USGS NSHM hazard curves at fdist 0.270.
  - Coefficients: best_bf 1.612, top op `zl.tokenize_numeric_sorted`, gap -3.8%, nearest SuiteSparse chemical-process Jacobians at fdist 0.300.
  - No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- Gate and verify:
  - `gate.py staging/<id>` passes with no warnings.
  - I ran `verify.sh` myself and it printed verify ok. It independently
    re-derives the selection and compares all 147 samples byte for byte.
  - `build.sh` reads only the local wheel; grep for curl/wget/http in the
    build and verify paths found nothing.
- Bytes: I decoded every sample with `struct`.
  - No NaN, inf or subnormal values.
  - Exponents are all positive. 67-97% of consecutive pairs decrease within
    each sample, the geometric run per shell.
  - Large coefficients (|c|>10) occur only in 13 generally contracted ANO,
    sigmaNZ, PP-5Z or core-valence samples, which is consistent with
    cancellation, not a different normalization convention.
- Near-duplicates: I matched whole shells (exponents) and whole contraction
  rows (coefficients, placeholder-only rows excluded) after rounding to 3
  significant digits. No pair of kept samples is 80% or more contained in
  another. The largest overlaps are design siblings: pob-TZVP in def2-TZVP at
  0.75, Sapporo DZP/TZP/QZP-2012 at 0.62-0.71, and def2-TZVP vs def2-mTZVPP at
  0.70. A plain value-tolerance test is not informative here: the dense HGBS
  and ANO-R samples match almost any value at 1e-3 relative tolerance.
- Selection: in both series the superseded filter removed `pople/bse_v0/3-21G.0`,
  `6-31G.0`, `6-31G-d-polarization.0` and `dunning/bse_v0/cc-pVDZ.0`,
  `cc-pV6Z.0`, `cc-pV6Z-diffuse.0`. The smallest referenced-value share among
  kept samples is 0.601.
- Rights: I read the LICENSE text from the local wheel and the v0.12 README
  license section.
- Novelty: `novelty.py --terms`, `--type/--instrument/--archive` (0/0/0) and
  `--vocabulary` found no basis-set material locally, in the registry, in the
  ledger or downstream. `--url` crashes with the known IPv6 parsing bug, and a
  manual grep for the host and package found nothing.
