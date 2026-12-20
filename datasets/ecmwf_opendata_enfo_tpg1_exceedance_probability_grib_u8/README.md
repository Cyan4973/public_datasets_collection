# ECMWF IFS ENS open data 0p4-beta: probability that 24 h precipitation exceeds 1 mm (tpg1, 0-24 h), GRIB2 8-bit codes (uint8)

There is one sample per 00z and 12z ECMWF IFS ENS run from 2023-01-18 00z to
2023-06-27 00z. Each sample is the complete global field of the ensemble
**event probability that total precipitation accumulated over forecast hours 0-24
exceeds 1 mm** (ECMWF short name `tpg1`). The values are the **stored GRIB2
simple-packing codes**: data representation template 5.0, 8 bits per value, no
bitmap. A field has 900 x 451 = 405,900 values on the 0.4 deg regular lat/lon grid
and is written unchanged as uint8, 405,900 bytes.

- Source: ECMWF real-time forecasts (open data), replicated to the AWS Open Data
  bucket `s3://ecmwf-forecasts` (eu-central-1). Per run, the ensemble-probability file
  `<yyyymmdd>/<hh>z/0p4-beta/enfo/<yyyymmdd><hh>0000-240h-enfo-ep.grib2` (834 MB) holds
  310 probability messages. Only the one tpg1 / `0-24` message (406,133 bytes) is
  range-fetched, located through the per-file JSON-lines `.index` (~327 KB). Attempts
  alternate between the CloudFront distribution listed in the AWS registry entry
  (`d2zvc0wgha4k2l.cloudfront.net`) and the S3 endpoint.
- License: CC-BY-4.0 plus the ECMWF Terms of Use. The bucket's `enfo/LICENCE.txt` says
  "The licence to the herein provided data can be found under
  https://apps.ecmwf.int/datasets/licences/general", and that page publishes the data
  under CC BY 4.0 with attribution to ECMWF. The AWS Open Data Registry entry
  (`datasets/ecmwf-forecasts.yaml`) says: "This ECMWF data is published under a
  Creative Commons Attribution 4.0 International license (CC-BY-4.0) and the ECMWF
  Terms of Use". Citation: https://doi.org/10.21957/open-data.

## What the numbers are

For a template-5.0 field, physical value = `(R + X * 2^E) / 10^D`. All three are
asserted on every message: R = 0.0, E = -1 and D = 0. So **probability (%) = X x 0.5**,
and codes run from 0 to 200 (code 200 is 100 %). The codes are emitted as they are. They
are not rescaled to percent, which would break the 0.5 % lattice. Since R/E/D are fixed,
all samples share one lattice.

The ENS has 51 members. Probabilities are computed by ECMWF and then interpolated to
the 0.4 deg open-data grid, so the codes are not limited to multiples of 100/51 %. All 201
codes occur. In seven probe fields (Jan-Jun, 00z and 12z), 35-42 % of points are 0
(no member above 1 mm) and 16-19 % are 200. The rest is spread over the full range,
with sharp spatial edges along precipitation systems.

Product definition (asserted): section 1 type of data 8 (event probability). Product
template 4.9: parameter discipline 0 / category 1 / number 52, generating process 5
(probability forecast), forecast time 0 h, probability type 3 (above lower limit),
lower limit 1 kg m-2 (scale 0), and one accumulation time range of 24 h ending at
reference time + 24 h.

Scan order is GRIB scanning mode 0: rows run from 90 N to 90 S, and each row runs
eastward starting at 180 deg (La1 = 90, Lo1 = 180, La2 = -90, Lo2 = 179.6).

## Why this window and this selection

- The bucket starts at 20230118.
- IFS cycle 48r1 became operational on 2023-06-27 (06 UTC). From then on the open data
  uses CCSDS packing (template 5.42), which has no pure-stdlib decoder. The bucket
  listing confirms it: the 20230627 00z ep file is 834,454,190 bytes like all earlier
  ones, while the 20230627 12z ep file is 328,290,472 bytes. So 2023-06-27 00z is the
  last run kept, and every sample comes from one model cycle (47r3) and one packing
  regime. The parser also fails hard on any template other than 5.0.
- One parameter (tpg1), one threshold (1 mm), one window (`0-24`). The same files also
  hold other thresholds (tpg5/10/20/25/50/100), other windows (`12-36`, `24-48`, ...
  `216-240`), 10 m gust probabilities (10fgg*) and 16-bit ptsa_* anomaly
  probabilities. None of them are collected, so no sibling clones are added.
- 00z and 12z come from the same system with the same product definition. Both are
  taken, so that the natural population of the window is collected rather than half of it.

The window has 321 runs (161 days x 2, minus the 48r1 run on 2023-06-27 12z). 13 runs
(2023-04-26 12z through 2023-05-02 12z) have no published 0p4-beta enfo ep file (HTTP 404
on the .index), so 308 runs are realized: 308 samples x 405,900 bytes = 125,017,200 bytes. A run without a published file (HTTP 404) is skipped and listed in
`downloads/<id>/missing_runs.tsv`. It is never replaced by another run. `verify.sh`
requires every run in the window to be either present or listed there.

## Scripts

- `download.sh`: for each run, fetches the `.index`, validates it (JSON lines, exactly one
  tpg1 / `0-24` line with matching date/time, type ep, stream enfo, `_length` 406,133),
  then range-GETs that message. Each request is paced (2 s). Every curl call uses
  `--retry 10 --retry-delay 5`, and an outer back-off loop handles S3 `SlowDown` 503s.
  Every message gets a full structural check before it is accepted. At the end the
  script writes `messages.tsv` (offset, length, SHA-256, URL). Re-runs resume and reuse
  messages that are already valid. Expected download is about 230 MB.
- `build.sh` runs `scripts/grib2_tpg1.py build` on local files only. It checks hashes and
  structure again, writes `samples/<id>/tpg1_0_24h_probability_codes_u8/<yyyymmdd>_<hh>z.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/run_stats.tsv`. Samples are ordered by
  date, with 00z before 12z.
- `verify.sh` runs `scripts/verify_tpg1.py`, an independent section walker that does not
  import the build parser. It compares each sample byte-for-byte with section 7, checks
  the key template fields, R/E/D, index fields, the scope, ordering, duplicates, and the
  manifest totals. It rejects constant fields, fewer than 150 distinct codes, any single
  code above 65 % of a field, and codes above 200.

## Caveats

- This is model output (ensemble post-processing), not an observation.
- About 40 % of the values are 0, which reflects real dry areas. The gate's fill warning
  threshold is 80 %.
- The nearest local relative is `ecmwf_opendata_ifs_vo500_grib_u16`: same bucket and
  same window, but a different stream (oper fc instead of enfo ep), a different
  quantity, and 16 bits. In an early Strict v2 run on seven probe fields, the nearest
  family was `sevir_vil_storm_events_u8` at fdist 0.295, with no clone (verdict OK).
