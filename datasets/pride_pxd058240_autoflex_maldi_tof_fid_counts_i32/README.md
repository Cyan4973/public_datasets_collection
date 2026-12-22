# PRIDE PXD058240 Bruker autoflex MALDI-TOF raw fid transients (int32)

Raw time-of-flight transients from MALDI target spots, recorded on a Bruker
autoflex in PRIDE project
[PXD058240](https://www.ebi.ac.uk/pride/archive/projects/PXD058240): a
botulinum neurotoxin A1 activity assay on functionalized MALDI chips. The
license is CC0.

Each Bruker flex `fid` file holds the summed ion-detector digitizer counts
of 10,000 laser shots on one target spot. It has 177,152 signed 32-bit
points at 0.2 ns per time bin. This is the uncalibrated time-domain signal,
before any baseline subtraction, smoothing or peak picking. The recipe emits
one spot per sample as native little-endian int32.

## Source and license

- The PRIDE v3 record at `https://www.ebi.ac.uk/pride/ws/archive/v3/projects/PXD058240`
  says `"license" : "Creative Commons Public Domain (CC0)"` and lists the
  instrument as `autoflex`. It was published 2025-03-21, with paper DOI
  10.1080/14789450.2025.2482933. The submitter is Zuzana Kalaninova and the
  lab PI is Petr Pompach. `download.sh` re-checks the accession, license and
  instrument on every run.
- Files are served from
  `http://ftp.pride.ebi.ac.uk/pride/data/archive/2025/03/PXD058240/`.
  **Use plain http**: HTTPS to `ftp.pride.ebi.ac.uk` does not connect through
  the proxy here.
- The upstream mirror is flaky. During probing it once answered with a
  `502` carrying `<html><body>kErrorConnectionReset</body></html>`, and the
  scout saw a 36-byte `kErrorRead` body. `download.sh` resumes with
  `curl -C -`, retries, aborts on stalls instead of using a hard time limit,
  and accepts a zip only after all of these checks pass:
  - the size matches the pinned size;
  - the end-of-central-directory record points at the pinned central
    directory (offset, size, entry count and SHA-256);
  - the zip has the pinned number of `fid` members;
  - every member passes a CRC-32 check (`zipfile.testzip`).

  PRIDE publishes no checksums, so these pins stand in for a whole-file
  hash. They are in `scripts/zips.tsv` and were read with ranged GETs of each
  zip's tail on 2026-12-22.

| zip | bytes | entries | fid members |
| --- | ---: | ---: | ---: |
| BoNTA-A1688-buffer.zip | 30,830,019 | 636 | 49 |
| BoNTA-A1688-food.zip | 29,768,546 | 624 | 48 |
| BoNTA-HcA78-buffer.zip | 29,823,300 | 624 | 48 |
| BoNTA-HcA78-food.zip | 31,339,716 | 648 | 50 |
| BoNTA-neutravidin-buffer.zip | 27,038,432 | 613 | 47 |
| BoNTA-neutravidin-food.zip | 29,358,995 | 628 | 48 |
| **total** | **178,159,008** | | **290** |

The six `*-results.csv` files (peak tables) are not downloaded.

## Material and homogeneity

Every zip has the layout
`<sample>_<replicate>/0_<spot>/1/1Ref/{acqu,acqus,fid,sptype,pdata/1/{1r,proc,procs}}`.
A few spots also carry `Analysis.FAmethod` and `AnalysisParameter.xml`. The
six zips cover three capture surfaces (anti-BoNT/A1 antibodies A1688 and
HcA78, and neutravidin) crossed with two matrices (reaction buffer and dog
food extract). Each zip holds six toxin levels (0 to 10 ng/mL) with about 8
replicate spots each. All spots come from the same instrument, digitizer
and acquisition method.

A fid is kept only when its sibling `acqus` matches all of these values
exactly:

| acqus key | pinned value |
| --- | --- |
| BYTORDA | 0 (little-endian) |
| TD | 177152 |
| DW | 0.2 (ns) |
| NoSHOTS | 10000 |
| INSTRUM | `<C71AUTOFLEX>` |
| InstrID | `<8264320.00736>` |
| DIGTYP | 16 |
| DELAY | 32932 |

A non-conforming fid would be dropped because of these parameters, never
because of its values, and would be listed under `dropped` in
`filtered/<id>/ingest_stats.json`. `AQ_mod` varies (1 or 2 in the probed
spots), so it is recorded per sample but not pinned. Probed spots with either
value have the same baseline, peak heights and shape. The method path is
`Bonta_RP_800-3500Da.par`, with HCCA matrix. The sibling PRIDE projects
PXD055622 (same lab, RhoA chips) and PXD084418 (ultrafleXtreme venoms) are
deliberately not mixed in.

Probed values: one spot had min 83, median 1,224, p99 74,776, max 735,547,
and 3,830 points above 32,767. Two others had maxima of 449,681 and 375,583,
about 1,000 points above 32,767, and no zeros or negatives. So the int32
width is used genuinely, by tall sparse ion peaks over a baseline of about
10^2 to 10^3 counts. In the probed spots `pdata/1/1r` was byte-identical to
`fid`. Only `fid` is emitted, and the build counts how many spots share that
property.

All 290 listed fids conform to the pins, and none is dropped for its
parameters. Four of them, however, are byte-identical copies of another fid
in the same zip. In each case the same spot ID appears under two consecutive
replicate folders, and the two `AQ_DATE` stamps are 7 to 39 s apart:

| dropped (later copy) | kept (first occurrence) |
| --- | --- |
| HcA78-food `Ab-HcA78_FOOD-BoNTA-10ngmL_04/0_N1` | `..._10ngmL_03/0_N1` |
| HcA78-food `Ab-HcA78_FOOD-BoNTA-1ngmL_05/0_N4` | `..._1ngmL_04/0_N4` |
| neutravidin-food `neut_FOOD-BoNTA-01ngmL_04/0_M7` | `..._01ngmL_03/0_M7` |
| neutravidin-food `neut_FOOD-BoNTA-1ngmL_06/0_N4` | `..._1ngmL_05/0_N4` |

The acquisition software most likely re-saved its last buffer, so the later
copy is not an independent measurement. The build therefore keeps only the
first occurrence of each byte content, in processing order (zips in
`zips.tsv` order, members in sorted name order). Each later copy is listed
under `dropped` in `ingest_stats.json` with `duplicate_of` and its
`AQ_DATE`. verify.sh re-derives the same drops on its own and fails if they
differ from the build's list, if an emitted copy remains, or if more than 2%
of the conforming fids are exact duplicates.

The remaining spot replicates are not near-duplicates. Between consecutive
replicates in each zip (first 12 per zip), at most 0.5% of the 177,152
positions hold equal values. The mean absolute difference is 7% to 80% of
the sample mean.

## Output

- Series `autoflex_maldi_tof_fid_counts_i32`: one file per target spot,
  `samples/<id>/autoflex_maldi_tof_fid_counts_i32/<zip-stem>__<sample>__<spot>.bin`,
  708,608 bytes (177,152 little-endian int32 values each).
- Realized scope: 286 samples, 50,665,472 values, 202,661,888 bytes. That
  is the 290 conforming fids minus the 4 exact duplicates. Per zip:
  49 + 48 + 48 + 48 + 47 + 46.
- Realized values: global min 0 and max 938,812, with no negatives.
  Per-sample medians (the baseline) run from 216 to 1,410. 285 of 286
  samples have a maximum above 65,535, the smallest sample maximum is 38,255
  and the median one is 499,448. 1.17% of all values exceed 32,767. Every
  fid is byte-identical to its `pdata/1/1r`. `AQ_mod` is 2 for 283 samples
  and 1 for 3.
- The gate's prefix scan warns about a "possible hollow width" (range
  2..4643), because each sample starts with a low-count baseline before the
  ion arrivals. Over the full samples, the peaks need int32 (see above).
- Index rows in `index/<id>/samples.jsonl` carry the standard fields plus
  the source zip and member, spot, `AQ_mod`, `AQ_DATE`, min, max, median,
  values above 32,767, negative count and SHA-256.

## Scripts

- `download.sh` fetches the PRIDE metadata and the six zips, and validates
  them as described above.
- `build.sh` runs `scripts/build_fids.py`, which uses `zipfile`. It selects
  `*/1Ref/fid` members, parses the sibling `acqus` (JCAMP-DX `##$KEY= value`
  lines), applies the pins, checks the length is `4*TD`, and writes the
  int32 values.
- `verify.sh` runs `scripts/verify_fids.py`. This is an independent reader:
  it walks the central directory with `struct`, inflates with raw `zlib` and
  checks CRC-32 itself. It re-selects fids with its own acqus lookup, then
  byte-compares every sample with the re-decoded transient and recomputes
  min/max, counts and SHA-256. It applies the same exact-duplicate drop on
  its own and cross-checks it against the build's list. It rejects constant
  samples and samples with fewer than 100 distinct values, requires at least 20
  samples, and checks that the manifest `sample_count` and
  `total_size_bytes` match the realized output.

Both parsers were self-tested on synthetic zips built from a real probed
spot. The test zips included a TD-mismatched fid (dropped), an `AQ_mod`
variant (kept), a negative value (kept and counted), a forced duplicate
(rejected) and a tampered sample (rejected).
