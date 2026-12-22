# Rfam 15.2 (EMBL-EBI, CC0) Full-Region Covariance-Model Hits: Per-Hit Infernal cmsearch E-value (evalue_score, 2-significant-digit scientific notation spanning about 1e-40 and below up to 1e+2, many values below the float32 normal range), One Rfam Family Hit List per Sample (families with at least 1000 hits), Float64

- Candidate id: `ebi_rfam152_full_region_cmsearch_hit_evalue_f64`
- Width: float64
- Quantity: Statistical significance (E-value: expected number of chance hits of at least this bit score against Rfamseq) of each genomic hit of an RNA-family covariance model, as computed by Infernal cmsearch during the Rfam 15.2 build. Exactly one series: the evalue_score column. The bit_score column is a deterministic sibling and is excluded.
- Source: https://ftp.ebi.ac.uk/pub/databases/Rfam/15.2/
- Resources: http://ftp.ebi.ac.uk/pub/databases/Rfam/15.2/Rfam.full_region.gz, http://ftp.ebi.ac.uk/pub/databases/Rfam/15.2/database_files/family.txt.gz, http://ftp.ebi.ac.uk/pub/databases/Rfam/15.2/COPYING
- License: CC0 1.0
- License evidence: http://ftp.ebi.ac.uk/pub/databases/Rfam/15.2/COPYING
- License quote: Rfam is freely available under the Creative Commons Zero ("CC0") licence. (http://creativecommons.org/publicdomain/zero/1.0/)
- Natural record: One Rfam family (rfam_acc). Rfam.full_region.gz is a single TSV (header: rfam_acc, rfamseq_acc, seq_start, seq_end, bit_score, evalue_score, cm_start, cm_end, truncated, type) with rows grouped by family in file order. One sample holds the evalue_score values of all rows of one family, in published row order (rfamseq accession, then position).
- Estimated samples: 361
- Estimated primary values: 9,389,793
- Estimated download bytes: 122,581,519
- Estimated primary bytes: 75,118,344
- Decode path: curl the 122 MB gzip (one file). Python gzip/zlib streaming, split each line on tabs, float(col 6) to struct.pack('<d'). Group rows by col 1 (rfam_acc) in file order. Keep families with at least 1000 rows (family.txt num_full or a counted pass). Drop the header row and optionally check that type is in {full, seed}. Pure standard library.
- Novelty kind: new_modality
- Measurement type: sequence_homology_search_evalue
- Instrument line: Infernal cmsearch covariance-model search (Rfam 15.2 build against Rfamseq)
- Archive collection: ftp.ebi.ac.uk/pub/databases/Rfam
- Novelty evidence: novelty.py --terms rfam infernal: no matches in recipes, registry, ledger, downstream or downstream_registry. --type sequence_homology_search_evalue: 0 same type, 0 same archive. The vocabulary has no search-statistic or E-value type; the nearest are genetic_association_statistics p-values (eQTL and GWAS, 4-significant-digit or full-precision values that cluster in (1e-3, 1)). No Rfam/Infernal entry in attempts/dataset_status.tsv or pipeline/candidates.tsv (checked with grep, because novelty.py --url crashes with 'Invalid IPv6 URL').
- Homogeneity: One quantity, one generation process: Infernal cmsearch E-values from one Rfam release, with one Rfamseq database size and one calibration procedure. Across families the E-value spread depends on model length (5S at least about 7.5e-23; U1/U2/5.8S reach 1e-39 to 1e-42; long rRNA families go lower), but the unit, the formatting (%.2g style, e.g. 1.1e-18, 2.5e+02) and the semantics are identical. The tRNA family RF00005 alone holds about 5.3M rows (one large sample, about 43 MB). That is a natural record and is kept whole, not sharded.
- Risks: (1) The proxy intermittently refuses HTTPS CONNECT to ftp.ebi.ac.uk (503); plain http:// works (206), so download.sh needs an http fallback. (2) Values have only 2 significant digits (about 90 mantissas x a wide exponent range), so they are low-entropy. Strict v2 may still find a low-cardinality f64 neighbour, though no E-value family exists. (3) Long rRNA families (RF02543, RF01960, RF00177, ...) were not probed; the builder must check whether Infernal prints 0 or values near 1e-300 there, and keep them as they are. (4) The judge may question whether a search significance score is a measurement; the precedent is the accepted GWAS/eQTL p-value families. (5) Restricting to families with at least 1000 hits is a size selection; the full population is 4,336 families, most of them tiny.
- Probe evidence: COPYING fetched (CC0 text quoted). Rfam.full_region.gz: one-byte range GET over http gives 206, Content-Range bytes 0-0/122175133 (HTTPS gave a proxy 503). A 12 MB prefix decoded to 5 families. RF00001: 594,154 rows, 1,928 distinct, min 7.5e-23, max 1.6, zlib 3.86x. RF00002: 16,501 rows, min 5.1e-42, 328 below float32 min normal, zlib 3.02x. RF00003: 40,184 rows, min 2.3e-42, 6,048 (15%) below 1.18e-38, zlib 3.05x. RF00004: 71,525 rows, zlib 2.86x. RF00005 (partial): min 1.2e-12, max 340, zlib 4.09x. No zeros. The float32-exact share in the RF00001 probe is 0.19%. family.txt.gz (406 KB): 4,336 families, sum num_full 9,823,267, of which 361 families have at least 1000 hits (9,389,793 hits, median 1,982 per family).

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_64bit/scout.20261222_063750_240657.jsonl`).
