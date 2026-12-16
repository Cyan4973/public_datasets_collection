# Juan Fernández petrel Intigeo wet-count uint8: development report

## Outcome

`movebank_jfpetrel_intigeo_wet_count_u8` is accepted. It keeps the complete CC0 saltwater-immersion record of every Migrate Technology Intigeo C65-SUPER geolocator in the Juan Fernández petrel study (Brooke & Clay 2026).

Each value is the number of 6-second conductivity tests in a 5-minute interval during which the logger was wet with seawater. It is an integer from 0 to 50:
- 0: flying, or in the burrow
- 50: sitting on the sea
- 1..49: foraging bouts, take-offs and landings

This is a new quantity for the corpus. No local, registry or downstream family records immersion or wet-dry activity. The two existing Movebank 8-bit families measure different things: `movebank_bas_gls_light_level_u8` is light level on BAS/Biotrack tags, and `movebank_lotek_collar_activity_xy_u8` is accelerometer activity on mammal collars.

## Source and rights

- Package: Movebank Data Repository doi:10.5441/001/1.733, handle 10255/move.3694, Movebank study 5022396890, published 2026-03-23.
- Primary file: `Juan Fernandez Petrel Pterodroma externa Geolocator Tracking-accessory.csv`.
  - 258,589,640 bytes.
  - Published DSpace MD5 `aa4b98cdbc8798b0afedd49a575ba57b`.
  - SHA-256 `01e146930c78daca9a4b1ef49edae2360daaa5e2fe00ad627d390350ff582bb7`.
- Supporting files:
  - `reference-data.csv`: 4,751 B, SHA-256 pinned. It gives the tag model and duty cycle.
  - `README.txt`: 22,729 B, SHA-256 pinned. It gives the license and the attribute dictionary.
- License: CC0 1.0.
  - Item metadata: `dc.rights = 'CC0 1.0 Universal'`, `dc.rights.uri = http://creativecommons.org/publicdomain/zero/1.0/`.
  - README: "this data package is licensed by the Creative Commons Zero (CC0 1.0) license".
  - The accessory CSV is an ORIGINAL bitstream of that item, so the license covers it.
- Access: anonymous HTTPS, with no credentials. The data contain no location fields and no personal data.

## Shape and conversion

- Natural record: one deployment (tag-local-identifier + individual-local-identifier), covering its whole series of about 2 years at 5-minute steps.
- Conversion:
  - The CSV is parsed with `csv.DictReader`.
  - Rows are sorted by (timestamp, event-id) within each deployment.
  - Each `wet-count` integer is written as one uint8.
  - No scaling, clipping, resampling or gap filling is applied. Any value off the 0..50 lattice stops the build.
- Gaps are recorded per sample in the index, not filled:
  - 299/301 s clock-drift steps.
  - 10 missing records in EF41 (600/599 s steps).
- Homogeneity: one species and colony, one tag model, and one duty cycle ("saltwater sample each 6 s, store wet count each 5 min") on all 7 reference rows. So there is one lattice, one cadence and one process.

## Accepted output

| | |
|---|---|
| Primary series | `intigeo_wet_count_5min_u8` (uint8, little-endian, role primary, native_numeric) |
| Samples | 7 (all deployments in the study) |
| Values / bytes | 1,442,428 / 1,442,428 |
| Values per sample | min 201,860, median 204,479, max 213,832 |
| Source rows kept | 1,442,428 of 1,442,428 (0 invisible, empty, out-of-window or malformed) |
| Per-sample shares | value 0: 0.516-0.548; value 50: 0.281-0.307; values 1..49: 0.166-0.190 |
| Distinct values | 51 in every sample |
| Aggregate output SHA-256 (sorted concatenation) | `4ba6798e2f25b649aeb03e1c4e497fca436d20f0dcbc61a3e1e715e9f4f4946f` |
| Strict v2 | OK; nearest `tr_ood:s2c1_l2a_snw_20m_snow_probability_u8` fdist 0.2816, d_bf 0.41; best_bf 4.11; gap_pct 4.15 |

## Judge checks

- **Mechanics.** `gate.py`: PASS, no warnings. `verify.sh`, run by the judge: OK. The independent re-parse saw 1,442,428 rows with 0 malformed and re-derived every byte and index statistic. build.sh reads only local files.
- **Bytes.** I read all 7 samples with stdlib Python.
  - Entropy and compression: H0 is 2.31-2.44 bits; zlib gives 4.1-4.4x and lzma 4.4-4.7x.
  - Run lengths: wet runs (50) last at most 70-123 intervals, i.e. 6-10 h. Dry runs (0) last up to 21 days.
  - Dry periods fall at deployment, during the Dec-Feb breeding season and before retrieval. The monthly wet fraction peaks at 60-79% in Jun-Sep of both years for every bird. This is coherent biology, not a dead sensor.
  - Birds aligned in time agree on at most 25.6% of non-zero intervals, which is chance level, so no deployment is a duplicate.
- **Steps.** Directly from the CSV: 300 s modal step, 299/301 s drift corrections, and 10 gaps of one missing record.
- **Rights.** I opened the downloaded item.json and README myself and confirmed CC0 on the exact package.
- **Novelty.**
  - `novelty.py --url`: only generic DSpace path matches, with different bitstream UUIDs.
  - `--terms`: no immersion or wet-count family anywhere.
  - `--type/--instrument`: 0 matches. The 2 same-archive families measure different quantities.
- **Population.** The builder's 7 samples are the whole population. I probed the Movebank DSpace search and other packages' reference data:
  - The only other CC0 study on the identical Intigeo C65-SUPER 6 s / 5 min configuration is Stejneger's petrel (move.1674). It publishes no accessory or wet-count file.
  - Other wet-count studies use other lattices or tags: W30A/P65A at 30 s/hourly with max 14, Intigeo C65 without this duty cycle, or Lotek.
- **Volume.** About 1.44 MB is kept from a 259 MB CSV. This is not aggregate salvage. The ratio reflects verbose CSV framing (repeated quoted strings and regular timestamps), and the kept column is the logger's native stored product. The shape matches accepted precedent `movebank_lotek_collar_activity_xy_u8` (8 samples, 1.84 MB).
- **Caveats.**
  - Thin but complete.
  - A DWD sunshine candidate with a similar U-shaped distribution has not been gated yet. Its own Strict v2 run must compare it against this family.
