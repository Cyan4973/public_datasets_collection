# JEFF-4.0 neutron sub-library: MF33 relative cross-section covariance elements, float64

This recipe collects the dimensionless **relative covariance elements** of
evaluated neutron cross sections, stored in ENDF-6 File 33 (MF33), from the
JEFF-4.0 neutron sub-library of the OECD NEA Data Bank. One sample is one
nuclide evaluation file (for example `n_26-Fe-056g.jeff`). It holds every
relative covariance element of that file, in stored MT / subsection /
sub-subsection order, as little-endian IEEE-754 binary64.

## Source

- Record: <https://data.oecd-nea.org/records/e9ajn-a3p20>,
  DOI 10.82555/e9ajn-a3p20, "JEFF-4.0 Evaluated Data: neutron data",
  published 2025-06-19 by the JEFF project / OECD NEA, version index 1 (latest).
- File: `JEFF40-Evaluations-Neutron-593.zip`, 608,170,633 bytes, published md5
  `51d00ee7bf1491d428f9b30a9782e41d`. It is the record's only file.
- The zip holds 593 flat members named `n_<Z>-<Sym>-<A>g.jeff` (ground
  state) or `...m.jeff` (isomeric targets). The sorted list was resolved from
  the portal zip previewer
  (`https://data.oecd-nea.org/records/e9ajn-a3p20/preview/JEFF40-Evaluations-Neutron-593.zip`)
  and is pinned in `scripts/expected_members.txt` (sha256 `34d8e3af…7cb7`).
- The content endpoint ignores HTTP Range: a ranged GET returns 200 and the
  full body. So `download.sh` cannot resume with `curl -C -`. Instead, each
  attempt refetches into a fresh `.part` file under a stall guard
  (`--speed-limit 1024 --speed-time 120`, no `--max-time`), up to 4 attempts.
- The archive is shared with nothing else in the corpus. The accepted
  `nea_jeff40_tsl_incoherent_inelastic_sab_f64` recipe comes from the same NEA
  portal but uses a different record (`scmva-nqh68`), a different zip (the TSL
  sub-library) and a different quantity (MF7 S(alpha,beta)).

## What MF33 holds and what is kept

ENDF-6 File 33 (ENDF-102 formats manual, chapter 33) gives, per reaction MT,
the covariance of its cross section with itself and with other reactions MT1,
possibly of another material MAT1, on group energy grids:

```
HEAD [MAT,33,MT/ ZA, AWR, 0, MTL, 0, NL]
NL x CONT [XMF1, XLFS1, MAT1, MT1, NC, NI]
     NC x CONT [0,0,0,LTY,0,0] + LIST            (derivation rules: skipped)
     NI x LIST [0,0, LT|LS, LB, NT, NE / data]   (explicit covariance)
SEND
```

The NI LIST records are dispatched on LB:

| LB | form | kept |
|---|---|---|
| 1 | NT = 2·NP pairs (E_k, F_k), relative variances of the diagonal intervals | F_1 … F_{NP-1}. F_NP belongs to the last boundary energy and is a placeholder, so it is dropped. |
| 2 | NT = 2·NP pairs (E_k, F_k), fractional standard-deviation components | skipped (counted). By ENDF-102 the covariance is relative Cov = Σ_k Σ_k' P P F_k F_k', so the F_k are not covariance elements. |
| 5, LS=1 | NT = NE(NE+1)/2: NE energies, then the symmetric upper triangle | all NE(NE-1)/2 values, row-wise |
| 5, LS=0 | NT = NE(NE-1)+1: NE energies, then a full block | all (NE-1)² values, row-major |
| 6 | NT = 1+NER·NEC: NER row energies, NEC column energies, then the block | all (NER-1)(NEC-1) values |
| 0, 8 | absolute covariance / variance | skipped (counted) |
| 3, 4 | two-grid relative forms | skipped (counted) |
| other | — | fatal |

Energies (eV, 1e-5 to 2e7) and control integers are never written, so the
stream holds a single quantity: relative covariance (dimensionless; diagonal
elements are squared relative standard deviations). Cross-material
subsections (MAT1 ≠ 0) are relative covariances too and are kept. Their
value share is reported in `ingest_stats.json` and in the index
(`values_cross_material`).

### Alignment guards (fatal for the whole build)

- every LIST must satisfy its LB/LS/NE count formula
- every NC LIST must satisfy NPL = 2·NCI (LTY=0) or 2·NEI+2 (LTY=1-3)
- every energy grid must be non-decreasing within [0, 1e10] eV
- LIST padding fields after the last item must be blank or zero
- each MT section's lines must be consumed exactly: no record runs into the
  next MT, and no lines are left over
- an MT section must not appear twice
- all MF33 lines must belong to one MAT

Magnitude is deliberately **not** a guard. The authoring draft treated
|value| ≥ 1e5 as an energy leak, but the first real build showed that
Mn-55 MT856 (a correctly aligned LB=5 LS=1 block: NE=16, NT=136, monotone
energies 2.25–60 MeV) stores relative variances up to 3.6e9 just above the
reaction threshold, where the cross section is tiny. That is evaluator data,
so such values are kept and counted (`abs_ge_1e5_values`, `abs_ge_1e5_mts`
per sample). The structural checks above are what prevents an energy leak.

## Selection (build.py, re-derived by verify.py)

Members are processed in sorted name order:

1. No MF33 section: excluded (`no_mf33`).
2. MF33 present, but no LB=1/5/6 values (only absolute or skipped forms):
   excluded (`no_relative_values`).
3. Fewer than 100 kept values: excluded (`below_min_values`). These are
   handfuls of diagonal LB=1 F-values, not covariance material.
4. Constant stream: excluded (`constant`).
5. Degenerate fill: one stored value fills at least 99% of the stream.
   Excluded as `degenerate_fill`. Only n_77-Ir-192n.jeff is affected: 99.2%
   exact zeros, and the remaining entries are round-off of ±7e-15.
6. Stream byte-identical to an earlier kept member: excluded
   (`duplicate_stream`). This guards against covariance files copied
   verbatim across TENDL isotopic chains.
7. Near-duplicate blocks: excluded as `near_duplicate_blocks`. For each kept
   NI LIST record, the reader keeps its kept-value count and the sha256 of its
   kept values packed as `<d`. A member is excluded when at least 90% of its
   kept values sit in records whose hash already occurs in an earlier **kept**
   member. `ingest_stats.json` records `duplicate_of` (the kept member that
   contributes the most matched values) and `duplicate_value_share`. Only
   `n_6-C-013g.jeff` is affected (share 1.0, duplicate of C-12). Its MT51 is
   C-12's verbatim, and its MT2 is C-12's minus one NI LIST. The ten highest
   shares are listed as `top_block_reuse_shares`. The next one is Fe-58 at
   0.56 (blocks shared with Fe-57), then Cr-53 at 0.41, and Fe-58 and Cr-53
   stay. build.py and verify.py implement this rule separately.

Files that are kept but have fewer than 1,000 values are reported in
`ingest_stats.json` (`samples_below_1000_values`).

## Conversion

`scripts/endf_mf33.py` is a pure standard-library ENDF-6 reader. Each
11-character field is parsed exactly. It handles:

- the ENDF exponent without `E` (`1.234567-3`, `-1.2345+10`, ` 1.0-10`)
- a space inside the exponent (`1.26000+ 2`)
- plain and integer-looking decimals
- Fortran `D`
- blank fields (ENDF: blank = 0, counted).

The normalized decimal text is converted once with Python `float()` to
binary64. Values are stored exactly as tabulated: there is no float32 step,
no symmetrization, no unpacking of triangles into full matrices, and no
rescaling. The index min/max are computed from the stored float64 values.

## Validation

- `download.sh` checks:
  - the record JSON: title, date, DOI, rights == `[cc-by-4.0]`, the single
    file key, size and md5
  - the zip's size and md5
  - the central directory against the pinned 593-name list
  - that `n_26-Fe-056g.jeff` decompresses with a valid CRC and holds more
    than 1,000 MF33 lines.

  It also enforces the zip sha256
  (`202c43e8…472f`), computed on the first download.
- `build.sh` runs `scripts/selftest.py` first. It builds a synthetic ENDF
  tape and checks that both the build reader and the verify walker return
  exactly the expected values. The tape has:
  - MF1/MF3 stubs and a tape ID line
  - LB=1 (with blank and odd float spellings), LB=5 LS=1, LB=5 LS=0
    and LB=6
  - skipped LB=0, LB=2 and LB=8
  - NC sub-subsections with LTY=0 and LTY=1
  - a cross-material subsection, partial last lines, and SEND/FEND/TEND.

  The self-test also checks that malformed variants are rejected: a dropped
  line, a wrong NT, an unknown LB, a left-over line, and a wrong NE. It also
  checks that an energy-sized value (2e7) inside a well-formed matrix is
  kept and counted by both readers, not rejected. A near-duplicate case
  runs three synthetic members. The second holds a subset of the first's
  blocks and must be excluded (share 1.0). The third has two blocks changed,
  so only 21 of its 30 values match (share 0.7), and it must be kept. Both
  readers' block hashes and both implementations of the rule must agree.
- `verify.sh` independently re-derives every sample from the zip. It uses a
  single forward cursor over all MF33 lines of a file and a regex float
  parser, sharing no code with the build. It then re-applies the selection
  and checks:
  - the bytes
  - the index fields (counts, min/max, zero/negative/distinct counts, MAT,
    cross-material count, sha256)
  - the exclusion list (including the re-derived near-duplicate rule and its
    `duplicate_of` / `duplicate_value_share`), the floors and the 1 GB cap
  - the manifest totals.

## Authoring notes and expectations (pre-download)

- The screener inspected the zip once by accident (a range probe returned the
  full body). It found that 582 of the 593 members contain MF33 lines, with
  roughly 15.4 M raw numbers in total, about 12 M of them matrix values. The
  largest files are Na-23, Ni-59, U-233 and Fe-56 (0.6-1.25 M values each).
  A raw-stream probe (energies still included) showed zero shares of 5-76%.
- The parser was validated only on synthetic data built to the ENDF-102
  specification, because no individual JEFF/TENDL/ENDF file was reachable
  from the authoring host. The structural guards above make a mis-parse fail
  loudly rather than silently.
- Expected output: about 12 M values, about 96 MB.

## Realized scope (build of 2026-12-23, after judge repair 1)

- **579 samples, 12,842,473 values, 102,739,784 bytes.** Per sample: min
  113 values, median 14,594, max 1,241,100 (Na-23). The four largest files
  (Na-23, Ni-59, U-233, Fe-56) hold 29.5% of all values.
- Exclusions (14):
  - 11 files have no MF33: H-3, He-3, N-14, O-18, Cr-54, Co-59, In-113,
    In-115, Pa-231, Pa-233 and U-237.
  - `n_1-H-002g` has only 36 values (`below_min_values`).
  - `n_77-Ir-192n` is `degenerate_fill`.
  - `n_6-C-013g` is `near_duplicate_blocks`: 237,246 values, all of them in
    blocks copied from C-12.
  - No byte-identical whole-stream duplicates were found.
- Values by LB:

  | LB | Values | Share |
  |---|---|---|
  | 6 | 8,947,588 | 69.7% |
  | 5 | 3,893,079 | 30.3% (16,098 LS=1 blocks, 44 LS=0) |
  | 1 | 1,806 | 0.01% |

- LB=2 is no longer emitted. Its 4 records (U-236, Pu-241, Pu-242, Am-243)
  held 141 F_k values (35, 30, 37 and 39). They are still counted in
  `ni_by_lb`.
- There are 97 NC sub-subsections (skipped), no blank fields, and no
  non-zero LB=1 placeholders.
- Cross-material subsections (MAT1 ≠ 0): 298 of 38,303 subsections, 142,074
  values (1.11%).
- 30.5% of values are exact zeros (uncorrelated group pairs) and 25.3% are
  negative.
- 5,049 values have |x| > 10. 10 values have |x| ≥ 1e5, all in Mn-55 MT856
  (see above).
- 11 kept samples have fewer than 1,000 values. They are small diagonal or
  LB=1-dominated files: Si-28/29/30, Cr-50/52/53, Fe-57/58, B-11, N-15 and
  O-16, with 113 to 868 values each.
- Fill: 3 kept samples have a mode share of at least 0.8, always 0.0. They
  are U-235 (0.81), Pu-239 (0.84) and Pu-240 (0.84), whose LB=6 cross-reaction
  blocks are mostly zero. These are genuine sparse covariances and are kept.
  Na-23 (0.80) is just below the threshold.
- Aggregate stream sha256 (member, sample sha256 list):
  `b768ed9fb500154196204dec296eec8153f701802d17613550eb443db7820bf0`
  (`ingest_stats.json`).
- Changes from the previous build (580 samples, 13,079,860 values): C-13 is
  excluded (−237,246 values) and LB=2 is dropped (−141 values, which shrinks
  the U-236, Pu-241, Pu-242 and Am-243 samples). The selection is otherwise
  unchanged.

## Rights and attribution

The record's `metadata.rights` is exactly `cc-by-4.0` (Creative Commons
Attribution 4.0 International), and the zip is the record's only file. Cite:

> Joint Evaluated Fission and Fusion Project (2025). *JEFF-4.0 Evaluated Data:
> neutron data*. OECD Nuclear Energy Agency.
> https://doi.org/10.82555/e9ajn-a3p20

According to the record description, JEFF-4.0 adopts files from TENDL-2023
(updated August 2024) and the TENDL-2025 beta, the IAEA INDEN project,
JENDL-4.0, JENDL-5.0 and ENDF/B-VIII.1. These are redistributed by the NEA
under the record's license.
