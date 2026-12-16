# Roadmap Epigenomics ChromHMM 18-State Expanded Model (ENCODE portal, hg19): Genome-Wide Chromatin-State Label per 200-bp Bin (states 1-18) per Reference Epigenome, UInt8

- Candidate id: `encode_roadmap_chromhmm18_state_bins_u8`
- Width: uint8
- Quantity: Chromatin-state label (1..18) of the Roadmap 18-state expanded ChromHMM model (6 marks: H3K4me3, H3K4me1, H3K27ac, H3K36me3, H3K27me3, H3K9me3) for each consecutive 200-bp genomic bin. It is a multi-regime categorical sequence: long quiescent and heterochromatin runs, short dense promoter/enhancer motifs, and gene-body transcription blocks.
- Source: https://www.encodeproject.org/search/?type=Annotation&annotation_type=chromatin+state&award.project=Roadmap
- Resources: https://www.encodeproject.org/search/?type=Annotation&annotation_type=chromatin+state&award.project=Roadmap&status=released&limit=all&format=json, https://www.encodeproject.org/files/ENCFF475JRM/@@download/ENCFF475JRM.bigBed, https://www.encodeproject.org/help/citing-encode/
- License: ENCODE Data Use Policy for External Users (no restrictions); same basis as the accepted encode_methylation_pct_u8 and encode_atac_fold_change_signal_f32
- License evidence: https://www.encodeproject.org/help/citing-encode/
- License quote: External data users may freely download, analyze and publish results based on any ENCODE data without restrictions.
- Natural record: One reference epigenome's genome-wide ChromHMM segmentation, i.e. one bigBed file per Roadmap annotation. Decoded to the model's native 200-bp bin grid over chr1-22 and chrX in karyotype order (about 15.2M bins). 98 annotations exist; all 98 use the same '18-state model' and hg19. All 98 would expand to about 1.5 GB, so take about 40 epigenomes evenly spaced over the sorted accession list.
- Estimated samples: 40
- Estimated primary values: 608,000,000
- Estimated download bytes: 312,000,000
- Estimated primary bytes: 608,000,000
- Decode path: ENCODE search JSON (limit=all) lists 98 annotations with one bigBed each (4.8-11.2 MB, 766 MB total). Fetch the @@download href with curl -L; it redirects to the public encode-public S3 object. Range GET returned 206 and magic 0x8789F2EB. Pure-stdlib bigBed reader: parse the 64-byte header (zoomLevels, chromTreeOffset, fullDataOffset, fullIndexOffset, uncompressBufSize), the chromosome B+ tree (names to ids), and the R-tree leaf items (block offset/size). zlib-decompress each data block. Each record is chromId u32, start u32, end u32, then a NUL-terminated rest string whose first field is the state name, e.g. '1_TssA'. Parse the leading integer as the state, verify that start/end are multiples of 200 and that segments tile each chromosome without gaps or overlaps, then expand to one u8 per 200-bp bin. Self-test on a synthetic bigBed before use.
- Novelty kind: new_quantity
- Measurement type: chromatin_state_segmentation
- Instrument line: chromhmm_roadmap_18state_expanded_model
- Archive collection: encodeproject.org/annotations (award.project=Roadmap)
- Novelty evidence: novelty.py --url egg2.wustl.edu/roadmap with terms chromhmm / 'chromatin state' / roadmap gives no recipe, registry, ledger or downstream match. --type chromatin_state_segmentation finds no members. The ENCODE host is already used for different quantities (CpG methylation percent u8, ATAC fold-change f32). Chromatin-state annotations are a genomics modality absent at every width.
- Homogeneity: A single joint model (the Roadmap 18-state expanded model, same state definitions and emission parameters across epigenomes), a single assembly (hg19) and a single 200-bp bin size. The ENCODE facet confirms all 98 annotations are 'ChromHMM 18-state model'. Do not mix with the 15-state core model, ENCODE v4 ChromHMM or Segway annotations, or other assemblies. Restrict to chr1-22 and chrX so male and female epigenomes cover the same chromosome set.
- Risks: (1) Strict v2: categorical long-run 1-D sequences could sit near uci_mhealth_activity_state_u8 or other state timelines. ChromHMM's 18 levels and its bursty short-segment regulatory regions differ, but this is unproven. (2) Files carry ENCODE status 'archived' (still downloadable, 206 verified). Pin sizes and md5 from the file JSON. (3) Expanding segments to bins decodes the model's native 200-bp grid; it is not tiling, but document it. (4) The rights basis is an ENCODE policy statement rather than a CC licence; the same basis is already accepted for two ENCODE recipes.
- Probe evidence: The ENCODE search API returned 98 released Roadmap chromatin-state annotations, all described as 'ChromHMM 18-state model ...', each with one hg19 bigBed (status archived), sizes 4,800,364-11,178,113 bytes, 765,688,266 total. A 64-byte range GET on ENCFF475JRM.bigBed returned 206 via the encode-public S3 redirect, with the bigBed magic eb f2 89 87 (LE 0x8789F2EB), version 4 and 8 zoom levels. The citing-encode page contains the no-restrictions sentence.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_012508_130859.jsonl`).
