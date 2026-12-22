# EarthScope MUSTANG noise-pdf hit counts: USArray TA BHZ station-years, uint16

Per-bin **PSD hit counts** of the EarthScope (SAGE) MUSTANG `noise-pdf` v1
product for USArray Transportable Array (network `TA`) broadband vertical
channels (`BHZ`, empty location code, quality `M`). One sample is one
station's complete calendar year.

MUSTANG computes hourly power spectral densities of each channel (1-hour
windows, 50% overlap, instrument response removed; McNamara and Boaz 2005). For
the PDF it counts how many of those PSDs fall into each combination of a
1/8-octave frequency bin (96 bins, 0.0052556-19.7403 Hz at 40 sps) and a 1 dB
power bin (McNamara and Buland 2004). The service stores these tables in
Day/Week/Month/Year/All-time database tiers, so a calendar-year query returns
the stored Year-tier histogram. `format=text` lists the non-empty bins as
`freq, power, hits`: frequency ascending, power ascending within each
frequency, zero bins omitted. The primary series is the `hits` column, stored
as little-endian `uint16` in that order.

What a sample looks like (probes of 2026-12-22, 11 station-years):

- About 6,000-7,300 values per full year: 96 consecutive count bumps, one per
  frequency bin. Each bump spans about 40-90 dB bins, is one- or multi-modal,
  and sums to the station-year's PSD count.
- A full year has 47 PSDs per day, so every frequency bin sums to exactly
  17,155 hits (365 days) or 17,202 (366 days), less any data gaps. Maximum
  single-bin counts in the probes were 2,367-10,078. 12-28% of values exceed
  255, and 1,150-1,260 distinct values appear per sample.
- zlib -9 compresses the uint16 stream by about 1.7-2.0x.
- An early Strict v2 check on 9 full-year probe samples returned verdict `OK`.
  The nearest family was `ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16`
  at fdist 0.38, with no clone against `fermi_gbm_daily_cspec_nai_channel_counts_u16`
  or `ooi_ce04osps_optaa_acs_spectral_counts_u16`.

## Source and license

- Product: `https://service.earthscope.org/mustang/noise-pdf/1/query?target=TA.<sta>.--.BHZ.M&starttime=<Y>-01-01&endtime=<Y+1>-01-01&format=text`.
  This is noise-pdf v1 (`pdf-service:1.6.0`). `service.iris.edu` returns
  identical bytes. The product is documented at
  <https://service.earthscope.org/mustang/noise-pdf/docs/1/help/>, which
  `download.sh` stores and checks.
- Station-years: fdsnws-station
  `net=TA&cha=BHZ&level=channel&format=text`, which lists 2,645 epochs at
  1,889 stations.
- License: CC BY 4.0. The EarthScope data-license page
  (<https://www.unavco.org/data/policies_forms/data-policy/data-license.html>)
  says "all data originating from EarthScope operated facilities will be
  licensed under the Creative Commons Attribution 4.0 International License
  (CC BY 4.0)" and names SAGE as one of those facilities. TA is a SAGE network
  and MUSTANG is SAGE's own QA product. `download.sh` re-fetches the page and
  fails if that text is gone. Accepted TA recipes rest on the same basis
  (`earthscope_ta_q330_soh_vco_control_u16` and others), but they collect raw
  miniSEED channels, not MUSTANG products.
- Citations: TA doi:[10.7914/SN/TA](https://doi.org/10.7914/SN/TA). MUSTANG:
  Casey et al. (2018), SRL 89(2A):630-639,
  doi:[10.1785/0220170191](https://doi.org/10.1785/0220170191).

## Selection (`discover.sh`, `selection.tsv`)

1. Take the empty-location TA BHZ epochs. Location codes `01`, `20` and `00`
   (a few co-located or temporary sensors) are excluded.
2. Merge each station's epochs when the next one starts within one day of the
   previous end. Sensor or response swaps split an epoch, but the MUSTANG
   target is the channel.
3. A station-year qualifies when the merged span covers 1 January through
   1 January of the next year and every overlapping epoch runs at 40 sps.

This gives 2,566 pinned station-years at 1,629 stations, 2005-2021 (densest
2007-2014 and 2017-2019, plus Alaska from 2014). Each (station, year) appears
once. Sensors are STS-2 G3, CMG-3T, STS-5A, Trillium 120PH/240, STS-2.5 and
STS-4B on Quanterra 330 loggers. The PDF is response-corrected, so the bins
and units are identical across sensors.

## Coverage rule (build and verify)

A station-year is kept only when all of the following hold:

- the header reads `# start=<Y>-01-01T00:00:00` and `# end=<Y>-12-31T23:59:59`;
- the frequency bins are exactly the 96 canonical centres, in order;
- the per-frequency PSD count (sum of hits) is the same in all 96 bins;
- that count is at least `ceil(0.90 x 47 x days)` (15,440 for 365 days, 15,482
  for 366 days) and at most `47 x days`;
- the sample has at least 200 distinct hit values and no single value covers
  50% or more of it.

Partial years (for example a station installed or removed mid-year, or
TA.D57A 2013) are rejected, not mixed in. The reasons are listed per
station-year in `filtered/<id>/ingest_stats.json`.

## Realized scope (build of 2026-12-21)

- All 2,566 pinned requests returned HTTP 200 with valid bodies (296,184,998
  response bytes, no 404/204 markers).
- Kept: **2,403 station-years at 1,576 stations, 2005-2020**. The only pinned
  2021 station-year (M65A) failed the coverage rule.
- Rejected: 163 station-years. 121 had a partial-year span and 42 fell below
  the 90% PSD-coverage threshold.
- Kept per year: 2005 8, 2006 62, 2007 165, 2008 166, 2009 200, 2010 212,
  2011 224, 2012 229, 2013 210, 2014 243, 2015 81, 2016 75, 2017 127,
  2018 186, 2019 139, 2020 76.
- Primary: 14,828,115 uint16 values, 29,656,230 bytes. Samples hold 4,878 to
  10,762 values (median 6,077).
- Strict v2 on the full build: verdict `OK`, no sibling clones. Nearest is
  `ucsc_dm6_phastcons124way_wigfix_posterior_milli_u16` at fdist 0.34 (best_bf
  2.07 vs 2.26). Next is `london_lcl_smart_meter_halfhourly_wh_u16` at fdist
  0.37, where d_bf 0.029 and c_top3 0.037 fall under the clone thresholds but
  fdist does not. The Fermi GBM CSPEC and OOI AC-S u16 families are not among
  the ten nearest.

## Outputs

| series | role | dtype | content |
|---|---|---|---|
| `noise_pdf_hits_u16` | primary | uint16 LE | hits, service row order |
| `noise_pdf_power_db_i16` | auxiliary | int16 LE | power bin (dB) of each row |
| `noise_pdf_freq_hz_f32` | auxiliary | float32 LE | frequency bin centre (Hz) of each row |

Samples are written to `samples/<id>/<series>/TA.<sta>.<Y>.bin`. Each index row
also records the station, year, PSD count, the response sha256 and size, and
the sensor descriptions.

## Scripts

- `download.sh` fetches the listing, the license page and the help page. It
  then sends one noise-pdf request per pinned station-year, sequentially, with
  a 0.25 s pause and curl retries. Expect about 2,566 requests of ~0.3-1.2 s,
  roughly 1 h and ~290 MB.
  - Responses already present and valid are skipped, so a re-run resumes.
  - HTTP 404/204 is stored as an empty marker and logged in
    `missing_station_years.tsv`.
  - HTML, `Error` or malformed bodies are refused and retried once, then moved
    to `invalid_bodies/`. The script exits non-zero until a re-run succeeds.
  - At the end it writes `responses.tsv` (sha256, bytes and name of every
    response). MUSTANG is database-backed and could be recomputed, so this
    pins what was actually collected.
- `build.sh` uses local files only. It checks every response against
  `responses.tsv`, parses it strictly, applies the coverage rule, and writes
  the samples and the index.
- `verify.sh` re-reads every response with an independent tokenizer. It
  re-applies the policy and requires the kept set to match exactly, compares
  every stored byte, rejects duplicate or degenerate samples, and checks the
  manifest totals.

## Caveats

- This is a derived product (`derived_operational_numeric`). The hit counts are
  exact integers from a stable, versioned QA service. They are not raw
  waveform samples.
- A few station-years contain glitch PSDs with power far outside the usual
  range (down to about -330 dB, or above 0 dB). They are part of the native
  product and are kept.
- Only BHZ is collected. BHN and BHE are statistically symmetric horizontal
  siblings and are left out on purpose.
