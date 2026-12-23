# CDSN Streckeisen STS-1V long-period vertical (LHZ) gain-ranged words, uint16

Station-days of the long-period vertical channel of the **China Digital
Seismograph Network** (CDSN), FDSN network **CD** (network years 1986-2001, DOI
10.7914/SN/CD), operated by the USGS Albuquerque Seismological Laboratory
(ASL). EarthScope (formerly IRIS DMC) serves it through the FDSN web services.

- Channel `LHZ`, blank location, 1 sample/s.
- Only epochs recorded with the **Streckeisen STS-1V** seismometer are used
  (9 stations). These epochs span 1986-2001; the accepted days span
  1986-08-03 .. 2000-06-01.
- Values are the **native CDSN gain-ranged sample words** (SEED data encoding
  16), stored as they were archived and only byte-swapped to little-endian
  uint16. They are not decoded.
- One sample is one complete UTC station-day: exactly 86,400 words
  (172,800 bytes).

## Word layout

SEED data encoding 16, "CDSN 16-bit gain ranged":

| Bits | Field | Meaning |
|------|-------|---------|
| 15-14 | gain code g (0..3) | multiplier (1, 4, 16, 128)[g] |
| 13-0 | mantissa m | offset binary around 8191 |

The physical digitizer count is `(m - 8191) * multiplier`. Decoded counts
reach about ±1.05M and would need int32. The recipe emits the 16-bit word,
which is the native archived sample (cf. companded PCM). It only uses decoded
counts for policy checks and index statistics.

What the words look like (2026-12-22 pilot: 18 plan-style days plus three
hand-picked days, 14 of them complete): quiet days stay
**entirely in gain code 0**, so they are 14-bit offset-binary seismograms with
words of about 0x1000..0x2FFF centred near 8191. The digitizer moves to codes
1-3 only when |count| exceeds the 14-bit range, i.e. during large
earthquakes. On BJI 1990-06-20 (M7.4 Iran teleseism), 7% of the words are in
codes 1-3 and 22 are the rail word 0xFFFF. MDJ 1989-05-31 has 56 words in
code 1. The scout card claimed gain switching "even on quiet days"; the pilot
does not support this. 10 of the 13 accepted pilot days (hand-picked ones
included) were pure gain-0. In the full build, however, **313 of the 677 days
(46%) use gain codes 1-3** (133 days use one extra code, 84 two, 96 all
three). Totals are 58,219,487 / 166,262 / 55,561 / 51,490 words in codes 0/1/2/3.
59 days contain rail words (20,801 rail words, 9,476 of them 0xFFFF).
Gain-band structure is therefore sparse within a day (about 0.47% of all
words) but frequent across days. The extreme day is
LSA 1994-10-04 (Kuril M8.3): 25% of its words are in codes 1-3.

## Scope

`plan.tsv` pins 1,152 station-days, 128 per station. It was resolved once, on
2026-12-22, by `discover.sh` / `scripts/discover.py`:

1. From the CD channel inventory, keep the LHZ epochs whose sensor is exactly
   `Streckeisen STS-1V Seismometer` (0.04 Hz, M, 1 sps).
2. Split each station's span of full days into 128 strata and pick one
   crc32-derived day per stratum.

No presence probe is made. The FDSN availability service is retired (HTTP
404), and every dataselect request takes about 2.5 s whatever its size, so a
10-minute probe would cost as much time as fetching the whole ~180 KB day.
`download.sh` fetches every plan day (HTTP 404 = no data). `build.sh` keeps
the days that pass the policy.

| Station | STS-1V LHZ epoch(s) | Plan days |
|---------|---------------------|-----------|
| BJI | 1986-07-23 .. 1993-06-06 | 128 |
| ENH | 1986-12-18 .. 1997-09-09 | 128 |
| HIA | 1986-07-20 .. 1994-12-04 | 128 |
| KMI | 1986-06-08 .. 1996-04-17 | 128 |
| LSA | 1991-11-29 .. 1995-07-24 | 128 |
| MDJ | 1986-10-18 .. 1988-02-23, 1989-04-10 .. 1989-10-24, 1991-05-17 .. 1996-11-08 | 128 |
| QIZ | 1992-05-18 .. 2001-02-18 | 128 |
| SSE | 1986-06-28 .. 1996-09-15 | 128 |
| WMQ | 1986-09-06 .. 1995-09-17 | 128 |

The full STS-1V population is about 27,000 station-days (~4.7 GB of words).
That exceeds the 1 GB primary cap, so it is sampled evenly in time per
station rather than taken whole.

**Pilot estimate (18 plan-style days, 2026-12-22):** 16 were present, 11 were
complete and 10 were accepted. 5 had gaps (338-3,608 s; three different
stations lost exactly 338 s), and 1 complete day had a stuck LSB. The estimate was
roughly 550-700 samples (~95-120 MB) from ~175 MB of downloads.

**Realized (2026-12-22 repair rebuild, same downloads):** 160,681,802 bytes
downloaded, 908 of 1,152 plan days present, **677 accepted**: 58,492,800
words, 116,985,600 bytes, accepted days 1986-08-03 .. 2000-06-01 (the
inventory epochs run to 2001; no QIZ plan day after 2000-06 passed).

| Station | Accepted days |
|---------|---------------|
| BJI | 112 |
| ENH | 32 |
| HIA | 86 |
| KMI | 107 |
| LSA | 102 |
| MDJ | 56 |
| QIZ | 81 |
| SSE | 47 |
| WMQ | 54 |

Skips: 244 no data, 105 gap, 24 short, 1 long, 4 overlap, 89 stuck bit
(WMQ 52, MDJ 31, BJI 2, HIA 2, KMI 2), 3 flat fill, 4 noisy steps, 1 format
mismatch. ENH and SSE are thinner because many of their plan days are absent
from the archive, not because of the policy. MDJ and WMQ are thinner because
their digitizers often had a stuck low mantissa bit (see Exclusions). `pinned_mseed.tsv` pins the bytes and sha256 of all 1,152 plan
downloads (empty files for no-data days).

## Exclusions (homogeneity)

- **BJI 1993-06-09 .. 1994-04-15**, listed as `Streckeisen STS-1V/VBB`. It
  has a different response: scale 4.0265E9 at 0.02 Hz in M/S, against
  1.8-2.06E9 at 0.04 Hz in M for the STS-1V epochs.
- **LZH**, whose LHZ is a Geotech KS-36000 borehole seismometer.
- Horizontals, the BH/SH/VH channels, and any day containing a record that is
  not encoding 16. No Steim or int16 record is ever mixed in.
- **Stuck-bit days.** A stuck mantissa bit puts the words on a different tick
  lattice. The day is split into 144 consecutive, non-overlapping 600-word
  windows (`STUCK_WINDOW = 600`, 10 minutes). If any of mantissa bits 0-3
  takes only one value within any window, the whole day is skipped
  (`stuck_bit_<k>`). On WMQ 1988-06-26 every word is even. An earlier
  whole-day test (bit constant over all 86,400 words) missed days where only
  a few words broke the pattern. Example: on WMQ 1988-08-27, bit 0 is 0 in
  86,399 of 86,400 words; the single odd word is 0x20b7 at index 21075.
  Others: MDJ 1996-07-01 (bit 0 = 1 except 5 words) and WMQ 1987-04-16
  (bit 1 = 0 except 1 word). The windowed rule skips 89 plan days, 58 more
  than the whole-day rule.

The per-station inventory scales differ slightly (1.8E9 .. 2.06E9 counts/m),
which is ordinary per-instrument calibration of the same sensor model and
digitizer.

## Decode and policy

`scripts/mseed.py` is the DW recipe's pure-stdlib miniSEED 2 reader with the
DWWSSN decoder replaced by a raw encoding-16 word reader (`>H`, no decoding).
`scripts/selftest_mseed.py` checks it before every validate, build and verify
run, using an independent synthetic encoder:

- words bit-packed from (gain, mantissa), including 0x0000, 0x1FFF, 0xC000
  and 0xFFFF;
- the decoded-count formula;
- both byte orders;
- blockette 1001;
- dedup, gap, overlap and conflict handling;
- rejection of foreign encodings 1, 10, 11 and 32.

`verify.sh` also re-reads every day with a second, minimal fixed-layout
decoder that does not use `mseed.py`.

A station-day is emitted only if all of these hold:

- **Stream:** every record is `CD.<sta>..LHZ` and overlaps the requested day.
  Anything else is fatal. Records starting before 00:00 or at the next
  midnight are dropped, because dataselect returns whole overlapping records.
- **Format:** every record is blockette-1000 encoding 16, word order 1,
  4096 bytes, 1 sps. One mismatching record skips the whole day.
- **Chain:** sorted by start, exact duplicates dropped, each record starting
  within 1 sample of the previous record's nominal end, and **exactly 86,400
  words**. The archive packs each day into midnight-aligned records of 1,984
  words.
- **Fill:** runs of 60 or more identical words cover at most 1% of the day.
  On the pilot the longest run was 10 words.
- **Clipping:** at most 5% of the words are the gain-3 rails 0xFFFF/0xC000.
  These words are kept and counted (`clip_count`, `word_65535_count`).
- **Constant:** the most frequent word covers at most 50% of the day, and the
  day has at least 64 distinct words.
- **Stuck bits:** none of mantissa bits 0-3 takes a single value within any
  of the 144 consecutive 600-word windows of the day. `verify.sh` applies the
  shared rule and also an independent per-window bit count.
- **Step noise:** the median absolute first difference of the decoded counts
  is at most 128. Pilot days had 2-6.

Days that fail are skipped whole and logged in
`filtered/<id>/ingest_stats.json`. Nothing is split, spliced or filled.

### Pinned checksums

Dataselect responses are dynamic and have no upstream checksum.
`download.sh` writes `mseed.sha256`. Once the first download has been
validated, `scripts/cd.py pin` writes `pinned_mseed.tsv` into the recipe
(station, day, bytes, sha256 per plan row). When that file is present,
validate, build and verify fail on any size or checksum difference.

## Breadth check

A Strict v2 gate (`zlsim.py gate`) on a 14-day pilot (10 accepted plan-style
days, the WMQ stuck-bit day, and three hand-picked complete days: BJI
1990-06-20, QIZ 2000-06-20, MDJ 1995-03-01) returned
**OK**, not a clone. The nearest family is NG7 SANS detector counts i16
(fdist 0.22). The DWWSSN i16 family (`earthscope_dw_dwwssn_lp_seismogram_i16`)
is not among the ten nearest families (all at fdist ≤ 0.31). The production
gap was -3.2%.

The earlier 735-day build was re-gated on 2026-12-22 with `zlsim.py gate`
(Strict v2): **verdict OK**, with no redundant series, sibling clones, or fill
or interleave warnings.

- Own ratio: 3.13 (top op `zl.delta_int`). Production gap: -3.7%.
- Nearest families: PacBio RS II pre-base frames u16 (fdist 0.364), MicroED
  diffraction frames u16 (0.379) and Azure LLM generated tokens u16 (0.385).
  None of them is a clone.

The 677-day repair rebuild (windowed stuck-bit rule) was re-gated on
2026-12-22: **verdict OK**, again with no redundant series, sibling clones, or
fill or interleave warnings.

- Own ratio: 3.35 (top op `zl.delta_int`). Production gap: -6.2%.
- Nearest families: MESSENGER GRS HPGe raw gamma spectra u16 (fdist 0.279 in
  the downstream mirror pool, 0.282 for the local recipe; its compressor does
  0.96-1.46% better than this family's own), then PacBio RS II pre-base frames
  u16 (0.338). The clone threshold is fdist 0.15, so none of them is a clone.
- The nearest distance dropped from 0.364 (735-day build) to 0.279. The
  gamma-spectrum family did not appear among the nearest families of the
  earlier run. Whether the cause is the removed stuck-bit days or a change in
  the comparison library was not separated. The distance is still well above
  the clone threshold.

## License

CDSN data are credited to the USGS (ASL):

- The FDSN CD page says "Operated by Albuquerque Seismological
  Laboratory/USGS (ASL), United States of America". The DataCite record of
  10.7914/SN/CD names ASL/USGS as the only creator and attaches no rights
  statement.
- The station service lists every CD station as `.UNRESTRICTED`.
- The USGS data-licensing page says federal works are "in the U.S. public
  domain, which means that anyone may use, copy, distribute, adapt, display
  and perform that work in the U.S. without permission".

`download.sh` re-fetches and checks all three. The basis is the same as for
the accepted DW recipe.

Caveat: the CDSN was a cooperative USGS / Chinese State Seismological Bureau
program, and the stations sat at Chinese observatories. No separate
host-institution terms are attached to the network, its DOI or the EarthScope
distribution.

## Access caveat

EarthScope announced that user authentication would be required for data
downloads from 2026-12-15. Anonymous dataselect still answered on 2026-12-22.
This recipe uses anonymous access only and fails loudly on HTTP 401/403.

## Scripts

- `download.sh` fetches the inventory, the station-level StationXML, the two
  license pages, and one miniSEED day per plan row (`nodata=404`), pacing
  requests by 0.3 s. It rejects non-miniSEED or wrong-stream bodies on
  arrival, then validates the whole download. It fails if fewer than 400 days
  or 8 stations pass.
- `build.sh` and `verify.sh` use local files only.
- `discover.sh` documents how `plan.tsv` was resolved. It is not part of the
  build.
