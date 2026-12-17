# NCEI Marine Trackline (MGD77T) shipboard free-air gravity anomaly, U.S. federal cruises, int16

Shipboard free-air gravity anomaly profiles from the NOAA NCEI Marine
Trackline Geophysical Database (DOI 10.7289/V5CZ35DR), restricted to survey
cruises run by U.S. federal agencies: USGS (Pacific Marine Geology, Woods
Hole), U.S. Navy NAVOCEANO, and NOAA (the selection includes NOS, POL, AOML
and ESSA; after screening, only AOML, ESSA, POL7004 and TAG70 remain). The
kept cruises date from 1967 to 1993. One sample = the `FREEAIR` column of one
cruise's `.m77t` file, in file record order, as integer tenths of a mGal in
little-endian int16. Cruises whose file record order is not chronological
are excluded (`time_order`), so file order is time order for every kept
cruise.

## Source and selection

- `survey_tables.zip` (pinned SHA-256, 2014-10-14 edition), member
  `trk_survey.h77ts`: the MGD77T survey header table (6,142 surveys).
  Selection: `COUNTRY == "USA"`, `COUNT_GRAV >= 1000`, and `INST_SHORT`
  starting with `USGS`, `NOAA` or `US Navy`. This gives 208 surveys with
  2,914,396 gravity records according to the table: USGS PMG 114, USGS 12,
  USGS Woods Hole 1, NAVOCEANO 46, NOAA 35.
- `discover.sh` / `scripts/discover.py` (run 2026-12-16) map each survey to
  `https://www.ngdc.noaa.gov/mgg/trk/trackline/<ship>/<cruise>/mgd77/<cruise>.m77t`.
  The ship directory is `PLATFORM` lower-cased with spaces turned into `_`.
  The cruise directory and file are matched case-insensitively to `SURVEY_ID`
  through the live directory listings, and exact sizes come from HEAD. All
  208 surveys mapped (no unmapped ones). `sources.tsv` pins them: 332,527,675
  bytes, Last-Modified 2010-2012.
- `build.sh` re-derives the selection from the downloaded survey table and
  fails if it differs from `sources.tsv`.

## Rights

NCEI states no license. ISO collection record G00129 (fetched and
grep-checked by `download.sh`) carries only liability text and a citation
request:

> Use liability: NOAA and NCEI cannot provide any warranty as to the accuracy,
> reliability, or completeness of furnished data. ...
> Distribution liability: NOAA and NCEI make no warranty, expressed or
> implied, regarding these data, nor does the fact of distribution constitute
> such a warranty. ...
> Cite as: NOAA National Geophysical Data Center. 1977: Marine Trackline
> Geophysical Database. NOAA National Centers for Environmental Information.
> https://doi.org/doi:10.7289/V5CZ35DR.

The rights basis is U.S.-federal authorship. Works of the U.S. Government are
not subject to copyright in the U.S. (17 U.S.C. 105). The USGS data policy
(quoted in accepted recipe `earthscope_dw_dwwssn_lp_seismogram_i16`) says
they are "in the U.S. public domain". That is why the recipe keeps only
cruises the survey table attributes to USGS, NOAA or the U.S. Navy, and
excludes academic-ship cruises (Lamont, Scripps, WHOI, Hawaii, Oregon State,
and others). Some USGS cruises used chartered or other-agency hulls
(Farnella, Starella, United Geo I, Cecil H. Green, Parizeau, Thomas G.
Thompson, Polar Star, Burton Island). The table still names USGS as the data
source for those. The usgs.gov licensing page returns 403 through the
pipeline proxy, so the automated check targets the NCEI record.

## Conversion

- The `FREEAIR` column is located by header name, never by position. Rows may
  omit trailing empty fields. A row with more fields than the header, or with
  a different `SURVEY_ID`, rejects the file.
- The decimal string `^-?[0-9]+(\.[0-9])?$` is converted exactly to integer
  tenths, without going through a float. Empty fields mean the record has no
  gravity and are skipped. Depth, magnetics and other columns are ignored.

## Cruise screens

Any failure excludes the whole cruise. Values are never dropped or imputed
inside a kept cruise. Every decision is logged in
`filtered/<id>/cruise_status.jsonl`.

| reason | rule |
|---|---|
| `parse` | bad header, extra fields, or foreign SURVEY_ID |
| `off_lattice` | a FREEAIR string with more than one decimal, or non-numeric |
| `sentinel` | \|FREEAIR\| >= 999.9 mGal (fill values; also guarantees the int16 range) |
| `too_few` | < 1000 kept values |
| `low_distinct` | < 50 distinct values |
| `integer_mgal` | > 30% of the cruise's distinct values are whole mGal (0.1-mGal cruises give about 7-17%) |
| `integer_mgal_segment` | a 200-value block with > 50% of its values on whole mGal (in the realized build the worst kept cruise, P193AR, peaks at 41%; all others at or below 31.5%) |
| `placeholder_zero_run` | >= 10 consecutive exact 0.0 values (FREEAIR written as 0 where it was never computed; e.g. the L174SC prefix shows 0 with EOTVOS 0 next to valid GRA_OBS) |
| `coarse_step` | with `d` = consecutive differences and `nz` = the nonzero `d`: more than 40% of `nz` are multiples of 5 tenths. This catches 0.5-mGal or 1-mGal observed gravity once a 0.1-precision normal-gravity term has been subtracted; the offset hides the coarse lattice from the distinct-value `integer_mgal` screen. Excluded cruises score 0.48-0.72; the highest kept cruise is KEA01-67 at 0.349 |
| `held_coarse` | more than 50% of `d` are zero AND fewer than 30% of `nz` have \|step\| <= 4 tenths. This catches sample-and-hold FREEAIR on a coarse lattice (K273SC, K373SC: FREEAIR constant for 2-5 records while GRA_OBS moves about 1.7 mGal/min). P193AR (zero share 0.598, small-step share 0.973) stays: its constant runs are a genuinely stationary ship in ice |
| `implausible_level` | \|median(FREEAIR)\| > 500 mGal (5000 tenths): a whole-cruise datum or base-tie error. L884SP has a median of -982 mGal over about 3,000 m of equatorial Pacific water (GRA_OBS about 977,003 mGal), so its base tie is about 1000 mGal off, the same failure as sister cruise L684SP, which `sentinel` catches at 1001.5. The highest kept \|median\| is 180.8 mGal (P985CB) |
| `stale_fill` | the most frequent kept FREEAIR value fills more than 10% of the kept values. This catches a frozen placeholder record interleaved with live data: in F989NC and F889NC every whole-minute record repeats one stale GRA_OBS/EOTVOS/FREEAIR triple between the live 20-second records (F989NC reads 326, 18, 13, 7, 326, 1, -5, -13, 326, ... tenths; 32.6 mGal fills 27.5% of 73,816 values; F889NC: 6.4 mGal fills 22.5% of 11,027). This is the nonzero analogue of `placeholder_zero_run`. The highest kept share is 0.026 (KEA11-71). `mode_value` (tenths) and `mode_share` are logged for every decoded cruise |
| `time_order` | more than 1% of consecutive kept records step backwards in (DATE string YYYYMMDD, float(TIME)) order, compared lexicographically; an empty or unparsable DATE or TIME on a kept record counts as a backward step. This catches files not stored chronologically: L-2-90-NC is stored in latitude order and interleaves two passes (1990-04-18 22:2x and 1990-04-19 06:2x) every three records (1,404 of 7,574 steps backwards, 0.185). The highest kept shares are POL7004 and U671AT at 0.0002 (daylight-saving shifts, a few out-of-order survey-line blocks); they stay, and their values are not reordered. `time_reversal_frac` is logged |
| `duplicate` | byte-identical payload to an earlier kept cruise |

Probes of 11 cruise prefixes found two cruises at integer-mGal resolution
(SURV72L1, NOAA 1972) and one with placeholder zeros (L174SC). These
homogeneity hazards are excluded, not mixed in. The step-based screens
(`coarse_step`, `held_coarse`) and `implausible_level` were added in the
first repair after a byte inspection found 14 cruises that the value-residue
screens missed; `stale_fill` and `time_order` were added in the second repair
after a further inspection found a frozen placeholder value interleaved in
F989NC/F889NC and a latitude-ordered file (L-2-90-NC). All five run after the
earlier screens and before the duplicate check. Values are never trimmed,
sorted or de-interleaved inside a cruise; exclusion is always whole-cruise.

## Homogeneity notes

There is one quantity (free-air anomaly), one unit and storage lattice
(0.1 mGal), and one platform class (surface-ship marine gravimeters such as
LaCoste & Romberg, Askania and Bell). Sampling is mostly 1-5 min along
track. The upstream quantization inside the 0.1 lattice is not perfectly
uniform: some 1969-1972 NAVOCEANO cruises show last-digit peaks at 0/3/5/8,
consistent with quarter-mGal source resolution, alongside ordinary 0.1-mGal
values. These quarter-mGal cruises are kept and documented. Their nonzero
steps are not dominated by multiples of 0.5 mGal, so `coarse_step` does not
remove them. The per-cruise last-digit histogram and step statistics
(`zero_step_frac`, `nz_step_mult5_frac`, `nz_step_small_frac`, `median`,
`mode_value`, `mode_share`, `time_reversal_frac`) are
in `cruise_status.jsonl`. Cruises with 0.5-mGal or coarser effective
resolution are excluded, whether they are stored as whole mGal
(`integer_mgal`, `integer_mgal_segment`) or the coarse lattice is hidden by a
0.1-precision normal-gravity offset (`coarse_step`, `held_coarse`). The
excluded cruises include ten 1967-73 NOAA POL cruises on 0.5-mGal steps and
KEA09-68 on 1-mGal steps. Within-cruise spikes and tares (e.g. L981AA) are
not filtered. Values are kept as archived:
GRA_QUALCO quality codes are not used to filter, so turn and Eötvös spikes
remain.

## Realized build (2026-12-16)

All 208 pinned files downloaded (343,702,604 bytes including the survey table).
151 cruises kept, 57 excluded:

| reason | cruises |
|---|---|
| `kept` | 151 (USGS 100: PMG 93, USGS 6, Woods Hole 1; U.S. Navy/NAVOCEANO 45; NOAA 6: EQUAP72, TAG70, TAG71IDO, CAG71IDO, OCPANAFZ, POL7004) |
| `integer_mgal` | 17 (e.g. SURV72L1, CMAPSU4S, CONMCALF, RAIN394, C-1-82-SP: 100% whole-mGal) |
| `integer_mgal_segment` | 8 (USGS L-cruises with whole-mGal stretches, e.g. L282NC, L782SP) |
| `placeholder_zero_run` | 6 (zero runs of 16-36, e.g. L1077BS, G179NP) |
| `low_distinct` | 5 (L174SC all zero; CMAPPI* and P183GM with 36-47 distinct) |
| `too_few` | 2 (L480WG, L984CP carry no FREEAIR values) |
| `off_lattice` | 1 (K473SC: `-19.47`) |
| `sentinel` | 1 (L684SP: `1001.5`) |
| `coarse_step` | 11 (POL6702, POL7008, POL7101, POL7103, POL7108, POL7201, POL7301-POL7304: 0.57-0.72; KEA09-68: 0.478) |
| `held_coarse` | 2 (K273SC: zero share 0.617, small-step share 0.071; K373SC: 0.618, 0.143) |
| `implausible_level` | 1 (L884SP: median -982.25 mGal) |
| `stale_fill` | 2 (F989NC: 32.6 mGal fills 0.275; F889NC: 6.4 mGal fills 0.225) |
| `time_order` | 1 (L-2-90-NC: 1,404/7,574 backward steps, 0.185) |

Output: 151 samples, 2,004,425 int16 values, 4,008,850 bytes; per-cruise
1,039 to 97,971 values (median 8,632), start years 1967-1993. Kept cruises
have 6.8-17.3% of their distinct values on whole mGal, a worst 200-value
whole-mGal block of 41% (P193AR; all others <= 31.5%), at most 0.349 of their
nonzero steps on multiples of 0.5 mGal, a most-frequent-value share of at
most 0.026, a backward-time step share of at most 0.0002, and \|median\| at
most 180.8 mGal. Over all samples, 18.5% of consecutive steps are 0, 63% are
at most ±0.3 mGal, and 98% are at most ±3 mGal.

## Outputs

- `samples/<id>/freeair_anomaly_tenth_mgal_i16/<SURVEY_ID>.bin`: int16 LE.
- `index/<id>/samples.jsonl`: standard fields, plus survey id, platform,
  institution, gravimeter description, start year, min/max/distinct, source
  URL/size/SHA-256 and payload SHA-256.

## Scripts

- `download.sh`: rights check, liveness check, then the pinned survey table
  and 208 m77t files. It is resumable (`curl -C -`, retries, stall-based
  speed limit) and validates each file's MGD77T header and size. It tolerates
  at most 5 size drifts, each confirmed by a fresh refetch, and writes a
  SHA-256 ledger.
- `build.sh`: `scripts/trk_build.py`, local files only.
- `verify.sh`: `scripts/trk_verify.py`. It re-decodes every file with an
  independent `decimal.Decimal` parser, re-applies the screens, and compares
  bytes, index fields and manifest totals. It rejects constant samples or
  samples where one value fills more than 10% (the `stale_fill` rule).

## Risks

- Extraction is thin: about 4.2 MB of int16 comes from about 333 MB of text,
  because each row also carries navigation, depth and magnetics. No leaner
  bulk gravity-only source exists; the trackline request tool is
  asynchronous and needs an e-mail address.
- Strict v2: smooth integer profiles with mostly ±0-3 steps might sit near
  other smooth int16 level series.
