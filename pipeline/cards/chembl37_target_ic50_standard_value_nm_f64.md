# ChEMBL 37 (EMBL-EBI, CC BY-SA 3.0) Literature-Curated Bioactivity: Per-Measurement IC50 standard_value in nM (standard_relation '=', exact decimal as curated, log-uniform over about 9 decades with heavy round-number mass at 10^k, 30, 50, 200...), activity_id Order, One Protein Target's Complete IC50 Set per Sample (targets with at least 3,000 such records), Float64

- Candidate id: `chembl37_target_ic50_standard_value_nm_f64`
- Width: float64
- Quantity: Half-maximal inhibitory concentration (IC50) reported in the literature for compounds against one protein target. This is ChEMBL's standardized value in nM, exact measurements only (relation '=').
- Source: https://www.ebi.ac.uk/chembl/
- Resources: https://www.ebi.ac.uk/chembl/api/data/activity.json?target_chembl_id=CHEMBL203&standard_type=IC50&standard_relation=%3D&standard_units=nM&only=standard_value&limit=1000&offset=0, https://www.ebi.ac.uk/chembl/api/data/status.json, https://ftp.ebi.ac.uk/pub/databases/chembl/ChEMBLdb/latest/LICENSE
- License: CC BY-SA 3.0 Unported
- License evidence: https://ftp.ebi.ac.uk/pub/databases/chembl/ChEMBLdb/latest/LICENSE
- License quote: Creative Commons Attribution-ShareAlike 3.0 Unported (the LICENSE file shipped with the ChEMBL release directory; REQUIRED.ATTRIBUTION sits beside it)
- Natural record: One ChEMBL single-protein target (e.g. CHEMBL203 EGFR, 19,646 records; CHEMBL279 VEGFR2, 13,182; CHEMBL4282 AKT1, 5,911). Every activity with standard_type=IC50, standard_relation='=', standard_units=nM and non-null standard_value is collected in API activity_id order. The target list is pinned from total_count probes, keeping targets with at least 3,000 records.
- Estimated samples: 150
- Estimated primary values: 1,100,000
- Estimated download bytes: 55,000,000
- Estimated primary bytes: 8,800,000
- Decode path: curl the paged JSON (limit=1000, offset loop up to page_meta.total_count; about 3.4 s and 46 KB per page) with only=standard_value projection. Parse with json and float(standard_value), then struct.pack as '<d'. Pin chembl_db_version=ChEMBL_37 from status.json and abort on drift. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: bioactivity_potency_measurement
- Instrument line: Literature-curated biochemical and cell-based inhibition assays (ChEMBL data curation)
- Archive collection: EMBL-EBI ChEMBL
- Novelty evidence: There is no local, staging, ledger or downstream bioactivity-potency family. novelty.py --terms chembl bioactivity matches only staging chembl_documents, chembl_molecules and chembl_molecule_properties (molecule descriptors), plus registry chembl_molecules (deferred: 'API pagination returned HTTP 500 after the first 1000-row page'). That retry condition now looks met: offsets 1000 and 8000 return 200 with full pages. The nearest vocabulary type, high_throughput_screening_concentration_response (PubChem NCGC qHTS percent activity, pipeline), measures a different thing: percent response at fixed concentrations, not curated potency.
- Homogeneity: One quantity, unit and generation process: curated literature IC50 in nM with exact relation only. Ki, EC50, percent inhibition and censored ('>' or '<') values are excluded. Assay formats (biochemical or cell-based) are mixed within a target, but unit and semantics stay the same.
- Risks: (1) Width honesty: 77% (EGFR) to 89% (AKT1) of values are integer-valued nM, and 79-90% are float32-exact. The other 11-23% are non-dyadic decimals (0.45, 5.31, 0.003), so neither an integer type nor f32 is exact. A judge may still call it mostly widened. (2) The sample boundary is target grouping of a database, not a published per-file record. (3) API-only reproducibility: about 1,100 requests, release drift guarded by status.json. (4) Strict v2: heavy round-number mass (zlib 3.2-3.5x, xz 4.0-4.4x) could sit near rounded-money f64 families such as HMDA closing costs, although the range is log-uniform over 9 decades rather than narrow. Confidence is below that of the AEMO candidate.
- Probe evidence: API pages for CHEMBL203 at offsets 0-5000 gave 5,997 values: 2,211 distinct, 77.3% integer, 78.6% f32-exact, zlib 3.16x, xz 3.98x, range 0.003 to 2.5e7; the top values are 1000, 10000, 30, 100000, 200, 10. CHEMBL4282 (3,000 values): 1,083 distinct, 88.7% integer, zlib 3.54x, xz 4.43x, range 0.16 to 445,000. Global IC50 '=' nM total_count is 2,589,358. status.json reports ChEMBL_37, released 2026-05-01. The ChEMBL FTP LICENSE file is CC BY-SA 3.0 Unported.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_64bit/scout.20261223_145606_004562.jsonl`).
