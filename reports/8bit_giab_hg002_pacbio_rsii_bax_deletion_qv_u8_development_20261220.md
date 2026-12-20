# GIAB HG002 PacBio RS II DeletionQV / MergeQV uint8 development

## Outcome

Accepted `giab_hg002_pacbio_rsii_bax_deletion_qv_u8`. It holds two native uint8 per-base error-mode quality-value series from the PacBio RS II primary-analysis basecaller, built from the same Genome in a Bottle HG002 polymerase reads:

- `deletion_qv_u8`: `/PulseData/BaseCalls/DeletionQV`, the Phred probability that a base was deleted just before this call.
- `merge_qv_u8`: `/PulseData/BaseCalls/MergeQV`, the Phred probability that this call merges two pulses into one.

This is a new quantity in a known modality (per-base sequencing quality). Existing families are FASTQ overall Phred (`ena_fastq_quality_phred`), BAM MAPQ, and the PacBio kinetics recipes (`ncbi_sra_prjna281410_pacbio_rsii_prebaseframes_u16`, Sequel IPD, Revio pulse width). None of them carries indel or merge error-mode QVs.

The dataset id names only DeletionQV, but the recipe also carries MergeQV as a separate series, which the card allowed.

## Source and rights

- Source: NIST GIAB HG002 (NA24385) PacBio RS II data, NIST 20 kb libraries sequenced at Mt. Sinai.
  - NCBI SRA experiment SRX1033794, served as original-format bax.h5 on the anonymous `sra-pub-src-1` S3 bucket.
- Scope: 14 pinned P6-C4 SMRT cells (SRR2036462 … SRR2036859) on instruments 42156, 42163R and 42177R, Jan-Feb 2015. Only the `p0.1.bax.h5` part of each cell is used (2.57-5.90 GB each, 56.2 GB in total).
- Pins: HEAD size and ETag, SRA md5, metadata.xml sha256, and selection and chunk-list sha256 per series, all in `sources.tsv`.
- Fetch: only byte ranges. The cached total is 169,048,793 bytes in the driver log.
- License: the GIAB open-data registry (ManagedBy NIST) says "There are no restrictions on the use of this data." NCBI policy places no restrictions on use or redistribution; this is the same basis as the accepted PacBio u16 recipe.
- No personal data: HG002 is a PGP-consented public reference material, and only QVs are emitted.

## Shape and conversion

- Natural record: one productive ZMW polymerase read.
  - Per cell, the first 500 ZMWs in hole order with HoleStatus == 0, Productivity == 1 and NumEvent >= 1000.
  - Offsets are the cumulative NumEvent over all 54,494 holes, checked equal to both QV dataset lengths.
- Decoding: a pure-stdlib HDF5 reader (superblock v0, v1 object headers and chunk B-trees) inflates the needed 16384-element deflate chunks. Each ZMW slice is copied unchanged as raw uint8.
- Run checks in download and build, per cell:
  - metadata.xml and in-file `/ScanData/RunInfo` show BindingKit 100356300 (P6) and SequencingKit 100356200 (C4).
  - Primary config is 2-3-0_P6-C4.xml and basecaller ChangeListID is 2.3.0.0.140640.
  - QVDecoding is 'Standard Phred encoding', and UnitsOrEncoding is 'Phred QV'.
- Not emitted:
  - SubstitutionQV: a second fill-dominated stream, 77-81% at QV 27.
  - InsertionQV: a Strict v2 clone of gpt_oss fp4 codes.
  - Tags, base calls and kinetics.

## Accepted output

- Cells: 14. Samples per series: 7,000.
- Values per series: 107,133,419. Primary bytes: 214,266,838.
- Sample size: minimum 1,017, median 11,860.5, maximum 94,250 values.
- deletion_qv_u8: 17 distinct values (0-15 and 17).
  - QV 17 holds 86.53% overall and 0.833-0.909 per cell.
  - The graded values peak at QV 5-7.
- merge_qv_u8: 68 distinct values (0-64, 66, 69 and the ceiling 100).
  - 100 holds 13.56% overall and 0.120-0.163 per cell.
  - The rest is a smooth distribution peaking at QV 19 (4.59%).
- Strict v2: OK.
  - DeletionQV: best_bf 21.3 (zl.range_pack), gap_pct -7.39, nearest geomorpho90m landform codes at fdist 0.351.
  - MergeQV: best_bf 1.70, gap_pct -0.17, nearest tr_ood phylop100way wib codes at fdist 0.215 (d_bf 0.21, c_top3 0.24).
  - No redundant series, sibling clones or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it myself and it passed. The independent walker gets byte equality on all 14,000 samples, and the manifest totals match.
- **build.sh:** confirmed local-only by reading the imports and RangeStore. A grep found no credentials.
- **Bytes:** I recomputed the per-series and per-cell histograms from build_stats. Over every 50th sample I checked mode share, distinct values and entropy. There are no duplicate sha256 values, and the excerpts are plausible raw Phred values.
- **Fill warning (DeletionQV, 86.5% at QV 17): justified.**
  - I made my own small range probe of SRR2036700 (91 KB into a /tmp store that symlinks the cache).
  - Over 3 ZMWs and 28,996 calls, QV == 17 exactly when DeletionTag == 'N' (22,744 calls). Every graded value carried a specific A/C/G/T tag.
  - QV 17 is the basecaller's stored deletion QV when it proposes no specific deleted base. It is consumed as-is by consensus tools and is not padding or a missing-value code.
  - This follows the JSOC SHARP code-50 and DANDI threshold-crossing precedents. The series also shows a meaningful production-model gap (-7.4%).
  - The 3 re-decoded samples matched the emitted files.
- **Rights:** I fetched the GIAB registry yaml and GIAB's HG002 PacBio sequence.index. All 14 SRR runs are listed with sample HG002 and matching movies.
- **Novelty:** I ran a /tmp copy of `novelty.py`, patched only to skip a malformed URL in another recipe. It found host-only overlap with the accepted u16 PreBaseFrames recipe, which uses different runs, organism, chemistry and quantity. There were no term hits for DeletionQV or MergeQV, no downstream hits, and 0 type/instrument/archive matches.
- **Homogeneity:** plan.json and metadata.xml for all 14 cells show identical kits, config and basecaller, and 21,600 s movies.
- **Minor notes, not blocking:**
  - The README says MergeQV covers '0 to 66 plus 100'; the realized values are 0-64, 66, 69 and 100.
  - The dataset id names only DeletionQV.
  - The builder said `scripts/__pycache__` was removed, but it is still on disk (it reappears when the scripts run). `.gitignore` excludes `__pycache__`, so it will not be committed.
