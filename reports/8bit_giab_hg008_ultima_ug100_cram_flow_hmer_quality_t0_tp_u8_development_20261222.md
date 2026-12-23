# GIAB HG008 Ultima UG100 flow homopolymer error-model streams (QS, t0, tp) 8-bit development

## Outcome

Accepted `giab_hg008_ultima_ug100_cram_flow_hmer_quality_t0_tp_u8`.

The recipe decodes three per-base outputs of the Ultima Genomics UG100 flow-space basecaller from whole CRAM 3.0 data containers of the NIST GIAB HG008 tumour/normal pair:

- `ug100_hmer_qual_qs_u8`: the base quality QS. It is the Phred probability that the base's homopolymer has the wrong length, on an 11-level lattice laid out symmetrically across each homopolymer.
- `ug100_zero_hmer_qual_t0_u8`: the `t0:Z` zero-hmer quality, phred+33 decoded.
- `ug100_hmer_offset_tp_i8`: the `tp:B:c` signed homopolymer-length offset that the QS probability refers to.

UG100 is a flow-based, mostly-natural sequencing-by-synthesis platform. tp and t0 are new quantities with no counterpart in the corpus at any width. QS is new content in the known per-base sequencing-quality modality. The nearest flow-space families (`ena_prjeb2065_454_sff_flowgrams_u16`, `ena_prjna1286176_ion_s5_zm_flow_signal_i16`) hold raw flow intensities at other widths, not error-model outputs.

## Source and rights

- Source: NIST GIAB `data_somatic/HG008/Liss_lab/Ultima_UG100-WGS_20240530/` on ftp-trace.ncbi.nlm.nih.gov. Only the two GRCh38-GIABv3 CRAMs are used:
  - `HG008-N-D_Ultima_234x_GRCh38-GIABv3.cram`: 270,002,656,960 B, md5 `5b33be27ed2f53f01c0d78a10406efb3`.
  - `HG008-T_Ultima_306x_GRCh38-GIABv3.cram`: 254,720,453,541 B, md5 `2cf82b6c0ce53e4a45dca7e02c04ffb0`.
- Pins: both CRAMs' md5 and Last-Modified must still match `checksum.md5` and the HEAD response. Both `.crai` files are md5-checked. Each container is validated against its container-header CRC32, every block CRC32, its `.crai` row and its pinned SHA-256.
- Fetched: 65,829,794 container bytes plus 31,031 header bytes, 8,698,869 B of `.crai`, the README and `checksum.md5`.
- License: NIST Data Use Policy. Under "Licenses/restrictions placed on the data, or limitations of reuse", `README_Ultima.md` refers to the policy appended at its end: 17 USC 105, a worldwide royalty-free right to prepare derivative works and distribute, an acknowledgement of NIST and a change notice. The manifest provides both. This is the same basis as the accepted `giab_hg002_pacbio_revio_hifi_binned_qv_u8`, whose data were also vendor-generated and NIST-distributed.
- Safety: HG008 is a GIAB donor consented for public release. Only quality and error-model values are emitted; no bases, read names or genotypes.

## Shape and conversion

- Natural record: one CRAM 3.0 data container, the file's own storage unit of 10,000 coordinate-sorted records with one compression header and one slice. One read is about 300 bases, under the 1,000-value floor, so the container is the sample. This follows the accepted BAM-window recipes (`giab_hg008_roche_sbx_duplex_base_quality_u8`, `bam_read_mapq_u8`, `encode3_wgbs_bismark_read_methylation_call_codes_u8`).
- Selection: per CRAM, the `.crai` rows on chr1-22,X in single-slice containers are eligible; 30 are picked at index `floor((2k+1)n/60)`. The selection is re-checked on every download and build.
- Decoder: pure-stdlib CRAM 3.0 reader. It supports raw, gzip and rANS 4x8 order 0/1 blocks and rejects CRAM 3.1 codecs. Content ids are read from each container's compression header, every external stream must be consumed exactly, and the decoder is self-tested on synthetic streams and containers on every build.
- Records: primary only (`flag & 0x900 == 0`); supplementary records repeat a primary read's arrays.
- Per-series conversion:
  - QS is copied unchanged.
  - t0 has its stop byte and NUL stripped and 33 subtracted.
  - tp has its `c` and int32-count framing dropped, keeping the int8 values.
- Missing values: an all-0xFF QUAL is dropped and counted (none occurred). Any length or framing mismatch is fatal.
- Order: arrays are in stored record order and SEQ orientation (`--tp-output reference`).

## Accepted output

- Containers: 60 (30 normal, 30 tumour). Records: 600,000. Primary reads kept: 593,537. Supplementary skipped: 6,463. Secondary: 0. Dropped for missing QUAL: 0.
- Samples: 180 (3 series × 60).
- Values per series: 177,312,082. Total primary bytes: 531,936,246.
- Values per container: min 2,600,044, median 2,952,115, max 3,051,306.
- `ug100_hmer_qual_qs_u8`: 11 values (0..35); Q35 85.17%, Q25 9.82%; order-0 entropy 0.881 bit; Strict v2 best_bf 9.48.
- `ug100_zero_hmer_qual_t0_u8`: 11 values (0..35); 35 at 95.35%, 25 at 2.58%; entropy 0.376 bit; best_bf 40.26.
- `ug100_hmer_offset_tp_i8`: 18 values (-10..+7); 0 at 65.50%, +1 at 23.85%, -1 at 9.42%; entropy 1.315 bit; best_bf 7.17.
- Strict v2: STRONG, with no redundant series, sibling clones or interleave warnings.
  - QS: nearest `giab_hg002_pacbio_revio_hifi_binned_qv_u8`, fdist 0.190, d_bf 13.6%.
  - t0: nearest `noaa_mrms_conus_precipflag_codes_u8`, fdist 0.250.
  - tp: nearest `dwd_cdc_hourly_cloud_layer1_genus_code_u8`, fdist 0.496.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** re-run by me; `verify=ok`.
- **Local build:** build.sh and verify.sh make no network calls.
- **Independent decode:** in `/tmp/autocollect/` I wrote my own container/block parser (with CRC32 checks) and a rANS 4x8 decoder for orders 0 and 1. It reproduced every block payload of containers N01, T16, T30 and N27 byte for byte: 176 blocks (91 rANS, with both orders present; 49 gzip; 36 raw).
- **Independent reconstruction:** from my decoded blocks for N01, T16 and T28:
  - The QS block length equals the sum of the tp counts.
  - t0 splits on stop byte 9 into exactly 10,000 values of read length + 1, each ending in NUL.
  - A greedy subsequence match reproduces all three sample streams exactly, skipping exactly 62, 127 and 153 reads, which equals the index's supplementary counts.
- **Values:**
  - QS and t0 take only the values {0,1,3,6,9,12,15,17,19,25,35}; tp runs from -10 to +7.
  - The series are distinct quantities: in N01 the mean run length is 6.2 (QS), 41 (t0) and 2.9 (tp), and QS=35 co-occurs with tp values 0, +1 and -1.
  - All 180 sample files are distinct (SHA-1).
  - Per-container mode shares are stable: QS 0.800-0.881, t0 0.931-0.962, tp 0.595-0.720.
- **Scout figures:** the card's histograms (tp mostly +1) came from the telomeric first chr1 container, which the build did not select. The mid-genome containers are consistent with each other.
- **Fill warnings:** justified. 35 is the cap of the basecaller's binned quality lattice (the @PG lines show a `--t0-lut` qual-map binning), so the dominant value is the measured quantity itself, not a fill code. The same reasoning was used for the HiFi QV (Q40 cap) and LiDAR return-number precedents. No sample exceeds the 0.995 near-constant check.
- **Header contract:** checked in the SAM header: a single @RG per CRAM, PL:ULTIMA, PM:V136, PU 038266_1, APL 5.1.0.19, UA 5.2.0 `--tp-output reference`, samtools 1.18.
- **Rights:** I read `README_Ultima.md` lines 104-105 and 213-224 myself.
- **Novelty:** checked with `novelty.py --terms` and `--type/--instrument/--archive`, both with no Ultima, UG100 or hmer matches. `--url` crashed on an unrelated recipe's malformed URL, so I grepped by hand and found no other recipe using the Ultima directory.
- **Caveats:** one sequencing run covering two samples. The even by-row pick leaves out a few small chromosomes per CRAM (normal: chr18, chr21, chr22; tumour: chr17, chr21, chr22).
