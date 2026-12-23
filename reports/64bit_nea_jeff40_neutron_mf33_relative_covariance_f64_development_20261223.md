# JEFF-4.0 neutron MF33 relative covariance float64 development

## Outcome

Accepted `nea_jeff40_neutron_mf33_relative_covariance_f64` after one judge repair cycle. This recipe collects the dimensionless relative covariance elements of evaluated neutron cross sections (ENDF-6 File 33) from the JEFF-4.0 neutron sub-library, one nuclide evaluation file per sample.

The corpus already has other nuclear-data quantities:
- FENDL-3.2 pointwise cross sections (`openmc_fendl32_neutron_reaction_xs_f64`)
- WMP multipole curve-fit coefficients (`github_mit_wmp_endfb71_multipole_curvefit_f64`)
- JEFF-4.0 TSL S(alpha,beta) (`nea_jeff40_tsl_incoherent_inelastic_sab_f64`), which comes from a different NEA record (`scmva-nqh68`) and a different zip.

None of them holds nuclear-data covariance, so this is a new quantity in a known domain.

Repair 1 fixed two defects:
1. `n_6-C-013g.jeff` (237,246 values) re-used C-12's MF33 blocks verbatim. It is now excluded by a block-level `near_duplicate_blocks` rule, which build.py and verify.py implement separately.
2. The 141 LB=2 F_k values were labelled as covariance elements, but per ENDF-102 they are fractional standard-deviation components. They are no longer emitted.

## Source and rights

- Record: <https://data.oecd-nea.org/records/e9ajn-a3p20>, "JEFF-4.0 Evaluated Data: neutron data", published 2025-06-19, DOI 10.82555/e9ajn-a3p20.
- File: `JEFF40-Evaluations-Neutron-593.zip`, the record's only file.
  - 608,170,633 bytes
  - published md5 `51d00ee7bf1491d428f9b30a9782e41d`
  - sha256 `202c43e8bbea9ed530b6368cc7ef9fc919776e87bc79db5d4bbde937a999472f`
  - 593 members, sorted name list pinned (sha256 `34d8e3af…7cb7`).
- License: record `metadata.rights` is exactly `[cc-by-4.0]`, and access is public/open. `download.sh` re-validates rights, DOI, title, date, the file key, size, md5 and sha256.
- Attribution: JEFF project / OECD NEA. The sub-library adopts evaluations from TENDL-2023/2025, IAEA INDEN, JENDL-4.0/5.0 and ENDF/B-VIII.1; these are credited in the README.

## Shape and conversion

- **Natural record:** one ENDF-6 nuclide evaluation file (`n_<Z>-<Sym>-<A>[g|m|n].jeff`). The zip is streamed, never extracted.
- **Sample content:** every kept relative covariance element of the file, in stored MT / subsection / sub-subsection order.
- **Kept NI LIST items:**
  - LB=1: F_1..F_{NP-1}
  - LB=5, LS=1: the NE(NE-1)/2 upper-triangle values
  - LB=5, LS=0: the (NE-1)^2 values
  - LB=6: the (NER-1)(NEC-1) values
- **Dropped:** energies, HEAD/CONT/LIST control words, NC sub-subsections, absolute LB=0/8, two-grid LB=3/4, and LB=2 standard-deviation components.
- **Conversion:** each 11-character decimal field is parsed once to binary64 and written little-endian. There is no float32 step, symmetrization, unpacking or rescaling.
- **Structural guards (fatal for the whole build):** the count formula for each LB/LS, monotone energy grids, zero padding, and exact line consumption per MT section.

Selection, in sorted member order:
1. no MF33
2. no relative values
3. fewer than 100 values
4. constant stream
5. degenerate fill (mode share >= 0.99)
6. byte-identical stream
7. near-duplicate blocks: at least 90% of the kept values sit in NI LIST blocks whose sha256 already occurs in an earlier kept member.

## Accepted output

- Members considered: 593
- Excluded: 14
  - 11 `no_mf33` (H-3, He-3, N-14, O-18, Cr-54, Co-59, In-113, In-115, Pa-231, Pa-233, U-237)
  - 1 `below_min_values` (H-2, 36 values)
  - 1 `degenerate_fill` (Ir-192n, 99.2% zeros)
  - 1 `near_duplicate_blocks` (C-13, share 1.0, duplicate of C-12)
- Primary samples: 579
- Primary values: 12,842,473
- Primary bytes: 102,739,784
- Values per sample: min 113, median 14,594, max 1,241,100 (Na-23). 11 samples have fewer than 1,000 values.
- Values by LB: LB=6 8,947,588; LB=5 3,893,079 (16,098 LS=1 and 44 LS=0 records); LB=1 1,806.
- Exact zeros: 30.5%. Negative values: 25.3%.
- Cross-material values: 142,074 (1.11%), in 298 of 38,303 subsections.
- |x| > 10: 5,049 values. |x| >= 1e5: 10 values, all in Mn-55 MT856, maximum 3.648e9.
- Highest remaining block-reuse share: Fe-58 at 0.563 (from Fe-57).
- Aggregate sha256: `b768ed9fb500154196204dec296eec8153f701802d17613550eb443db7820bf0`
- Strict v2: STRONG. The nearest family is `desi_dr1_redrock_template_coeff_f64`: fdist 0.425, d_bf 0.59, c_top3 0.49. Own best_bf is 2.27 (top op `zl.range_pack`), and gap_pct is +39.14. Redundant series, sibling clones, fill warnings and interleave warnings are all empty.

## Judge checks

- **gate.py:** PASS, no warnings.
- **verify.sh:** I ran it myself and it printed `verify_ok`. It re-derives all 579 samples, the 14 exclusions and the near-duplicate detail.
- **selftest.py:** I re-ran it from `/tmp`: `selftest_ok values=30 cases=10`. It includes the subset member (excluded at share 1.0) and the share-0.7 member (kept).
- **Third walker:** I wrote my own ENDF MF33 walker (fixed columns, sharing no code with the recipe). It reproduces the stored bytes exactly for 9 members: U-236, Pu-241, Pu-242, Am-243, Fe-56, Mn-55, C-12, U-235 and Na-23. In each LB=2 file, the single MT102 LB=2 record is skipped, giving the expected -35/-30/-37/-39 values.
- **Raw text:** Mn-55 MT856 is LB=5 LS=1 with NE=16, NT=136 and a monotone 2.25-60 MeV grid. The large values sit in the matrix, not in the energies.
- **Distributions:** across 8 random samples, zeros are 4-41%, negatives 12-27%, and median |x| is about 1e-4 to 1e-2. The share of values exactly representable in float32 equals the zero share: all non-zero values are decimals that need float64.
- **Near-duplicate scan:** I hashed 8-value windows across all kept samples, skipping all-zero windows and sampling 1/8 of hashes. The median share already seen in earlier samples is 0.0. Only 3 tiny files (113-218 values) exceed 0.2.
- **Rights:** I read the record JSON myself: rights == [cc-by-4.0], files public, single file. build.sh and verify.sh contain no network access and no credentials.
- **Novelty:** `novelty.py --terms` finds no URL or record match. `--type`/`--instrument`/`--archive` return 0/0/0. `--url` crashes on a malformed corpus entry, which is a tool defect; I grepped `datasets/`, the registry and the ledger directly instead.
