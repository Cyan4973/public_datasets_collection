# GEO GSE121141 RRBS Bismark CpG methylation percentage (float64)

Per-CpG DNA methylation level in percent from the Bismark coverage files of
GEO series **GSE121141**, "A whole lifespan mouse multi-tissue DNA methylation
clock" (Meer et al., eLife 2018, PubMed 30427307). The series has 81 male
C57BL/6 samples (20 cortex, 21 heart, 20 liver, 20 lung) at ages 6, 10, 12,
20 and 30 months. The protocol was RRBS on a HiSeq X Ten, trimmed with Trim
Galore 0.4.1 (`--rrbs --paired`) and aligned with Bismark v0.15.0 / Bowtie2
in paired-end mode to mm10.

## Material

Each GSM has one supplementary file
`<GSM>_<title>_..._bismark_bt2_pe.bismark.cov.gz`: tab-separated
`chrom, start, end, methylation_percentage, count_methylated, count_unmethylated`,
with one line per covered CpG cytosine.

- **Primary series** `rrbs_cpg_methylation_percent_f64` is column 4 only,
  parsed with `float()` from the text. Bismark computes this value as the Perl
  double `($m/($m+$u))*100` and prints it with Perl's default `%.15g`
  formatting. Probes of all 81 files found every line byte-identical to
  `'%.15g' % (m/(m+u)*100)`. The counts serve only to validate the text; they
  are never used to recompute the emitted value.
- The count columns, positions and chromosome names are not emitted. Tissue,
  age and the chromosome runs covered by each sample are recorded in the
  sample index.

## Scope: bounded leading prefix

The full files total 2.98 GB of gzip, about 5-6 M CpGs each, which comes to
about 3.6 GB as float64. That exceeds the 1 GB cap. The recipe therefore
fetches the leading **4 MiB** (4,194,304 bytes) of each of the 81 gzip
streams with HTTP Range requests: 339.7 MB in total. It inflates each prefix
with `zlib.decompressobj(31)`, drops the trailing partial line, and keeps
every complete line, 462k-703k CpGs per sample (median 560k, 45.9 M in total). `GSE121141_RAW.tar` is
never fetched.

Bismark writes chromosomes in Perl hash order, so the prefix of each file
covers its own first 2-6 chromosomes (e.g. `chr17`; `chrY, chr5, chr12`;
`chr18, chr5, chr7, chr8, chr1`; a few begin with `chrM`). The realized runs
are listed per sample in `samples.jsonl` under `chromosomes`.

## Width honesty

Values lie in [0, 100]. Over the 81 built samples, 17.5-60.1% of values per
sample are exactly 0 (39.0% pooled) and 15.4-28.6% are exactly 100 (20.4%
pooled). The rest is a dictionary of small-denominator rationals k/n·100,
written to 15 significant digits (3.6k-36.6k distinct values per sample).
Between 48.1% and 89.0% of values per sample are float32-exact (67.5% pooled).
The remaining ~32.5% (e.g. `16.9014084507042`) are not, so float64 is needed to
keep the published value losslessly. The build reports the realized
per-sample and pooled `float32_exact_share`, `integer_share`, `zero_share`
and `hundred_share`.

## Files

- `files.tsv`: the pins. For each of the 81 GSMs it records the GSM, title,
  tissue, age, file name, Content-Length, Last-Modified, the sha256 of the
  first 64 KiB, and an optional prefix sha256. It is produced by
  `discover.sh`.
- `discover.sh`: re-resolves the pins with small probes only: filelist,
  series matrix, one HEAD and one 64 KiB range per file.
- `download.sh`: fetches the README.ftp rights statement, the filelist and
  the series matrix, then the 81 version-locked 4 MiB prefixes. Each prefix
  is fetched with If-Range and resumably, its identity is checked before and
  after the fetch, its first 64 KiB must match the pinned hash, and it must
  pass line-level validation (`check-prefix`). The prefix hashes go to
  `SHA256SUMS`.
- `build.sh`: runs the selftest, then builds one `<GSM>.bin` per sample plus
  `samples.jsonl` and `build_summary.json`.
- `verify.sh`: re-derives every sample independently (a `gzip.GzipFile`
  read1 loop plus `csv.reader`) and byte-compares it. It also checks the
  index fields, recomputes the statistics, applies the degeneracy rules
  (top-value share < 0.80, at least 100 distinct values, at least 100k
  values), and checks the manifest totals.

## Rights

NCBI FTP README: "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED
SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES." The accepted GEO
recipes rely on the same basis. `download.sh` re-checks this sentence on
every run. Please cite GEO GSE121141 and Meer et al. 2018.
