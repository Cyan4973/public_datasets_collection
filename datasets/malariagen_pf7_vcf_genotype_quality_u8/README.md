# MalariaGEN Pf7 VCF per-sample genotype quality (FORMAT/GQ), uint8

This recipe collects the GATK per-sample **genotype quality** (`FORMAT/GQ`) of the
MalariaGEN Pf7 *Plasmodium falciparum* short-variant call set (20,864 worldwide
samples from 33 countries, GATK GenomicsDBImport + GenotypeGVCFs + VQSR).

- **One sample = one VCF site record**: a uint8 vector of 20,864 values. Element
  *i* is the GQ of the *i*-th sample column, in the column order that every
  nuclear-chromosome VCF shares. All 14 `#CHROM` lines are byte-identical, and
  that order is pinned by sha256 `1274747351fc...909c74`. Sites are never
  concatenated.
- **Values**: GQ is a Phred-scaled genotype confidence, an integer from 0 to 99
  (GATK caps it at 99). A missing GQ is stored as **255**. A GQ is missing when
  the sample field is `.`, when the field is truncated before the GQ position
  (e.g. `./.:0,0:0`), or when the GQ subfield is `.`. Any other token, or a value
  above 99, is fatal in build and in verify.
- **No identifiers are emitted**: no sample IDs, genotypes, depths, or metadata.
  The index rows carry the site coordinate (chrom, pos), FILTER, the number of
  ALT alleles, and the FORMAT layout.

## Scope and window selection

The 14 nuclear-chromosome VCFs are 36-170 GB each, so the recipe never fetches
one whole. It fetches two contiguous core-genome windows per chromosome:

1. Download the `.tbi` and parse its linear index in pure Python. The index
   gives one BGZF virtual offset for each 16 kb genomic window.
2. Take the window `floor(f * contig_length / 16384)` for `f = 0.30` and
   `f = 0.70`. Contig lengths come from the VCF header.
3. Fetch `bytes=(voffset>>16)-(voffset>>16)+21,999,999`. The build discards the
   `voffset & 0xffff` bytes of the first block that precede the window's first
   record, drops the BGZF block cut by the range end, and drops the truncated
   final record.

`windows.tsv` pins the window index, virtual offset, compressed and in-block
offsets, range length, and first-record position of all 28 windows.
`download.sh` re-derives each offset from the downloaded `.tbi` and checks the
first record. `chromosomes.tsv` pins each remote VCF size and the sha256 of
each `.tbi` and header range.

A probe on 2026-11-30 showed that the first record of all 28 windows is
`INFO/RegionType=Core`. The organelle VCFs (`Pf3D7_API_v3`, `Pf_M76611`) are
excluded because their depth regime differs. The build skips any record with
`RegionType != Core` (SubtelomericRepeat, SubtelomericHypervariable,
InternalHypervariable, Centromere) and counts it. Each window holds about 190
records spanning roughly 0.5-1 kb, because Pf7 variants are dense.

**Record rule:** keep every contiguous complete record in the window,
regardless of FILTER. PASS and VQSR-filtered records (`Low_VQSLOD`, ...) are
both kept, because GQ has the same meaning and scale in both. SNPs and indels,
bi- and multi-allelic, are all kept. A record is skipped and counted in
`filtered/<id>/ingest_stats.json` when:

- its FORMAT lacks GQ (none were seen in the probes; RGQ-only reference blocks
  are never mixed in), or
- every one of its 20,864 values is identical (constant record).

The GQ position in FORMAT differs from record to record (`GT:AD:DP:GQ:PL`,
`GT:AD:DP:GQ:PGT:PID:PL:PS`, ...), so the build looks it up for each record.

## Realized output (build of 2026-11-30)

- Download: 617,934,788 bytes in total: 28 window ranges of 22,000,000 bytes
  (each sha256 now pinned in `windows.tsv`), plus 14 header ranges of 128 KiB,
  14 `.tbi` files, and the README.
- **5,274 samples** (131-245 complete records per window), each 20,864 bytes:
  **110,036,736 primary bytes**. No record was skipped: all were
  `RegionType=Core`, all FORMATs carried GQ, and none was constant.
- FILTER: 3,639 PASS and 1,635 `Low_VQSLOD`. FORMAT layouts:
  `GT:AD:DP:GQ:PGT:PID:PL:PS` (3,156) and `GT:AD:DP:GQ:PL` (2,118). ALT counts
  range from 1 to 6 (2,861 bi-allelic records).
- Value distribution over all 110 M values:
  - GQ=99 (the GATK cap) is 53.2%, and missing (255) is 10.6%. Every missing
    value is the `.` GQ subfield form (e.g. `./.:0,0:0:.:...`); no bare `.`
    or truncated fields occurred.
  - Next come 3 (3.1%), 6 (2.2%), 0 (1.8%), 9 (1.8%) and 12 (1.6%).
  - All 101 legal values (0-99 plus 255) occur.
- Per record:
  - The share of the most common value ranges from 0.131 to 0.782, with a
    median of 0.548.
  - That value is 99 in 5,142 records, 255 in 82, and 0 in 50.
  - The missing share ranges from 5.1% to 34.8%, with a median of 10.2%.
- Statistics are in `filtered/<id>/ingest_stats.json`. `verify.sh` prints the
  headline shares.

## Rights

The Pf7 data note (Wellcome Open Research 8:22, PMC9971654) lists, under Data
availability, "Short variants genotypes: Genotype calls on 10,145,661 SNPs and
short indels in all 20,864 samples ... available both as VCF and zarr files."
It then states: "Data are available under the terms of the Creative Commons
Attribution 4.0 International license (CC-BY 4.0)."

The same section and the 2022 Pf7 README also refer to the P. falciparum
Community Project Terms of Use, but both of those URLs return HTTP 404 as of
2026-11-30. MalariaGEN's current terms page
(https://www.malariagen.net/data/our-approach-sharing-data/) says those terms
"were lifted in February 2017. This dataset is now available open access", and
lists no datasets still under them. The Pf7 data-package page says "These data
are available open access" and asks users to cite the data note.

## Running

```bash
bash staging/malariagen_pf7_vcf_genotype_quality_u8/download.sh
bash staging/malariagen_pf7_vcf_genotype_quality_u8/build.sh
bash staging/malariagen_pf7_vcf_genotype_quality_u8/verify.sh
```

- `download.sh` uses curl only. Ranges are appended to `.part` files and resumed
  from the current size with fresh ranged requests. It uses stall-based limits
  (`--speed-limit 1024 --speed-time 120`), never `--max-time`, and
  `--max-filesize` rejects a server that ignores `Range`.
- `build.sh` decodes BGZF with `scripts/pf7_gq.py` (pure stdlib; self-tested on
  synthetic BGZF covering partial and truncated records, mixed FORMAT layouts,
  and all three missing forms).
- `verify.sh` re-decodes every range with its own gzip-member walk and field
  parser, compares every sample byte for byte, enforces values in 0-99 or 255,
  rejects constant records, and checks the index and manifest totals.
- Logs are written to `.data/logs/malariagen_pf7_vcf_genotype_quality_u8/`.
