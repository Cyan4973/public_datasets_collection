# ga_gnss_archive_rinex3_gps_l1c_carrier_phase_millicycle_i64

GPS L1 C/A **carrier phase** (RINEX observation code **L1C**) and, as a second
primary series, GPS L1 C/A **pseudorange** (**C1C**). Both are recorded by the
geodetic receivers of the Australian Regional GNSS Network (ARGN, including the
AuScope sites) and decoded from the daily 30-s Hatanaka-compressed RINEX 3
observation files in the Geoscience Australia GNSS Data Archive. They are
stored as **little-endian int64**: phase in exact millicycles, pseudorange in
exact millimetres, one sample per station-day and observable.

## Source

- Archive: <https://data.gnss.ga.gov.au/>. Files are named
  `<SITE>00CCC_R_20251820000_01D_30S_MO.crx.gz`: daily, 30 s, multi-GNSS,
  CRINEX 3.0 of RINEX 3.04, gzip-compressed.
- Access: the S3 bucket behind the archive is not anonymously readable (the
  bare object URL returns 403). The anonymous JSON API
  `GET /api/v2/rinexFiles?stationId=<SITE>&startDate=…&endDate=…&filePeriod=01D&rinexVersion=3&fileType=obs`
  returns per file `fileSize`, `fileId`, created/modified times and a
  presigned `fileLocation` URL (S3 `versionId`, 1 h expiry). Notes on the API:
  - `stationId` is required: there is no bulk per-day query.
  - `filePeriod` must be `01D`.
  - It also returns the following day's file, so only the entry with the
    target file name is used.
  - It answers HTTP 404 with body `[]` when no file exists.
- Day: **2025-07-01 (doy 182)**, one fixed day. The accepted
  `igs_bkg_rinex3_gps_l1_doppler_i32` recipe used 2025 doy 060/150/240/330 for
  IGS stations, some of which (ALIC, HOB2, DARW, …) are also ARGN sites.
  Choosing another day means no source file is shared with it.
- Station population (`stations.tsv`, from the GA site-log API
  <https://gws.geodesy.ga.gov.au/corsSites>, 2,029 sites):
  - 212 sites have an open ARGN (network 51) or AUSCOPE (101) tenancy.
  - 6 of them are excluded as not PUBLIC: 5 PROPOSED, and RDGL, which is
    private and also in SmartNet.
  - The other **206** are candidates. Their open tenancies are only APREF,
    ARGN, AUSCOPE, IGS, NPIC and RVS, all GA or international networks; none
    is also in a state or commercial CORS network (GPSnet, CORSnet-NSW,
    SunPOZ, SmartNet, …).
- Pinned list: `sources.tsv`, resolved by `discover.sh` from one API request
  and one 32 KiB range GET per station.
  - 20 stations have no daily RINEX 3 file for the day.
  - The other **186** station-days are kept: 1,026,661,678 bytes, 186 distinct
    stations, 183 `00AUS` + 3 Antarctic `00ATA`. Receivers: 104 Trimble Alloy,
    77 Septentrio PolaRx5, 3 PolaRx5TR, 2 Trimble NetR9.
  - All 186 declare GPS L1C and C1C (L1C at index 1 and C1C at index 0) with a
    30-s interval.
- Pinning: each file is pinned by name, API `fileSize`, S3 `versionId` and
  `fileId`. GA publishes no checksums, so sha256 is pinned only for the 3
  files fetched in full during authoring (ALIC, ANDA, CA07). Every run writes
  the observed digests to `downloads/<id>/download_plan.tsv`. Re-running
  `discover.sh` rewrites `sources.tsv` with empty sha256; re-add the 3 pins by
  hand.

## License

**CC BY 4.0.** The GA eCat ISO 19115-3 record for "Geodesy - Continuously
Operating" has these identifiers:

- UUID `c692fb4b-4d67-719d-e044-00144fdd4fa6`
- eCat 74501
- DOI 10.4225/25/552B5AAD0C34A

Its `MD_LegalConstraints` has restriction code `license` with "Creative
Commons Attribution 4.0 International Licence", "CC-BY", "4.0". Its abstract
reads: "Data collected from the Australian Regional Global Navigation Satellite
System (GNSS) network, AuScope network and other GNSS observatories located
around the world over the last 15 years." The record XML was fetched on
2026-12-23 with sha256 `2b7a8d5e…a109cdb9e`. The Research Data Australia record
<https://researchdata.edu.au/geodesy-continuously-operating/3408780> states the
same licence. The station restriction above keeps the collection inside
GA-operated networks. Attribution to Geoscience Australia is required.

## Output

There are two primary series, from the same station-days:

- `gps_l1ca_carrier_phase_l1c_millicycle_i64`: L1C × 1000 (millicycles).
  Values run about 1.0e11–1.4e11, i.e. 37 bits, well above the int32 range.
- `gps_l1ca_pseudorange_c1c_mm_i64`: C1C × 1000 (mm). Values run about
  2.0e10–2.6e10, i.e. 35 bits.

Layout and value order:

- Files: `samples/<id>/<series>/2025182_<STATION9>.bin`.
- In each sample, satellites are in PRN order (G01..G32) and each satellite's
  tracked epochs are in time order. Blank or untracked epochs are skipped, so
  there is no fill and no sentinel. LLI/SSI flags are not values and are
  dropped.
- `filtered/<id>/segments.jsonl` holds the per-sample satellite segment table
  (PRN, offset, count). Trimble files write PRNs as `G 1`, Septentrio as `G01`.
- `filtered/<id>/station_days.tsv` gives the per-station-day decision and
  statistics for each series.
- `filtered/<id>/lattice_by_receiver.tsv` gives the last-digit histograms per
  receiver type.

The two series are different measured quantities, not axis or frequency
siblings:

- L1C is the PLL carrier phase. It is smooth within an arc, at mm-level noise.
- C1C is the DLL code delay. It carries decimetre-level code noise and
  multipath.

They share the range trend because the receivers align the phase ambiguity to
the pseudorange at lock. No L2/L5 phases, no L1W/L1X and no other
constellation are added: those would be frequency or signal siblings of the
L1C series.

## Decoding

The decoder is `crxd1c.decode_observable`, imported from
`datasets/igs_bkg_rinex3_gps_l1_doppler_i32/scripts/crxd1c.py` (not copied). It
is generic over observable codes and was cross-checked byte-exactly against
RNXCMP `crx2rnx` in that recipe. Points checked for this use:

- No path assumes an int32 range. Python integers are unbounded, `k&v` arc
  initialisation parses arbitrary-length integers, and values are packed with
  `array('q')` (verify uses `struct '<q'`).
- Sorting by `int(sat[1:3])` handles `G 1` as well as `G01`.
- An arc restart is handled: a blank field ends the arc, and a later
  difference without the `k&v` re-initialisation is fatal.

`build.sh` runs a self-test before the build:

- the crxd1c D1C self-test;
- a handcrafted CRINEX with hand-computed L1C values of 113,592,532,650 and
  −51,234,567,890 millicycles, order-3 arcs, a Galileo satellite in between,
  and a blank followed by a `2&` / `1&` re-initialisation;
- a negative test: a difference after a blank must be rejected;
- 40 randomized Hatanaka round trips with ±2e11 offsets, smooth quadratic
  ramps, arc restarts, events, escape lines and short lines.

In every case the build decoder and the independent verify decoder must agree.

Authoring check on the 3 complete files: both decoders give identical L1C and
C1C for every satellite.

| Station | Receiver | L1C values | C1C values |
|---|---|---|---|
| ALIC | Septentrio PolaRx5 | 28,256 | 29,804 |
| ANDA | Trimble Alloy | 30,788 | 31,263 |
| CA07 | Trimble NetR9 | 31,719 | 31,965 |

All three receivers align L1C near the range (1.04e11–1.38e11, no negative
values). L1C last digits are flat (9.8–9.9% zeros). The Trimble C1C last-digit
histogram shows a mild excess at 3 and 8, a receiver rounding signature that
stays on the 1 mm lattice.

## Station-day selection (build, full day; verify re-applies it)

Each series is selected separately. A station-day is kept when:

- it has at least 1000 values and 4 satellites;
- at most 30% of its values end in digit 0 (the full 0.001 lattice; about 10%
  is expected);
- for C1C only, every value lies within 1.5e10..3.5e10 mm.

Excluded station-days are listed in `station_days.tsv` with the reason.

## Homogeneity

- L1C is one quantity: GPS L1 C/A carrier phase.
- It has one unit and tick (0.001 cycle) and one product type (GA daily 30-s
  RINEX 3).
- The receivers come from 2 makers (Septentrio, Trimble), and both align the
  ambiguity to the range, so the offset convention is the same.
- C1C is a separate series with its own unit (mm).

## Scripts

- `discover.sh`: re-resolves `stations.tsv` and `sources.tsv`. It makes
  metadata requests only: site-log pages, API JSON and 32 KiB range GETs.
- `download.sh` fetches the `keep` rows. For each file it:
  1. requests a fresh presigned URL from the API (again on every resume
     attempt);
  2. requires the API `fileSize` and S3 `versionId` to equal the pinned ones;
  3. downloads resumably with `curl -C -` and a stall limit;
  4. checks size, gzip CRC, the CRINEX 3.0 and RINEX OBS header lines and the
     pinned sha256;
  5. runs a full header parse with L1C and C1C at the recorded indexes.

  The presigned URLs, which carry temporary credentials, are not kept.
- `build.sh` runs the self-test, then decodes each station-day and writes the
  samples, `index/<id>/samples.jsonl` and the filtered reports.
- `verify.sh` runs `scripts/verify_l1c.py`, an independent crx2rnx-literal
  decoder. It restores all GPS observables, re-derives and byte-compares every
  sample, and re-checks every selection decision, the index fields, the
  segment tables, the manifest totals and non-degeneracy. It also checks that
  L1C actually exceeds the int32 range.

## Realized output (build 2026-12-23)

The download was 1,026,661,678 bytes of source files (186 files; the driver
counted 1,026,727,370 bytes including the plan and logs). All 186 station-days
decoded without error and passed selection for both series:

| Series | Samples | Values | Bytes | Values per sample (min / median / max) | Range |
|---|---|---|---|---|---|
| L1C millicycles | 186 | 5,908,827 | 47,270,616 | 9,443 / 32,038 / 36,667 | 102,975,274,877..139,232,884,350 |
| C1C mm | 186 | 6,042,739 | 48,341,912 | 9,489 / 32,713 / 36,769 | 19,595,538,477..26,495,114,391 |

All L1C values are positive and above 2^36. L1C last digits are flat for
every receiver type. Trimble C1C shows the mild excess at last digits 3 and 8
seen during authoring (see `lattice_by_receiver.tsv`). `verify.sh` re-decoded
all 372 samples with the independent decoder, with byte-identical results.
