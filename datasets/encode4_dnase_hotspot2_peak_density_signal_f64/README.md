# encode4_dnase_hotspot2_peak_density_signal_f64

Per-peak **hotspot2 DNase I cleavage density** (narrowPeak column 7) from
ENCODE4 uniform-pipeline **DNase-seq** peak calls (GRCh38), stored as
little-endian IEEE float64. Each sample is one experiment's preferred-default
`peaks` narrowPeak file, with one value per peak in stored row order.

## Material

- Quantity: hotspot2's normalized cleavage density. In
  `scripts/density-peaks.bash` (Altius/hotspot2), the per-peak value is
  `c*x[5]` with `c=1000000./totalTags`, i.e. an integer number of DNase cut
  sites in the density window times one per-file tags-per-million constant.
  awk computes it as an IEEE double and prints it with its default `%.6g`.
  The final narrowPeak line is written as
  `chrom start end . 0 . <density> -1 -1 <half-bin>`.
- So every value in a file sits on a `k * c` lattice, giving a low-cardinality
  dictionary. Probes: ENCFF637NQZ (muscle of arm) has 21,726 peaks over 159
  distinct values (0.365381-14.563); ENCFF256HHR has 42,824 peaks over 1,259
  distinct values (0.106837-21.3568). The scout's probes found 4,179-5,383
  distinct values over about 200k peaks. None of these files has a zero, and
  0-0.75% of values are float32-exact.
- Source: ENCODE portal files of type bed narrowPeak, output_type `peaks`,
  lab `ENCODE Processing Pipeline`, assay `DNase-seq`, GRCh38, released,
  `preferred_default=true`.
- One pipeline generation only: analysis step
  `dnase-peak-calling-step-v-1-0` (analyses `ENCODE4 v3.0.0-alpha.2 GRCh38`
  and `ENCODE4 v3.0.0 GRCh38`). The ENCODE3
  `dnase-call-hotspots-{se,pe}-step-v-2-1` files are also preferred-default
  for many of the same experiments, but their column 7 holds raw integer
  counts. That is a different regime, so they are excluded by step name. As a
  guard, any file with more than 1% integer-valued densities is rejected.

## Selection (frozen in `sources.tsv`; see `discover.sh` and `scripts/select_files.py`)

- The search returned 4,380 records.
- 1,458 of them are preferred-default `dnase-peak-calling-step-v-1-0` files,
  exactly one per experiment (asserted), totalling 1,559,983,359 bytes.
- Sorted by file accession, every 8th file is kept (indices 0, 8, ...). The
  result is **183 files** (147 alpha.2 and 36 v3.0.0 analyses): 85 tissue,
  57 primary cell, 32 cell line and 9 in vitro differentiated, over 117
  biosample terms.
- The download is 212,906,484 bytes of gzip (228 KB - 3.2 MB per file).
- Why a stride: the full population would hold about 150M peaks, i.e. about
  1.2 GB of float64, which is above the 1 GB primary cap. The stride is
  value-blind.
- Realized output (build 2026-12-25): 183 samples, 19,224,129 values,
  153,793,032 bytes. Peaks per file: 21,726 / 86,770 / 290,875
  (min / median / max). Distinct values per file: 159 / 1,777 / 14,745.
  The values range from 0.0103775 to 1944.02. Only 62 of the 19.2M values are
  integer-valued.

## Conversion

`float(column-7 token)` -> `struct.pack('<d')`. There is no scaling, no
reordering, and no reconstruction of the integer counts or of `c`.
Rebuilding them would be a local remap of the published artifact. Rows stay in
the stored order, which is `sort-bed`'s lexicographic chrom order, then start.

Columns 5, 8 and 9 are the constants `0`, `-1` and `-1`, and column 10 is a
constant half-bin (75). They are validated, not emitted.

### Width: why float64

- The producer computes in double (awk), and the archival form is the
  6-significant-digit decimal. float64 stores the exact correctly rounded
  value of each token, and verify checks that every stored value prints back
  to its token with `%.6g`.
- Caveat, disclosed: 6 significant digits is within float32's decimal
  round-trip guarantee (`FLT_DIG = 6`), so a float32 copy would also
  reproduce every token as text. This follows the accepted decimal-text-to-f64
  precedent `encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64`
  (MACS2 `%.5f` text stored as f64).

## Validation

These checks run in download (via `scripts/hotspot2_peaks.py check`), in build,
and again in verify through an independent zlib/byte parser that does not
import the build module:

- pinned size and md5;
- 10 fields per row, a `chr*` interval with start < end, the fixed columns
  `.`/`0`/`.`/`-1`/`-1`, and an integer column 10;
- column 7 is a plain positive decimal: no sign, exponent, leading zero or
  trailing fraction zero, at most 6 significant digits, equal to its own
  `%.6g` rendering, and no zeros;
- at most 1% integer-valued densities, >= 1,000 peaks and >= 50 distinct
  values.

verify additionally re-derives every vector byte-for-byte, recomputes sha256
and the index min/max (from stored float64) and distinct counts, rejects
constant samples, byte-identical samples and any sample where one value fills
more than 80%, and checks the manifest totals.

## Nearest families

Strict v2 gate result (2026-12-25): verdict OK, with no clones and no sibling
issues. The candidate's best_bf is 6.857 and its gap is -0.54%.

- The nearest family is `nasa_power_daily_wind` ws2m, at fdist 0.152,
  d_bf 0.056 and c_top3 0.089. That is just outside the fdist and d_bf
  thresholds (0.15 and 0.05), so the margin is thin.
- `nasa_power_daily_wind` ws10m has a near-identical codec profile (d_bf 0.009,
  c_top3 0.010) but sits at fdist 0.193.

Named families, against the same standardized pool:

- `encode_histone_h3k4me3_macs2_narrowpeak_fold_enrichment_f64`: same file
  format, but a MACS2 fold-enrichment ratio printed `%.5f`, a heavier dictionary
  of 2k-16k values, and values >= 1.25. Strict v2: fdist 0.359, d_bf 0.558.
- `gdc_tcga_mirnaseq_mirna_reads_per_million_f64`: also count x per-file
  constant, but 53-60% exact zeros, a fixed hairpin order and a tail to 1e5.
  Strict v2: fdist 1.423, d_bf 0.013, c_top3 0.069. The codec profile is
  similar, but the features are far apart.
- The sibling ENCODE TF ChIP-seq SPP candidate: continuous, sorted values with
  5 decimals. It was not built at the time of this gate, so it was not compared.

## License

ENCODE Data Use Policy for External Users: "External data users may freely
download, analyze and publish results based on any ENCODE data without
restrictions. This applies to all datasets, regardless of type or size"
(https://www.encodeproject.org/help/citing-encode/). `download.sh` re-checks
this sentence on every run.

## Scripts

- `discover.sh` resolves `sources.tsv`. It documents the resolution only and is
  not part of the acceptance path.
- `download.sh` runs the parser self-test and the license check, then fetches
  each pinned file via `@@download` (resumable, stall-based abort, retries
  restart from `@@download`) and validates it.
- `build.sh` writes `$DATA_DIR/samples/<id>/dnase_hotspot2_peak_density_f64/<experiment>.<accession>.bin`
  and `$DATA_DIR/index/<id>/samples.jsonl`.
- `verify.sh` runs the independent re-derivation and all of the checks above.
