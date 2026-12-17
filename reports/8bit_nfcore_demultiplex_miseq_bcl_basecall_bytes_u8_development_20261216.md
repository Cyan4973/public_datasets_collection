# Illumina MiSeq RTA per-cycle BCL base-call bytes (uint8): development

## Outcome

Accepted `nfcore_demultiplex_miseq_bcl_basecall_bytes_u8` from the immutable nf-core/test-datasets commit `309b5c50fc636fc634cab9ab05cc73825d63b960` (demultiplex branch).

This is the first raw Illumina instrument base-call material in the corpus. Each value is the per-cluster byte that Real-Time Analysis writes into a per-cycle `.bcl` file: `(Phred quality << 2) | base`, where base 0..3 is A/C/G/T and byte 0 is a no-call.

It differs from the accepted families as follows:
- **`ena_fastq_quality_phred`** holds decoded FASTQ quality strings in read order, after demultiplexing. This family is per-cycle, column-wise across clusters, packs the base call in the low 2 bits, and uses a native no-call code.
- **`ncbi_refseq_viral_genomes_u8`** and **`pfam_seed_alignments_u8`** hold sequence letters.
- **`ena_prjeb2221_illumina_gaii_srf_slxi_intensity_u16`** holds cluster intensities, one step earlier in the pipeline.

## Source and rights

- Source: `https://raw.githubusercontent.com/nf-core/test-datasets/309b5c50fc636fc634cab9ab05cc73825d63b960/testdata/MiSeq/220422_M11111_0222_000000000-K9H97.tar.gz`
- Compressed bytes: 42,674,625
- SHA-256: `8502d4dfae37b7b05f4c6e0f4f5905ea4745682dfcbea509476e4f9a19f2b8d7`
- RunInfo.xml (SHA-256 `68e13733…`): run `220422_M11111_0222_000000000-K9H97`, instrument M11111, one non-indexed read of 110 cycles, `TileCount=19` on 2 surfaces.
- License: MIT ("Copyright (c) 2018 nf-core"), the LICENSE at the root of the same pinned git tree (SHA-256 `1fa2a62f…`). The data lives inside the licensed repository, not on a separate host.
- The branch README says the MiSeq folder holds data from a MiSeq run trimmed to the first tile in each cycle.

## Shape and conversion

- Natural record: one BCL file, `Data/Intensities/BaseCalls/L001/C<n>.1/s_1_1101.bcl`, for each cycle n = 1..110.
- Conversion: the build checks `struct.unpack('<I', raw[:4])[0] == len(raw) - 4` and writes `raw[4:]` unchanged, one sample per cycle, in cycle order. Cluster order (the `.locs` order) is kept.
- All clusters are kept, whether or not they passed the quality filter. The `.filter` file shows 91.6% passed.
- Ignored members, counted in `ingest_stats.json`:
  - 224 AppleDouble `._*` files
  - 110 `.stats`
  - 1 `.filter`, 1 `.locs`, 1 `.control`
  - 2 XML files
  - 7 InterOp `.bin` files
- The packed byte is kept whole. It is the documented machine-facing RTA format that bcl2fastq and bcl-convert read. Splitting it would produce local derivatives: quality alone duplicates the phred modality, and bases alone are a symbol stream.

## Accepted output

- Primary samples: 110 (cycles 1..110)
- Values per sample: 673,257, identical for all cycles (= cluster count)
- Primary values = bytes: 74,058,270
- No-calls (byte 0): 4,271 (5.77e-5 overall; 0 to 2.08e-4 per cycle)
- Base mix of called bytes: A 0.278, C 0.258, G 0.199, T 0.265
- Quality: Q9..Q38. Q38 accounts for 70.6% of calls; cycles 1–2 are capped at Q34.
- Value range: 0 to 155 (36 to 155 excluding no-calls); 40 to 112 distinct values per cycle
- Strict v2: STRONG
  - best_bf 2.339 with `zl.range_pack`
  - gap_pct -15.0
  - nearest family `ncei_digisonde_au930_16c_channel_amplitude_u8` at fdist 0.1705, d_bf 0.32
  - no redundant series, no sibling clones, no fill or interleave warnings

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/nfcore_demultiplex_miseq_bcl_basecall_bytes_u8` passed with no warnings.
- **Verify.** I ran `bash staging/…/verify.sh` myself; it printed verify=ok.
  - It uses an independent hand-written gzip+tar walker and compares bytes and SHA-256 for all 110 cycles.
  - It also checks the index and manifest totals and rejects constant, degenerate or duplicate cycles.
- **Local-only scripts.** A grep of build.sh, verify.sh and scripts/ finds no network calls and no credentials. `sha256sum` of the local tarball matches the pin.
- **Bytes.** I inspected nine cycles with stdlib Python.
  - The values sit on the 4Q+b lattice.
  - H0 rises from 2.69 to 5.13 bits and zlib-6 ratio falls from 2.50 to 1.49 as quality decays with cycle.
  - Adjacent cycles share only 19–21% identical bytes, so there are no near-duplicates.
  - Reads reconstructed across cycles are plausible 110 bp reads with realistic quality strings.
- **Provenance and personal data.** nf-core's `samplesheet/1.3.0/flowcell_input.csv` points this run at `modules/data/genomics/homo_sapiens/illumina/bcl/`, and the modules README describes it only as "bcl data generated on a MiSeq sequencer", so I tested the bytes.
  - Among 86,715 high-quality reads (every 7th cluster), Alu 16-mers (either strand) hit 1 read. Human genomic or transcriptomic DNA would show several percent.
  - 90.7% of reads carry the constant linker `GTGCCAGCACGATCC` at stagger offsets 11–14.
  - The material is therefore an amplicon or barcode library, not identifying human genomic sequence. No read names or identifiers are emitted.
- **Novelty.**
  - `novelty.py --terms bcl miseq nf-core basecall` finds no prior BCL, MiSeq or nf-core source locally, in the registry, the ledger, or downstream.
  - `--type`, `--instrument` and `--archive` return 0 matches each.
  - `novelty.py --url` crashes in `normalize_url` on an existing recipe's bracketed URL. This is a tooling bug, not related to this candidate.
- **Scope.** The output is a single tile of a test fixture, and that is the entire published scope. The README states it honestly. The material is 74 MB in 110 natural records, so it is not thin by the protocol's measure: no single sample and no aggregate salvage.
