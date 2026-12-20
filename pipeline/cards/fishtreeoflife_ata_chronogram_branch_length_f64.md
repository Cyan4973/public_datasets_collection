# Fish Tree of Life (Rabosky et al. 2018 Nature, updated ATA release; CC0): 100 All-Taxon-Assembled Time-Calibrated Chronograms of Ray-Finned Fishes (31,516 species, treePL backbone + TACT taxonomic imputation), Per-Branch Lengths in Millions of Years in Newick Order, One Pseudoposterior Tree per Sample, Float64

- Candidate id: `fishtreeoflife_ata_chronogram_branch_length_f64`
- Width: float64
- Quantity: Branch length (millions of years) for every edge of an ultrametric actinopterygian chronogram, in Newick traversal order
- Source: https://fishtreeoflife.org/downloads/
- Resources: https://fishtreeoflife.org/downloads/actinopt_full.trees.xz
- License: CC0 1.0
- License evidence: https://fishtreeoflife.org/about/#license
- License quote: All data on this page are released under the CC0 1.0 Universal public domain dedication. (Downloads page) / The data products on this website, such as the phylogenies, ... are released under the Creative Commons CC0 1.0 Universal public domain dedication. ... The same terms apply to the data released here after that package, including the enhanced ATA trees (About, License)
- Natural record: One of the 100 TACT pseudoposterior all-taxon chronograms in actinopt_full.trees, ';'-terminated Newick. A sample is the tree's 63,030 branch lengths (31,516 tips) in Newick order.
- Estimated samples: 100
- Estimated primary values: 6,303,000
- Estimated download bytes: 34,747,684
- Estimated primary bytes: 50,424,000
- Decode path: curl the single 34.7 MB .xz (pin sha256; last-modified 2026-12-18). Python stdlib lzma streams the text. Split trees on ';' and tokenize each Newick with stdlib re/state machine, taking every ':'-prefixed decimal with float() into array('d'), little-endian. Assert 63,030 values and 31,516 tips per tree and exactly 100 trees.
- Novelty kind: new_modality
- Measurement type: phylogenetic_branch_length
- Instrument line: treePL penalized-likelihood dating + TACT taxonomy-constrained imputation (time-calibrated ultrametric chronograms)
- Archive collection: fishtreeoflife_downloads
- Novelty evidence: novelty.py --url https://fishtreeoflife.org/downloads/ --terms 'fish tree' fishtreeoflife chronogram: no URL, recipe, registry, ledger or downstream matches. The vocabulary has no phylogeny type. This is a different generator and regime from the GTDB candidate (ultrametric time tree vs ML substitution phylogram; 6-decimal and 11-13-digit values vs a 1e-5 lattice; zlib 1.24x vs 2.2-2.8x).
- Homogeneity: One quantity and unit (Myr), one producer and pipeline (treePL backbone + TACT imputation), the same 31,516-tip set in every tree, and fixed-length records. Within each tree, branches in the dated molecular backbone print at 6 decimals and TACT-imputed branches at 11-13 significant digits. That is a property of every published record, not a mix across samples. Ultrametricity puts exact equal values on sister tips (cherry pairs), a repeated motif. Only 1,752 of 63,030 values (2.8%) are position-identical between trees 1 and 2, and 24% of tree 2's values occur in tree 1, so the samples are not near-duplicates.
- Risks: (1) Strict v2: zlib 1.24x on one tree is inside the saturated 1.14-1.38x band of generic dense f64. Distinct features (paired exact duplicates, a 6-decimal sub-lattice share, heavy positive tail 1.5e-4 to 321 Myr) may or may not lift fdist past 0.15; a clone verdict is plausible. (2) Mixed decimal precision inside each tree (backbone vs imputed) may be read as two sub-regimes, though it is inherent to every record. (3) TACT-imputed branches are synthetic placements of unsampled species, model-generated rather than directly inferred, which a judge could treat as less genuine. (4) The file was re-published on 2026-12-18 (an 'enhanced ATA' update), so pin sha256 and size.
- Probe evidence: Downloads page and About#license fetched (CC0 text quoted). HEAD actinopt_full.trees.xz: HTTP 200, 34,747,684 B. A 1 MB range prefix decompressed to 3.64 MB holding 2 complete trees: 63,030 values each, 31,516 tips, 0.005% f32-exact, 83% distinct, min 0.000151 and max 320.909, decimals 11-digit 40%, 6-digit 24%, 12-digit 17%, zlib 1.24x. Methods page: 'pseudoposterior distribution of 100 synthetic phylogenies using TACT'. The companion 170 KB actinopt_12k_treePL.tre (23,274 values, 6 decimals) gave zlib 1.34x and xz 1.63x.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_072505_060737.jsonl`).
