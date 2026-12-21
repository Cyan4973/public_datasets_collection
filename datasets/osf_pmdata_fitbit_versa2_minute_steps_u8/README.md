# PMData Fitbit Versa 2 Per-Minute Step Counts (OSF vx4bk) UInt8

Per-minute step counts from the Fitbit Versa 2 wrist trackers worn by the
16 participants of **PMData: A Sports Logging Dataset** (Simula Research
Laboratory). Logging ran for about 5 months, from Nov 2019 to Mar 2020. The
data is published on OSF (project `vx4bk`, DOI 10.17605/OSF.IO/VX4BK) under
**CC BY 4.0**.

Attribution: Thambawita et al. (Simula), "PMData: A Sports Logging Dataset",
MMSys 2020, https://doi.org/10.1145/3339825.3394926.

## Scope

- **Full population.** PMData has exactly 16 participants (`pmdata/p01` to
  `pmdata/p16`), and the recipe takes all of them, one sample per
  participant. It is not a subset sized to clear the floor. Realized size:
  1,534,146 values = 1,534,146 bytes, 48,412 to 218,677 values per
  participant (median 89,720).
- Only `pmdata/pNN/fitbit/steps.json` is downloaded: 16 files,
  78,809,287 bytes. The recipe does not fetch the archive zip, food images,
  Google Forms reports, PMSys files, `participant-overview.xlsx`, or any other
  Fitbit file (heart rate, sleep, exercise and so on).

## Source and resolution

`download.sh` walks the OSF API folder listing at run time:
`/v2/nodes/vx4bk/files/osfstorage/5e99d05ef135350590d5316d/` (folder
`/pmdata/`) -> `pNN` -> `fitbit` -> `steps.json`. It checks that the size
and sha256 in the live OSF metadata (`extra.hashes.sha256`) equal the pins in
`scripts/pmdata_steps.py` and `manifest.toml`. It then downloads each file
from its OSF `links.download` URL with
`curl -fL -C - --speed-limit 1024 --speed-time 120` and no `--max-time`, and
checks the size and sha256 again. Those URLs redirect to signed storage URLs
that expire after 60 s. Each curl run re-resolves the stable URL, so resuming
works. The download needs about 79 MB for the payloads plus about 1 MB for
the 33 API listing pages. `datasets.simula.no` is not used because its TLS
chain is broken.

## Conversion

Each `steps.json` is a JSON list of `{"dateTime": "YYYY-MM-DD HH:MM:SS",
"value": "<digits>"}` records.

- Each value must be an ASCII digit string with `int(value) <= 255`.
  Fractional, negative, empty or larger values make the build fail. The
  realized maximum is 219 (p01); every other participant stays at or below 186.
- Values are written as uint8, one byte per record, **in the published
  record order**. Nothing is sorted, resampled or zero-filled.
- Only exact duplicate `(dateTime, value)` records are removed, keeping the
  first occurrence. The per-participant count is stored in the index field
  `exact_duplicate_rows_removed` and in
  `filtered/<id>/ingest_stats.json`.
- These cases are reported but kept: records that share a `dateTime` with
  different values (`same_datetime_conflicts_kept`), out-of-order steps
  (`out_of_order_steps`), zero-length steps (`zero_gap_steps`), and gaps of
  more than one minute (`gaps_over_1_min`, `max_gap_minutes`).
- Timestamps are not emitted as a series. Each index row records only the
  first and last `dateTime`.

Primary series: `fitbit_steps_per_minute_u8` under
`samples/<id>/fitbit_steps_per_minute_u8/pNN.bin`. Index min/max are computed
on the stored uint8 bytes.

## Caveats

- **Irregular minute lattice.** p01's export appears dense, but for the
  other participants about 13% of consecutive records are 2 to 4 minutes
  apart (scout probe). Missing minutes stay missing, and the series is the
  sequence of logged minutes, not a regular grid.
- **Zero-inflated.** Between 49.1% (p06) and 83.5% (p16) of logged minutes
  are zero, and the median is about 58%. Strict v2 raises its fill warning
  because the series' mode share is 0.835 (p16). Those zeros are real
  measurements, minutes with no steps (rest, sleep, sitting), and not a
  missing-value fill. The build reports `zero_fraction` for each sample.
- **Realized duplicates and conflicts.** The build removed 559 exact
  duplicate records in total: p01 159, p06 183, p13 217, and none for the
  other participants. p01 also has 67 timestamps that each appear with two
  different values. Both records are kept in file order, so p01 has 67
  zero-length steps. No participant has out-of-order timestamps. Gaps of
  more than one minute range from 208 (p01, maximum 10 minutes) to 24,057
  (p16). Some participants also have multi-day gaps, for example p02 with a
  maximum of 2,186 minutes.
- **Small sample count.** 16 samples is the entire source population, which
  is acceptable under the "limited source" guidance.
- **Personal data.** Participants are pseudonymous (p01 to p16), and the
  authors published the data openly. Step counts are activity data, so the
  manifest flags them conservatively as personal and sensitive, as the
  accepted Fitbit heart-rate recipe does.

## Similarity (Strict v2, 2026-12-21)

The Strict v2 verdict is OK: no redundant series and no sibling clones.
- Nearest families by fdist: local `zenodo_livox_mid360_driving_reflectivity_u8` at 0.389, then
  `tr_ood:meped_tel90_p1_codes_u8` at 0.404, `tr_ood:mid360_frame_reflectivity_u8` at 0.407,
  and Lotek collar activity at 0.410 (tr_ood) and 0.411 (local).
- `gcc_raw_stick_x_i8` is not among the 10 nearest, so its fdist is above 0.466.
- Every neighbour is far above the clone threshold of 0.15.
- Own depth-3 bruteforce ratio: 2.35 (top operation `zl.sparse_num`). Production gap: -0.07%.

## Scripts

- `download.sh`: OSF API discovery, pin check, resumable curl with
  size/sha256 checks, then `check-download`, which parses every file and
  checks the value domain.
- `build.sh`: parses with the `json` module and writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: re-derives every sample with a separate regex tokenizer over
  the raw text, which must account for every `{` in the file. It compares
  the bytes, index fields, hashes, manifest resource pins and totals. It
  rejects samples with fewer than 1,000 values, fewer than 10 distinct
  values, all zeros, or duplicate payloads.
