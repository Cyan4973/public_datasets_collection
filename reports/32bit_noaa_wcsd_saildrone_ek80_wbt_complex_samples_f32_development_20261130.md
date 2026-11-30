# NOAA WCSD Saildrone EK80 WBT Mini 38 kHz complex echo samples, float32: development

## Outcome

`noaa_wcsd_saildrone_ek80_wbt_complex_samples_f32` is accepted. It holds the raw complex (I/Q) receiver samples of the 38 kHz split-beam channel of the Simrad EK80 WBT Mini echosounders on NOAA Saildrone USVs SD1045 and SD1046 during the NOAA SWFSC Summer 2019 California Current Ecosystem Survey.

The local corpus already holds echosounder material, but only as reduced or detected quantities: EK60 power i16 and angles i8, EM302 water-column amplitude i8, and ADCP/ADV echo intensity u8. This recipe adds the instrument's pre-detection complex samples: three transducer sectors with phase, the transmit burst, the volume-backscatter decay and the receiver noise. The novelty kind is new quantity in a known modality. The card's `new_modality` label overclaimed: acoustic IQ already exists as ultrasound RF IQ i16, and RF IQ exists at 32 bits.

## Source and rights

- Source: the anonymous public S3 bucket `s3://noaa-wcsd-pds` (NOAA NCEI Water-Column Sonar Data Archive, NODD / AWS Open Data), under `data/raw/Reuben_Lasker/SD1045-2019-06/EK80/` (670 hourly files) and `SD1046-2019-06/EK80/` (852 hourly files). The files are about 240 MB each.
- Pinning: 64 objects, each pinned by full size and S3 ETag. They are re-checked against the live ListObjectsV2 listing before any fetch. Every range GET carries `If-Match` on the pinned ETag. The prefix sha256 values are recorded at download time and re-checked by verify.
- License: the AWS Open Data registry entry `ncei-wcsd-archive.yaml` (resource ARN `arn:aws:s3:::noaa-wcsd-pds`) says: "The data may be used and redistributed for free but is not intended for legal use, since it may contain inaccuracies", followed by a no-warranty disclaimer. These are the same bucket-wide terms as the accepted `noaa_wcsd_em302_water_column_i8`. The data were collected by NOAA SWFSC, a U.S. Government agency.
- Citation: DOIs 10.25921/yx41-d114 (SD1045) and 10.25921/bs2z-2040 (SD1046), taken from the MD5-pinned per-drone READMEs.

## Shape and conversion

- Natural record: one active ping of the 38 kHz channel, that is, one RAW3 datagram with datatype 0x308 (complex float32, 3 complex values per range sample) and count 5750.
- Sample content: the 138,000-byte payload, copied unchanged. Only the 140-byte RAW3 header and the datagram framing are removed.
- Element order: [range_sample][sector 1..3][re, im]. This is the same layout echopype produces: it reads the field as float32, views it as complex64 and reshapes to (count, n_complex).
- Per-ping check: every ping is checked against the Parameter XML0 with the same timestamp. The required values are ChannelMode 0, PulseForm 0 (CW), Frequency 38000, PulseDuration 0.001024 s, SampleInterval 0.0002346867 s, TransmitPower 500 and Slope 0.102796055.
- Drops: passive (listen-only) pings, about 3 at the start of each file, are dropped and counted. NaN, Inf, zero and no-burst guards exist, and none fired.
- Exclusions: the 200 kHz single-sector channel is excluded. Saildrone SD1047 is excluded because it logs a 3451-sample range window.
- Subset: the first 4 MiB of one hourly file per drone and survey day. The start hour is `(7*day + 11*drone) mod 24`, so the picks cover the whole diel cycle. Each file contributes about the first minute of its hour.

## Accepted output

| Item | Value |
| --- | --- |
| Files | 64 (SD1045: 29, SD1046: 35), 2019-07-09 to 2019-08-12 |
| Downloaded prefix bytes | 268,435,456 (64 × 4 MiB), plus listings and READMEs |
| 38 kHz RAW3 datagrams seen | 1,600 |
| Passive pings dropped | 192 |
| Other drops (mismatch, layout, no parameter, bad value, no burst) | 0 |
| Primary samples | 1,408 (SD1045: 638, SD1046: 770), 22 per file |
| Primary values | 48,576,000 float32 (34,500 per sample) |
| Primary bytes | 194,304,000 |
| Global stored min / max | -182.25029 / 156.75038 |
| Burst-to-tail power ratio per ping | 117.6 to 162.2 dB |
| Distinct sample sha256 | 1,408 of 1,408 |

## Character of the material

- Transmit leakage: confined to range bins 0-4 (about 1.17 ms, matching the 1.024 ms pulse). Magnitudes reach about 180, and the three sectors are nearly identical.
- Decay: volume backscatter falls from 1e-1 at bin 5 to about 1e-4 by bin 100. Below that is a receiver noise floor of median |x| about 2e-7.
- Range of exponents: the float exponent field spans 100-134.
- Echo structure: between 11% and 69% of range bins per ping sit more than 10x above the far-range floor. Some files show seabed-like steps at about 650-920 m.
- Low mantissa bits: the low 16 bits are not random. Byte lane 1 has about 2.9 bits of entropy. The low half behaves like a bf16-like copy of the same signal: its correlation with the high half is 0.85-0.998 in bins 50-300. At far range it has its own floor of about 1e-5 and is uncorrelated with the high half. This is native to the instrument's float32 field, as written by EK80 and read by echopype; the recipe does not widen anything. Compressor work should treat it as a real property of this source.

## Judge checks

- Gate: `python3 tools/autocollect/gate.py` passed with no warnings, reporting 48,576,000 values, 194,304,000 bytes, 1408 samples, median 34,500 values and width 32.
- Verify: I ran `bash verify.sh` myself. The prefix sha256 check passed. The independent walker re-derived every ping byte for byte and checked the index fields, stored-float32 min/max, sha256, per-file drop counters and manifest totals. Its drop counts were: passive 192, everything else 0.
- Bytes, examined with stdlib `struct` on about 50 samples across both drones and many days:
  - value ranges and percentiles
  - exponent histograms
  - distinct-value counts
  - the transmit lattice
  - sector agreement, which confirms the element order
  - lag correlations between the low and high mantissa halves
  - per-drone transmit level and noise floor
  - similarity of consecutive pings: |corr| at most 0.43 and at most 5 equal values per 34,500
  - range profiles of the noisiest files (real echoes, not degeneracy)
- Decode reference: I fetched echopype's `ek_raw_parsers.py`. Datatype bit 3 is float32, viewed as complex64 and reshaped (count, n_complex), which matches the recipe exactly.
- Rights: I read the registry YAML myself and confirmed that the ARN covers the exact bucket. No credentials appear in any script. Personal data: the configuration XML (IP/MAC) is never emitted.
- Novelty: `novelty.py` URL and term search, `--vocabulary`, and `--type/--instrument/--archive`. There is no EK80, Saildrone or WBT material locally, downstream or in the registry. Same-modality families are all reduced quantities. The driver measured breadth OK (nearest `downstream:lep_z0._0`, distance 0.0658).
- No fill warnings.
