# nasa_pds_lro_crater_pha_events_u16

LRO CRaTER (Cosmic Ray Telescope for the Effects of Radiation) Level-0 primary
science. Each sample holds the per-event pulse-height analyser (PHA) amplitudes
of the six silicon detectors D1..D6. They are native 12-bit ADC codes, widened
losslessly to little-endian uint16, event-major `[N_events x 6]`.

## Source

- Collection: `LRO-L-CRAT-2-EDR-RAWDATA-V1.0`, NASA PDS PPI node (UCLA),
  <https://pds-ppi.igpp.ucla.edu/data/LRO-L-CRAT-2-EDR-RAWDATA-V1.0/>, with
  anonymous HTTPS access and HTTP Range support.
- Product: `DATA/<YYYY>/<YYYYDDD>/CRAT_L0_PRI_<YYYYDDD>_V01.DAT`, one per UTC
  day, 18-54 MB. 2012 days live under `DATA/2013/2012/`. On 2026-11-30 there
  are 6,273 labeled days, from 2009-180 to 2026-273. 183 `_V02.DAT` files
  from 2023-274 onward have no PDS label and sit next to labeled V01 products.
  They are ignored.
- Format, from `CRAT_L0_PRI_*.LBL`, `LABEL/CRAT_L0_PRI.FMT`, `CRAT_L0_HDR.FMT`
  and `LROHDR.FMT`:
  - A 64-byte LRO header comes first: FILEID = 200, then FILENAME.
  - Variable-length CCSDS packets follow, with byte length = 7 + the u16
    big-endian value at packet offset 4.
  - Each packet starts with a 12-byte primary and secondary header: APID 120,
    TIME, TESTFLAG, SERIALNUMBER.
  - Up to 48 EVENT items of 9 bytes follow. Each event is exactly six
    12-bit `MSB_UNSIGNED_INTEGER` bit columns, `EVENTAMP1..6` at START_BIT
    1, 13, 25, 37, 49 and 61 (MIN 0, MAX 4095). 6 x 12 = 72 bits = 9 bytes,
    so there are no reserved or padding bits.
- License: NASA SMD open scientific data policy (see `manifest.toml`). No
  restriction appears in the labels, FMT files or `AAREADME.TXT`. The rights
  basis is the same as for the accepted `nasa_pds_lola_rdr_spot_radius_range_i32`.

## Selection (bounded subset)

The full archive is about 250 GB of L0 primary science. The Level-1 ASCII
`.TAB` files hold the same amplitudes at about 537 MB/day and are not used.
The recipe takes:

1. **Days.** `discover.sh` and `scripts/select_days.py` do the selection,
   with the result pinned in `days.tsv`.
   - Candidates are the labeled V01 day products listed in the volume
     inventory `CHECKSUMS.TXT`.
   - A UTC day is dropped when any non-nominal state in
     `DOCUMENT/MODE_CHANGES.TAB` touches it. These states are power-off and
     power-on, the POST self test, stand-alone LLD sweeps, internal pulser
     sweeps, the 2010 HV-bias-off anomaly, elevated or extreme rate modes
     (coincidence-only triggering, raised thin LLD), and the 2012 off-nominal
     LLD = 72 periods. Excluding them keeps one trigger configuration and one
     generation process. 6,019 days remain eligible.
   - 48 days are evenly spaced by index over the eligible list, from
     2009-242 to 2026-209, so they span a full solar cycle and a half.
2. **Prefix.** Each sample is the first 5,000,000 bytes of its day product,
   one fixed length for every day, with no full days mixed in. Products start
   at 00:00 UTC and are time-ordered, so a prefix is one contiguous
   acquisition window. It lasts about 2.2 h at solar minimum (54 MB/day) and
   up to about 6.7 h at solar maximum (18 MB/day), i.e. at least about one
   LRO orbit. This is a bounded subset of a natural record, in the same way
   as the accepted `bam_read_mapq_u8` byte-range prefixes. The build keeps
   every complete packet. Only the single packet cut by the range end (< 444
   bytes) is dropped.

Expected download: 48 x 5,000,000 = 240,000,000 bytes, plus about 86 KB of
documentation. Expected output: about 530k events x 6 x 2 bytes, roughly
6.4 MB per day and about 310 MB in total.

## Decode and output

`scripts/crater_l0.py` is a pure-stdlib decoder; `python3 crater_l0.py` runs
its self-test on synthetic packets. The build reads each event as a 72-bit
big-endian integer and splits it MSB-first into D1..D6. Values are written
as `<u2`, in event order and detector order.

- Samples:
  `samples/nasa_pds_lro_crater_pha_events_u16/lro_crater_pha_d1_d6_u16/CRAT_L0_PRI_<day>_V01_prefix5000000_d1d6_u16.bin`
- Index: `index/nasa_pds_lro_crater_pha_events_u16/samples.jsonl`. Besides
  the standard fields, it records `sample_shape`, `sha256`, min and max,
  packets, events, the dropped tail bytes, the window length and the source
  URL.
- Stats: `filtered/nasa_pds_lro_crater_pha_events_u16/ingest_stats.json`,
  with per day and per detector max, mean, zero fraction and fraction above
  255.

## Validation

- **`download.sh`**
  - Requires HTTP 206 and a `Content-Range` total equal to the pinned full
    size, which detects re-versioned products.
  - Requires an exact prefix length.
  - Checks the LRO header FILEID and FILENAME.
  - Checks every complete packet: APID 120, CCSDS version, type and flags,
    TESTFLAG = 0, serial 2, zero reserved bits, length 12..444, a body that
    is a multiple of 9, and non-decreasing in-span time.
  - Requires at least 100k events.
- **`build.sh`** repeats the structural checks.
- **`verify.sh`**
  - Uses `scripts/verify.py`, an independent packet walker and nibble-based
    12-bit unpacker that does not import the build decoder.
  - Compares every sample byte-for-byte with its own re-decode.
  - Checks sha256, sizes, counts, the 12-bit range, min and max, that no
    detector is constant, a zero fraction of at most 0.9, that the upper
    12-bit range is used, and that the manifest totals match.

## Value distribution (hollow-width and zero-dominance note)

The native distribution is heavy-tailed and zero-rich. In most events only
some detectors register a deposit; the others read 0 or a few counts.
Probes of 128 KB prefixes (about 14k events each) from 2009-200, 2010-100,
2013-100 and 2016-100 gave:

- **Zeros.** Overall zero fraction is 0.51-0.63.
- **Thin detectors (D1, D3, D5).** Means are 1.0-2.1 and maxima are
  303-2489. About 0.03-0.06% of values exceed 255.
- **Thick detectors (D2, D4, D6).** Means are 27-35 and every probe reaches
  the 4095 maximum. About 1.6-2.0% of values exceed 255.

Realized build (2026-11-30): 48 samples, 25,600,131 events, 153,600,786
values, 307,201,572 bytes. Every day holds 523k-536k events, and each window
lasts 2.18-6.76 h. Overall zero fraction is 0.567 (per day 0.48-0.64), and
0.974% of all values exceed 255. Per-detector ranges across the 48 days:

| detector | max over days | days reaching 4095 | mean | zero fraction | fraction > 255 |
|---|---|---|---|---|---|
| D1 thin  | 2929-4095 | 38/48 | 1.34-6.37  | 0.14-0.54 | 0.016-0.047% |
| D2 thick | 4095      | 48/48 | 26.1-100.0 | 0.37-0.64 | 1.47-15.9%  |
| D3 thin  | 3137-4095 | 45/48 | 0.83-1.46  | 0.43-0.69 | 0.012-0.042% |
| D4 thick | 4095      | 48/48 | 16.3-29.9  | 0.63-0.86 | 1.48-1.89%  |
| D5 thin  | 2400-4095 | 44/48 | 0.92-1.18  | 0.62-0.82 | 0.013-0.042% |
| D6 thick | 4095      | 48/48 | 22.0-30.5  | 0.50-0.71 | 1.43-2.38%  |

The 16-bit container is the smallest standard width that holds the native
12-bit code. Values above 255 make up a few percent of the thick-detector
channels, and every channel reaches far above 255, so an 8-bit version would
be lossy. Per-day figures are in `ingest_stats.json` and the build log.

The extremes of D1 mean (6.37), D2 mean (100.0) and D2 fraction > 255
(15.9%) all come from a single day, 2024-286 (2024-10-12), whose window is
also the shortest (2.18 h). This fits the solar energetic particle activity
of early October 2024: low-energy protons stop in the front D1/D2 pair, and
on that day D4 mean falls to its minimum of 16.3. The mode table lists no
rate-mode change for that day, so it is kept as natural variation (see
Caveats). Without that day, D2 mean is 26.1-41.9 and D2 fraction > 255 is
at most 4.4%. D4 and D6 fractions > 255 are then at most 1.9%, and D1 mean
is at most 2.74.

## Homogeneity

The family has one instrument (CRaTER flight unit serial 2), one product
type, one 12-bit PHA lattice and one nominal trigger configuration. The LLD
is 71 throughout because the LLD-72 and rate-mode days are excluded. Event
rate and composition vary with the solar cycle (fewer galactic cosmic rays at
solar maximum), but unit, scale and generation process do not change. Thin
and thick detectors have different gains and stay interleaved inside the
natural 6-amplitude event record; days are not split by detector.

## Caveats

- The days are chosen to be nominal for the whole UTC day, so solar particle
  events that did not trigger a rate-mode change can still appear. They are
  natural variation within the same trigger configuration.
- `days.tsv` pins the 2026-11-30 inventory. If PDS re-versions a product, the
  size check in `download.sh` fails and `discover.sh` must be rerun.
