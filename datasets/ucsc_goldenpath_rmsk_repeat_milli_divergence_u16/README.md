# UCSC goldenPath RepeatMasker milliDiv per main chromosome (uint16)

Each sample holds the `milliDiv` column of one main chromosome's rows in the
UCSC Genome Browser `rmsk` table (the RepeatMasker annotation), in table
(genomic) order, as little-endian uint16. The data cover 7 vertebrate
assemblies: hg38, mm39, canFam6, bosTau9, monDom5, xenTro10 and danRer11.

## Material

- **Quantity**: `milliDiv` is the base-mismatch divergence of an annotated
  repeat copy from its Repbase/Dfam library consensus, in parts per thousand.
  It measures the age of a repeat copy: young insertions sit near 0 and
  ancient ones at 200–400. Values are integers. Probes of the first 4 MB of
  each table gave a maximum of 445–700, so the high byte is genuinely used.
  There are spikes at round values (0, 100, 250).
- **One quantity, one process**: every row is a RepeatMasker alignment
  published in the UCSC `rmsk` table, with the same schema in all 7
  assemblies. All repClasses are kept, identically for every assembly: SINE,
  LINE, LTR, DNA, Simple_repeat, Low_complexity, Satellite, RNA classes and
  Unknown. Samples are not split by class.
- **Representation**: `native_numeric`. The schema column is
  `milliDiv int(10) unsigned`. The decimal text is parsed and written as
  uint16 with no scaling or remap.
- **Not emitted**: `milliDel`, `milliIns` and `swScore` describe the same
  records. They would be sibling or proxy series, so they are left out on
  purpose. Coordinates are not emitted either.

## Natural record

One sample = the rmsk rows of one main chromosome of one assembly. This is a
chromosome-scale annotation track, following the per-chromosome precedent of
the accepted UCSC recipes (`ucsc_goldenpath_2bit_softmask_block_start_u32`,
`ucsc_hg38_gc5base_wib_gc_percent_codes_u8`).

- Main chromosome means a name matching
  `^chr([0-9]+[A-Z]?|[0-9]+[LR]|X|Y|Z|W)$`, the same rule as the softmask
  recipe. `chrM`, `chrUn*`, `*_random`, `*_alt` and `*_fix` are dropped, as is
  any main chromosome with fewer than 1,000 rows.
- The expected kept-chromosome counts are pinned in `scripts/assemblies.tsv`:
  hg38 24, mm39 21, canFam6 39, bosTau9 30, monDom5 9, xenTro10 10 and
  danRer11 25, i.e. 158 samples.
- Rows are assigned to their `genoName` and keep file order within each
  chromosome. The build does not assume chromosomes are contiguous in the
  file; it records the number of runs per chromosome in `build_stats.json`.
  `genoStart` must be non-decreasing within each chromosome (equal starts are
  allowed), except for local backsteps of at most 1,000 bp below the running
  maximum, which are kept in file order and counted in `build_stats.json`. A
  larger backstep is fatal. The realized build has 0 backsteps in 6
  assemblies and 5 in the 2009 monDom5 dump (chr1 x3, chr3, chr5; at most
  5 bp, overlapping annotations such as a SINE starting 2 bp before the
  previous row's start). So the emitted order is genomic order up to these
  few bp-scale ties.
- Column positions come from each assembly's `rmsk.sql`, not a hardcoded
  index. At authoring, all 7 declared the same 17 columns (`bin, swScore,
  milliDiv, milliDel, milliIns, genoName, genoStart, ...`). Every row must
  have exactly the schema's column count.

## Sources (scripts/assemblies.tsv)

Probed 2026-12-22 with HEAD requests. UCSC publishes no checksum for
`database/` dumps (there is no md5sum.txt), so download.sh pins Content-Length
and Last-Modified. The SHA-256 of each table was taken from the first driver
download (2026-12-22) and is now pinned in `assemblies.tsv` and the manifest;
download.sh and verify.sh fail on any mismatch.

| assembly | clade | rmsk.txt.gz bytes | Last-Modified |
|---|---|---|---|
| hg38 | primate | 155,633,856 | 2022-10-19 |
| mm39 | rodent | 142,017,372 | 2020-07-30 |
| canFam6 | carnivore | 126,520,408 | 2021-05-13 |
| bosTau9 | ruminant | 149,380,558 | 2019-06-07 |
| monDom5 | marsupial | 208,577,204 | 2009-07-20 |
| xenTro10 | amphibian | 64,092,597 | 2021-02-23 |
| danRer11 | teleost | 118,116,022 | 2017-11-01 |
| **total** | | **964,338,017** | |

The expected primary output is about 34 M values, about 68 MB, which is about
7% of the download. No leaner product exists: the gzip text table is itself
the source.

Only `hgdownload.soe.ucsc.edu` is contacted. `genome.ucsc.edu` (conditions and
credits pages) is behind a Cloudflare captcha, so it is cited here rather than
fetched.

## Rights

- `https://genome.ucsc.edu/conditions.html`: "The sequence and annotation data
  displayed in the Genome Browser are freely available for any use with the
  following conditions: Usage restrictions for genome sequence data are noted
  within the species sections on the Credits page. ... To check for
  restrictions associated with a particular annotation data set, review the
  Genome Browser description page associated with the track."
- The rmsk track description page (kent `src/hg/makeDb/trackDb/rmsk.html`)
  credits RepeatMasker, Repbase and Dfam and gives citations. It states no
  use restriction.
- Per species: these 7 assemblies are a subset of the 12 whose credits.html
  sections were audited for the accepted
  `ucsc_goldenpath_2bit_softmask_block_start_u32` recipe ("may be freely
  downloaded, used in analyses, and repackaged in databases if the data
  provider is properly acknowledged"; hg38 is the GRC reference). The soft-mask
  in that recipe comes from these same RepeatMasker runs.
- Mechanical guard in download.sh (`scripts/rmsk.py check-download`): each
  assembly's `bigZips/README.txt` must contain its pinned phrase, "NCBI places
  no restrictions on the use or distribution of the GenBank data" (6
  assemblies) or "All files in this directory are freely usable for any
  purpose" (monDom5). It must not contain "Toronto" or "reserve the right".
- There is no SPDX identifier. This is the same UCSC free-use basis as the
  accepted UCSC recipes.

## Novelty

- No local recipe, staging draft or registry row uses `rmsk.txt.gz` or a
  repeat-divergence quantity. The novelty kind is new quantity in the genomic
  annotation area.
- The nearest relative is `ucsc_goldenpath_2bit_softmask_block_start_u32`. It
  stores u32 interval **start coordinates** read from `.2bit` headers: a
  different file and a different quantity (sorted coordinates, versus
  near-iid bounded per-mille values here). The UCSC conservation
  (phyloP/phastCons) and gc5Base recipes are per-base tracks, not
  per-element alignment statistics.
- Risk: in genome order, per-element divergence values are only weakly
  autocorrelated (order-0 entropy about 8.3 bits over 0..~600). A Strict v2
  match against some iid-ish ~9-bit u16 table column is possible. The
  bounded per-mille shape with round-value spikes is distinctive, but this is
  for the gate to judge.

## Scripts

- `download.sh` runs a HEAD identity check (size and Last-Modified) for each
  file, then `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120`
  into `.part` and renames on success. It then runs `gzip -t`, fetches
  `rmsk.sql` and `bigZips/README.txt`, and runs `rmsk.py check-download`
  (schema, first 2,000 rows, rights phrases, SHA-256 against the pin if one
  is set). That step writes `validation.json`.
- `build.sh` runs `rmsk.py selftest` (a synthetic gzip table with interleaved
  chromosomes, junk contigs, equal starts and a too-small chromosome, plus
  a tolerated 5-bp backstep, plus negative cases: a >1,000-bp inversion, value > 1000, wrong column count, non-integer,
  fill >= 80%). It then runs `rmsk.py build`, which writes samples, the
  `samples.jsonl` index (with per-sample min/max of the stored u16,
  distinct count, top-value fraction and sha256) and `build_stats.json`.
- `verify.sh` (`verify_rmsk.py`) re-hashes the downloads against the pins,
  then re-derives every sample through an external `gzip -dc` pipe with its
  own schema scan and chromosome regex, and compares the bytes. It also
  checks 0 <= v <= 1000, at least 20 distinct values, no value at 80% or more
  per sample, index fields and min/max from the stored values, floors, the
  1 GB cap, use of the high byte, and the manifest `sample_count` /
  `total_size_bytes`.

## Realized output (build 2026-12-22)

158 samples, 34,198,369 uint16 values, 68,396,738 bytes; values 0..772;
median 162,275.5 values per sample. Kept rows per assembly: hg38 5,317,286;
mm39 5,312,475; canFam6 4,721,904; bosTau9 5,468,048; monDom5 7,477,087;
xenTro10 2,417,249; danRer11 3,484,320.
