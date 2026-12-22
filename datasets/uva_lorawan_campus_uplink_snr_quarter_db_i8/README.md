# UVA campus LoRaWAN uplink packet SNR, quarter-dB codes (int8)

Source: *A LoRaWAN Communication Metadata Dataset from an Urban Deployment*,
University of Virginia Dataverse, doi:10.18130/V3/RFTICK, version 1.0
(released 2025-07-31). License: **CC BY 4.0**, set at dataset level and covering
all 35 files. Cite: Fateme Nikseresht, Victor Ariel Leal Sobral, Jonathan L. Goodall,
Bradford Campbell (2025), https://doi.org/10.18130/V3/RFTICK.

Ten Linovision S500 sensors (one CO2 and nine temperature/humidity units) on the
UVA campus sent LoRaWAN uplinks from 2024-02-09 to 2025-06-11. Three Cisco
IXM-LPWA-900-16-K9 gateways (Semtech SX1301-class concentrators) received them:
A on a five-story roof, B on a single-story roof about 1 km west, and C indoors
on the second floor of a two-story building. Every received packet is one row,
holding Timestamp (UTC), RSSI, SNR, spreading factor and other fields. The
creators publish one parquet file per sensor-gateway pair (30 files) plus a
combined file.

## What is collected

- **Series `gateway_packet_snr_quarter_db_i8`** (primary, int8): the
  `SNR (dB)` value of every uplink with a non-null SNR, multiplied by 4. Code 60
  is +15.0 dB and code -40 is -10.0 dB. Every source value lies exactly on the
  0.25 dB lattice, and both build and verify assert this per value. The quarter-dB
  unit is the resolution in which SX130x concentrators measure packet SNR. The
  x4 step is therefore a lossless integer re-expression, with no rounding,
  clipping or remap.
- **One sample = one sensor-gateway link** (`sensorXX_gatewayY.bin`): all of its
  uplinks in Timestamp order. The pinned files are already strictly increasing.
  Build does a stable sort anyway and reports inversions and ties per link
  (expected 0/0).
- **Scope:** the 24 of the 30 links with at least 1,000 non-null SNR values,
  1,964,004 values in total. Links range from 1,253 values
  (sensor05_gatewayB) to 150,699 (sensor02_gatewayC), median about 102k. The 6
  excluded links hold 24-991 values each and are not downloaded.
- Not emitted: RSSI, which would sit in the regime of the existing i8 RSSI/RSL
  families; spreading factor (always SF7 in the probed files), bandwidth,
  frequency, airtime, frame counter, receiving-gateway count, and the weather file.

## Regimes and things a reviewer should know

- **One process, two ends of a range.** Strong links (gateway C next to its
  sensors) pile up at +12..+15 dB, apparently at the report ceiling of +15 dB
  (code 60). In the full build, sensor03_gatewayC is 78.2% code 60 and
  sensor02_gatewayC 72.9% (plus 18.5% code 56); sensor06_gatewayA 62.0%,
  sensor05_gatewayA 49.5%. No link reaches the 80% fill threshold. Weak links
  (rooftop gateway B) sit mostly below the noise floor (per-link modes -9..-2 dB
  at 10-21% share; ranges down to -15 dB), where LoRa still demodulates. These are the same quantity, unit and
  lattice from the same deployment. Per-link `mode_code` and `mode_share` are in
  the index. Any link with a mode share of 0.8 or more is listed under
  `links_mode_share_ge_0_8` in `filtered/<id>/ingest_stats.json`. Such links are
  kept, not dropped; the realized list is empty. The full code range observed is
  -60..+60 (-15..+15 dB; the -60 is in sensor09_gatewayB), 100 distinct codes,
  the most common code (60) is 23.9% of all values.
- **Mostly whole-dB values.** In the probed links, 95.4% (weak link) to 99.99%
  (strong link) of the values are whole dB, so codes are divisible by 4. The
  rest are genuine quarter-dB values (for example -10.75 dB). This presumably
  reflects rounding somewhere upstream (gateway or network server) for most
  packets. Both kinds are kept exactly. `non_integer_db_share` is reported per
  link.
- **No 0 dB, and nulls are probably 0 dB.** The source never contains
  SNR = 0.0, although it contains +-0.25..+-1.0 dB. In the weak link
  sensor08_gatewayB, the 12,271 null-SNR rows (14.7%) have the RSSI profile of
  the +-1 dB rows. Most nulls are therefore very likely true 0 dB readings that
  the upstream export turned into nulls (a falsy-zero bug). This recipe drops
  null rows and does not impute them. Code 0 is consequently absent, and weak
  links lose a share of their near-zero packets: 125,595 of the 24 links'
  2,089,599 rows overall (0-16% per link). This is the most questionable aspect
  of the recipe. Imputing 0 would be a guess, so it is not done.

## Conversion

`scripts/minipq.py` is a pure-stdlib parquet reader, copied with attribution
from `datasets/hf_jat_babyai_bosslevel_symbolic_object_grid_u8/scripts/minipq.py`.
This recipe extends it with `read_flat_fixed_chunk` for flat optional
INT64/DOUBLE leaves and a linear-time RLE/bit-packed decoder,
`rle_hybrid_wide`. It handles SNAPPY, PLAIN dictionary pages, RLE_DICTIONARY and
PLAIN data pages (v1 and v2), 1-bit definition levels, and any number of row
groups (the pinned files have one). `scripts/selftest_minipq.py` checks all of
these on synthetic parquet before every build and verify.

For each link file, `scripts/lorawan_snr.py build` runs these steps:

1. Check the schema: Timestamp is INT64 TIMESTAMP(MICROS, UTC); `SNR (dB)` is
   an optional DOUBLE; the Sensor and Gateway Alias columns match the file name.
2. Decode Timestamp and SNR, drop rows with a null SNR, and check the pinned
   row and non-null counts.
3. Stable-sort by timestamp.
4. Compute `code = int(v*4.0)`, failing unless the result is exact and in
   -128..127.
5. Write the codes as signed bytes.

`verify` re-decodes every link file and converts it through exact rational
arithmetic (`float.as_integer_ratio`). It compares bytes and full index rows and
rejects constant or degenerate samples. It then decodes the separately
published `lorawan_combined_dataset.parquet` and requires these to match for
each of the 30 pairs:

- row count and non-null count, against the per-pair file
- the multiset of (timestamp, code) for each link, against the sample

## Run

```bash
bash staging/uva_lorawan_campus_uplink_snr_quarter_db_i8/download.sh   # ~71.3 MB
bash staging/uva_lorawan_campus_uplink_snr_quarter_db_i8/build.sh
bash staging/uva_lorawan_campus_uplink_snr_quarter_db_i8/verify.sh
```

`download.sh` fetches the following, resumably, through the public Dataverse
access API:

- the version-1.0 metadata JSON, checked for the license and each pinned file's
  id, name, size and md5
- README.md
- the 24 link parquet files (49,361,537 B)
- the combined parquet (21,895,656 B)

Each parquet file is validated by size, md5 and a footer parse. Logs go to
`.data/logs/uva_lorawan_campus_uplink_snr_quarter_db_i8/`.

## Novelty

Novelty kind: new quantity. LoRa packet SNR is a demodulator quality metric in
dB relative to in-band noise, and it can be negative. It is not a power level.
The nearest local int8 families are `zenodo_lora24_indoor_rssi_i8` (2.4 GHz LoRa
RSSI in dBm) and `tudelft_4tu_nl_cml_nokia_received_power_i8` (microwave link
RSL in dBm). Both are received power, with different ranges and no 0.25 dB
lattice. `hf_simulamet_jammertest25_gsv_cn0_u8` is GNSS C/N0 in dB-Hz, a
different instrument. The corpus has no packet-SNR family at any width, and this
Dataverse archive has not been used before. Whether it is byte-distinct from the
RSSI/RSL families is decided by the Strict v2 gate at build time.
