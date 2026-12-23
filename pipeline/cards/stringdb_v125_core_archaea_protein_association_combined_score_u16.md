# STRING v12.5 Functional Protein Association Networks (CC BY 4.0): Per-Protein-Pair Combined Confidence Score (combined_score, integer 150..999 = probability x 1000, the >=150 low-confidence threshold of the published file) of Every Link in the Network of Each 'core' Archaeal Organism (all 77 core Archaea), Native File Order (grouped by protein1), One Organism Network File per Sample, UInt16

- Candidate id: `stringdb_v125_core_archaea_protein_association_combined_score_u16`
- Width: uint16
- Quantity: STRING combined association confidence score per protein pair (integer per-mille probability combining genomic-context, co-expression, experimental, database and text-mining evidence; 150..999, about 800-840 distinct levels)
- Source: https://string-db.org/cgi/access
- Resources: https://stringdb-downloads.org/download/protein.links.v12.5/, https://stringdb-downloads.org/download/protein.links.v12.5/243232.protein.links.v12.5.txt.gz, https://stringdb-downloads.org/download/species.v12.5.txt
- License: CC BY 4.0
- License evidence: https://string-db.org/cgi/access
- License quote: All data and download files in STRING are freely available under the Creative Commons Attribution 4.0 (CC BY 4.0) licence. ... The licence covers the following STRING outputs ... tables, data files, individual scores and data points
- Natural record: One organism's complete STRING v12.5 network file ({taxid}.protein.links.v12.5.txt.gz): every scored protein pair of that proteome, rows grouped by protein1. Recommended: keep each undirected pair once (rows with protein1 < protein2, in native order). The published file lists every link in both directions.
- Estimated samples: 77
- Estimated primary values: 12,400,000
- Estimated download bytes: 117,380,541
- Estimated primary bytes: 24,800,000
- Decode path: curl the 77 per-organism gz files selected from species.v12.5.txt (STRING_type == core and domain == Archaea; all 77 have files, 152 KB to 4.9 MB each, total 117,380,541 bytes per the directory listing). Python gzip + line split: header 'protein1 protein2 combined_score'. Parse the third integer field, assert 150 <= v <= 999 and that protein ids carry the file's taxid prefix, keep protein1 < protein2 rows (or all rows if the builder prefers the verbatim file), and emit LE uint16 in file order.
- Novelty kind: new_modality
- Measurement type: protein_functional_association_score
- Instrument line: string_db_v12_5_combined_evidence_scoring
- Archive collection: stringdb-downloads.org/download/protein.links.v12.5
- Novelty evidence: novelty.py --url stringdb-downloads.org/... gave no URL matches, and terms STRING/interaction/combined matched only unrelated recipes. No registry or ledger rows for string-db, protein.links or interaction. The vocabulary has no protein-interaction or association score type. --type protein_functional_association_score and --archive stringdb-downloads.org both return 0. The closest bio score types (protein_structure_prediction_confidence pLDDT u16, variant_effect_prediction_score in pipeline) are different quantities from different sources.
- Homogeneity: A single quantity: the same STRING v12.5 scoring pipeline, the same per-mille integer lattice and the same >=150 threshold, over one complete natural population (all 77 'core' Archaea; periphery organisms, Bacteria and Eukaryotes are excluded, since periphery networks are built with reduced evidence and eukaryote networks are 10-50x denser). One series, one organism network per sample.
- Risks: (1) Strict v2: low-cardinality 3-digit scores with no temporal correlation could sit near other small-integer u16 streams, though the skewed 150-floor distribution with operon-neighbour high scores is distinctive. (2) Volume is moderate (about 25 MB deduplicated, about 50 MB if both directions are kept). Extending to core Bacteria (2,002 organisms, 6.4 GB) would need a deterministic subset and is not recommended for homogeneity. (3) Dedup choice: the both-direction file has scattered exact duplicates. The builder should document whichever is chosen. (4) v12.5 files are dated 2026-08-01; pin sizes from the listing.
- Probe evidence: Directory listing of protein.links.v12.5/: 12,535 organism files (133.8 GB total). 1-byte range GET -L on 511145 (E. coli) returned 206. Range-GET 80 KB of 243232 (M. jannaschii, core Archaea) decompressed to header 'protein1 protein2 combined_score' and 16,886 rows: min 150, max 999, 839 distinct values (e.g. '243232.MJ_0001 243232.MJ_0002 775'). An E. coli 60 KB prefix gave 12,546 rows, 803 distinct values, mode near 150-160. species.v12.5.txt (1,023,159 B) lists 77 core Archaea, all with link files summing to 117,380,541 bytes (min 152,301, max 4,888,103). The licence page quote was fetched from string-db.org/cgi/access.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_16bit/scout.20261222_225303_958992.jsonl`).
