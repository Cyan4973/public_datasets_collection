# cloudnet_cl51_ceilometer_backscatter_codes_i32

This recipe collects native backscatter profiles from three **Vaisala CL51** lidar ceilometers. The values come
from the daily raw data-message log files that ACTRIS Cloudnet archives
(`https://cloudnet.fmi.fi/api/raw-files?instrument=cl51`). The source writes each value as a 5-hex-digit 20-bit
two's-complement code; the recipe stores it sign-extended as little-endian `int32`.

| site (Cloudnet `site.id`) | instrument | serial | file pattern | cadence | days |
|---|---|---|---|---|---|
| `ny-alesund` (AWIPEV, 78.9 N) | AWI CL51, uuid 38c84797-... | F0520002 | `naYYMMDD.cl` | ~15.6 s (~5,300 profiles/day) | 2017-02-15, 2018-06-15, 2019-10-15, 2021-03-15, 2022-08-15, 2024-01-15, 2025-05-15 |
| `neumayer` (Neumayer III, 70.7 S) | AWI CL51, uuid f9703e0d-... | F3460002 | `nmYYMMDD.cl` | 16 s (5,400/day) | 2023-02-15, 2023-08-15, 2024-01-15, 2024-06-15, 2025-03-15, 2025-10-15, 2026-05-15 |
| `chilbolton` (51.1 N) | UKRI CL51, uuid 1ca2b7d6-... | K0150001 | `CYMMDD00.DAT` | 30 s (2,880/day) | 2015-05-15, 2016-12-15, 2018-04-15, 2019-09-15, 2021-02-15, 2023-06-15, 2025-10-15 |

The `na` files are Ny-Alesund, not Neumayer: the API's `site.id` and serial F0520002 show this. Neumayer's files are `nm`.

## Material

- Natural record: one daily raw log file. The sample holds every valid profile of that day as a time x 1540
  `int32` matrix (row = profile in file order, column = 10 m range gate from the lowest gate up to 15.4 km).
  Realized: 21 samples, 95,290 profiles (1 of 95,291 messages dropped, for alarm status), 146,746,600 values,
  586,986,400 bytes. Ny-Alesund and Neumayer samples are 32-34 MB each (5,215-5,442 profiles); Chilbolton samples
  are 17.7 MB (2,880 profiles).
- Quantity: attenuated backscatter, sensitivity-normalized, in units of 1e-8 1/(sr m) at SCALE 100 %, as
  transmitted in CL51 data message 2, subclass 6. The noise floor straddles zero, so negative codes are frequent
  and genuine; noise grows with range. Aerosol and boundary-layer returns are tens to thousands. Liquid-cloud and
  fog returns can go beyond the int16 range, but rarely. Realized: overall range -27,399..170,864; 7,673 values
  (0.005 %) fall outside int16, in 13 of the 21 samples (the other 8 samples fit in int16). About 42 % of codes
  are negative. Most of the upper bytes therefore carry sign extension, not magnitude. The native code range is
  -524,288..524,287, and int32 is the smallest standard container that holds it. `verify.sh` fails if no value in the collection leaves the int16 range,
  and the index records `beyond_int16_count` and `negative_fraction` per sample.
- Homogeneity: one instrument model and one message type. Every kept profile is data message 2, subclass 6 with
  parameter line `00100 10 1540 ...` (SCALE 100, 10 m, 1540 gates). Header variants seen: `CL010126`
  (Ny-Alesund, SW 101), `CL010326` (Chilbolton and Neumayer up to early 2024, SW 103) and `CL221026` (Neumayer
  from 2024-06, unit id 2, SW 210). These differ only in unit id and firmware level; the profile semantics and
  scaling are identical. Cadence differences change only the profile count.
- Not used: the other Cloudnet CL51 sites. Their natural files are not daily: Potenza uploads 6-hour files,
  Norunda hourly files, and Sonnblick and L'Aquila 5-minute files of about 20 profiles. They are not stitched into
  days. CL31 and CS135 instruments are excluded as well.

## Message format (checked strictly)

```
-2024-06-01 00:00:02<CR><LF>                  logger timestamp
<SOH>CL010326<STX><CR><LF>                    CL + unit id + SW level (3) + msg 2 + subclass 6
0W ///// ///// ///// 000004800080<CR><LF>     status (2nd char W = warning, A = alarm)
  0 ////  0 ////  0 ////  0 ////  0 ////<CR><LF>   sky condition
00100 10 1540 100 +25 100 05 0004 L0032HN15 004<CR><LF>   SCALE RES LEN ENERGY TEMP WIN TILT BKGND PULSE SUM
0008f0008e00091...  (7,700 hex digits)<CR><LF>
<ETX>3f74<EOT>                                CRC-16/CCITT over SOH+1..ETX, init FFFF, xor FFFF
```

The CRC rule was confirmed on real messages from all seven Cloudnet CL51 sites. It equals
`binascii.crc_hqx(msg, 0xFFFF) ^ 0xFFFF`, and the self-test cross-checks it against a table implementation.

Drop rules (identical in both decoders, counted per reason in `samples.jsonl` `drop_reasons`):

- bad framing
- CRC mismatch
- wrong parameters (anything but SCALE 100 / 10 m / 1540)
- bad hex
- alarm status
- wrong date
- non-increasing timestamp
- constant profile

Each file must keep at least 1,000 profiles and drop at most 10 % of its messages.

## Scripts

- `discover.sh` (authoring only) turns the three site listings into `sources.tsv`. Each row holds site, nominal
  date, date, uuid, filename, size and API MD5. `scripts/cl51.py` pins `sources.tsv` by SHA-256.
- `download.sh` checks each per-file API record against the pin (site id, instrument uuid and serial, size,
  MD5, status). It then fetches each file whole: the server ignores Range, so it uses curl with retries and a
  speed-limit stall guard, without `-C -` or `--max-time`. Each file must pass size, MD5 and a full decode.
  Expected download: 750,131,403 bytes.
- `build.sh` runs the byte-scanning decoder (`int(g,16)` sign extension). It writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`. The index records per-sample min/max,
  distinct count, modal value and share, negative fraction, beyond-int16 count, message, profile and drop counts,
  and source uuid/md5.
- `verify.sh` runs an independent regex message decoder with `int.from_bytes` + xor sign extension. It compares
  bytes, recomputes every index field, checks the degeneracy rules and manifest totals, and requires some values
  outside the int16 range.
- `scripts/cl51.py selftest` covers sign extension of `fffff`→-1, `ffff3`→-13, `80000`→-524288 and
  `7ffff`→524287, plus 12 negative message cases. It runs before every stage.

## Degeneracy policy

Each sample must be non-constant, have at least 500 distinct values and a modal share below 0.80 (the breadth
gate's fill flag), and its first and last profiles must differ. Duplicate samples are fatal. Constant profiles
(blank or saturated messages) are dropped and counted.

## License

docs.cloudnet.fmi.fi, section "License": "Cloudnet data is licensed under a Creative Commons Attribution 4.0
international licence." The statement covers the whole portal, and the raw files are served anonymously. The
accepted recipes `cloudnet_lindenberg_ld40_spf_backscatter_u16` and `cloudnet_lindenberg_chm15k_beta_raw_f32`
rely on the same text. Attribution: ACTRIS Cloudnet, plus AWI (Ny-Alesund, Neumayer) and UKRI/STFC (Chilbolton).

## Novelty

No Vaisala CL31/CL51 recipe exists in `datasets/`, `attempts/dataset_status.tsv` or `pipeline/candidates.tsv`.
The local `atmospheric_lidar_backscatter` families are:

- the Lufft CHM15k calibrated `beta_raw` float32 (CloudnetPy NetCDF product)
- the LD40 non-negative decimal codes stored as uint16
- the MiniMPL count rate float32

This recipe is a different instrument line and representation: signed 20-bit native integer codes whose noise
floor straddles zero. Same archive host as five accepted Cloudnet recipes, so breadth must be judged on the bytes
(Strict v2).
