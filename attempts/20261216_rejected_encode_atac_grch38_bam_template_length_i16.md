# encode_atac_grch38_bam_template_length_i16

- Date: 2026-12-16
- Status: rejected
- Candidate dataset: ENCODE ATAC-seq (ENCODE Processing Pipeline, Bowtie2, GRCh38) Filtered Paired-End Alignments: Per-Alignment Signed Observed Template Length (BAM TLEN; Tn5 Fragment Sizes with the Nucleosome Ladder) from a Bounded Coordinate-Sorted Prefix per BAM, Int16 (native int32 field, all values within +/-2,000)
- Source: https://www.encodeproject.org/search/?type=File&assay_title=ATAC-seq&file_format=bam&output_type=alignments&status=released&assembly=GRCh38
- Why it looked promising: see `pipeline/cards/encode_atac_grch38_bam_template_length_i16.md`
- Failure class: autocollect driver limit
- What happened: byte-level breadth (Strict v2): every primary series is feature- and compression-equivalent to an existing family: bam_template_length_i16 ~ local:bosch_cnc_milling_ciss_vibration_i16:cnc_ciss_vibration_xyz_i16 (fdist 0.1323, d_bf 0.0404, c_top3 0.0406, gap -1.67% vs 0.44%)
- Evidence:
  - 2026-12-16T12:20:33 proposed: {"log": ".data/pipeline/logs/scout_16bit/scout.20261216_120243_130932.jsonl"}
  - 2026-12-16T12:23:21 screened: {"decision": "approve", "reason": "New quantity (ATAC Tn5 fragment-size TLEN) with no 16-bit insert-size family locally or downstream. It differs from the staging RNA-seq STAR TLEN i32 in assay, aligner, files and width. ENCODE data policy is unrestricted and encode-public S3 answers 206 anonymously
  - 2026-12-16T12:32:42 builder: {"phase": "author", "status": "ready_for_download", "log": ".data/pipeline/logs/encode_atac_grch38_bam_template_length_i16/builder.20261216_122327_457725.jsonl", "cost": 2.1462326000000007}
  - 2026-12-16T18:50:29 download: {"rc": 0, "reason": "", "bytes": 2013338409, "log": ".data/pipeline/logs/encode_atac_grch38_bam_template_length_i16/download.20261216_184918.log"}
  - 2026-12-16T18:54:10 builder: {"phase": "build", "status": "ready_for_judge", "log": ".data/pipeline/logs/encode_atac_grch38_bam_template_length_i16/builder.20261216_185030_184891.jsonl", "cost": 0.2712224}
  - 2026-12-16T19:00:26 rebuild: {"ok": true}
- Logs: `.data/pipeline/logs/encode_atac_grch38_bam_template_length_i16/`, `.data/logs/encode_atac_grch38_bam_template_length_i16/`
- Decision: rejected
- Retry conditions: Retry only with material whose bytes differ measurably under Strict v2 (NumericFeaturesV2 + depth-3 OpenZL codec profile) from all existing families.
