# cloudnet_lindenberg_fd12p_visibility_mor_u16

The 1-minute meteorological optical range (MOR) of the DWD Vaisala FD12P
present-weather sensor at Lindenberg (MOL-RAO), 2004-2014. MOR is forward-scatter
horizontal visibility in integer metres, with an instrument ceiling of 50,000 m.
The source is the ACTRIS Cloudnet raw-files archive (`instrument=fd12`), under CC BY 4.0.

One sample = one UTC day (`PWyymmdd.DAT`): the day's valid 1-minute MOR values
in time order, as little-endian `uint16`.

## Source

- Listing: `https://cloudnet.fmi.fi/api/raw-files?instrument=fd12`. On 2026-12-20 it
  held 3,926 records (470,957,758 B) from one instrument, `DWD FD12P` (uuid
  `fcb1c89a-...`, PID `https://hdl.handle.net/21.12132/3.fcb1c89ab4434692`,
  owner DWD).
- Files: `https://cloudnet.fmi.fi/api/download/raw/<uuid>/PWyymmdd.DAT`. The endpoint
  ignores HTTP Range, so each file is fetched whole. The median file is about 119 KB.
- `discover.sh` derives `sources.tsv`: 3,904 files of at least 60,000 B, pinned by
  uuid, size and md5. The 22 smaller files are partial days, plus one corrupted
  file (`PW060819.DAT`).
- License: docs.cloudnet.fmi.fi says "Cloudnet data is licensed under a Creative
  Commons Attribution 4.0 international licence." The accepted Cloudnet
  LD40 and CHM15k recipes rely on the same statement.

## Format

Line layouts:

```
01.07.2005   00:00:22   FD   100   48981   49903   R-   61   61   0   0.05   99.40   94      (2004-2006)
16.02.2013   00:00   FD   100   695   537   C   30   30   30   0.00   30.37   501               (2007-2014)
01.01.2007   00:00   FD   100   19869   G   19137   G   C   G   0   G ...                     (PW070101 only)
21.06.2010   00:00   FD   101   /////   /////   ///   //   ...                                 (no data)
```

The recipe emits only the 1-minute MOR, which is the token two places after `FD`. It never
emits the 10-minute running mean, the status, or the weather codes.

## Rules (build and verify agree)

- **Line:** printable ASCII; date = file date; valid time; `FD` tag at token 2;
  status `100` or `102`; MOR = 1-5 digits in 0..50,000; the 10-minute token is
  digits or `/`, followed by at least one more token. Within each day, the
  minute of day must be strictly increasing: the first line per minute stamp is
  kept, and backwards stamps are dropped.
- **Dropped, never clipped:** `/////` values, status 101 lines, corrupted
  lines, values above 50,000, and duplicate stamps. Duplicate stamps come from
  logger jitter: a repeated stamp sits next to a skipped one, so the dropped
  reading is a real neighbouring minute. In the full build there are 2,183
  such drops: 0-2 per day on 94% of days, and at most 23 on one day.
- **Day:** at least 1,000 kept values, a modal-value share below 0.80 (this
  drops clear days saturated at the 50,000 m cap), and at least 50 distinct
  values.
- **Cross-day copies:** the archive holds re-dated copies of readings. In May
  2011, `PW110508` and `PW110509` have identical MOR content, `PW110511` and
  `PW110523` are identical, and 05-08/09 also repeat runs of several hundred
  minutes from 05-07 and 05-10. The files have different md5s, because only
  the date stamps differ. Among the days that pass the per-day rules, any day
  that shares a run of 60 consecutive kept values holding at least 10 distinct
  values with another day is excluded, and so is the other day. The files do
  not show which copy is the original. A scan of the whole build found this
  cluster of 6 days and nothing else (2011-05-07/08/09/10/11/23).

`build.sh` decodes with whitespace tokens. `verify.sh` decodes again with an
anchored regex, re-applies the rules and compares the output byte for byte.
`scripts/fd12.py selftest` runs synthetic cases through both decoders.

## Realized output

3,859 samples (days from 2004-01-01 to 2014-11-16), 5,540,383 values,
11,080,766 B. The median day holds 1,440 values and the smallest 1,008. The
50,000 m cap is 9.4% of all values. The largest modal share on a single day is
0.763, and the median day's modal share is 0.018. 70 days have a cap share
above 0.5. Of the 3,904 pinned files, 45 days are excluded, each listed with
its reason in `filtered/.../ingest_stats.json`: 33 have fewer than 1,000
values, 5 have no valid values (all `/////`, June 2010), 1 has a modal share
of at least 0.80, and 6 fall under the copy rule.

## Notes

- About 2.4% of the downloaded bytes are kept: roughly 11 MB of primary data
  from about 474 MB of download. No leaner product exists.
- The data comes from a single site and instrument. The cap value 50,000 makes up
  9.4% of kept values overall, and up to 76% on clear days that are kept.
- The nearest local material is `knmi_uurgeg_hourly_visibility_vv_code_u8`.
  It holds hourly SYNOP visibility class codes (u8, categorical), not
  continuous 1-minute MOR in metres. The other Cloudnet Lindenberg recipes
  share the archive, but they are ceilometer backscatter (a different
  instrument and quantity).
