# PubChem NCGC qHTS concentration-response percent activity float64 development

## Outcome

Accepted `pubchem_ncgc_qhts_concentration_response_activity_f64` after one repair cycle.

The family holds the normalized percent activity that NCGC (NIH Chemical Genomics Center, now NCATS) published for each tested concentration of each compound in its 1536-well quantitative high-throughput screening (qHTS) titrations of the MLSMR library. One sample is one PubChem BioAssay AID data table.

Nothing comparable exists in the corpus at any width: there is no screening or concentration-response family locally, in the registry, or downstream. The only other PubChem family is `pubchem_cid_monoisotopic_mass_f64`. It is built from a different file (Compound CID-Mass) and holds a different quantity (computed molecular mass).

Repair 1 removed AIDs 720579 (17.57% exact 0.0) and 743266 (38.41%). In both, the depositor had censored one side of the distribution to exactly 0, which is a different generation regime. Repair 1 also added a pinned exact-zero share bound of 5%, enforced at download validation, build and verify.

## Source and rights

- Data: `https://ftp.ncbi.nlm.nih.gov/pubchem/Bioassay/CSV/Data/<range>.zip`, member `<range>/<AID>.csv.gz`.
  - Members are fetched by HTTP byte range, located through a suffix-range read of each zip's central directory. Offsets are re-derived on every run because PubChem regenerates the range zips.
  - Each member's CRC32 and uncompressed size are pinned in `aids.tsv`.
  - 30 members come from 12 range zips, 635,419,685 compressed bytes in total.
- Metadata: PUG REST `assay/aid/<AIDs>/summary/JSON` and `/description/JSON`, checked on every run. Checks: SourceName NCGC, SIDCountAll equal to the pinned value, project_category mlpcn, and exact `Activity at <conc> uM` result names with unit percent, type float and a dose-response id.
- License: the PubChem FTP README Fair Use Disclaimer, "NCBI itself places no restrictions on the use or distribution of the data contained therein".
  - The submitter-IP caveat does not apply, because every AID was deposited by NCGC, an NIH intramural centre (US Government work, 17 USC 105).
  - The disclaimer is the same one used by the accepted `pubchem_cid_monoisotopic_mass_f64`.
  - The README sha256 `1e6b69ec566f1d5e76a0ab43d979a6b58129090d269ecbaea6ffb5d4aaf855cf` is recorded, and download.sh re-checks the disclaimer text.

## Shape and conversion

AIDs were selected by checks, not names, at author time:
- SIDCountAll ≥ 300,000;
- mlpcn project category;
- ≥ 6 exact unprefixed `Activity at <conc> uM` PERCENT float dose-response columns;
- a 400 KB prefix with ≥ 3 values per row and ≥ 80% of [1,10) tokens written with 4 decimals, which rejects 4-significant-digit tables;
- byte-identical depositions dropped (2289 = 2288).

64 AIDs qualified. Every second one was pinned (32), and the two censored AIDs were then removed, leaving 30.

Each data row (numeric PUBCHEM_RESULT_TAG) contributes its non-empty `Activity at` cells, in published row order (activity-score sorted) and then in strictly increasing concentration order. Blank cells are skipped and counted; they are columns of another plate ladder in the union column set. Each token is parsed once with `float()` and written as IEEE-754 binary64 little-endian. The 4-decimal lattice is not float32-representable, so float64 is the native width.

Fit parameters, potency, efficacy, scores, outcomes, SMILES and IDs are not emitted. There is no clipping, rescaling or imputation.

## Accepted output

- Primary samples: 30, one per AID.
- Primary values: 52,631,186.
- Primary bytes: 421,049,488.
- Sample size: minimum 1,216,309 values (AID 2100), median 1,815,350.5, maximum 2,312,179 (AID 504648).
- Data rows per AID: 300,904–424,003. Activity columns: 6–26.
- Distinct values per AID: 83,795–714,361.
- Off-lattice (e-notation or more than 4 decimals) token share: at most 0.08%.
- Exact-zero share: minimum 4e-6 (2100), median 0.27%, maximum 3.29% (588855). The bound is 5%.
- Strict v2: OK.
  - best_bf 2.9873, top operation zl.range_pack, production gap +1.62%.
  - Nearest family is `globalcmt_catalog_f64:globalcmt_mpp_f64` at fdist 0.0402, but d_bf 0.351 and c_top3 0.368, so it is not a clone.
  - The redundant, sibling, fill and interleave lists are all empty.

## Judge checks

- `gate.py` PASS, with no warnings.
- `verify.sh` run by the judge: exit 0, `verify_ok samples=30 total_size_bytes=421049488 values=52631186 median_values=1815350.5`. This is an independent whole-member DictReader re-derivation with byte equality, CRC32, exact-zero recount and duplicate-multiset checks.
- Bytes: all 30 samples decoded with stdlib `array`/`struct`.
  - 4-decimal lattice share 0.9992–1.0000 and float32-exact share 0.0014–0.073, so the width is honest.
  - p01 −124 to −2.2 and p99 5 to 117, with documented artifact extremes up to −91,247.8 / +698,117 (AID 504832).
  - Near-symmetric around 0: count(0<x<1)/count(−1<x<0) is 0.53–1.35.
- Exact zeros, investigated in 588855, 652104 and 2100:
  - The zeros are written as `0`, sit in specific concentration columns, and are not marked in `Excluded_Points`.
  - They are spread uniformly across SID blocks of 1,408 (about 3.4% in every block of the affected columns), so they are not whole-plate dropouts. This is a systematic NCGC placeholder rather than one-sided censoring.
  - They are disclosed in the README and manifest and stay far below the fill threshold.
- AID 492947's narrow range is a low-noise assay with the same PERCENT unit and "% Activity at given concentration" descriptor.
- The EPAC1 agonist/antagonist pair (720707/720709), joined on 364,940 SIDs: 0.19% equal cells, correlation −0.02, 0.2% negation pairs. These are separate readouts, not transforms of each other.
- Rights: opened the downloaded README myself and confirmed the disclaimer. The PUG summary shows SourceName NCGC for all retained AIDs. No credentials appear in any script.
- Novelty: novelty.py `--url`/`--terms` (through a scratch wrapper, since the stock URL matcher crashes on an unrelated malformed corpus URL) and `--type`/`--instrument`/`--archive`. There are no matches beyond the candidate itself; the PubChem host is shared only with families built from other files.
- Housekeeping note for the driver, not a recipe defect: `.data/downloads/pubchem_ncgc_qhts_concentration_response_activity_f64/` still holds the pre-repair `720579.*` and `743266.*` files (.csv.gz and .validated.json). Build and verify ignore them. A local re-run of download.sh would stop at its final check, which counts every `*.validated.json` file in the directory (32 found vs 30 expected), until those 4 files are deleted. A fresh download is unaffected.
