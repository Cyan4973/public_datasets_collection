# wwPDB NMR NEF NOE distance upper-limit float64 development

## Outcome

Accepted `wwpdb_nmr_nef_cyana_noe_distance_upper_limit_f64` after one repair cycle.

The family holds the calibrated upper distance bounds of NOE-derived interproton distance restraints deposited with solution-NMR structures. They come from the wwPDB combined NMR data files in NEF (`<id>_nmr-data.nef.gz`), one sample per PDB entry.

The PDB archive is already a corpus source: mmCIF coordinates, structure factors, PDB-REDO B-factors and DSSP, and VolServer density. NMR restraint bounds are a new quantity. They are also unrelated to the deferred 32-bit chemical-shift candidate, which reads different files (`_cs.str.gz`) and a different quantity.

The repair cycle fixed two duplication defects:
- **Re-deposited list versions stacked within an entry.** For example, 7d2o held 19 near-identical versions of one list.
- **Three byte-identical entry pairs.**

## Source and rights

- **Source:** `https://files.wwpdb.org/pub/pdb/data/structures/divided/nmr_chemical_shifts/<hh>/<id>_nmr-data.nef.gz`.
  - 4,708 files are pinned in `file_list.tsv`, crawled 2026-12-23.
  - 4,403 files are from the 2025-09-25 remediation release, plus later additions.
- **Downloaded:** 4,708 ok, 0 missing, 173,300,740 bytes. The per-file sha256 is recorded at download time and enforced by build and verify.
- **License:** CC0 1.0. The wwPDB usage policy says: "Data files contained in the PDB archive are available under the CC0 1.0 Universal (CC0 1.0) Public Domain Dedication." The NEF files sit inside the PDB archive tree.
- **Access:** anonymous HTTPS, no credentials, no personal data. Only numeric bounds are emitted.

## Shape and conversion

Each natural record is one PDB NMR entry's NEF file. The steps are:

1. A stdlib STAR parser keeps `_nef_distance_restraint_list` saveframes whose `restraint_origin` is `noe`.
2. It takes `upper_limit` from the first row per `restraint_id`, so ambiguous-contribution rows are not duplicated.
3. It keeps only lists on the calibrated 0.01-A lattice:
   - every token has at most 2 decimals;
   - at least one token has exactly 2 decimals;
   - fewer than 25% of values are float32-exact.

   This excludes XPLOR class bins, 1-decimal classes, ARIA 3-decimal lists and full-precision lists.
4. Within an entry, a later lattice list whose atom-pair keys are at least 50% covered by earlier kept lists is skipped as a re-deposited version. Exact (pair, bound) duplicates across kept lists are dropped.
5. Entry gate: at least 500 restraints, at least 50 distinct values, float32-exact share below 25%, top-value share below 80%, and all values within 1.5-15 A.
6. Entries are processed in pdb_id order, and an entry byte-identical to an earlier kept one is excluded.

Each value is `float(token)` packed as `'<d'`. Float64 is the honest width: the decimal 0.01 lattice is not representable in float32, and only 8.8% of values are float32-exact.

## Accepted output

- Pinned and downloaded files: 4,708
- Excluded entries: 3,316

| Exclusion reason | Entries |
|---|---|
| No NOE list on the 0.01-A lattice | 2,319 |
| Fewer than 500 restraints | 714 |
| No distance lists | 143 |
| No noe lists | 109 |
| Fewer than 50 distinct values | 17 |
| Outside the range check | 11 |
| Byte-identical duplicate | 3 |

- Redundant list versions skipped: 43 lists in 25 entries (64,284 restraints counted before the entry gate). 8 of those entries are kept.
- Exact cross-list (pair, bound) duplicates dropped: 57, in 2 entries
- Primary samples: 1,392
- Primary values: 2,336,102
- Primary bytes: 18,688,816
- Sample size: min 500, median 1,492, max 8,784 values
- Kept-list formats, counted per entry: CYANA 742, XPLOR-NIH 568, AMBER 48, CNS 18, others 17
- Values: 1.51-11.91 A, 941 distinct values corpus-wide. Per entry, median 274 distinct values (deciles 212-334).
- Aggregate decoded SHA-256 (samples concatenated in index order): `394fddbdbf3d0c53cbf3660bb39f68366af0f82cd77cc72b013d5e2d179b8234`
- Strict v2: OK. The nearest family is `nasa_power_wind_ws2m_f64` (fdist 0.143, d_bf 0.113, c_top3 0.306, so not a clone); best_bf 6.47, gap -1.93%.

## Judge checks

- **gate.py:** PASS with no warnings.
- **verify.sh:** re-run by the judge. Result: `VERIFY OK samples=1392 values=2336102 bytes=18688816 median_values=1492 distinct_values=941 duplicate_samples=3`.
  - The independent regex STAR reader re-derives every entry.
  - It mirrors the overlap and duplicate rules and enforces source sha256.
  - `build.sh` makes no network calls.
- **Bytes:** all 1,392 samples were parsed with `struct`.
  - Every value is an exact 2-decimal value.
  - Exponent fields are 1023-1026, i.e. honest binary64.
  - Float32-exact share is 8.8% overall and at most 0.2495 per entry.
  - Mode is 5.5 A at 4.4%.
  - No sorted samples and no byte duplicates.
- **Repair results:** the repaired entries (7d2o, 9u9x, 9wps, 8kcq, 9wpr, 2vb5, 6d74, 5w8y) match the previous judge's reproduced counts. 2m9v, 2m17, 2mbm and 2n75 are absent.
- **Known residuals:**
  - About 7 near-identical pairs of separate PDB depositions (about 0.6% of values) remain.
  - 9 class-bin-dominated entries (about 0.5% of values) remain.
  - Both were judged acceptable natural variation.
  - Minor documentation nit: the manifest `representation_notes` says "2-22%" float32-exact, while the realized per-entry range is 0-25%.
- **Rights:** the judge opened the wwPDB usage-policies page; the CC0 statement covers PDB archive data files.
- **Novelty:**
  - `novelty.py --terms`, `--type`, `--instrument` and `--archive` find nothing comparable, locally, in the registry or downstream.
  - `--url` crashes with a tool bug, so the judge grepped the manifests instead: no NMR restraint source exists in the corpus.
