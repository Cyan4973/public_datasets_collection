# NIST mds2-2553 spectrum occupancy: raw 0.5 ms RF band power (mW), float64

Source: NIST Public Data Repository record **mds2-2553** v1.0.0, *Distributed
Sensing of Radio Spectrum Occupancy Amid COVID-19* (NIST Communications
Technology Laboratory, DOI 10.18434/mds2-2553). License: NIST public data,
https://www.nist.gov/open/license (17 U.S.C. 105, not subject to US
copyright), as declared in the PDR record and re-checked by `download.sh`.

## Material

In 2020 NIST CTL deployed swept RF spectrum-occupancy sensors at 13 staff
residences (telework sites `00`-`12`) and one hospital. Each sensor dwells on
one of 21 band centres at a time: cellular 702-888 MHz, 2.41-2.7 GHz WLAN/WPAN,
and 5.17-5.8 GHz WLAN. For each dwell window it records the average power in a
4 MHz channel over 210 consecutive 0.5 ms time bins. The 'time series' product
converts the sensor's binary output to CSV, with an offset calibration to mW
at the sensor input and **no** noise subtraction:

```
Time,Frequency,Sweep,0.195,0.1955,...,0.2995
2020-08-01 12:29:22.130000,2.46e+03,0,2.75e-05,1.38e-05,...
```

The power cells are 3-significant-digit decimals (`%.3g`). In probes they
span about 2.6e-10 to 1.1e-2 mW: a noise floor of a few 1e-9 mW, with bursts
from cellular and WLAN traffic.

## Scope and sample rule

- One sample per site = the **first member in tar order** of
  `time series/<site>.tar.gz`. Each member is one daily sensor CSV
  (`<site> <creation timestamp>.csv`), starting at a collection restart or
  after one day. 14 samples in total. Tar order is not chronological, and
  the rule is applied as stated.
- Taking more members per site would exceed the 1 GB cap. The 14 first
  members hold 96,138,000 values (769,104,000 bytes as float64), from 1.1 M values
  (site 12, a 43-minute file) to 27.6 M values (site 03, 250 MB of CSV).
  Samples are uneven and are kept whole, not sharded. Realized time spans
  (first to last row) are 0.7 to 24.0 h: only site 03's first member is a
  full day, and the others end at a collection restart. The dwell-window
  (row) rate also differs between sensors (about 1.5 rows/s at sites 03-04
  versus 0.2 rows/s at site 08). Consecutive rows are separate dwell
  windows, often at different band centres, not one contiguous stream.
- Not used: `time series denoised` (the noise-subtracted sibling),
  `histograms` and `occupancy durations` (both derived from the denoised
  product), `network profiling`, and `source-code.zip`.

## Download (byte ranges, never whole archives)

The archives total 129 GB, ranging from 10.2 MB to 20.2 GB. `download.sh`
fetches 8 MiB HTTP Range chunks from byte 0 of each archive and requires
HTTP 206 with the exact length. It appends them until
`scripts/spectrum.py check-prefix` confirms that the first member's header,
all of its `size` bytes, its zero padding and the next 512-byte tar header
decompress. The prefix length is therefore deterministic: the first multiple
of 8 MiB that suffices (realized: 8-48 MiB per site, 226.6 MB in
total). A ceiling equivalent to a 2.5x compression ratio is
enforced (the observed ratio is about 5x). Expected total: about 0.24 GB.

`pins.tsv` holds, per site:

- whole-archive size and SHA-256 (cross-checked against the live PDR record);
- first-member name and size (from the tar headers);
- realized prefix length, prefix SHA-256 and member-CSV SHA-256.

The `.sha256` sidecars cover whole archives only, so they cannot verify a
range. Integrity comes from the pinned prefix/member hashes (all 14 pinned
from the first full download on 2026-12-23; site 12 matched its earlier probe
pin) plus the
tar-header checksum and the complete-member check.

## Conversion

`build.sh` uses `zlib.decompressobj(31)` on the truncated gzip and a
hand-written ustar header parser (checksum, magic, typeflag, octal size;
GNU longname/PAX headers before the member are fatal). It reads exactly
`size` member bytes, validates the CSV header (213 columns, bin labels on
the 0.195 + 0.0005*i grid), and requires 213 fields in every row. It parses
the 210 power cells with `float()` and writes them as little-endian float64,
in file order. Time, Frequency and Sweep are validated but not emitted.
Frequency is `%.3g` text, a band label rather than an exact centre.

Missing values: blank, unparseable, NaN, infinite, zero or negative cells are
fatal (none were seen in probes), and so is any short row or incomplete
member. No upper range limit is imposed.

`verify.sh` re-derives every sample independently (tarfile stream mode,
gzip and csv.reader) and must reproduce the sample SHA-256. It then
recomputes all index statistics from the stored float64 files and applies
the same degeneracy checks as build (at least 100k values, non-constant, at
least 1,000 distinct values, adjacent repeats <= 90%, mode share <= 50%). It
also checks the manifest totals.

## Width honesty

The source is decimal text with 3 significant digits, about 10 bits of
information per value. Float64 is the faithful parse (nearest binary64). It
is not an f32 mirror: in probes, 0.0% of the values are exactly representable
as float32.

## Breadth

`zlsim.py gate` (Strict v2) on the 14 built samples (2026-12-23) gave verdict
**OK**, with no redundant series and no sibling clones. Own best ratio 8.19x
(top op `zl.tokenize_numeric_sorted`), production gap +0.2%. The nearest
features are `local:household_power_uci:power_global_active` (fdist 0.298),
then UCI wine fixed acidity (0.387) and USGS dissolved oxygen (0.400). All are
far outside the 0.05 redundancy distance. The earlier probe-sample run had
put `binance_spot_aggtrades_quantity_f64` nearest (fdist 0.349).
