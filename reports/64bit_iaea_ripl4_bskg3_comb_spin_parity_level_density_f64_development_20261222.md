# IAEA RIPL-4 BSkG3 + combinatorial level-density float64 development

## Outcome

Accepted `iaea_ripl4_bskg3_comb_spin_parity_level_density_f64`. The recipe collects the BSkG3 Skyrme-HFB plus combinatorial microscopic nuclear level densities that S. Goriely provided to the IAEA Reference Input Parameter Library RIPL-4 in 2025.

This is the first RIPL or nuclear-structure statistical-model family in the corpus. The nearest local nuclear families hold different material:

- `openmc_fendl32_neutron_reaction_xs_f64`: evaluated neutron reaction cross sections.
- `github_mit_wmp_endfb71_multipole_curvefit_f64`: windowed-multipole fit coefficients.

Here the material is the density of excited nuclear states per MeV, resolved in excitation energy, spin and parity.

## Source and rights

- Source: GitHub `IAEA-NDS/RIPL-4` at commit `ef97ec77008f2728da708221abfacf4ad01ef08a` (main, 2026-12-18). Files are fetched from raw.githubusercontent.com because nds.iaea.org/RIPL-4 returns 403 to scripted clients.
- Files: `densities/total/bskg3-comb/z008.tab` to `z110.tab` (103 files, 468,857,412 bytes), plus `bskg3-comb-tab.readme` (3,217 bytes) and `LICENSE.md` (846 bytes).
- Pinning: each file's size, git blob SHA-1 and SHA-256 are in `scripts/files.tsv`.
- License: CC BY 4.0. The pinned `LICENSE.md` says: "Unless otherwise indicated, numerical data developed and distributed as part of RIPL-4 are made available under the Creative Commons Attribution 4.0 International (CC BY 4.0) licence", and "RIPL-4 numerical data --> CC BY 4.0". The code in the repository is MIT, but no code is collected. The bskg3-comb readme gives no other terms.
- Citation: RIPL-4, Goriely et al. 2025 (EPJA, submitted) and Grams et al. 2023 (BSkG3).

## Shape and conversion

The natural record is the publisher's isotopic-chain file zXXX.tab, one file per Z. The readme says: "Each isotopic chain is included in a zxxx file".

Each nucleus in a file has two blocks of 60 rows: positive parity, then negative parity. Each data row has the format `(f7.2,f7.3,1x,1p,53e9.2)`.

The recipe keeps only the 50 spin-resolved RHO columns:

- J = 0..49 for even A;
- J = 1/2..99/2 for odd A.

U, T, NCUMUL, RHOOBS and RHOTOT are parsed and validated but not emitted.

Conversion:

- Each decimal e9.2 field is converted with `float()` to the correctly rounded binary64 value, with no rescaling.
- Values are written little-endian in native order `[nucleus (ascending A)][parity +, -][energy 0.25..200 MeV][J]`. Each nucleus contributes 2 × 60 × 50 = 6,000 values.

The strict fixed-width parser aborts on:

- overflow asterisks, 3-digit exponents, NaN, negative or unnormalised fields;
- a wrong U grid, a wrong Z, or a header that does not match the parity of A;
- broken banner pairing.

A separate regex-free token parser in `verify.py` re-derives every sample byte for byte. A self-test makes both parsers reject 23 mutations of a synthetic file.

Float64 is required by range, not chosen for convenience: 9.1% of values exceed the float32 maximum, up to 6.94e68.

## Accepted output

- Source files: 103 (Z = 8..110, every file in the directory)
- Nuclei: 7,677
- Primary samples: 103
- Primary values: 46,062,000
- Primary bytes: 368,496,000
- Minimum sample: 132,000 values (z008, 22 nuclei)
- Median sample: 498,000 values
- Maximum sample: 648,000 values
- Exact zeros: 14,148,196 (30.7%), ranging from 15.9% (z109) to 66.2% (z008). These are genuine model values (no states at that U, J, π).
- Values above the float32 maximum: 4,202,938 (9.1%), reaching 17.4% in z110
- Value range: 2.48e-5 to 6.94e68
- Strict v2: STRONG
  - best_bf 11.94; top operation `zl.tokenize_numeric_sorted`; gap_pct -17.8
  - nearest family `tr_train:power_global_reactive` at fdist 0.536 (d_bf 0.173, c_top3 0.649)

## Caveats

- These values are computed model output with 3 significant digits.
- The two parity blocks are strongly correlated: 71.7% of negative-parity values exactly equal their positive-parity counterpart, i.e. 35.8% of the payload.
  - Rows become identical mostly at high excitation energy: 6–7% of nuclei have identical positive- and negative-parity rows at low U, 77% at 200 MeV. This reflects parity equilibration.
  - About 6% of nuclei have fully parity-symmetric blocks.
  - This redundancy is native to the source and is kept.
- RIPL-4 is a living repository. The commit pin plus per-file content hashes make the build reproducible.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself. It passed in 25 s (`verify ok: samples=103 nuclei=7677 values=46062000 bytes=368496000 zero_share=0.3072 above_f32_max_share=0.0912`).
- **Local-only build:** `build.sh`, `build.py` and `ripl_common.py` read only `.data/downloads`. No network calls and no credentials appear in any script.
- **Upstream pinning:** `git ls-remote` confirms ef97ec77 is main. The GitHub contents-API listing of `densities/total/bskg3-comb` at that commit matched all 103 pinned sizes and git blob SHA-1 values, so the 100 SHA-256 values recorded after download are anchored to content hashes.
- **Bytes, six samples (z008, z026, z050, z082, z092, z110), decoded with struct:**
  - no sign bits;
  - every non-zero value lies on the 3-significant-digit lattice (`float('%.2E'%v)==v`);
  - exponents span -4..68;
  - 14.6k to 52k distinct values per sample;
  - energy growth and a bell-shaped spin profile, with the peak moving from J=4 to J=12 as energy rises.
- **Spot check:** 4,800 random (row, J) values from 12 files, read with my own fixed-width slicing of the raw text: 0 mismatches.
- **Duplicates:** 0 duplicate nucleus blocks among 7,677. z008 vs z009 share 0.3% of non-zero values. I quantified the parity redundancy (above) and judged it native physics.
- **Rights:** I read the downloaded `LICENSE.md`, the bskg3-comb readme and the top-level RIPL-4 README. None of them gives other terms for these tables.
- **Novelty:** `novelty.py` on the URLs, the terms (RIPL, level density, bskg3, Goriely, TALYS, nuclear level) and the breadth keys found only substring false positives and this staging recipe. The vocabulary has no level-density type.
  - Labelled `new_source`, not `new_modality`, because computed nuclear-data tables already exist at 64 bit.
- **Natural record:** the per-Z file is the publisher's unit. Each 6,000-value nucleus block would clear the median floor on its own, so the per-file grouping does not help pass any floor.
