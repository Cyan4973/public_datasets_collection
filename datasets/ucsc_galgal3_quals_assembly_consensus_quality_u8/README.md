# UCSC galGal3 per-base assembly consensus quality (uint8)

These are per-base consensus quality scores for the May 2006 chicken draft
assembly, galGal3. The assembly is WUGSC Chicken Genome Assembly 2.1, built
with PCAP from Sanger whole-genome shotgun reads plus finished BAC clones.
UCSC distributes the scores as `galGal3.quals.fa.gz`. Each sample is one
placed autosome record, written as one uint8 value per base in coordinate
order.

## Material

- **Quantity**: the Phred-like quality that the assembler assigned to each
  consensus base of the chromosome sequence.
  - Whole-genome-shotgun contig bases take **1..97**. The scale is capped at
    97, which is the dominant value.
  - Bases from finished BAC clones (AGP component type `F`) carry **99**.
    The only `D` component is chrM, which is excluded.
  - Assembly gap (`N`) bases carry **0**.
  - 98 did not occur in the probes.
- **Natural record**: one quality FASTA record (`>chrN`), which is one
  assembled chromosome. Records are kept whole, with no sharding. Sample
  length equals the chromInfo chromosome length.
- **Representation**: `native_numeric`. The source's decimal integers are
  written as uint8 unchanged, with no remap, offset or clipping.
- **Byte structure**:
  - Over the realized 957,966,592 values, 97 is 86.2% of all values and
    90.0% of non-gap values. 0 is 4.18% (40,007,628 AGP gap bases plus 11,757
    isolated zero-quality calls inside contigs). 99 (finished clones) is
    1.81% and occurs on only 14 of the 31 records. All of 0..97 and 99
    occur; 98 never does.
  - The 97 plateau is broken by valleys of lower quality: multi-valued,
    stepwise runs such as 57/59/62/68 that mirror read-coverage dips. Long
    0 runs (gaps) and long 99 runs (finished clones) also occur.
  - Over the realized output the value changes at 6.5% of positions.
  - **A fill warning (one value ≥ 80%) is expected. It is the native cap
    behaviour of the PCAP consensus quality, not a defect.**

## Scope and selection rule

`chromInfo` lists 57 sequences totalling 1,100,480,441 bases. The quals file
itself holds 56 records (1,036,609,635 values). It has no record for
`chrUn_random` (63,870,806 bases, unplaced). That absence is upstream, and
build and verify pin it as the only missing record. Even the 56 records are
above the 1,000,000,000-byte primary cap if all were kept. The recipe keeps every
**placed autosome record**: names matching
`^chr([0-9]+|E22C19W28_E50C23|E64)$`. That is chr1–chr28, chr32, and the two
placed autosomal linkage groups chrE22C19W28_E50C23 and chrE64. The result is
**31 samples and 957,966,592 values (bytes)**. The median sample is chr15 at
12,968,165 values. The smallest is chr32 at 1,028 values; the largest is chr1
at 200,994,015.

Excluded:

- chrZ and chrW (sex chromosomes; chrZ alone is 74.6 M)
- chrM
- chrUn_random and all `*_random` unplaced records

The rule is pinned in both build and verify (31 records / 957,966,592
values), and both fail hard if the total would exceed the cap. All 56 quals
records are still parsed, range-checked and length-checked against chromInfo.

Other UCSC `*.quals.fa.gz` assemblies are deliberately **not** mixed in. They
come from other assemblers and use other caps and lattices (for example cap 50
for canFam2, monDom5 and gasAcu1; cap 90 for bosTau4 and oryLat2; cap 99 for
panTro2).

## Validation

- `download.sh`:
  - pins sizes and checksums: the upstream MD5 for quals and AGP, SHA-256
    for chromInfo, AGP and md5sum.txt
  - checks that md5sum.txt lists the pinned MD5s
  - checks the WUGSC notice phrases in README.txt
  - runs `gzip -t` and prechecks the first 1 M values of `>chr1` (line shape
    of 20 values in 60 characters, range 0..99, not degenerate)
- `build.sh` (`scripts/galgal3_quals.py`) makes one streaming pass over the
  gzip text:
  - maps every token through a 0..99 lookup table; anything else is fatal
  - checks every record length against chromInfo
  - checks that every chromInfo record appears exactly once
  - writes the 31 kept records
  - checks against the AGP that every gap base is 0 and that every 99 lies
    inside an F/D component
  - rejects constant records
  - writes `filtered/<id>/build_stats.json` with per-record histogram-derived
    stats: zeros, gap bases, zeros outside gaps, 97 and 99 counts
- `verify.sh` (`scripts/verify_quals.py`) re-derives every sample with
  independent line-based code (`int()` per token) and compares SHA-256
  against the sample files. It also re-checks:
  - chromInfo lengths
  - AGP gap zeros
  - index fields and min/max
  - the manifest `sample_count` and `total_size_bytes`
  - the cap
  - non-degeneracy, both per record and globally (at least 50 distinct
    values)

## Novelty

There are no `galGal`, `quals.fa`, or assembly-quality recipes in
`datasets/`, `staging/`, or the registry. The existing UCSC recipes
(`ucsc_hg38_phylop100way_wib_conservation_codes_u8`,
`ucsc_hg38_phastcons100way_wib_conservation_codes_u8`) hold comparative
conservation scores from other files of another assembly. The read-level
quality recipe (`bam_read_mapq_u8`) holds per-read mapping quality, not
per-base assembly consensus quality. Novelty kind: new quantity. Byte-level
similarity is left to the Strict v2 gate. The nearest risk is a run-heavy,
capped u8 family such as gnomAD median coverage.

## License notice (carried verbatim from the bigZips README.txt)

> The Chicken sequence is made freely available to the community by the
> Genome Sequencing Center, Washington University School of Medicine, with
> the following understanding:
>
> 1. The data may be freely downloaded, used in analyses, and repackaged in
>    databases.
>
> 2. Users are free to use the data in scientific papers analyzing these data
>    if the providers of these data are properly cited:
>    International Chicken Genome Sequencing Consortium.
>    Sequence and comparative analysis of the chicken genome provide unique
>    perspectives on vertebrate evolution.
>    Nature. 2004 Dec 9;432(7018):695-716.  PMID: 15592404
>    See http://genome.ucsc.edu/goldenPath/credits.html for credit information.
>
> 3. Any redistribution of the data should carry this notice.

This is a project free-use notice, not an SPDX license. It explicitly allows
download, use, and repackaging, with citation and the notice carried on
redistribution.

## Running

```
bash staging/ucsc_galgal3_quals_assembly_consensus_quality_u8/download.sh   # ~132.7 MB
bash staging/ucsc_galgal3_quals_assembly_consensus_quality_u8/build.sh      # ~2 min, writes 958 MB
bash staging/ucsc_galgal3_quals_assembly_consensus_quality_u8/verify.sh     # ~2-3 min
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/ucsc_galgal3_quals_assembly_consensus_quality_u8/`.
