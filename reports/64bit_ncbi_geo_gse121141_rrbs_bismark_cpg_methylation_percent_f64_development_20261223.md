# GEO GSE121141 RRBS Bismark CpG methylation percent float64 development

## Outcome

Accepted `ncbi_geo_gse121141_rrbs_bismark_cpg_methylation_percent_f64`. Each sample is the per-CpG DNA methylation percentage that Bismark v0.15.0 published in column 4 of its `.bismark.cov.gz` coverage files for GEO series GSE121141, "A whole lifespan mouse multi-tissue DNA methylation clock" (Meer et al., eLife 2018).

This family is distinct from the accepted `encode_methylation_pct_u8`:

- `encode_methylation_pct_u8` stores human ENCODE bedMethyl percent, already rounded to integers, as uint8.
- This recipe keeps Bismark's unrounded Perl double (`%.15g`), as float64, from mouse RRBS.
- The material is a dictionary of small-denominator rationals k/n·100 with heavy masses at exactly 0 and 100.

It is the same quantity in a known modality (`new_content_same_modality`), not a new modality.

## Source and rights

- Source: NCBI GEO FTP over HTTPS, per-GSM supplementary files `<GSM>_<title>_..._bismark_bt2_pe.bismark.cov.gz`, GSM3426754–GSM3426834 (81 files).
  - Full files: 2,982,398,181 bytes gzip.
  - Last-Modified: 2018-10-09/10.
- Series metadata, checked at download:
  - platform GPL21273 (HiSeq X Ten);
  - Trim Galore 0.4.1 `--rrbs --paired`, then Bismark v0.15.0 / Bowtie2 paired-end to mm10;
  - 81/81 samples are Mus musculus Bisulfite-Seq.
- Rights:
  - NCBI `README.ftp`: "ALL DATA HERE IS PUBLIC, NON-SENSITIVE, UNRESTRICTED SCIENTIFIC DATA SHARING AMONG SCIENTIFIC COMMUNITIES. THESE SERVERS ARE INTENTIONALLY PUBLIC." `download.sh` re-checks this sentence on every run.
  - This is the same `LicenseRef-NCBI-Public-Data` basis as the accepted GEO recipes, e.g. `ncbi_geo_mm285_methylation_idat_mean_u16`.
  - No submitter rights claim is attached to GSE121141, and the associated eLife article is CC BY 4.0.
  - Male C57BL/6 mice only; no personal data.

## Shape and conversion

- **Natural record:** one GSM coverage file (5–6 M CpG lines each).
- **Why a bounded prefix:** taking all 81 files whole would come to about 3.6 GB as float64, over the 1 GB cap. The recipe instead fetches the leading 4,194,304 bytes of each gzip stream:
  - HTTP Range with If-Range on the pinned Last-Modified;
  - identity checked before and after the fetch;
  - first-64-KiB and full-prefix sha256 pinned in `files.tsv`.
- **Decode:**
  1. Inflate with `zlib.decompressobj(31)`. Any zlib error fails the sample, and the stream must not end inside the prefix.
  2. Cut after the last newline.
  3. Validate every line: 6 fields, chromosome pattern, start == end, integer counts with m+u ≥ 1, percent text byte-identical to `'%.15g' % (m/(m+u)*100)`, value in [0, 100], contiguous chromosome runs.
  4. Write `float(column 4)` as little-endian IEEE-754 binary64.
- **Not emitted:** counts, positions and chromosome names. The counts only validate the text.
- **Chromosome coverage:** Bismark writes chromosomes in Perl hash order, so each sample covers its own first 2–6 chromosomes. These runs are recorded per sample in the index.

## Accepted output

- Primary samples: 81 (20 cortex, 21 heart, 20 liver, 20 lung; ages 6, 10, 12, 20, 30 months)
- Primary values: 45,911,622
- Primary bytes: 367,292,976
- Sample size: minimum 462,019 values, median 559,505, maximum 703,407
- Range: [0, 100] in every sample, no NaN
- Zero share per sample: 0.175–0.601 (pooled 0.390)
- Exactly-100 share per sample: 0.154–0.286 (pooled 0.204)
- Distinct values per sample: 3,561–36,559
- float32-exact share per sample: 0.481–0.890 (pooled 0.675). The remaining ~32.5% need binary64.
- Range download: 339,738,624 bytes. `GSE121141_RAW.tar` (2.98 GB) is never fetched.
- Strict v2 breadth: STRONG
  - nearest `cdaweb_msl_rad_l2_let_neutral_histogram_f64`, fdist 0.4198
  - best_bf 8.81, top op `zl.tokenize_numeric_sorted`
  - gap_pct −6.02

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it myself and it passed. Its independent gzip.GzipFile + csv.reader path is byte-identical for all 81 samples. Realized totals match the manifest.
- **Build locality:** `build.sh` and `scripts/rrbs_cov.py` use only local downloads; no network calls.
- **Pins:** all 81 `prefix_sha256` pins are present and unique.
- **No credentials** in any script.
- **Bytes:** I decoded 5 samples spread across tissues with `struct`.
  - Values are bimodal methylation percentages.
  - Non-integer values carry full 52-bit mantissas (e.g. `0x4030e6c2b4481cd1` = 16.9014084507042), so the float64 width is honest.
  - All 81 sample hashes are unique.
  - Per-tissue zero/distinct ranges overlap, so tissue is not a separate regime.
- **Interleave warning (lag 2, ratio 0.37):** I checked it against source positions.
  - 41–46% of adjacent lines are the two strands (p, p+1) of one CpG, which Bismark coverage output reports separately.
  - The alternation is irregular and both strands carry the same quantity in native genomic order.
  - So it is a genomic-order false positive, not a multi-component interleave.
- **Rights:** I read the downloaded `README.ftp` and the series matrix (mouse only, public since 2018-11-20).
- **Novelty:**
  - `novelty.py --terms` and `--type`/`--instrument`/`--archive` find only `encode_methylation_pct_u8` (u8 integer percent) as the same quantity. GEO siblings are microarray families.
  - A grep of `datasets/` and `staging/` manifests for GSE121141, GSE121nnn, bismark.cov and RRBS finds only this recipe.
  - `novelty.py --url` crashed on an unrelated recipe URL (an urlparse "Invalid IPv6 URL" error). That is a tool bug, unrelated to this candidate.
