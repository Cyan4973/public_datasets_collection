# PhysioNet LTMM lower-back vertical acceleration int16 development

## Outcome

Accepted `physionet_ltmm_dynaport_lower_back_v_accel_i16` from the PhysioNet
Long Term Movement Monitoring Database 1.0.0, a versioned and immutable release.

The family is the stored WFDB format-16 code sequence of the vertical
(v-acceleration) axis of a lower-back 3D accelerometer, worn by older adults
living in the community for about 3 days of daily life. Body-worn
accelerometry is not a new modality: wrist GENEActiv, E4 wrist, smartphone HAR
and chest SCG families already exist. This recipe is therefore
`new_content_same_modality`. It is a single-axis trunk sensor recorded over
multiple days, with day/night regimes, on a coarse ~16-code delta lattice.
Strict v2 measured it STRONG: the nearest family is
`noaa_crw_5km_degree_heating_week_i16` at fdist 0.4525, the best depth-3 ratio
is 43.7 (top op `zl.divide_by_gcd`), and gap_pct is -4.48. There were no
redundant, sibling-clone, fill or interleave flags.

## Source and rights

- Source: https://physionet.org/files/ltmm/1.0.0/ (anonymous; redirects to
  physionet-open S3)
- `SHA256SUMS.txt` is pinned: 24,125 bytes, SHA-256 `e6b1814f…b217c`, 294 lines.
- All 71 top-level `.hea` files and the 11 kept `.dat` files are pinned by size
  and by their SHA256SUMS line (`scripts/ltmm_pins.py`).
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0). The
  project page says "Anyone can access the files, as long as they conform to
  the terms of the specified license. License: Open Data Commons Attribution
  License v1.0". The page's JSON-LD license is
  opendatacommons.org/licenses/by, DOI 10.13026/C2S59C. `LICENSE.txt` returns
  404, so the page is the license statement. download.sh saves it and requires
  those sentences.
- Attribution (in the manifest): Weiss et al., Neurorehabil Neural Repair 2013,
  the PhysioNet DOI, and the PhysioNet platform citation.
- Personal data: de-identified open-access records. The `#Age`/`#Sex` header
  comments and the clinical spreadsheets are never emitted or fetched.

## Shape and conversion

- Each WFDB record has 6 signals at 100 Hz in format 16: 12-byte frames of 6
  interleaved little-endian int16.
- Selection: of the 71 headers, which carry 46 distinct v-acceleration
  gain(baseline) tokens, only the records whose line 2 reads exactly
  `<rec>.dat 16 5463.8346(16)/g … v-acceleration` are kept. These 11 records
  share one code lattice: CO002, CO035, CO036, CO037, CO039, CO040, CO044,
  FL004, FL033, FL035, FL036.
- Excluded:
  - the equally large 16943.7565(-136)/g group (a 3× different scale)
  - the near-gain groups (other baselines, non-integer step)
- Signal 0 is streamed out unchanged: no gain or baseline, filtering,
  clipping or fill. That is one sample per complete 3-day record.
- Excluded channels: ml/ap acceleration (sibling axes) and yaw/pitch/roll gyro
  (a different quantity).
- build.sh checks each record's frame count, `.dat` size (12 × frames), first
  value against the header's initial value, and the 16-bit checksum.

## Accepted output

| Item | Value |
|---|---|
| Records validated | 71 headers, 11 kept records (3,489,166,188 `.dat` bytes downloaded) |
| Primary samples | 11 |
| Primary values | 290,763,849 |
| Primary bytes | 581,527,698 |
| Minimum sample | 25,712,423 values (CO037) |
| Median sample | 26,368,693 values |
| Maximum sample | 26,999,977 values (CO002, FL033 and FL035, the 75 h cap) |
| Distinct codes per record | 1,258-2,205 |
| Mode share | 2.6-13.2% |
| Zero deltas | 63.2-81.9% |
| Deltas that are multiples of 16 | 95.9-99.6% |
| WFDB invalid (-32768) | 0 |

Aggregate SHA-256 of the samples, concatenated in index order:
`2f54261738b15980d575dc9e8cc22aca45a60c3a6d368b733277af0916e00e4f`

## Judge checks

- **Gate:** `gate.py` PASS, with no warnings.
- **Verify:** I ran `bash verify.sh` myself: exit 0 in 56 s. Its independent
  `struct '<h10x'` decoder matched every sample byte, and it recomputed all
  index fields, ingest stats and manifest totals.
- **Local-only build:** grep found no curl, wget or http in build, verify or
  the helper scripts.
- **Credentials:** none in any script.
- **Gain groups:** I parsed all 71 headers myself. They give 46 tokens, the
  5463.8346(16)/g group has exactly the 11 kept records, and the
  16943.7565(-136)/g group is the other 11-record group.
- **Bytes, levels:** 1-99th percentiles run about -6100 to +8300 codes, i.e.
  -1.1 to +1.5 g, consistent with trunk acceleration including gravity.
  Active windows show gait-like oscillation around +1 g (about 5480 codes).
- **Bytes, lattice:** the off-lattice deltas are exclusively 16k±1, i.e.
  residue drift on one lattice of about 16.0 codes per step, not mixed
  lattices.
- **Bytes, long constant runs:** for example 5.5 h at code 0 in FL004 and
  3.6 h at 880 in CO044. I checked them against the raw `.dat`. Inside the
  runs the gyro channels keep varying (24-52 distinct values per 30 s) and the
  ap axis reads about 1 g, so these are real still or lying periods, not gap
  fill.
- **Bytes, full scale:** ±32767 appears only 2-9 times per record, as
  isolated impact peaks that rise smoothly to the clip.
- **Rights:** I read the downloaded landing page myself. It gives the ODC-By
  1.0 license, the open access policy and the DOI.
- **Personal data:** 0 age/sex fields in the index and ingest stats.
- **Novelty:**
  - Grep found no LTMM or DynaPort match in `datasets/`,
    `attempts/dataset_status.tsv` or the downstream 16-bit list and registry.
  - The type/instrument/archive query returns 0/0/0.
  - `novelty.py --url` crashed on an unrelated malformed URL in an existing
    recipe (a tool bug), so I matched URLs manually.
- **Volume:** 11 is the whole homogeneous population at this gain. Raising the
  count would mean mixing lattices, which the homogeneity policy forbids. The
  6× download overhead is tolerable because the kept signal is 581 MB and no
  per-channel product exists.
