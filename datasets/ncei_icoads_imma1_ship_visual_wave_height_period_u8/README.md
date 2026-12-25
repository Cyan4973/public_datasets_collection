# ICOADS R3.0 IMMA1: ship-observer wind-wave height, swell height and wave period (uint8)

Three primary uint8 series from the IMMA core of ICOADS Release 3.0 monthly
IMMA1 files (NOAA NCEI final-untrim archive, file version `IMMA1_R3.1.0`),
ship platforms only:

| series | IMMA core field | columns | units |
|---|---|---|---|
| `wh_wind_wave_height_half_metre_u8` | 45 WH wave height | 101-102 | 0.5 m (1 = 0.5 m) |
| `sh_swell_height_half_metre_u8` | 48 SH swell height | 107-108 | 0.5 m |
| `wp_wind_wave_period_seconds_u8` | 44 WP wave period | 99-100 | whole seconds |

There is one sample per series per monthly file. Values are written exactly as
stored (2-digit integers 0-99), in stored record order, and blank fields are
dropped.

## Source and scope

- Archive: https://www.ncei.noaa.gov/data/international-comprehensive-ocean-atmosphere/v3/archive/final-untrim/
  (3,232 monthly files, 1662-12..2014-12; format document `R3.0-imma1_short.pdf`
  in the same directory).
- Selection: 55 files, the months 1968-01 + 7k for k = 0..54 (1968-01, 1968-08,
  1969-03, ..., 1999-07). A 7-month step cycles through all 12 calendar
  months, giving 4-5 files per calendar month. Total 2,410,281,889 bytes;
  names and sizes are pinned in `scripts/pinned_files.tsv`. `discover.sh` shows
  how the list was resolved from the directory listing.
- Why 1968-1999:
  - WP has been reported in seconds since 1968. Before that, ICOADS converted it
    from a code (R3.0 Table D5a, lattice 0, 5, 7, ..., 22).
  - After 2000 the files grow quickly (70 MB/month in 2000, 133 MB in 2010)
    while ship reports become a small minority (about 11% of records in a
    2007-07 head, against 94% in 1968-07). The 1968-1999 era gives the most
    visual ship observations per downloaded byte.
- License: NOAA NCEI distribution of a U.S. federal work. The NCEI ICOADS
  product page (https://www.ncei.noaa.gov/products/international-comprehensive-ocean-atmosphere-data-set;
  icoads.noaa.gov redirects there) says "These products are freely
  distributed worldwide". NCEI metadata use constraints are warranty and
  liability disclaimers only. Cite Freeman et al. (2017), doi:10.1002/joc.4775.

## Record structure (checked on real records, 2026-12-25)

- Each report is one line starting with the file's `YYYY` + month (2 chars,
  blank left-filled, e.g. `1985 7`, `198510`). The line holds the 108-char core
  and the attachments, ending with the Uida attachment (`9815` + 6-char UID +
  release digits).
- R3.0 final files also contain **secondary lines** that start with the Uida
  attachment `9815...`, followed either by Rean-qc blocks (attachment 95,
  61 chars each; lines of 503 chars) or by an Ivad block (attachment 96,
  53 chars). The card's "68-char continuation lines" are these Uida(15) +
  Ivad(53) lines. They are counted and skipped. Any other line class is counted
  as `other_lines`, and more than 100 in one file is fatal.
- Attachment 1 (Icoads, 65 chars) sits right after the core: ATTI/ATTL
  `" 165"` in columns 109-112, DCK 119-121, SID 122-124, **PT 125-126**,
  **WX 132**, SX 133. In the four probe heads (1968/1985/1999/2007-07), every
  record had it. Records without it are dropped and counted (`drop_no_attm1`),
  never defaulted to ship.
- Attachments are walked by ATTI/ATTL to find attachment 5 (Immt) and its
  **WMI** (indicator for wave measurement, offset 10). Attachment 8 (Nocn) has
  ATTL `2U`, which is base36 for 102.

## Filters

1. Platform: attachment-1 PT 0-5 (0 US Navy/deck log/unknown, 1 merchant ship
   or foreign military, 2-3 ocean station vessels, 4 lightship, 5 ship). Moored
   buoys (6), drifting buoys (7), C-MAN (13) and the other platforms are
   excluded, which removes the NDBC instrumental wave heights that ICOADS also
   stores in WH/WP.
2. Measured-wave exclusion: if attachment 5 is present and WMI is 1-9 (wind
   sea and/or swell measured by a shipborne recorder, buoy or other system), the
   record is dropped. WMI 0 (estimated), blank, and an absent attachment 5 are
   kept. WMI is mostly blank before 2000 (for example 7,838 blank and 19 "0" in
   the 1985-07 head).
3. WP only: values with WX = `1` (period converted from code into whole
   seconds) are dropped, so WP keeps only periods reported in seconds. This
   matters in the early years: in the 1968-07 head, 8,656 WX=1 records were
   dropped, leaving 651 values in seconds. By 1999 no WX=1 remain. WH and SH
   are not code-converted and keep all kept records.
4. WH/SH only: a value of 67 from deck 732 (attachment-1 DCK, columns
   119-121; Russian MORMET, SID 57) is treated as missing. That deck writes a
   constant 67 in WH and SH thousands of times per month in 1974-1981 (7,066 of
   33,943 deck-732 WH values in 1975-01), while its other values follow the
   normal climatology and no other deck reports 67 at a meaningful rate. In the
   realized build, 53,140 WH and 40,483 SH values were dropped this way
   (`deck732_placeholder_67`). The 18 WH=67 and 41 SH=67 values left come from
   other decks and are kept.
5. A blank field is missing and skipped. A non-digit field is counted and
   skipped (none seen in the probes).
6. Whole samples with fewer than 1,000 values or fewer than 4 distinct values
   are excluded and listed in `filtered/<id>/ingest_stats.json`.

The screener's note mentioned a "wave indicator WI at col 96". That does not
exist in the IMMA core: WI (core field 19, column 50) is the **wind-speed**
indicator, and column 96 is CH (high cloud type). The IMMA wave-method
information is attachment-5 WMI (used above), and the code-conversion flags
are attachment-1 WX/SX.

## Special codes (kept as stored)

- WP 99 is defined in IMMA as a confused sea. The R3.0 doc says it is "not in
  use in R3.0", yet it occurs (13 times in the 1999-07 head, 27 in 2007-07).
  It is kept.
- WH/SH: the format range is 0-99. Rare implausible codes (e.g. 83, 92, 99,
  mostly from decks 128, 888, 926) are source content and are kept unchanged.
  In the realized output, WH=99 occurs 4,385 times and SH=99 3,207 times out of
  7.7 M and 5.6 M values. No QC trimming is applied. The only exception is the
  deck-732 placeholder 67 (filter 4).
- Code 0 means calm or no waves for heights, and calm or period not determined
  for WP.

## Homogeneity notes

- All kept values are human visual estimates from ships, on one lattice per
  series: 0.5 m steps for WH/SH and 1 s steps for WP. `verify.sh` prints early
  (1968-1983) vs late (1984-1999) code histograms. On the probe heads, WH is
  1:31.7%/31.7%, 2:25.2%/24.0%, 3:14.4%/15.4%. SH code 0 is more frequent early
  (15.7% vs 7.0%), which reflects reporting practice, not a different lattice.
- WH and SH share units but describe different processes: local wind sea
  versus remote swell, which has a heavier tail and its mode at 2-3 rather
  than 1. If the Strict v2 gate flags them as sibling clones, drop SH and keep
  WH and WP.
- Stored record order interleaves many ships (it follows source deck/time
  order), so each sample is a near-i.i.d. stream of small codes. That is the
  natural record of the archive, and no re-sorting is done.

## Realized output (build 2026-12-25)

- 165 samples (55 monthly files x 3 series), 18,767,179 bytes in total.
- WH: 7,687,015 values. SH: 5,588,119. WP: 5,492,045.
- Per sample: 68k-188k (WH), 47k-140k (SH), 7k-200k (WP). WP is small in the
  1968-1970 files because most periods there are WX=1 code conversions, which
  are dropped.
- Records: 18,060,684 in total, 10,381,635 kept as ship. Dropped: 7,666,884 for
  non-ship PT, 12,102 for blank PT, 63 for WMI-measured waves, 0 for missing
  attachment 1. Secondary lines: 22,053,452.
- 1,474,052 WP values were dropped as WX=1 code conversions. The WP value set
  is 0-30 plus 99.

## Outputs

- `samples/<id>/<series_id>/<YYYY-MM>.bin`: raw uint8.
- `index/<id>/samples.jsonl`: the standard fields plus `source_file`,
  `year_month`, `min`, `max`, `distinct_values`, `sha256`.
- `filtered/<id>/ingest_stats.json`: per-file line/record/drop counters, PT
  and WMI tallies, excluded samples, and value histograms.

`verify.sh` checks `SHA256SUMS`, then re-derives every sample with a separate
decoder (raw zlib with multi-member support, a fixed attachment-length table
with ATTL cross-check, and str-based fields). It compares every byte, index
field and ingest counter, checks the manifest totals, and rejects constant,
duplicate or below-floor series.
