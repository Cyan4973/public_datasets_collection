# EarthScope USArray TA: Q330 GPS-disciplined oscillator VCO control word (VCO), 2013 station-years, uint16

Raw integer **VCO control word** of the Quanterra Q330 datalogger's timing
servo, recorded at unattended USArray Transportable Array (network `TA`)
seismic stations as the state-of-health channel `VCO` (empty location code,
0.1 samples/s). The value is the 12-bit DAC word that steers the datalogger's
voltage-controlled crystal oscillator so its time base stays phase-locked to
GPS. One sample is one station's complete calendar year 2013 (up to 3,153,600
values), decoded from the miniSEED served by the NSF EarthScope (formerly IRIS
DMC) FDSN web services and stored as little-endian `uint16`.

What the stream looks like (probes of 2026-12-20):

- The servo moves in single-count steps: about 93-96% of consecutive
  differences are 0 and the rest are exactly ±1. This makes a staircase random
  walk that follows oscillator ageing and thermal drift, both diurnal and
  seasonal.
- Each station has an offset set by its crystal trim. Across the 206 stations
  probed on two days, values run from 1808 to 2557 counts.
- Daily ranges are mostly 2-30 counts. They reach about 300 counts at an
  Alaskan site (TOLK, not pinned).
- Full-year probes: 121A spans 2088-2267 with 180 distinct values; A04D spans
  1917-2186 (270 distinct); POKR 2079-2222 (144); H48A 2142-2181 (40). Each
  probe is 100% complete in one segment, and its longest constant run is
  651-1734 samples (1.8-4.8 h).
- Compressibility is very high: zlib -9 gives 22-43x and lzma 24-42x on those
  four station-years.

**Unit.** The values are raw DAC counts. fdsnws-station lists every TA VCO
epoch with scale 6.66667 and unit "V". That is the generic Q330 SOH
placeholder shared with VEP, not a calibration for this channel, so it is
ignored. Every value is checked to lie in the DAC range 0..4095.

## Source and license

- Station metadata: `fdsnws/station/1/query?net=TA&cha=VCO&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01&nodata=404`.
  It lists 659 epochs: 648 "Quanterra 330 Linear Phase Composite", 8 "330HR"
  and 3 "Below 100". All are at 0.1 sps.
- Data: `fdsnws/dataselect/1/query?net=TA&sta=<sta>&loc=--&cha=VCO&starttime=2013-01-01T00:00:00&endtime=2014-01-01T00:00:00&nodata=404`,
  one request per station-year. The manifest shows a concrete example URL
  (`sta=121A`).
- License: CC BY 4.0. The EarthScope data-license page
  (<https://www.unavco.org/data/policies_forms/data-policy/data-license.html>)
  says "all data originating from EarthScope operated facilities will be
  licensed under the Creative Commons Attribution 4.0 International License
  (CC BY 4.0)" and names SAGE as one of those facilities. The TA is a SAGE
  network. `download.sh` re-fetches the page and fails if that text is gone.
  The accepted `earthscope_ta_q330_soh_supply_voltage_vep_u8`,
  `earthscope_ta_q330_sts2_mass_position_vm1_i8` and
  `earthscope_ta_hyperion_infrasound_bdf_i32` recipes rest on the same
  basis. They cover the same network but different channels and quantities.
- Citation: IRIS Transportable Array (2003). USArray Transportable Array.
  International Federation of Digital Seismograph Networks.
  doi:[10.7914/SN/TA](https://doi.org/10.7914/SN/TA).

## Selection (`discover.sh`, `selection.tsv`)

1. **Candidates.** A station qualifies if its only 2013 VCO epoch is exactly
   "Quanterra 330 Linear Phase Composite", with empty location and 0.1 sps,
   and spans all of 2013. That gives 212 stations, all on identical
   hardware. Stations with several 2013 epochs, or with 330HR or "Below 100"
   epochs, are excluded.
2. **Coverage screen.** One dataselect POST fetched two one-day windows,
   2013-04-15 and 2013-10-15, for all 212 candidates (3,678,208 bytes; see
   `probe_stats_2026-12-20.txt`). 176 stations had at least 17,000 of the
   17,280 values in those two days and were kept.
   - About 30 south-eastern stations (rows U-Y, columns 49-54) plus 060A,
     061Z, L47A, Y22D and a few others have no VCO data in October, although
     their epochs stay open. Full-year probes of 060A and V53A gave 74.9% and
     64.6% completeness.
   - Six candidates (N23A, S22A, S51A, S52A, T25A, T52A) returned no VCO data
     at all.
3. **Pinning.** Every 2nd station of the 176, in station-code order, is
   pinned: 88 stations, `121A` .. `Z54A`. They are spread over:
   - the Great Lakes, Ontario, Quebec and the Ohio valley (most stations);
   - the Pacific Northwest and northern California;
   - Georgia;
   - Arkansas and Texas;
   - western reference stations (121A, H17A, O20A, TPFO, W18A);
   - the Dakotas (MDND, SUSD);
   - Alaska (POKR, TCOL).

`download.sh` re-checks each pinned station against the live listing. Station
code, coordinates, sensor description and epoch bounds must all match.

Responses that carry no usable data are handled like this:

- HTTP 204/404 responses, and HTTP 200 bodies that do not decode as
  `TA.<sta>.--.VCO` miniSEED, become empty marker files. The station is
  listed in `downloads/<id>/missing_stations.tsv`.
- The run fails if more than 10 payloads in it are invalid.
- Any other HTTP status is fatal, so a re-run resumes.

The service ignores HTTP `Range` and answers 200 with the full body, so
`curl -C -` cannot resume. Each station-year (about 3.5 MB) is re-fetched
whole on retry instead. `--speed-limit 1024 --speed-time 120` catches
stalls, and there is no `--max-time`.

## Decode and policy (`scripts/ta_vco_mseed.py`, pure standard library)

The decoder and assembly logic are the same as in the accepted VEP recipe
(`ta_vep_mseed.py`). Only the channel, output width, range and degeneracy
rules change.

- **Records.** miniSEED 2.4: a 48-byte big-endian fixed header and blockette
  1000.
  - Encoding must be 10 (Steim1) or 11 (Steim2), with big-endian word order.
  - Record length must be a power of two from 2^8 to 2^16.
  - The SEED rate must be within 1e-4 of 0.1 sps.
  - The stream must be `TA.<sta>.--.VCO`.
  - An unapplied time correction is added to the start time.
- **Steim frames.** X0 forward constant, then first differences, then an Xn
  reverse-constant check on every record.
- **Assembly.**
  - Records are sorted by start time.
  - A record that starts within 5 s of the predicted next time continues the
    current segment.
  - A later start is a gap. A new segment begins and nothing is
    interpolated.
  - An earlier start is an overlap. The already-covered samples are dropped,
    and any that differ from the kept values are counted.
  - Segments are trimmed to `[2013-01-01, 2014-01-01)` and concatenated in
    time order.
  - The index records `segment_count`, `gaps`, `gap_seconds`, `overlap_*` and
    `completeness`.
- **Keep rules.** These are applied in `build` and re-applied to the stored
  bytes in `verify`. A station-year is kept only if:
  - it is at least 90% complete (at least 2,838,240 of 3,153,600 values);
  - every value is in 0..4095;
  - at most 0.1% of values sit at the rails 0 or 4095 (a railed servo);
  - it has at least 8 distinct values;
  - no single value covers 60% or more of the year. This stays well under the
    Strict v2 80% fill warning;
  - on at least 80% of covered days (days with at least 4,320 values) the
    word moves by at least 1 count. A GPS-unlocked oscillator freezes the
    word, so its daily range is 0.
- **Output.**
  - One uint16 sample per kept station-year:
    `samples/<id>/ta_q330_soh_vco_control_counts_u16/TA_<sta>_VCO_2013.bin`.
  - `index/<id>/samples.jsonl` holds the standard fields plus per-sample
    station metadata, value statistics (including `rail_fraction`,
    `active_day_fraction` and `max_identical_run`), and the source and sample
    sha256.
  - Rejected station-years and their reasons go to
    `filtered/<id>/ingest_stats.json`.
- **`verify.sh`.**
  - Re-decodes every pinned source and requires byte equality with each
    stored sample.
  - Re-reads the stored uint16 values and re-checks completeness, range,
    rails, distinct count and dominance.
  - Compares every index field with the re-derived values.
  - Rejects samples that are indexed but cannot be derived from the sources,
    and identical-byte duplicates.
  - Checks the manifest totals.
- **`selftest`** runs first in every script. It covers:
  - 80 random Steim1/Steim2 round trips covering every packing;
  - synthetic 512- and 4096-byte VCO records with both encodings and all
    three rate pairs;
  - year trimming, gap splitting, reordering, and duplicate and overlap
    de-duplication;
  - detection of corruption and foreign streams;
  - every keep rule (near-constant, dominant value, frozen days, railed at 0
    and at 4095, out of range);
  - a byte-exact check of the uint16 little-endian packing.

## Size

- Expected download: about 307 MB (88 × ~3.49 MB of miniSEED), plus the
  listing and the license page.
- Realized download (2026-12-20): 307,048,448 bytes of miniSEED for all 88
  pinned station-years (no no-data or invalid payloads).
- Realized output (first build, 2026-12-20): 86 station-years, 269,099,418
  values, 538,198,836 bytes. D50A (88.1% complete) and J52A (87.1%) are
  rejected as incomplete; no other rule rejected anything. Kept
  station-years are 90.5-100% complete (median 100%), have 34-463 distinct
  values, a dominant value at 1.1-15.8% of the year, 91-96% zero
  consecutive differences, and 1-18 segments (195 in total, gaps are not
  interpolated). Values span 1868..2626 counts. `verify.sh` checks these
  manifest totals.

## Known questions

- This is extremely compressible (about 22-43x zlib), slowly varying
  telemetry. The ±1 servo staircase is a genuine control-loop signal, not a
  fill. Its place relative to other u16 families is left to the Strict v2
  gate.
- Some may call SOH housekeeping. Yet the value is the actual actuator
  command of a GPS-disciplined oscillator: an ordered integer magnitude that
  tracks crystal temperature and ageing. It is not a flag or an ID.
- This is the third TA Q330 SOH channel from the same service. The quantity,
  the width (12-bit, against 8-bit for VEP and VM1) and the dynamics (pure
  ±1 steps) all differ.
