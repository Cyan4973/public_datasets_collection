# VSB-TUO covered-conductor partial-discharge signals int8 development

## Outcome

Accepted `dataverse_vsb_covered_conductor_pd_signals_i8` from Harvard Dataverse
doi:10.7910/DVN/JYJJ5W, version 1.1. That is the full release of the
"Terabyte-Scale Dataset for Partial Discharge Detection in Covered Conductors
via Contact Galvanic Method" (Klein et al., VSB-TU Ostrava). The Kaggle "VSB
Power Line Fault Detection" competition used about 3% of the same material.

Each sample is one native signed 8-bit ADC capture from the VSB-TUO
contact-galvanic PD sensor on a 22 kV covered-conductor overhead line. A capture
is one phase over one 50 Hz cycle, 20 ms at 40 MS/s, which gives 800,000
values. It contains the coupled line-voltage sine plus high-frequency
partial-discharge pulses, corona and noise.

No local or downstream family covers PD-sensor waveforms. The closest are
`figshare_oscgrid_comtrade_raw_adc_i16` (relay COMTRADE point-on-wave at kHz
rates, 16-bit) and `ascad_atmega8515_raw_power_traces_i8` (side-channel power
traces). Grid voltage waveforms already exist at 16 bits, so the novelty is
labelled `new_source`. zlsim rates breadth OK: the nearest family is
`physionet_mimic3wdb_abp_i8` at distance 0.0816, with compression loss 1.8%.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/JYJJ5W v1.1 (released
  2026-04-02). It holds 18 files and 385,975,947,802 bytes: 16
  `partN_M_X.tar.gz` archives of about 24 GB each, plus `feature_vector.csv`
  and `train_set.tab`.
- Pinned in `sources.tsv`: datafile id, full size and Dataverse MD5 for all
  16 parts. `download.sh` re-checks them against the v1.1 JSON.
- License: CC BY 4.0. The version JSON reads
  `license = {name: 'CC BY 4.0', uri: http://creativecommons.org/licenses/by/4.0}`
  with null termsOfUse and termsOfAccess and `restricted = false` on every
  file. I confirmed this against the live API on 2026-11-30.
- Version 1.0 was CC BY-NC 4.0. `download.sh` aborts unless the version is
  1.1 RELEASED with CC BY 4.0.
- Access is anonymous. The Dataverse access API returns a 303 redirect to a
  presigned S3 URL, which is re-resolved on every request and never stored.
- The data is electrical-grid sensor waveforms with no personal data.

## Shape and conversion

- Natural record: one `<measID>_<phase>.bin.gz` member of a part tarball,
  which gunzips to exactly 800,000 raw int8 bytes.
- Bounded subset: bytes 0-9,999,999 of every one of the 16 parts. Each prefix
  yields 32-38 complete signals.
- Decoding:
  - The truncated outer gzip is inflated with `zlib.decompressobj(31)`.
  - A 512-byte ustar/GNU header walk verifies header checksums.
  - The 16 directory entries and the 16 trailing partial members are dropped.
  - Each member is gunzipped with CRC and ISIZE checks, must be exactly
    800,000 bytes, and is written unchanged: no rescaling, offset, filtering
    or phase concatenation.
- Rail codes (-128 and +127) are kept. They come from PD and interference
  pulses.
- Class annotations from the MD5-pinned `feature_vector.csv` are index
  metadata only.

## Accepted output

| Measure | Value |
|---|---|
| Primary series | `vsb_pd_line_voltage_i8` (int8, little-endian) |
| Samples | 564, from 564 distinct measIDs (one phase each; phases 1/2/3 = 179/191/194) |
| Samples per part | 32-38 |
| Values per sample | 800,000 |
| Primary values and bytes | 451,200,000 |
| Download footprint | 352,746,526 bytes |
| Class annotations | 0: 552, 1: 7, 2: 3, 3: 1, 5: 1 (no class selection) |
| 50 Hz fundamental amplitude | 14.9 / 19.0 / 31.4 codes (min / median / max) |
| Order-0 entropy | 5.13-7.04 bits per signal |
| Signals touching rails | 75 |
| Rail value share | 2.03e-5 |
| Pinned members (`members.sha256.tsv`) | 564 sha256 values |

Aggregate SHA-256 over the samples in index order:
`36287f302def444fd0b22f73537d24fe9197635a66ef38e1802a85134d84c39c`

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 451,200,000 values, 564
  samples, median 800,000 values, width 8.
- **verify.sh:** I re-ran it and it passed (about 20 s). The stdlib
  `tarfile` stream re-decode, which is independent of the build's walker,
  equals the sample set byte for byte, and the 564 pinned sha256 values
  match.
- **Download log:** "metadata ok: version 1.1 RELEASED, license CC BY 4.0",
  16 "prefix ok" lines, `fetched=16`.
- **Bytes:** I read 8 samples with `struct` format `b`.
  - Each holds one centred 50 Hz cycle: window means trace a full sine of
    amplitude 12-31 codes, with ±1-3 code noise and occasional spikes to the
    rails.
  - The most common code covers 8.6% of a record at most.
  - The longest constant run is 129 samples.
  - There are no diff-signature collisions, so no near-duplicates.
- **Homogeneity across parts:** the 16 parts are statistically flat. Median
  fundamental is 18.0-19.9 codes, median H0 5.41-5.51 bits, and p0.1/p99.9
  about -25/+24. This is one ADC regime with gain spread from station
  coupling.
- **Novelty:** `novelty.py` finds no hits outside this candidate itself for
  the DOI, the datafile URL, or the terms partial discharge, covered
  conductor, VSB, JYJJ5W or power line fault. The measurement-type,
  instrument and archive keys have 0 matches each. The downstream layers
  have no VSB or PD material.
- **Credentials:** none in any script; a grep for token, key, secret and
  Authorization is empty.
- **Caveat:** `feature_vector.csv` (192.7 MB) is downloaded only for label
  metadata. This is tolerable given the 451 MB kept signal.
