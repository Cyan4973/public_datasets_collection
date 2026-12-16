# movebank_jfpetrel_intigeo_wet_count_u8

Saltwater-immersion wet counts from Migrate Technology Intigeo C65-SUPER geolocators
worn on the legs of seven breeding Juan Fernández petrels (*Pterodroma externa*,
Isla Alejandro Selkirk, Chile). The tags were deployed in Jan-Feb 2020 and retrieved in
Jan 2022. Source: Brooke & Clay 2026, Movebank Data Repository,
[doi:10.5441/001/1.733](https://doi.org/10.5441/001/1.733), **CC0 1.0**.

## Quantity

Every 6 s the logger tests whether its electrodes are wet with seawater. For each
5-minute interval it stores the number of wet tests, an integer from 0 to 50:

- 0: dry for the whole interval (flying, or in the burrow)
- 50: wet for the whole interval (sitting on the sea)
- 1..49: mixed intervals (foraging bouts, take-offs, landings)

The reference data states the duty cycle as "saltwater sample each 6 s, store wet count
each 5 min".

## Output

- One primary series, `intigeo_wet_count_5min_u8`.
- One sample per deployment (tag-local-identifier + individual-local-identifier):
  `samples/movebank_jfpetrel_intigeo_wet_count_u8/intigeo_wet_count_5min_u8/<tag>__<individual>.bin`.
- Each sample is raw uint8, one byte per 5-minute record, in timestamp order.
- Realized: 7 samples, 201,860..213,832 values each (median 204,479), 1,442,428 bytes in total.
  All 1,442,428 source rows are kept: no row was invisible, empty, out of window or malformed.
- `index/<id>/samples.jsonl` records per-sample gap statistics, fill shares (0, 50, 1..49),
  mode share with an 80% `fill_flag`, drop counts and sha256.
- `filtered/<id>/ingest_stats.json` holds the global and per-deployment drop counts.

## Homogeneity

- One study, species and colony.
- One tag maker and model (all 7 reference rows: Migrate Technology Ltd., Intigeo C65-SUPER).
- One firmware duty cycle (6-s tests in 5-min bins, maximum 50), so every sample shares
  the same 0..50 lattice.
- Wet counts from other Movebank geolocator studies use other lattices (for example
  0..480 per 4 h). They are a different regime and are not included.

## Pipeline

1. `download.sh`
   - Fetches the DSpace item and bundle JSON, README.txt and reference-data.csv (all
     pinned), then checks the license, DOI, bitstream identities, tag model and duty
     cycle.
   - Then fetches the 258,589,640-byte accessory CSV, resumable, with its published MD5
     pinned, and checks its header and first rows.
   - The light-levels, twilights and tracks files are different quantities and are not
     downloaded.
2. `build.sh`
   - Runs a synthetic self-test, then parses the CSV with `csv.DictReader`.
   - Drops, and counts, invisible rows, empty rows and rows outside the
     deploy-on..deploy-off window.
   - Treats any value off the 0..50 integer lattice as fatal.
   - Sorts each deployment by (timestamp, event-id) and writes uint8.
   - Gaps (clock-drift steps of 299/301 s, rare longer gaps) are recorded, not filled.
3. `verify.sh`
   - Re-parses the CSV with an independent split-based tokenizer and re-derives every
     byte and index statistic.
   - Checks degeneracy (fewer than 1,000 values, fewer than 10 distinct values, modal
     step other than 300 s, repeated timestamps), the floors, and the manifest's
     `sample_count` and `total_size_bytes`.

## Caveats

- Only 7 natural samples (the whole study). That is above the soft minimum of about 5,
  but thin.
- About 1.5 MB is kept from a 259 MB verbose CSV. No leaner source exists: the kept
  signal is the complete native record, not an aggregate.
- The distribution is U-shaped and bounded: 0 holds 52-55% per sample, 50 holds 28-31%,
  1..49 holds 17-19%. No value reaches the 80% fill flag.
- Clone check (zlsim gate, strict_v2) returned OK, not redundant.
  - Nearest family: Sentinel-2 snow probability u8, fdist 0.28 (threshold 0.15),
    d_bf 0.41.
  - `movebank_bas_gls_light_level_u8`: fdist 0.53.
  - `movebank_lotek_collar_activity_xy_u8` is not among the 10 nearest families.
  - The DWD sunshine candidate is not accepted, so it is not in the library and could
    not be compared.
- Timing: the modal step is 300 s. Non-modal steps are mostly 299/301 s clock-drift
  corrections; the maximum step is 600 s. Gaps are recorded but not filled.
