# nf-core test-datasets (demultiplex branch, MIT): Illumina MiSeq Run 220422_M11111_0222_000000000-K9H97, RTA Per-Cycle BCL Base-Call Bytes (bits 0-1 = base A/C/G/T, bits 2-7 = Phred quality, 0 = no-call), Tile 1101, One BCL File per Sequencing Cycle (110 cycles x 673,257 clusters), UInt8

- Candidate id: `nfcore_demultiplex_miseq_bcl_basecall_bytes_u8`
- Width: uint8
- Quantity: The byte the Illumina Real-Time Analysis software writes for each cluster in each cycle: (quality << 2) | base, where base is 0..3 for A/C/G/T, quality is the unbinned MiSeq Phred score (about 2-41), and byte 0 means no-call. Clusters stay in detection order along the tile.
- Source: https://github.com/nf-core/test-datasets/tree/demultiplex/testdata/MiSeq
- Resources: https://raw.githubusercontent.com/nf-core/test-datasets/demultiplex/testdata/MiSeq/220422_M11111_0222_000000000-K9H97.tar.gz, https://raw.githubusercontent.com/nf-core/test-datasets/demultiplex/testdata/MiSeq/220422_M11111_0222_000000000-K9H97/RunInfo.xml, https://raw.githubusercontent.com/nf-core/test-datasets/demultiplex/LICENSE
- License: MIT
- License evidence: https://raw.githubusercontent.com/nf-core/test-datasets/demultiplex/LICENSE
- License quote: MIT License Copyright (c) 2018 nf-core Permission is hereby granted, free of charge, to any person obtaining a copy ... (LICENSE at the root of the demultiplex branch, the same git tree that holds the BCL files)
- Natural record: One Illumina BCL file Data/Intensities/BaseCalls/L001/C<cycle>.1/s_1_1101.bcl: a uint32 little-endian cluster count (673,257), then one byte per cluster. One file per sequencing cycle, which is the instrument's own file unit.
- Estimated samples: 110
- Estimated primary values: 74,058,270
- Estimated download bytes: 42,674,625
- Estimated primary bytes: 74,058,270
- Decode path: curl the pinned 42.7 MB tar.gz (sha256 from GitHub etag 78197f29...). Python tarfile+gzip (stdlib) iterate the members C*.1/s_1_1101.bcl. struct.unpack('<I') the header and check it equals the remaining length (673,257). Emit bytes[4:] unchanged as uint8. Cross-check RunInfo.xml (1 read, 110 cycles) and that all 110 cycles are present.
- Novelty kind: new_modality
- Measurement type: sequencer_basecall_code
- Instrument line: Illumina MiSeq RTA BCL
- Archive collection: github.com/nf-core/test-datasets
- Novelty evidence: novelty.py --terms bcl / nf-core / MiSeq: no recipe, registry or ledger hit beyond unrelated substring matches (umich_nclt 'hdl32e', lczero). Nothing local or downstream draws from nf-core/test-datasets. The vocabulary has seq_quality_score (FASTQ phred ASCII after demultiplexing, BAM MAPQ), sequencing_cluster_intensity (GAII SRF u16) and sequencing_flowgram (454/Ion u16), but no raw sequencer base-call byte stream. The BCL byte packs call and quality in instrument order before demultiplexing, so its histogram (4q+b, peaks at 152-163) and cluster-order structure differ from FASTQ quality strings.
- Homogeneity: One instrument (MiSeq M11111), one run, one tile, one RTA version, unbinned MiSeq quality scale. Every sample has the same cluster count and differs only by cycle, so quality decays with cycle number. No mixing of binned/unbinned instruments: NovaSeq CBCL in the same repo and the 10x HiSeq tiny-bcl sets are deliberately excluded.
- Risks: (1) Scope: a trimmed test fixture with a single tile of one run (74 MB, 110 records). A judge may call it a thin bounded slice even though volume and sample count clear the floors. (2) Packed field: the byte combines a 2-bit categorical base with a 6-bit quality. It is the native machine-facing RTA representation consumed by bcl2fastq, not a local remap, but a judge might ask for quality only, which would fall back toward the phred modality. (3) Data provenance: MIT is the repository license, and the files sit inside that repo, not on a separate host. (4) Larger public BCL sets I found (10x cellranger/atac/spaceranger tiny-bcl on cf.10xgenomics.com, 136 MB to 1.38 GB) have no explicit license, so they were not used.
- Probe evidence: One-byte range GET on the tar.gz returns 206 with content-length 42,674,625. The GitHub tree lists 110 cycle directories C1.1..C110.1, each s_1_1101.bcl 673,261 bytes. RunInfo.xml: Run 220422_M11111_0222_000000000-K9H97, 1 read of 110 cycles, Instrument M11111. Decoded C50.1 (673 KB raw file): header 673,257 matches length, 88 distinct byte values, H0 3.61 bits, quality spread over Q9-Q38 (Q38 about 75%), zlib-6 ratio 1.93.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_8bit/scout.20261216_110006_142043.jsonl`).
