# STRING v12.5 core-Archaea protein association combined_score uint16 development

## Outcome

Accepted `stringdb_v125_core_archaea_protein_association_combined_score_u16`.

Each sample is the `combined_score` column of one organism's STRING v12.5 functional protein association network file. There is one sample for each of the 77 'core' archaeal organisms. This is the corpus's first protein-interaction or association-network family. Novelty kind: `new_source`. Other per-mille or centi biological confidence scores already exist at u16 (AlphaFold pLDDT centi, phastCons posterior milli), so this is not labelled a new modality.

## Source and rights

- Source: official STRING download server, `https://stringdb-downloads.org/download/protein.links.v12.5/{taxid}.protein.links.v12.5.txt.gz` (files dated 01-Aug-2026).
- Selection table: `species.v12.5.txt`, 1,023,159 B, SHA-256 `4bb4c99c14db8d695decadf3b403a5b87ac490b468a842cbc54ec2e412400fec`. The selection is the rows with `STRING_type == core` and `domain == Archaea`, which gives 77 taxids.
- Download: 77 files, 117,380,541 bytes. Each file's size is pinned in `organisms_pinned.tsv`, and download.sh records a per-file SHA-256 inventory.
- License: CC BY 4.0. The page `https://string-db.org/cgi/access` says: "All data and download files in STRING are freely available under the Creative Commons Attribution 4.0 (CC BY 4.0) licence". Coverage explicitly includes "tables, data files, individual scores and data points", and the page explicitly allows "training or evaluating machine learning models" with attribution. download.sh re-asserts the grant on every run.
- Attribution: the README and manifest cite Szklarczyk et al., NAR 2025, name STRING v12.5, and state the changes made (score column only, re-encoded to uint16, ids dropped).

## Shape and conversion

- Natural record: one organism's complete `protein.links` network file. Rows are grouped by protein1.
- Kept: the third column `combined_score`, round(1000 × probability), an integer from 150 to 999. It is written unchanged as little-endian uint16 in native row order.
- Protein ids are dropped and no auxiliary series is emitted.
- No deduplication. Upstream lists every undirected link in both directions with the same score; I confirmed this on 8 files in full, with zero asymmetric scores and zero exact duplicate rows. The verbatim layout is kept, so each score appears twice per sample.
- Validation runs in download, build and verify, and any violation is fatal:
  - the header must be exactly `protein1 protein2 combined_score`;
  - each row must have 3 fields;
  - both protein ids must carry the `{taxid}.` prefix;
  - each score must be an integer from 150 to 999.

## Accepted output

- Samples: 77, all core Archaea in STRING v12.5.
- Values: 24,540,808 uint16.
- Bytes: 49,081,616.
- Sample size: minimum 31,498 values (taxid 1801632), median 264,534, maximum 997,706.
- Distinct values per sample: 849 or 850, out of 850 possible.
- Largest single-value share in any sample: 3.01%.
- Aggregate distribution: mode 150 at 1.23%; 18.9% of values are 400 or more, 6.7% are 700 or more, 3.0% are 900 or more.
- Aggregate SHA-256 of the samples concatenated in pin order: `9ba5d378eb511f18632759c90172bd45494b5585b4ffd80b2713be42a4ea4cc9`.
- Strict v2: OK. Best brute-force ratio 1.886 with top operation `zl.range_pack`; production gap -1.71%. The nearest neighbour is `nasa_pds_messenger_ns_event_pulse_heights_u16`:
  - fdist 0.1553, over the 0.15 threshold;
  - d_bf 0.029 and c_top3 0.032, both under their thresholds;
  - production gap -12.53% against -1.71% here, so the gaps are not compatible.

  With two of the four clone conditions failing, it is not a clone.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I ran it myself and it ended with `verify_ok samples=77 values=24540808 bytes=49081616 max_mode_fraction=0.0301`. It uses a separate regex parser and compares each sample byte for byte.
- build.sh, verify.sh and `scripts/stringlinks.py` make no network calls and read only local downloads. No credential patterns appear in any script.
- Byte inspection:
  - I decoded 6 samples with `struct` (first, middle, last, smallest, largest).
  - Their first rows match the raw gzip text.
  - Quantiles look sensible: the distribution is skewed toward 150, with medians between 204 and 401 depending on the sample.
  - High bytes are 0 to 3, so the values need 10 bits and u16 is the honest minimal width.
- No duplication across samples: all 77 sha256 are unique, no two samples share a prefix, and the largest 8-gram Jaccard between any pair is 0.0004.
- License: I read the captured `string_access.html` myself; it covers data files, individual scores and ML training.
- Novelty:
  - `novelty.py --url` for stringdb-downloads.org, string-db.org and protein.links returned nothing.
  - The terms returned only this candidate.
  - The type, instrument and archive keys returned 0.
  - No STRING or PPI rows exist in the registry or downstream.
- Known documentation flaw, not blocking: the README and manifest say rows are sorted by protein2 within each protein1 block. That holds fully in only 58 of 77 files (141,797 of 153,167 blocks). Native order is kept regardless, so the bytes are unaffected.
