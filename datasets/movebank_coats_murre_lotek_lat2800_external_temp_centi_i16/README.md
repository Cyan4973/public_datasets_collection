# Coats Island thick-billed murre: Lotek LAT2800S leg-band tag external temperature (int16 centi-degC)

Source: Movebank Data Repository package
[doi:10.5441/001/1.81bs0nf7](https://doi.org/10.5441/001/1.81bs0nf7) (handle 10255/move.1543;
Patterson, Gilchrist, Robertson, Hedd, Fifield & Elliott 2022, supplement to *Movement Ecology*
10:45). The reference data are the separate item 10255/move.1570 (doi:10.5441/001/1.81bs0nf7/5).
**License: CC0 1.0**. DSpace `dc.rights` on both items, and the README says "This data file is
licensed by the Creative Commons Zero (CC0 1.0) license".

## What is collected

Leg-band Lotek LAT2800S archival geolocator / time-depth recorders on thick-billed murres
(*Uria lomvia*) from Coats Island, Nunavut. The duty cycle is "light, temp, depth, wet/dry state recorded
every 10 sec". The publisher released only the winter months, Jan 1..Mar 31 of 2018 and of 2019.
Each winter is split into two CSV zips (0101-0214 and 0215-0331).

- **One sample = one deployment x winter.** A deployment is (tag-local-identifier,
  individual-local-identifier). Both half-winter files are joined and the rows sorted by
  (timestamp, event-id). The reference data list 52 deployments, all Lotek LAT2800S, leg-band,
  Uria lomvia: 30 for 2017-2018, 4 for 2017-2019 and 18 for 2018-2019. The four 2017-2019
  deployments (tags 683, 697, 709, 718) have rows only in winter 2018; the 2019 zips contain none
  for them, so they give one sample each. That makes 52 deployment-winters with rows.
- **Value:** the Movebank `external-temperature` column, converted exactly to integer centi-degC
  (`'2.06'` becomes 206 and `'-0.7'` becomes -70) and stored as little-endian int16. The tag resolution is 0.02 degC, so
  every code is even. Build and verify both assert this (T*50 is an integer). Centi-degC keeps a
  plain decimal unit; the native step code would be value / 2.
- **Cadence:** native 10 s. Nothing is resampled, smoothed or gap-filled. The index records, per
  sample, how many timestamp steps are not exactly 10 s, the gaps over 10 s, the missing 10-s
  steps and the maximum step.
- **Meaning:** this is *tag* temperature on the leg. The README defines it as different from
  ambient or body temperature. It sits near seawater temperature (about -1.5..+2 degC) while the
  leg is immersed. It rises toward +10..+38 degC when the leg is tucked into the plumage or the
  bird rests, and drops into Arctic air values (down to about -15..-20 degC) in flight. Each transition
  relaxes with thermal lag. Per-sample maxima are mostly +22..+39 degC (see below for the rare
  corrupted spikes).

## Realized output (build of 2026-12-21)

- 51 samples (34 for winter 2018 and 17 for winter 2019), 39,346,707 values, 78,693,414 bytes.
  Every reference deployment has rows. One deployment-winter is excluded as a publisher-side
  duplicate (next item); no other exclusion rule fired.
- **Excluded duplicate: 2019|687|99696840.** Tag 687 was recovered from bird 99696848 on
  2018-07-13 and redeployed on bird 99696840 on 2018-08-01. The 2019 record of the second
  deployment replays the first deployment's memory with a +392-day clock shift: its values
  [233280:777600] are byte-identical to 2018|687|99696848 [0:544320]. That is 544,320 values at a
  constant lag of 233,280 steps (27 days). 2018|687|99696848 is kept. The rule is pinned in
  `scripts/murre_temp.py` (`DUPLICATE_EXCLUSIONS`) and applied by both build and verify. Both
  re-check the equality and the pinned overlap length (at least 500,000 values) every time and
  stop with a fatal error if it no longer holds. The exclusion is listed in
  `filtered/<id>/ingest_stats.json` and the build log. The acceptance judge found the duplicate by
  scanning bytes across samples. Its scans over all sample pairs, exact and offset-invariant,
  found no other shared material. `verify.sh` now also runs a generic guard: 20 seeded 64-value
  windows (at least 20 distinct codes each) per kept sample must not occur int16-aligned in any
  other kept sample.
- 47 samples are complete: 777,600 values each, which is 90 days x 8,640 exact 10 s steps. The
  other four:
  - 2018/698 ends 2018-03-19T03:30:50Z: 666,546 values, no gaps.
  - Three 2019 samples have unfilled gaps, 17 non-10 s steps in total:
    - 808: 2 gaps, 889 steps missing
    - 814: 12 gaps, 18,200 steps missing, and the record ends 2019-03-11T06:50:50Z, so 580,426 values
    - 817: 3 gaps, 1,776 steps missing
- Published anomalies. The source does not flag them, so they are kept as published:
  - 242 values (0.0006%) sit at exactly -20.00 degC: 60 in 2018/689, 106 in 2019/808, 9 in 814
    and 67 in 817. In 2018/689 and 2019/808 they form smooth runs of up to 40 values, consistent
    with clipping at the sensor's lower range limit.
  - About 300 isolated corrupted readings (about 0.0008% of values). They jump by multiples of
    about 20.48 degC (about +-2048 centi, sometimes +-4096) between consecutive 10 s samples and
    return to the baseline within a few samples. They occur at sea, between winter days 47 and 87,
    and are not handling or recovery artefacts. The judge counted 80 in 2019/808, 167 in 814, 49
    in 817, 4 in 812 and 1 in 2018/715; exact counts depend on the detection rule. They cluster
    in the three records with gaps and include all 248 values at or above +40 degC (max +61.90).

## Filtering and policy

- Rows kept: `sensor-type = solar-geolocator-raw`, `visible = true`, non-empty
  `external-temperature`, inside the reference deploy-on..deploy-off window. The **wet** column is not
  used for filtering. Roughly 13% of rows are wet=false; that regime switch is the material, and
  its share is recorded per sample.
- Dropped and counted: invisible rows, empty-temperature rows, out-of-window rows, other sensor
  types, malformed rows (fatal above 1%), and duplicate timestamps (the lowest event-id is kept;
  fatal above 1%).
- Fatal: a value not exact at 0.01 degC, an odd centi code, a value outside int16, a timestamp
  outside the file's winter, a deployment missing from the reference data, or a modal step that is
  not 10 s.
- Excluded deployment-winters, by fixed rules that verify applies too: fewer than 1,000 values,
  fewer than 10 distinct codes (constant or failed sensor), one code at or above 80% of the
  record (stuck sensor), or the pinned, evidence-checked duplicate above. They are listed in `filtered/<id>/ingest_stats.json` and the build log,
  together with reference deployments that have no rows at all.
- Not emitted: depth and pressure (already covered by the animal dive-depth family), light
  (covered by the geolocator light-level family), wet and behavioural classification. The related
  track package doi:10.5441/001/1.p1m75qn1 is not used.

## Scripts

- `download.sh` fetches the item, bundle and reference-item JSON, the README and the reference CSV
  (size, MD5 and SHA-256 pinned). It then fetches the four zips: resumable `curl -C -`, stall-bounded
  `--speed-limit/--speed-time`, no `--max-time`, into `.part` files. Each zip is checked for magic,
  pinned size, published MD5 and the SHA-256 pinned from the first download. `check-meta` validates the license, DOI
  and the exact set of bitstreams. `check-zip` validates the single CSV member against the pinned
  CRC32 and size over its full stream, the pinned header, and the first 20,000 rows.
- `build.sh` runs a synthetic end-to-end self-test, then `check-meta`, then the build. The build
  uses zipfile, csv.reader and Decimal, one winter at a time.
- `verify.sh` re-parses independently. It hand-parses the central directory, inflates with raw zlib
  and checks the CRC, splits fields with a left/right byte split, and parses values with integer
  string arithmetic. It then re-derives every sample byte, the exclusion set (including the
  duplicate evidence) and every index statistic. It checks the lattice, the cadence, the floors
  and the manifest totals, and runs the cross-sample duplicate guard (about 30 s).

Download size is about 403 MB (four zips of 70-133 MB). The four CSV members total about 7.3 GB
uncompressed; they are streamed and never extracted. The output is 39.3 M values, 78.7 MB.
