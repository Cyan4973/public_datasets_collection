# Digitraffic rail onboard-GPS train speed uint8 development

## Outcome

Accepted `digitraffic_rata_train_gps_speed_u8`. Each sample is one complete Finnish train run, given as the native integer km/h `speed` field the train's onboard GPS reports about every 5 s, ordered by timestamp.

This is a new source of rail-vehicle speed profiles within the known vehicle-telemetry modality. The nearest local families by type are `zenodo_aegis_obd_pid_u8` and OpenF1 car data, but they are a different instrument line and archive. No local, registry, ledger or downstream entry uses Digitraffic. Measured zlsim breadth is OK: the nearest family is `downstream:seismic_waveform_u8` at 0.0754.

## Source and rights

- Source: Fintraffic Digitraffic railway open data. Daily train-location dumps at `https://rata.digitraffic.fi/api/v1/train-locations/dumps/` (public S3 behind CloudFront, anonymous GET).
- Pinned input: 60 consecutive daily zips, 2024-01-01 .. 2024-02-29, 1,091,678,599 bytes. Each zip's size, S3 ETag and LastModified are in `sources.tsv`. `download.sh` recomputes ETags locally and checks the member, CRC-32 and JSON prefix.
- License: CC BY 4.0. The Digitraffic terms of service state "Fintraffic's open data is licensed under the Creative Commons 4.0 By license" and give rata.digitraffic.fi API data as an example of covered use.
- Credit line: "Source: Fintraffic / digitraffic.fi, license CC 4.0 BY". The README and manifest carry a modification notice.
- Personal data: none.

## Shape and conversion

- Dumps are partitioned by departureDate, so runs that cross UTC midnight are complete inside one file. Build and verify fail if that invariant breaks, or if trainNumber records are not contiguous.
- For each run (trainNumber + departureDate), fixes are sorted by timestamp. Equal-timestamp duplicates are collapsed (7,918), and the integer speeds are written one byte each.
- Excluded runs:
  - any null, non-integer, negative or >255 speed (56 runs)
  - conflicting duplicate timestamps (9)
  - fewer than 1,000 fixes (61,363)
  - median interval outside 4-6 s (1)
  - constant runs (53)
- Nothing is clamped or filled, and GPS outage gaps are left as they are.
- Only `speed` is emitted.

## Accepted output

- Dumps: 60
- Records parsed: 94,619,809
- Runs: 85,313
- Primary samples: 23,831
- Primary values = bytes: 61,436,603
- Sample length: minimum 1,000, median 1,940, maximum 16,382 fixes
- Speed range: 0..236 km/h, 229 distinct values, zero share 19.04%
- Cadence: median interval exactly 5 s for 23,822 runs, 6 s for 9
- Distinct train numbers: 2,644
- Runs spanning UTC midnight: 2,481
- Aggregate SHA-256 of samples in index order: `8e09da2eea96132ae86e2707822518a2a5ea0e6cc709943cb16943aa88c0853b`
- Index SHA-256: `2b6554996d1af7990ce4ff704b08f0da1b3a09d287510c1b0cbe409f4047ba87`

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself to completion, exit 0. Output: verify ok samples=23831 values=61436603 median=1940 distinct=229 zero_share=0.1904, outcomes matching the build.
- **Integrity:** I recomputed ETags myself (2024-02-02, 2024-02-12, multipart 2024-01-02), and all match `sources.tsv`. A live HEAD still matches the pin.
- **Local-only build:** build.sh is local-only and no script holds credentials.
- **Bytes:**
  - Real profiles show stops, ramps and cruise plateaus, and there are no duplicate sample hashes.
  - The 0-to-cruise single-fix spikes (326 samples) are native feed behaviour under degraded GPS accuracy: the coordinates keep advancing in the raw records.
  - Mostly-zero parked runs hold 0.6% of bytes.
- **Rights:** I fetched the terms page and confirmed the CC BY 4.0 statement.
- **Novelty:** `novelty.py` URL, term and type checks found no prior Digitraffic material.
- **Length selection:** the 1,000-fix minimum follows accepted natural-record length-selection precedent (e.g. the Pfam HMM recipe).
