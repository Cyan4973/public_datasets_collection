# JEFF-4.0 proton MF6 Kalbach-Mann emission spectrum float64 development

## Outcome

Accepted `nea_jeff40_proton_stable_mf6_kalbach_emission_spectrum_f64`. The source is the JEFF-4.0 evaluated proton sub-library for stable targets.

It is distinct from the two accepted JEFF-4.0 recipes:
- `nea_jeff40_tsl_incoherent_inelastic_sab_f64` (TSL record scmva-nqh68, MF7 S(alpha,beta)).
- `nea_jeff40_neutron_mf33_relative_covariance_f64` (neutron record e9ajn-a3p20, MF33 covariances).

This recipe uses a separate NEA record and emits a quantity the corpus does not yet have: charged-particle-induced continuum emission spectra and the Kalbach precompound fraction (ENDF-6 MF6/MT5, LAW=1, LANG=2).

## Source and rights

- Source: OECD NEA Data Bank record `h1k1t-vfy36` (DOI 10.82555/h1k1t-vfy36), "JEFF-4.0 Evaluated Data: proton data for stable targets", published 2025-06-18.
- File: `JEFF40-Evaluations-Proton-Stable.zip`, the record's only file.
  - 199,066,952 bytes.
  - md5 `4c71d97d1004f96175fede1db4a1cb46`.
  - sha256 `70c0ec80555eb976889f8e0c642d4a80fc08e2be5bb65e7801d686d9e92fca86`.
  - 288 members, 906,134,133 bytes of ENDF-6 text. The sorted member list is pinned.
- License: CC-BY-4.0.
  - The record's `metadata.rights` is exactly `[cc-by-4.0]`.
  - Access is record/files public and open, with no embargo.
  - The grant covers the exact data object.
- `download.sh` re-validates on every run: title, publication date, rights, single file key, size, md5, sha256 and the member list. It also decodes a probe member, Al-27.
- The NEA endpoint ignores HTTP Range, so each download attempt restarts from scratch, behind a stall guard.

## Shape and conversion

Each natural record is one target-nuclide ENDF-6 evaluation file (one MAT). From its MF6/MT5 section, every LAW=1 LANG=2 LIST record holds continuum tuples `(E', b0, r)`. They are de-interleaved into two homogeneous series, kept in stored order: product, then incident proton energy, then E'. Each 11-character ENDF decimal is converted once with `float()` to IEEE-754 binary64 and written little-endian.

Not emitted:
- the E' grid (a coordinate)
- yields and interpolation tables
- LANG=1 subsections (residual recoil spectra with LIP copies, and gamma)
- LAW 0/2/5/6/7 bodies

Fatal structural checks:
- `NW == NEP*(NA+2)`
- E' non-decreasing within each LIST
- `b0 >= 0`
- `0 <= r <= 1`
- every section consumed exactly up to SEND

Some MF1 comment text contains non-ASCII bytes, so the text is decoded as latin-1. Numeric fields are still parsed strictly.

## Accepted output

- Members considered: 288. Kept: 257 per series.
- Excluded: 31, the same for both series.
  - 3 with no MF6/MT5: H-1, He-3, He-4.
  - 28 with zero Kalbach tuples: H-2 plus the non-TENDL LAW=7 evaluations (Li, Be, C, N, O-16, Ti-49, Cu-63, Y-89, Rh, Pd, Ag, Ta, W, U-235/238).
- Series `jeff40_proton_mf6_mt5_kalbach_b0_emission_spectrum_f64`:
  - 257 samples, 3,034,878 values, 24,279,024 bytes.
  - 1.49% exact zeros, 10.84% at the 1e-19 floor, no negatives.
  - One value of 1.396565e+6 in O-18 is a source artifact kept as stored. The next largest value is 6.82e-4.
- Series `jeff40_proton_mf6_mt5_kalbach_precompound_fraction_r_f64`:
  - 257 samples, 3,034,878 values, 24,279,024 bytes.
  - 21.29% exactly 1, 2.89% exactly 0.
  - Largest per-sample mode share: 0.327 (Pb-208).
- Both series together: 514 samples, 48,558,048 bytes.
- Sample size: 9,620 to 12,546 values, median 11,910.
- Tuples by product: n 589,479, p 591,082, d 474,672, t 442,747, 3He 401,513, alpha 535,385.
- Aggregate SHA-256: `fd6be376e6d5793c20c857844bbeeffb4535312fe4ec04699dff3e722dc4bed9`.
- Strict v2: STRONG.
  - b0: nearest is `cfpb_hmda2023_lar_closing_costs_f64` at fdist 0.222 (d_bf 0.63), gap -4.63%.
  - r: nearest is `materialscloud_li_electrodeposition_phasefield_order_parameter_f64` at fdist 0.444, gap +15.23%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings.
- `verify.sh`, run by the judge: rc=0, `verify_ok`.
  - The independent position-based reader reproduced all 257 × 2 samples byte-for-byte.
  - Index stats, exclusions and manifest totals all matched.
- `build.sh`: reads only the local pinned zip. The self-test passed (`selftest_ok` in the build log). No network calls or credentials in build, verify or the Python scripts.
- Bytes, checked with struct on Al-27, Fe-56, O-18, Sn-120 and Pb-208, then aggregated over all samples:
  - Every b0 value is a 7-significant-digit decimal, with decades 1e-19 to 1e-4 peaking at 1e-9 to 1e-8 /eV.
  - The only float32-exact values in either series are the exact 0 and 1 values, so float64 is the honest width.
  - The realized fractions match the README and manifest.
- O-18 anomaly: the raw source line 5896 reads `1.396565+6` literally, so this is not a parser slip.
- Near-duplicates: joint lzma of six isotope pairs is 0.98–1.00 of the separate sizes. At most 0.1% (b0) or 3.7% (r) of distinct values are shared, so there is no near-duplication across members.
- Homogeneity:
  - All 257 kept members are SCK-KIT EVAL-FEB25 files citing TENDL-2023.
  - LANG=2 products are exactly the six light ejectiles in every member.
  - LIP is 0 throughout, with zero discrete tuples and zero blank fields.
- Rights: the judge read the saved and the live record JSON. Rights are `[cc-by-4.0]`, files are public, and the zip is the only file.
- Novelty:
  - `novelty.py --terms` found no prior MF6 or Kalbach family, locally or downstream.
  - The breadth-key query returned 0/0/0.
  - `novelty.py --url` crashed on another recipe's malformed URL (a tool issue). A manual grep for `data.oecd-nea.org` shows only the two JEFF siblings, which hold different records and quantities.
