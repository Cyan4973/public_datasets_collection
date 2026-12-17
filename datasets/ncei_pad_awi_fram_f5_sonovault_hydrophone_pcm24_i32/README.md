# AWI FRAM F5-17 Sonovault SV1088 hydrophone: raw 24-bit PCM as int32

Raw underwater acoustic-pressure ADC codes recorded by the Develogic Sono.Vault
recorder SV1088 (RESON TC4037-3 hydrophone, 808 m depth, 48 kHz, 24 bit, mono)
on the AWI FRAM Observatory mooring F5-17 in Fram Strait (79.00 N, 5.67 E).
The recorder ran continuously from July 2016 to July 2017. The data are
published by AWI on PANGAEA (doi:10.1594/PANGAEA.956286, CC BY 4.0) and
mirrored as 10-minute FLAC files in the NOAA NCEI Passive Acoustic Data
bucket `gs://noaa-passive-bioacoustic/fram/`, which this recipe reads over
anonymous HTTPS.

## Scope

- 8 complete 10-minute recordings, one every 45 days. The dates are 2016-08-10,
  09-24, 11-08 and 12-23, then 2017-02-06, 03-23, 05-07 and 06-21. On each
  date the recipe takes the first file starting at or after 12:00 UTC. The
  picks span the open-water and sea-ice seasons, and all fall inside the
  deployment's single quality-controlled segment (constant gain 41.9 dB, so
  the deployment and recovery days are skipped).
- One sample per file: 28,800,000 int32 values (115.2 MB), 921.6 MB in total.
  Eight files are the most that fit the 1 GB primary cap, and files are never
  cut into pieces.
- Download: 412,099,058 bytes of FLAC plus about 250 kB of metadata.
- Pinned table: `scripts/pinned_files.tsv` (GCS name, size, md5, STREAMINFO
  total and MD5). `scripts/discover.sh` reproduces it from per-day bucket
  listings and 4 KiB header range requests.

## Conversion

ffmpeg decodes each FLAC to packed s24le. The MD5 of the decoded stream must
equal the STREAMINFO MD5 signature, so the decode is bit-exact. Each 3-byte
code is then sign-extended to an int32 LE value. `verify.sh` re-decodes the
same files through ffmpeg s32le and checks that the stored values equal
`word >> 8`. It also recomputes every statistic in the index: min/max,
mean/sd, the 10-second block sd range, the clipping count at ±2^23, the zero
fraction, the fraction of values outside int16, and the low-byte uniformity.

## Notes

- The recorder has a constant DC offset of about −28,800 codes. Prefix probes
  of the 8 files gave sd 22k–119k codes and peaks of about 420k, so the files
  are far from the 8.4M full scale. On average, about 18 of the 24 bits carry
  signal.
- Do not mix in other NCEI deployments. ADEON, JASCO and Glacier Bay have
  different effective bit depths and gain regimes.
- Required tools: curl, python3 (standard library), ffmpeg.
- License: CC BY 4.0. Cite Thomisch, Spiesecke and Boebel (2023), PANGAEA,
  https://doi.org/10.1594/PANGAEA.956286.
