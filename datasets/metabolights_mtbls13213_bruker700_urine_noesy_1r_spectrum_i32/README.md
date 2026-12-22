# MetaboLights MTBLS13213: infant urine 1H NMR processed 1-D spectra (Bruker 700 MHz, TopSpin 1r, int32)

Processed one-dimensional 1H NMR spectra of **1,620 infant urine samples** from
the ELICIT trial (Tanzania), MetaboLights study
[MTBLS13213](https://www.ebi.ac.uk/metabolights/MTBLS13213), released
2025-10-30 under **CC0 1.0 Universal**. Each sample is the Bruker TopSpin
`pdata/1/1r` file of one urine sample: the real part of the Fourier-transformed,
phased and baseline-corrected spectrum, 65,536 native little-endian int32
points (DTYPP=0, BYTORDP=0), copied bit-for-bit.

| | |
|---|---|
| Series | `urine_noesy_1r_i32` (one primary series) |
| Samples | 1,620 (one per urine sample), 262,144 bytes each |
| Primary bytes | 424,673,280 (106,168,320 int32 values) |
| Download | 318,379,969 bytes of exact ZIP byte ranges (plus ~2 MB of headers and study metadata) out of 1.25 GB of archives |
| License | CC0-1.0 (`Comment[License]	CC0 1.0 Universal` in `i_Investigation.txt`, re-checked every run) |

## Homogeneity

One study, one cohort and one instrument/protocol: the assay table lists a
single instrument ("700 MHz Bruker NMR spectrometer equipped with a cryoprobe
and refrigerated SampleJet autosampler maintained at 6 °C"), a single pulse
sequence (`noesygppr1d`) and 32 transients for all 1,620 rows. Every pinned
sample was checked at discovery (and is re-checked in download, build and
verify) for `SI=65536`, `DTYPP=0`, `BYTORDP=0` (procs) and
`PULPROG=<noesygppr1d>`, `SOLVENT=<urine>`, `700.0 <= SFO1 <= 700.3` (acqus;
observed 700.13329 MHz for all). All 1,620 pass; `excluded.tsv` is empty.

The only per-sample processing difference is TopSpin's intensity exponent
`NC_proc` (10..16; physical intensity = value × 2^NC_proc), chosen by TopSpin so
the spectrum fills the int32 range. It is recorded in the index (`nc_proc`)
and **not applied**: the stored integers are the native material. The `1i`
imaginary sibling, the time-domain `fid` (float64) and the parameter files are
not emitted, so the series holds one homogeneous scalar component.

## Pipeline

- `discover.sh` (documentation/re-pinning aid, not run by the pipeline):
  sample list from the assay table's `Free Induction Decay Data File` column
  (not the 1,622-entry directory listing); per ZIP, a suffix range gives the
  EOCD + central directory (members use data descriptors, so offsets/sizes/CRCs
  come from the central directory), then the small procs and acqus members are
  fetched to apply the selection rule. Output: `members.tsv`, `excluded.tsv`.
- `download.sh`: parser self-test on a synthetic data-descriptor ZIP, CC0 gate,
  assay-table cross-check (FID id set must equal `members.tsv` ∪
  `excluded.tsv`), then per sample two byte ranges of `<id>.zip`:
  range A = `<id>/pdata/1/1r` through the end of `<id>/pdata/1/procs`
  (1r, auditp.txt, intrng, outd, proc, procs are contiguous in every archive),
  range B = `<id>/acqus`. EBI's HTTPS front end through the proxy often refuses
  new connections (HTTP 503 at CONNECT) but serves ranges fast over a
  kept-alive connection, so curl reads batched `-K` config files (4 in
  parallel, `--retry 10 --retry-delay 5 --retry-all-errors`, stall-based
  `--speed-limit/--speed-time`, no `--max-time`), and up to 10 validation
  rounds re-fetch whatever failed. Every range must be HTTP 206 with the exact
  `Content-Range` (pins the archive size) and the pinned ETag; local headers,
  raw-DEFLATE termination, data descriptors, CRC32/sizes, the selection rule
  and a non-degenerate 1r are validated before a sample counts. Re-runs reuse
  validated samples.
- `build.sh`: checks `ranges.sha256`, re-validates every sample with the
  helper, writes `samples/<id>/urine_noesy_1r_i32/<sample>.i32`, the index and
  `filtered/<id>/build_stats.json`.
- `verify.sh`: independent parser (does not import the helper) re-inflates
  1r/procs/acqus from the ranges, re-applies the selection rule, compares every
  sample byte-for-byte with the decoded 1r, recomputes min/max/distinct/sha256
  from the stored int32, rejects constant/degenerate/duplicate spectra and
  checks the manifest totals.

## Material notes

Per spectrum (probed): baseline noise about ±1e4–1e5, metabolite and
residual-water peaks up to several 1e8 of either sign; 51k–62k distinct
values. Full build: median fraction of values with |x| ≥ 2^16 is 39.2%, so
the int32 width is used; global range −580,890,146 … 601,815,327. Raw
DEFLATE gives ~1.3–1.4× on 1r.

Strict v2 check (`zlsim.py gate`) on the full 1,620-sample build: verdict OK,
not redundant, no sibling clones (best bruteforce 1.669, top op
`zl.delta_int`). The nearest by features is the P156 HSQC 2rr family (tr_ood
fdist 0.120, local fdist 0.123), but d_bf is 0.137 and c_top3 0.20, so it is
not a clone. The 800 MHz 1H FID i32 family (tr_ood `bruker800_1h_zg30_fid_i32`)
is close on compression (d_bf 0.043, c_top3 0.047) but its fdist is 0.297,
well above 0.15.

## Privacy

Human infant urine spectra from a published clinical-trial metabolomics study.
Spectra carry no personal identifiers. Only the numeric 1r and the anonymous
numeric ZIP id are kept. No assay or sample metadata columns (sample names,
characteristics, factors) are copied into the recipe, index or samples; the
assay table is read only for the FID file column and the pulse-sequence
column.

## Citation

MetaboLights MTBLS13213, "Birth season shapes the infant metabolome and
development in Tanzania: a secondary explorative analysis of The Early Life
Interventions for Childhood growth and development in Tanzania (ELICIT)
trial", Wimborne, Hampel, Allen, ..., DeBoer, Swann. CC0 1.0.
