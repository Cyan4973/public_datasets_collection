# dataverse_aspergillus_abi3730xl_fsa_raw_dye_traces_i16

Raw capillary-electrophoresis fragment-analysis fluorescence traces, stored as native
signed int16. They come from Harvard Dataverse
[doi:10.7910/DVN/CXX0TG](https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/CXX0TG),
"Aspergillus Ethiopia Genetic Fingerprinting" (Renee Arias, USDA-ARS, version 1.0,
released 2021-05-24, **CC0 1.0**).

## Material

The deposit is the electropherogram set behind a genetic-fingerprinting
study. It covers 184 *Aspergillus* section *Flavi* isolates from Ethiopian
peanuts, screened with 24 insertion/deletion (InDel) markers located in the
aflatoxin-biosynthesis gene cluster (related paper: Arias et al. 2020,
*Microbiol Resour Announc*). There are 4,416 `.fsa` files, one per
isolate × marker injection, plus one `Readme.tab`. The readme is not
downloaded. It says:

> File names are organized as follows: Example: 1180_01-Afc_190-340_C18.fsa.
> The first number (1180) corresponds to the number of isolate in our database;
> 01_Afc_190-340 is the name of the InDel marker [...] located with the
> Aflatoxin biosynthesis gene cluster (Afc), in the nucleotide positions
> 190-340 nt [...]; C18 is the letter/number position of the well in a
> 384-well microplate.

Every file is an Applied Biosystems ABIF run file written by an ABI 3730xl
DNA Analyzer. Every run uses a 50 cm array, POP7 polymer, the `Any4Dye-HDR`
dye set and the `GS500(-250)ROX` size standard (ABIF tags, enforced by the
build).

The run-module parameters come from the XML embedded in each file (ABIF tag
`RMdX`), measured across all 4,416 files. The injection time and the run time
are **not** the same for every run. The full build found two 3730xl units:

| unit (MCHN) | run module (RMdN) | DC_Injection_Time | DC_Run_Time | scans per run | runs |
|---|---|---|---|---|---|
| MOJO1-1410-020 | GeneMapper50-10Sec | 8 s | 1350 s | 6,711 (632) / 6,712 (2,864) | 3,496 |
| MOJO2-1526-004 | GM50_2kv_10sec_D | 10 s | 1450 s | 7,211 | 552 |
| MOJO2-1526-004 | GM50_2kv_10sec_D | 12 s | 1450 s | 7,211 | 368 |

The module names are misleading. MOJO1's `GeneMapper50-10Sec` injects for
8 s, and MOJO2's `GM50_2kv_10sec_D` injects for 10 s or 12 s. The
`InSc` tag (elemtype 5, long) repeats the injection time and agrees with the
XML in every file. `InVt` is 2000 V in every file.

The two scan counts come from the run time. The scan period is the same on
both units: readouts of 200/200 ms, about 0.2 s per scan. So the extra 100 s
of run time on MOJO2 gives about 500 more scans (7,211 vs 6,711/6,712).

These acquisition parameters are identical in all 4,416 files:

| RMdX parameter | value |
|---|---|
| Injection_Voltage | 2.0 kV |
| Run_Voltage | 15.0 kV |
| DC_Scale_Divisor | 2.0 |
| DC_Down_Sample | 1 |
| DC_Laser_Power_Setting | 25.0 |
| Oven_Temperature | 63 |
| First_ReadOut_Time / Second_ReadOut_Time | 200 / 200 |
| DC_Data_Delay | 650 |

The other XML parameters were also constant in this deposit but are not
enforced. They include PreRun_Voltage 15.0, DC_PreRun_Time 180,
Buffer_Temperature 35 and Voltage_Tolerance 0.6.

**Why one series per channel.** Chemistry, optics, voltages, scan period,
scale divisor and down-sampling are all the same, so every value is the same
physical quantity sampled the same way. Injection time (8, 10 or 12 s at
2 kV) only changes how much DNA is loaded electrokinetically, which scales
peak amplitude. Run time only changes how many scans are recorded. The
amplitude step between injection times is smaller than the run-to-run spread
from PCR yield. For DATA1 per-run peak maxima:

| injection | p10 | median | p90 | runs with ≥1 scan at 32767 |
|---|---|---|---|---|
| 8 s | 4,499 | 12,430 | 20,689 | 4 of 3,496 |
| 10 s | 4,211 | 17,132 | 30,141 | 25 of 552 |
| 12 s | 12,262 | 32,553 | 32,767 | 181 of 368 |

The 12 s group is clearly hotter. About half of its DATA1 runs touch the
detector ceiling, but saturated values are still only 588 of its 2.65 M
values (0.022%). DATA4 saturation is similar in every group: 0.059%, 0.041%
and 0.053% of values for 8, 10 and 12 s. All of it is in the DATA4 front
peak; the ladder fragments never saturate (see the series table).

The two units also differ in baseline: a constant DC shift per unit, about
-32 (DATA1) and -21 (DATA4) on MOJO1-1410-020 versus about -2 and 0 on
MOJO2-1526-004 (per-run medians, see the series table). The shift does not
change the signal's structure. Delta entropy and zlib ratio, which I
measured over the full build by unit and injection time, stay close:

| channel | MOJO1 8 s | MOJO2 10 s | MOJO2 12 s |
|---|---|---|---|
| DATA1 delta entropy (bits) / zlib-6 ratio | 4.69 / 2.38 | 4.74 / 2.36 | 4.83 / 2.26 |
| DATA4 delta entropy (bits) / zlib-6 ratio | 4.95 / 2.22 | 4.78 / 2.34 | 4.87 / 2.28 |

The distributions are written to `filtered/<id>/ingest_stats.json`:
`instrument_serials`, `run_modules`, `scan_count_histogram`,
`injection_time_histogram`, `run_time_histogram` and
`unit_module_injection_run_scans`. They are also recorded on each index row
(`instrument_serial`, `run_module`, `scan_count`, `injection_time_s`,
`run_time_s`), so downstream users can split by regime if they want to.

## Series (both primary, int16, one sample per run)

| series | ABIF tag | content |
|---|---|---|
| `abi3730xl_fsa_sample_dye_data1_i16` | DATA1 (dye 1, 540 nm) | labelled InDel amplicon: primer front, allele and stutter peaks on a near-zero baseline with a per-unit DC offset. The per-run median baseline is about -32 on MOJO1-1410-020 (median of 3,496 runs; per-run range -66..-1, p1-p99 -55..-14) and about -2 on MOJO2-1526-004 (920 runs; range -14..+13, p1-p99 -11..+8). Range -175..32767; 210 runs have 1-6 saturated scans (650 values in total); 18 runs peak below 500 (weak injections, kept) |
| `abi3730xl_fsa_rox_ladder_data4_i16` | DATA4 (dye 4, 615 nm, ROX) | GS500(-250) internal size standard. Each run starts with an early, often saturating front peak, followed by the 16 GS500(-250) ladder fragment peaks (35-500 bp) on a near-zero baseline. The per-run median baseline is about -21 on MOJO1-1410-020 (range -48..-7) and 0 on MOJO2-1526-004 (range -9..+11). **All saturation is in the front peak**: 4,063 of 4,416 runs have 32767 scans, at most 7 per run (median 4), 16,933 of 30.1 M values (0.056%), all at scans 330-666, before the front peak falls back to baseline (by scan 394-716) and before the 35 bp fragment. No run has a 32767 scan at or after the first ladder fragment. The ladder peaks never saturate: their per-run maximum is 882-3,173 (median 1,605). Range **-3648..32767**: 149 runs dip below -500 (minimum -3648, `1218__02-AfC_1367-1521_B21`, scan 2254). Each of these dips lines up with a very strong DATA1 peak: 122 lie within ±3 scans of a saturated DATA1 scan, and the other 27 lie within ±10 scans of a DATA1 peak of 17,141-32,086. They are native instrument output and are kept verbatim |

What is left out, and why:

- **DATA2 and DATA3** (dyes 2 and 3) carry mostly spectral cross-talk in
  this single-label assay.
- **DATA5-DATA8** (about 460-535 values) are run telemetry: voltage,
  current, power and temperature.
- **DATA9-DATA12** (processed or analyzed data) do not exist in these raw
  run files.

The two emitted channels are separate homogeneous series and are never
interleaved.

## Conversion

`DATA1` and `DATA4` are ABIF elemtype-4 short arrays, which means big-endian
int16. Their count equals the `Scan` tag. Each one is rewritten as
little-endian int16 with identical values: no baseline subtraction,
multicomponent (spectral) correction, smoothing or clipping. Output path:
`samples/<id>/<series>/<fsa filename stem>.bin`. Lengths vary with the run
time (`DC_Run_Time` 1350 s vs 1450 s), so no fixed length is assumed.

## Validation

- **download.sh**
  - Pins dataset version 1.0 (RELEASED) and the CC0-1.0 license from the API.
  - Checks every `sources.tsv` row (filename, datafile id, size, Dataverse
    MD5, `restricted=false`).
  - Fetches each file with
    `curl -fL --retry ... /api/access/datafile/{id}`. Each attempt
    re-resolves the 303 redirect to a fresh presigned S3 URL. Four
    parallel workers by default (`DOWNLOAD_JOBS`).
  - Rejects any file whose size, MD5 or `ABIF` magic does not match, then
    runs a full structural check of all 4,416 files.
- **build.sh** fails on:
  - a malformed ABIF directory;
  - a DATA1-4 that is not a short array, or unequal channel lengths;
  - a `Scan` tag that does not match the channel length;
  - any regime tag other than: `MODL=3730`, `HCFG3=3730xl`,
    `StdF=GS500(-250)ROX`, `DySN=Any4Dye-HDR`, `Dye#=4`, `DyeW1=540`,
    `DyeW4=615`, `LNTD=50`, `GTyp=POP7`;
  - an `RMdX` run-module XML that is missing, does not parse, or gives any
    value (compared numerically) other than `Injection_Voltage=2.0`,
    `Run_Voltage=15.0`, `DC_Scale_Divisor=2.0`, `DC_Down_Sample=1`,
    `DC_Laser_Power_Setting=25.0`, `Oven_Temperature=63`,
    `First_ReadOut_Time=200`, `Second_ReadOut_Time=200`,
    `DC_Data_Delay=650`;
  - `DC_Injection_Time` outside {8, 10, 12} s, or `DC_Run_Time` outside
    {1350, 1450} s;
  - an `InSc` (long) that differs from `DC_Injection_Time`, or an `InVt`
    other than 2000 V.

  The self-test builds synthetic files with each of these faults and checks
  that every one is rejected.
- **verify.sh**
  - Re-parses every file with an independent directory walk and decodes
    each value separately.
  - Re-derives the run provenance without the builder's XML parser:
    `injection_time_s` comes from the `InSc` long, and `run_time_s` plus the
    nine constant parameters come from a byte-regex scan of the raw `RMdX`
    payload. It also cross-checks `InSc` against the XML
    `DC_Injection_Time` and `InVt` = 2000 V, and applies the same allowed
    sets.
  - Compares the sample bytes and every index field (min, max, saturation
    count, sha256, `scan_count`, `injection_time_s`, `run_time_s`), and
    compares the `ingest_stats.json` injection-time and run-time histograms.
  - Checks the exclusion policy and the manifest totals.
  - Rejects series that are constant or degenerate: under 256 distinct
    values, mode share of 0.8 or more, duplicate samples, or more than 1%
    constant samples.

## Missing values and exclusions

- Weak, failed and off-scale injections are kept as recorded.
- Saturated scans (32767) are kept: DATA1 peak scans, and the
  DATA4 front peak. The DATA4 ladder fragments never saturate.
- Negative DATA4 dips under strong DATA1 peaks (down to -3648) are kept.
- The only exclusions are zero-length runs and exact DATA1+DATA4 duplicates
  of an earlier run. Both are logged in `ingest_stats.json`. The full build
  had none, so all 4,416 runs were kept.

## Novelty and breadth

The nearest local family is `zenodo_sanger_abif_i16`. It holds Sanger
*processed* basecalling traces (DATA9-12), with dense regular peaks about
every 12 scans. This recipe holds *raw* (DATA1-4) fragment-sizing traces: a
long baseline with sparse peaks, plus a fixed ladder motif. That is a
different assay with different statistics.

I ran Strict v2 (`tools/autocollect/strict_v2.gate_recipe`) on the full
build (2026-12-20). The verdict is `OK` for both series, with no redundant
series, no sibling clone, no fill warning and no interleave warning:

| series | nearest family | fdist | d_bf | c_top3 | gap |
|---|---|---|---|---|---|
| DATA1 | `dwwssn_lhz_sprengnether_counts_i16` | 0.33 | 0.31 | 0.43 | -0.63% |
| DATA4 | `tls_co2_reference_harm_highgain_i16` | 0.35 | 0.19 | 0.38 | -0.69% |

(The thresholds are fdist 0.15, d_bf 0.05 and c_top3 0.10. The best ZL ratio
is 3.14 for DATA1 and 3.05 for DATA4, with `zl.delta_int` the top operator
for both.)

DATA1 and DATA4 are not siblings of each other. `zenodo_sanger_abif_i16` is
not among either series' 10 nearest neighbours.

## Scripts

- `discover.sh` / `scripts/discover.py`: how `sources.tsv` was resolved from
  the version-1.0 JSON (documentation only).
- `scripts/fsa.py`: ABIF parser and its self-test, metadata and download
  checks, build.
- `scripts/fetch_one.sh`: per-file curl fetch with validation.
- `scripts/verify_samples.py`: independent verifier.
