# NuSTAR FPMA science-mode cleaned event lists: PRIOR live time and TIME (float64)

Two native float64 per-event columns from NuSTAR focal-plane-module-A,
observing-mode-01 (science) cleaned event files `nu<obsid>A01_cl.evt.gz` in
the HEASARC NuSTAR archive:

| series | column | meaning |
| --- | --- | --- |
| `nustar_fpma_cleaned_event_prior_livetime_f64` | `EVENTS/PRIOR` (1D, s) | detector live time elapsed since the previous triggered event (dead-time bookkeeping) |
| `nustar_fpma_cleaned_event_time_met_f64` | `EVENTS/TIME` (1D, s) | photon arrival time, seconds since 2010-01-01 (MET), onboard clock (CLOCKAPP=F) |

One sample per observation per column: the complete column in table (time)
order, big-endian FITS doubles byte-swapped to little-endian, bit-exact.

## Scope and selection

- Pipeline regime: a single NuSTARDAS build,
  `SOFTVER = Hea_12Mar2025_V6.35_nustardas_11Mar25_v2.1.5`,
  `CALDBVER = 20250317`, `CLOCKAPP = F`, `OBSMODE = SCIENCE`,
  `DEPTHCUT = NOMINAL`, grades `0:26`. It is checked in the primary and
  EVENTS headers of every file.
- Population: HEASARC TAP `numaster` rows with that software_version,
  status `archived` (public) and observation_mode `SCIENCE`: 538
  observations, 2025-03-19 to 2026-08-15. Every one has an A01 cleaned file.
- Eligible: NAXIS2 >= 1,000 events (64 fail) and gzip size <= 50 MB
  (118 fail). The excluded files are bright sources up to 835 MB gzip with
  millions of events. They are left out whole, never truncated or sharded.
  356 files are eligible, about 363 MB of primary output in total.
- Kept: the 139 files at evenly spaced positions in start-time order. This is
  the smallest such set reaching 150 MB of primary output. It covers 108
  distinct targets.
- Realized: 10,281,615 events per series. Per-file sizes run from 2,097 to
  241,782 events (median 46,833), giving 82,252,920 bytes per series and
  164,505,840 bytes in total. Downloads total 2,142,928,165 bytes of gzip
  (about 208 compressed bytes per event against 16 bytes kept).
- Spread: count rates from 0.71 to 515 events per exposure-second (median
  1.04). DEADC runs from 0.41 to 0.94.

## Data character

- **PRIOR** values lie on the onboard clock-tick lattice. The smallest
  spacing seen is 1/14,745,600 s (about 6.78e-8 s), and 14,745,600 = 2^16 x
  225, so most values are not binary fractions. About 0.5% are
  float32-exact. Values range from about 3e-5 s to about 1 s with a heavy
  right tail, and no 0 or fill sentinel appeared in the probes, first row
  included. The value scale follows the trigger rate. The lattice and the
  generation process stay the same across targets.
- **TIME** is continuous (not frame-locked) and strictly increasing in the
  probes. Gaps are Poisson at the event rate, plus GTI and orbit gaps. The
  values are not float32-representable.

## Rights

NASA SMD data license: data from NASA-led missions are Creative Commons
Zero, "There are no restrictions on the usage of these data."
`download.sh` fetches the page and asserts the CC0 sentence on every run.
The HEASARC data policy reads "HEASARC materials are all available freely
for your use." The event-file headers carry no restrictive notice.

## Scripts

- `discover.sh` / `scripts/discover.py`: author-phase only. Runs the TAP
  query plus one header range request per obsid and writes `sources.tsv`
  with the pinned URL, size, ETag, header values and offsets.
- `download.sh`: fetches the license evidence and the 139 pinned files
  (resumable curl, stall-based limits). It checks exact sizes and gzip
  magic, then calls `scripts/check_payload.py all`. That step checks the
  gzip CRC, the FITS CHECKSUM of every HDU, the EVENTS DATASUM, the pinned
  header values and the regime. It also requires NAXIS2 >= 1000, TIME
  finite, non-decreasing and within [TSTART, TSTOP], and PRIOR finite and
  >= 0. It writes `download_plan.tsv` with a SHA-256 per file.
- `build.sh`: runs `scripts/selftest.py` (synthetic FITS: name-based column
  lookup with PRIOR before TIME, DATASUM, rejection paths), then
  `scripts/build.py` writes the samples, `samples.jsonl` and
  `filtered/<id>/file_stats.json` (per-file rate, PRIOR statistics, zero
  count, f32-exact count).
- `verify.sh`: re-decodes every file with its own independent FITS reader,
  compares the stored bytes against that decode, and re-applies the same
  missing-value and degeneracy policy. It also checks the index, the stats
  and the manifest totals.

## Missing values

Neither column has a TNULL. The following are fatal everywhere: non-finite
values, negative PRIOR, decreasing TIME, TIME outside [TSTART, TSTOP],
constant samples, and any single value covering >= 80% of a sample. Nothing
is filtered or imputed.

## Notes and risks

- **Excluded bright sources.** Leaving out the bright sources skews the
  selection toward low and moderate rates. The kept range is still wide
  (0.7 to 515 cps).
- **TIME overlap.** TIME may overlap with other float64 photon-time families
  (Fermi GBM TTE, Swift XRT). PRIOR is the novel series. The gate run on
  the full 139-file build (2026-12-21) passed without a redundant_series
  flag, so both series are kept. If a later breadth check flags TIME, drop
  it and keep PRIOR alone.
- **Related livetime family.** `heasarc_ixpe_gpd_l1_event_livetime_pha_i32`
  holds the analogous per-event live time for IXPE. It is a different width
  and representation: unscreened Level-1 triggers counted as integer
  microseconds (1J). Here the values are float64 seconds on a
  1/14,745,600 s tick lattice, taken from screened (cleaned) events.
- **Reprocessing.** Upstream files were last modified in 2025-11 or 2026
  (reprocessing). If HEASARC reprocesses again, pinned sizes or checksums
  will fail loudly and `discover.sh` must be re-run.
