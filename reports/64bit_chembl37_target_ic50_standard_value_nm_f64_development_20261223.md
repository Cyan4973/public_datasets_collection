# ChEMBL 37 per-target IC50 (nM) float64 development

## Outcome

I accepted `chembl37_target_ic50_standard_value_nm_f64`: literature-curated IC50 potencies from ChEMBL release 37 (`ChEMBL_37`, released 2026-05-01). Each sample is one protein target's complete set of IC50 activities with relation `=` in nM, in `activity_id` order, minus rows ChEMBL itself flags as invalid. It is the first bioactivity-potency family in the local corpus, and nothing comparable exists downstream.

## Source and rights

- Source: the anonymous ChEMBL REST activity endpoint (`https://www.ebi.ac.uk/chembl/api/data/activity.json`) with filters `standard_type=IC50`, `standard_relation==`, `standard_units=nM`, `standard_value__isnull=false`; projection `only=activity_id,standard_value,data_validity_comment`; `order_by=activity_id`; `limit=1000`.
- Release pin: `status.json` must report `ChEMBL_37` / `2026-05-01`, checked before and after the page loop. Each page's `total_count` is pinned per target in `scripts/targets.tsv`.
- License: CC BY-SA 3.0 Unported. Two files from the versioned `releases/chembl_37/` directory are pinned:
  - `LICENSE`: 21,142 B, sha256 `f0c22ca33207ad8a85129a71f1454fcf8f2f71c99e68da5da01538210fa3ffba`
  - `REQUIRED.ATTRIBUTION`: 733 B, sha256 `41eb0cf5eb2ceec5954db84f6c73969c7d928799fe39a7771140cdb0afc4a0df`
- REQUIRED.ATTRIBUTION asks for the Mendez et al. 2019 NAR citation and for ChEMBL IDs and the release number to be kept. The recipe meets this: samples are named by `target_chembl_id`, index rows carry `chembl_release`, and `activity_id` sidecars are kept.
- Reproducibility caveat: the API serves only the current release, so `download.sh` aborts by design once ChEMBL 38 goes live. A successor would re-pin the release.

## Shape and conversion

- Natural record: one ChEMBL SINGLE PROTEIN target's complete IC50 activity set, the standard QSAR and target-report unit. Samples are neither concatenated nor split.
- Scope: all 100 targets with at least 3,000 matching rows (623,731 source rows, 673 pages).
- Conversion: each decimal `standard_value` string is parsed once with `float()` and packed as `<d`. Index min/max come from the stored doubles.
- Filtering uses ChEMBL's own `data_validity_comment`:
  - 8,478 `Outside typical range` rows dropped: zeros, negatives, values below 0.01 nM and most values above 1e5 nM.
  - 1,623 `Potential transcription error` rows dropped.
  - Null and `Manually validated` comments are kept. Any other comment is fatal.
- Width: 72.3% of kept values are integer nM and 75.0% are exact in float32. The rest are decimals of 1–5 places, so float64 is the faithful carrier of the source decimal column.

## Accepted output

- Source rows validated: 623,731; flagged rows excluded: 10,101.
- Primary samples: 100
- Primary values: 613,630
- Primary bytes: 4,909,040
- Sample sizes: minimum 2,089 values (CHEMBL2581), median 4,931, maximum 24,481 (CHEMBL2041).
- Value range: [0.01, 6.88e6] nM; 28,579 distinct values globally.
- Aggregate decoded SHA-256 (index order): `cd0441c1b4356cbc526c06d6f84399a72f2c987985d06b19a1eda1f14c817e83`
- Strict v2: OK. best_bf 4.95, top op `zl.tokenize_numeric_sorted`, gap_pct 0.99. The nearest family is `cfpb_hmda2023_lar_closing_costs_f64:hmda2023_lender_credits_f64` (fdist 0.081, d_bf 0.31, c_top3 0.38; not a clone).

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` and it passes. It re-derives every byte from the local pages and checks the index, the sidecars, the manifest totals and the degeneracy limits.
- **Bytes:** I decoded all samples with `struct`. Values are positive and finite, spread log-normally over about 8 decades (peak at 10–100 nM), and every sample has at least 751 distinct values. The largest single-value share is 15.4% (CHEMBL2189121, 5500 nM). No two samples are identical, and the largest cross-target 8-value window overlap is 6.3%.
- **Patent bin midpoints:** about 4% of values are activity-bin midpoints (55, 550, 5500, 50500 nM) that the source curates with relation `=`. They are kept as source material.
- **Source strings:** 1–5 decimal places, at most 8 significant digits, and all round-trip exactly through float64. Only the expected keys appear in the pages.
- **Scope:** a live ES terms-aggregation probe (SINGLE PROTEIN, IC50, `=`, nM, value present) returns exactly the 100 pinned targets with identical counts. The next target has 2,981 rows. `status.json` still reports ChEMBL_37.
- **Rights:** I opened the pinned LICENSE (CC BY-SA 3.0 Unported text) and REQUIRED.ATTRIBUTION; both sha256 values match. BY-SA has accepted precedent. The scripts contain no credentials and the data contain no personal data.
- **Novelty:**
  - The URL and terms search finds only staging ChEMBL metadata and descriptor drafts and the deferred `chembl_molecules`.
  - The type, instrument and archive queries return 0 hits each.
  - The closest vocabulary entry is PubChem qHTS percent response, a different quantity.
- **Volume:** a ≥1,000-row tier (324 targets, about 1.0M rows) exists if a later expansion is wanted. The current ≥3,000 selection is coherent, gives 100 natural samples, and is not sized to the floor.
