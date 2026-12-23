# giab_hg008_roche_sbx_duplex_base_quality_u8

Per-base duplex base qualities written by the Roche Axelios 1 SBX-D basecaller
(Sequencing by Expansion, duplex mode). They are read from the `QUAL` field of
the two GIAB HG008 tumour/normal BAMs and emitted as native `uint8`, one sample
per window of whole BGZF blocks.

## Source

- NIST GIAB FTP:
  `https://ftp-trace.ncbi.nlm.nih.gov/ReferenceSamples/giab/data_somatic/HG008/Liss_lab/Hartwig_Roche-Axelios1_20260904/`
- Data producer: Hartwig Medical Foundation. Roche Axelios 1, SBX-D mode,
  single-end ~1x250, one run (POOL-26-0029, 2026-07-31). Basecaller
  `ppa2bam 18.2.4`. Aligned with bwa-mem 0.7.15 + parabricks 4.8. NIST
  converted the CRAMs to BAM with samtools 1.21 and states that the alignment
  content is unchanged.
- Files used: only the two NIST-converted BAMs, their BAIs, the README and
  `checksums.md5`:
  - `HG008-N-D_Roche-Axelios1_44X_GRCh38.bam`: normal duodenal tissue, 44x,
    59,036,014,138 B, md5 `a3539b36…`
  - `HG008-T_Roche-Axelios1_119X_GRCh38.bam`: PDAC tumour cell line p23, 119x,
    169,819,856,783 B, md5 `bd3300c2…`
- Not used: the original Hartwig CRAMs `HG008R.cram` / `HG008T.cram` (same
  alignments, so they would duplicate the BAMs), the multiqc reports, the
  metrics CSV and the reference FASTA.

## License

The release README says, under *Licenses/restrictions placed on the data, or
limitations of reuse*: "CC0, full NIST data use policy at the end of this
document". The appended NIST policy grants a worldwide, royalty-free right to
copy, modify and distribute. It asks that modified works note the change and
that NIST be acknowledged as the source. This recipe changes the data in one
way: it extracts the QUAL byte stream of primary records in fixed windows.
`download.sh` fetches the README (sha256-pinned) and checks that it contains
the CC0 statement.

## What is collected

- **Quantity**: the BAM `QUAL` byte of each base, a Phred score with no +33
  offset in BAM. The SBX-D basecaller writes only three levels:
  - 39: the two strands of the hairpin duplex agree
  - 22: simplex-only, e.g. the read tail beyond the duplex region
  - 5: the strands disagree

  Values form long runs along each read. In the probe, the shares were about
  73% / 26% / 1.4%.
- **Sample** (`natural_record_kind = bgzf_block_window_of_coordinate_sorted_bam`):
  one contiguous window of whole BGZF blocks `[start_coff, end_coff)` of one
  BAM. The bounds come from the BAI:
  - `start` is the 16 kb linear-index entry for window
    `floor(f * ref_len / 16384)`. It is a virtual offset, so it points at a
    record start inside the first block.
  - `end_coff` is the first later linear-index entry that is at least
    1,048,576 compressed bytes further on.

  Windows are 1.10–2.34 MB compressed and hold about 2–5.5 M values each.
  Single reads (~245 bases) are below the 1,000-value floor, so the window is
  the record. The same windowing has precedents: `bam_read_mapq_u8` (bounded
  BAM byte ranges) and `malariagen_pf7_vcf_genotype_quality_u8`
  (index-located BGZF windows of a huge sorted file).
- **Placement**: 2 BAMs × 23 chromosomes (chr1–22, X) × f ∈ {0.30, 0.70} =
  92 windows, all pinned in `windows.tsv`. Normal and tumour come from the same
  instrument, chemistry mode (`@RG PL:SBX PM:SBX-D`) and basecaller version,
  and in the probe both had the same 3-level lattice and similar level shares.
  They are one regime.
- **Record filter**:
  - Only primary records are kept (`flag & 0x900 == 0`), so supplementary and
    secondary copies do not duplicate qualities.
  - Duplicate-flagged and placed-unmapped primary records are kept, because
    their qualities are genuine basecaller output.
  - Records with missing QUAL (`l_seq == 0` or `QUAL[0] == 0xFF`) are dropped
    and counted.
  - The partial record at the window end is dropped.
  - The build fails if any emitted value is outside {5, 22, 39}.
- **Orientation**: QUAL is emitted in stored order. BAM stores reverse-strand
  reads with SEQ reverse-complemented and QUAL reversed to reference
  orientation. They are not re-oriented back to sequencing order. Reads are
  concatenated in coordinate-sorted record order.
- Not emitted: SEQ, CIGAR, read names, positions, tags.

## Integrity

- `bams.tsv` pins:
  - remote BAM sizes (checked with HEAD)
  - md5s of both BAMs and both BAIs, which must match `checksums.md5`
  - sha256 of each BAI
  - sha256 of the 512 KiB header range of each BAM
- `download.sh` checks the header: `SO:coordinate`, `PL:SBX`, `PM:SBX-D`,
  `@PG ppa2bam`, and chr1..chrX as references 0..22.
- The whole BAMs (55/158 GB) are not md5-checked. Instead, every window has
  each BGZF block checked: magic, BC subfield, BSIZE, raw inflate, CRC32 and
  ISIZE. The blocks must tile the window exactly.
- Window offsets are re-derived from the downloaded BAI and must equal
  `windows.tsv`.
- All 92 window sha256s are pinned in `windows.tsv`, and a mismatch is fatal.
  Four come from the author-phase probe, and the first full download
  (2026-12-22) reproduced them. The other 88 come from that download.

## Scripts

- `download.sh`: release files, both BAIs, both header ranges and 92 window
  ranges (about 142 MB in total), fetched with curl ranged requests that resume
  after failures.
- `build.sh`: uses `scripts/sbx_bam.py` (pure stdlib) to inflate each window,
  walk the records from the BAI uoffset, and write
  `samples/<id>/<id>/<bam>_<chrom>_f<frac>_coff<start>.u8`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: an independent decoder (a gzip-member walk with zlib's gzip mode
  plus a separate record parser) re-derives every sample and compares bytes. It
  then checks:
  - the value set ⊂ {5, 22, 39}
  - each sample has at least 2 distinct values and at least 1 M values
  - no level exceeds 95% of a sample
  - the index fields and the manifest totals

## Probe notes (author phase, 2026-12-22)

- I fetched 4 windows (normal chr1 f0.30 and chrX f0.70, tumour chr2 f0.70 and
  chr17 f0.30):
  - 15,013,824 values
  - shares Q39 73.0%, Q22 25.6%, Q5 1.4%
  - no missing QUAL and no partial trailing records
  - 5% of records were secondary or supplementary and were dropped
- Strict v2 (`zlsim.py gate`) on those 4 samples gave verdict **OK**:
  - nearest family: `pgc_arcticdem_v41_mosaic_dem_count_u8`, fdist 0.255,
    d_bf 0.48
  - production gap −6.8%
  - best_bf 52.4×
- The synthetic self-test of `sbx_bam.py` passed. It covered multi-block BGZF,
  a non-zero block offset, secondary/supplementary/missing-QUAL records, a
  partial trailing record, CRC corruption (rejected) and an out-of-lattice
  value (rejected).
