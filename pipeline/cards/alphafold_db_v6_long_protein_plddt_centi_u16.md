# AlphaFold Protein Structure Database v6 (EMBL-EBI / Google DeepMind, CC BY 4.0): Per-Residue Predicted Local Distance Difference Test (pLDDT) Confidence Profiles of Long Single-Model Proteins (1,000-2,700 residues) of the Reviewed Human and Mouse Proteomes, Native 2-Decimal Score Lattice as UInt16 Centi-pLDDT (0..10000), One Protein Model per Sample

- Candidate id: `alphafold_db_v6_long_protein_plddt_centi_u16`
- Width: uint16
- Quantity: AlphaFold2 per-residue pLDDT, the predicted lDDT-Calpha confidence (0-100), published with 2 decimals in confidenceScore. It is stored as an exact integer x100. Ordered folded domains sit on plateaus near 85-98; disordered linkers and termini dip to 20-50.
- Source: https://alphafold.ebi.ac.uk/
- Resources: https://alphafold.ebi.ac.uk/files/AF-P04637-F1-confidence_v6.json, https://alphafold.ebi.ac.uk/api/prediction/P04637, https://rest.uniprot.org/uniprotkb/search?query=organism_id:9606+AND+reviewed:true+AND+length:%5B1000+TO+2700%5D&format=list, https://rest.uniprot.org/uniprotkb/search?query=organism_id:10090+AND+reviewed:true+AND+length:%5B1000+TO+2700%5D&format=list
- License: CC-BY-4.0
- License evidence: https://alphafold.ebi.ac.uk/main-4KOEGYQV.js
- License quote: Licence and attributions ... AlphaFold data are available under the Creative Commons Attribution 4.0 International license (CC BY 4.0), except AlphaFold Kinome data, which are available under the Creative Commons Attribution-NonCommercial ...
- Natural record: One AFDB F1 model confidence document (AF-<acc>-F1-confidence_v6.json) = the full per-residue pLDDT profile of one protein, 1,000-2,700 values
- Estimated samples: 4,100
- Estimated primary values: 6,000,000
- Estimated download bytes: 130,000,000
- Estimated primary bytes: 12,000,000
- Decode path: Pin the accession lists from UniProt REST: reviewed, organism 9606 (2,193 hits) and 10090 (1,940 hits), length 1000-2700, so every protein is a single F1 model; use format=list with cursor pagination. curl each https://alphafold.ebi.ac.uk/files/AF-<acc>-F1-confidence_v6.json; a browser User-Agent is needed, or the host returns 403. Skip 404s. Python json: check that len(confidenceScore) == len(residueNumber) and that residueNumber == 1..L. Emit round(score*100) as uint16 LE, and verify every value is an exact 2-decimal lattice point in 0..10000. Pin sha256 per JSON and record AFDB latestVersion=6.
- Novelty kind: new_quantity
- Measurement type: protein_structure_prediction_confidence
- Instrument line: alphafold2_monomer_v2_afdb_v6
- Archive collection: alphafold_db
- Novelty evidence: novelty.py --url alphafold.ebi.ac.uk/files --terms alphafold plddt: the only match is alphafold_db_pae_matrices_f32 (32-bit, PAE JSON documents, a different file and quantity). Downstream has only protein_predicted_aligned_error_f32. No pLDDT recipe, attempt or ledger row exists, and --type protein_structure_prediction_confidence has 0 members. Prescreen: strict_v2 V2 features on 8 long human proteins (BRCA1, MTOR, EP300, CREBBP, MYH9, TP53BP1, ERBB3, EGFR) gave nearest fdist 0.477 (ncei_itrdb_tree_ring_width_um_u16 and ooi phsen light counts), then appl_rv 0.48 and uniprot_length_u16 0.61. That is above the 0.40 STRONG bar on features.
- Homogeneity: One generator (AlphaFold Monomer v2.0 pipeline, AFDB v6), one quantity, one 0.01 lattice on 0-100. The 1,000-2,700 residue window keeps every protein a single full-length F1 model (no fragment tiling), so all records have the same semantics. Human and mouse come from the same pipeline. Do not mix in AlphaFold Kinome or AF3 data.
- Risks: (1) Thin primary bytes (about 12 MB for human+mouse). Adding the other reviewed model organisms from the same AFDB pipeline (Arabidopsis 804, yeast 517, zebrafish 254) would raise it if the judge wants more. (2) The length filter is a documented selection that meets the 1,000-value median floor; per-residue profiles of shorter proteins are below the floor. (3) The 2-decimal values come from model internals (some look like 1/32 steps). The centi lattice is exact as published, but values cluster in plateaus. (4) The host needs a User-Agent header; AFDB may bump the version (pin v6 URLs and sha256). (5) About 4,100 small HTTP requests: rate-limit politely.
- Probe evidence: The AFDB API for P04637 returned 200 with plddtDocUrl .../AF-P04637-F1-confidence_v6.json and latestVersion 6. The JSON (5,417 bytes) has keys residueNumber, confidenceScore, confidenceCategory; values look like 42.72, 43.59, 75.5. Eight long-protein JSONs fetched OK: lengths 1,210-2,549, centi range 1780-9888. The UniProt REST X-Total-Results header gives 2,193 (human) and 1,940 (mouse) reviewed entries of length 1000-2700. The license sentence is in the current AFDB web bundle main-4KOEGYQV.js; the accepted PAE recipe pins an earlier bundle as its license evidence. I rejected AlphaMissense on the same host: its bucket header says 'Licensed under CC BY-NC-SA 4.0'.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_234248_262069.jsonl`).
