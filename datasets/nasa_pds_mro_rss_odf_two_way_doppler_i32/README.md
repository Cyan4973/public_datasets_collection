# MRO Radio Science DSN Orbit Data Files: two-way X-band Doppler observable (int32)

Native int32 two-way coherent X-band Doppler observables of the Mars
Reconnaissance Orbiter (MRO). They were measured by the NASA Deep Space Network
and archived as TRK-2-18 Orbit Data Files (ODF) in the PDS Geosciences Node
volume `MRO-M-RSS-1-MAGR-V1.0` / `mrors_0xxx`
(<https://pds-geosciences.wustl.edu/mro/mro-m-rss-1-magr-v1/mrors_0xxx/odf/>).

## Material

- **Source format.** Each ODF holds fixed 36-byte big-endian records and comes
  with a PDS3 label. The Orbit Data Group covers records
  `[^ODF3C_TABLE, P)`, where `P` is the smallest label pointer after
  `^ODF3C_TABLE`. That is the first `ODF4A<dss>` ramp header, or `ODF5A`/`ODF8A`
  when a file has no ramp group. Several 4A/4B pairs (one per station) may
  follow. Record `^ODF3C_TABLE - 1` is the 3A header (key 109), and record `P`
  is a 2030/3030/-1 group header. Both are checked.
- **Kept records.** Data type 12 (two-way Doppler, Hz), X-band downlink, uplink
  and exciter, validity bit 0, compression time Item 21 = 100 (1.00 s), and
  transmitting station = receiving station. Item 4 = INT32_MIN (a sentinel:
  176 records in 64 of the 590 files) and |Item 5| >= 1e9 are dropped. Every drop reason is counted in
  `filtered/<id>/ingest_stats.json`.
- **Natural record = one track.** A track is one ODF, one receiving station
  (Item 7) and one Doppler channel (Item 15, "Channel Number if Doppler" in
  TRK-2-18 rev 3), in stored time order. Time tags must be strictly increasing
  inside a track (fatal otherwise). Nothing else is reordered.
  - Parallel receiver channels of one station duplicate the same epochs (for
    example DSS-65 channels 2 and 4 in `mromagr2006_244_0800`). Larger tracks
    take precedence, and epochs already emitted for that station are dropped
    from smaller ones.
  - Sequential channels of a station on separate passes (for example DSS-43
    channels 1, 5 and 6 in `mromagr2011_100_1610`) stay separate tracks.
  - Tracks with fewer than 1,000 records are not emitted.
- **Series** (record-aligned, one sample per track each):
  - `odf_dt12_observable_integer_hz_i32` (primary): Item 4, the integer part in
    Hz. It traces a smooth orbital Doppler curve: within-track ranges up to
    about ±1.7e6 Hz, and second differences mostly 0/±1 on the probed tracks.
  - `odf_dt12_observable_fraction_1e9hz_i32` (primary for now): Item 5, the
    fractional part × 1e9, with the same sign as Item 4. Near-uniform in its
    low bits: on every 60th track of the full build, zlib -9 ratio 1.007 and
    xz ratio 1.039 (integer part on the same tracks: zlib 1.484, xz 3.63).
  - The full observable is `Item4 + Item5 × 1e-9` Hz. The ODF stores it natively
    as this pair of int32 words, and the samples are those words byte-reversed
    (no arithmetic).
  - The Strict v2 gate did not flag the fraction series as redundant, so it
    stays primary. The integer series alone clears every size threshold
    (23.65 M values, 1,855 samples, median 12,146 values), so the fraction
    series is not needed for acceptance.

## Selection and scope

- **Population.** 3,554 ODF stems (2006-242 .. 2017-117, 7.63 GB). ODFs
  stopped being a standard product on 2017-04-27 (`aareadme.txt`).
- **Rule** (`scripts/discover.py`, pinned in `sources.tsv`): sort stems, drop
  the 16 ODFs under 360,000 bytes (fewer than 10,000 records), and keep every
  6th of the remaining 3,538, starting with the first.
- **Result.** 590 files: 1,319,060,736 ODF bytes plus 34,508,726 label bytes,
  spread over every year 2006-2017.
- **Pins.** Each file is pinned by listing size and by its MD5 in the official
  volume manifest `mrors_0xxx_261202.md5`, which `download.sh` also fetches and
  cross-checks.
- **Realized output.** For each series: 1,855 samples, 23,651,909 values and
  94,607,636 bytes. Track lengths run from 1,000 (min) through 12,146 (median)
  to 72,762 (max) values. Both series together total 189,215,272 bytes.
  - Orbit records: 36,151,168. Records surviving the record filters:
    23,678,076 (65.5%). The drops are data type 11 (one-way) 9,209,055,
    type 13 (three-way) 3,246,382, type 37 (range) 9,937, types 51 and 52
    3,771 each, and sentinel 176. No data-type-12 record failed the band,
    validity, count-time, station or fraction checks.
  - At track level, 18,290 parallel-channel duplicate epochs and 7,877
    records in tracks under 1,000 were dropped.
  - 7 files emit no track (2008_340, 2011_025, 2011_033, 2011_040, 2013_102,
    2013_111, 2015_166).
  - Tracks per year: 2006 44, 2007 169, 2008 190, 2009 185, 2010 179,
    2011 156, 2012 157, 2013 177, 2014 180, 2015 174, 2016 181, 2017 63.
  - 14 receiving stations: DSS-14/15/24/25/26 (Goldstone),
    34/35/36/43/45 (Canberra) and 54/55/63/65 (Madrid).

## Scripts

- `download.sh` runs a liveness check, then fetches the evidence (the volume
  MD5 manifest and `aareadme.txt`, both pinned). It confirms all 1,180 pinned
  MD5s appear in the manifest. It then fetches each `.lbl` and `.odf` with
  resumable `curl -C -` and stall limits, checks size and MD5, and runs the
  structural check `scripts/odf.py check`.
- `build.sh` runs `scripts/odf.py build`. It writes
  `samples/<id>/<series>/<stem>_dss<SS>_ch<CC>.i32`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs `scripts/verify.py`, an independent re-derivation with its
  own label reader and `int.from_bytes` bit slicing. It checks:
  - a byte comparison against the reversed source words;
  - the index fields, stored-dtype min/max and sha256;
  - matching sample sets in both series;
  - at least 1,000 values per sample, at least 100 distinct values, and no
    value above 50%;
  - monotonic time;
  - integer/fraction sign agreement;
  - no duplicate content;
  - size thresholds and manifest totals.
- `scripts/discover.sh` regenerates `sources.tsv` from the live listing and MD5
  manifest. It is documentation only and is not called by `download.sh`.

## License

NASA science data license: data from NASA-led missions are CC0 unless the file
is marked otherwise (<https://science.data.nasa.gov/about/license>). MRO is a
NASA/JPL mission, the ODFs are DSN products, and no restrictive notice appears
in the labels, `aareadme.txt` or `errata.txt`.
