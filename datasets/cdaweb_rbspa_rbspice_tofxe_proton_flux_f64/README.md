# Van Allen Probe A RBSPICE L2 TOFxE hydrogen intensity FPDU (float64)

`cdaweb_rbspa_rbspice_tofxe_proton_flux_f64` collects the native float64
directional differential proton intensity `FPDU` (counts/(MeV cm² s sr)) of
the RBSPICE time-of-flight x energy hydrogen channel on Van Allen Probe A,
Level-2 product v1.2.9. Each sample is the full `FPDU` variable of one UTC day:
`records x 6 telescopes x 14 energy channels`, little-endian float64, in C
order with the energy channel fastest. A record is one accumulation of about
0.44 s in one of 12 spin sectors.

## Source and license

- Files: NASA GSFC HelioCloud public bucket `gov-nasa-hdrl-data1`, a mirror of
  SPDF/CDAWeb `rbsp/rbspa/l2/rbspice/tofxeh/`. Access is anonymous HTTPS and
  the bucket is not requester-pays.
- License: CC0-1.0. DataCite record
  [10.48322/ydv2-ch72](https://doi.org/10.48322/ydv2-ch72), titled "Van Allen
  Probe A RBSPICE TOF x Energy Hydrogen Rates converted Level-2 data", has
  `rightsIdentifier: cc0-1.0`. The NASA Science Data license page states that
  data from NASA-led missions is CC0 unless the file carries a restrictive
  notice. The files carry none: `Rules_of_use` only points to the "RBSP Data
  Use Rules of the Road". `download.sh` re-checks both documents.

## Selection: one instrument configuration

The TOFxE sectoring and accumulation time changed several times. HTTP range
reads of `Duration`, `Sector` and `FPDU_Energy` on about 200 days from 2013
to 2016 show these eras:

| era | sectors per spin | accumulation | notes |
|---|---|---|---|
| 2013-01 .. 2013-05 | 12 | 0.434-0.452 s | another energy table (37-488 keV, checked on 2013-01-28); hour-long all-zero blocks (instrument inactive; 74% of records on 2013-01-28) |
| 2013-05 .. 2013-12 | 18 | ~0.44 s | |
| 2013-12 .. 2014-10 | 18 | 0.29-0.30 s | many days with few records (May-July 2014) |
| **2014-11-13 .. 2015-08** | **12** | **0.435-0.451 s** | **chosen**: energy table 44.7-597.6 keV |
| 2015-08 .. 2015-10 | 18 | ~0.30 s | |
| 2015-11 onward | 36 | ~0.15 s | 230-260k records/day |

Only the chosen window is collected, so every sample has the same energy
table, sector set and accumulation regime. `discover.sh` walks a 12-day grid
from 2014-11-15 to 2015-08-05 and checks each grid day with range reads:
- the Sector values must be exactly {0, 3, ..., 33};
- every Duration must lie in [0.430, 0.460] s;
- FPDU_Energy must match the pinned SHA-256;
- at most 1% of the records may carry a non-zero `FPDU_Quality` flag.

A day that fails is replaced by the next listed day that qualifies, never
reaching the next grid day. The quality screen was added after the first
build. Three pinned v1.2.9-00 days (2014-11-15, 2015-01-02, 2015-02-07) flag
every cell of every record with quality 10 (the flag's VALIDMAX), so the
record policy dropped them whole. Whole-day flagging comes in runs:
2014-11-15..16, 2015-01-02..11 and 2015-02-07..08. Four replacements:

| grid day | taken | reason |
|---|---|---|
| 2014-11-15 | 2014-11-17 | whole-day quality 10 |
| 2015-01-02 | 2015-01-12 | whole-day quality 10 through 2015-01-11 |
| 2015-02-07 | 2015-02-09 | whole-day quality 10 |
| 2015-03-15 | 2015-03-19 | Duration excursions 0.415-0.475 s on 2015-03-15..18 |

The result is 22 days, pinned with key, size, ETag and FPDU record count in
`sources.tsv`. The download is 745,120,796 bytes holding 1,290,361 FPDU
records (32,901 to 70,966 per day).

Realized build: all 22 days kept, none skipped. 76 records (0 to 21 per day)
carry a non-zero quality flag and are dropped; there are no fill, NaN,
infinite or negative values. The output is 1,290,285 records, 108,383,940
values and 867,071,520 bytes. 30.3% of the values are exact zeros (17.7% to
52.0% per day), and all-zero records make up 1.7% to 3.3% of each day. Of
75,587,343 distinct nonzero values (summed over the per-day counts), 2 are
float32-exact (one each on 2015-01-14 and 2015-02-09).

The population is the roughly 265 days of the window. A sample per day is
40-48 MB, so the 1 GB cap allows about 22 days. The cap, not the source,
limits the sample count.

## Decode and policy

The files are CDF v3 with NETWORK (big-endian) encoding, row-major layout and
an MD5 trailer. `FPDU` is CDF_DOUBLE [6,14] with per-variable GZIP: about 600
CVVR leaves per day behind a nested VXR tree. `scripts/cdfread.py` is the
HPCA recipe's reader, adapted to NETWORK encoding. Each CVVR is inflated, the
leaves are checked to cover records 0..MaxRec exactly, and each 8-byte value
is byte-reversed to little-endian with its bits unchanged.

Record policy (applied identically by `rbspice.py` and the independent
`verify_samples.py`). A record, meaning one 84-value block, is dropped whole
if it contains:
- FILLVAL (-1e31);
- a NaN, an infinity or a negative value (-0.0 is kept as zero);
- a non-zero `FPDU_Quality` flag in any of its 84 cells.

`VALIDMAX` (6e6) is a stale skeleton attribute and is not applied: 44% of the
values on 2015-03-03 exceed it, up to 2.66e9.

Day skip rules:
- more than 20% all-zero records (the instrument-inactive signature);
- more than 80% zeros;
- fewer than 1,000 distinct nonzero values;
- no record kept.

Skipped days and their reasons go to
`filtered/<id>/ingest_stats.json`.

Identity checks: the TEXT, Logical_source_description, Mission_group and
Descriptor globals, the FPDU schema and attributes, and Epoch falling on the
file's day. `Source_name`, `Logical_source` and `Logical_file_id` are not
checked. They are stale skeleton values: most RBSP-A files say "RBSP-B". The
pinned S3 key, size and ETag carry identity. The RBSP-B files of the same
days are different objects.

## Probe evidence (2015-03-03, one of the pinned days)

- 57,887 records, 4,862,508 values. No fill, NaN or negative values, and every
  quality flag is 0.
- 33.6% exact zeros. 2.6% of records are all-zero, spread through the day
  (hourly zero share 0.15-0.43).
- Nonzero values run from 1.23e5 to 2.66e9. There are 3,230,710 distinct
  nonzero values, and none is float32-exact, so the data is not widened
  float32. The low 29 mantissa bits are never all zero.
- The values are count-derived but not on a lattice. `FPDU x Duration` per
  channel starts at about one count's worth (e.g. channel 5: 104,311,
  104,984, 105,099, ...) and varies continuously, because the producer
  applies per-record corrections.
- Spectra are smooth along the fastest axis. A typical block falls from
  1.9e8 (channel 1) to 6.6e5 (channel 12) per telescope. Channel 0 and
  channels 11-13 are zero 40-95% of the time, channels 1-6 about 3%.
- zlib level 6 compresses the little-endian sample 1.54x.

Expected nearest neighbours (Strict v2): `cdaweb_mms1_hpca_brst_hplus_flux_f64`
(MMS HPCA H+ flux, also a zero-inflated full-mantissa float64 count-derived
flux, but 16x63 blocks at 1.4 eV-37.6 keV and about 60% zeros) and
`rbsp_ect_rept_l3_pitch_angle_electron_flux_f64` (same spacecraft, but REPT
relativistic electrons, L3 pitch-angle binned).

## Files

- `discover.sh`, `scripts/discover.py`: author-time selection. Not used by
  download, build or verify.
- `download.sh`: license checks, liveness check, then resumable curl per
  pinned key, with size, ETag and `rbspice.py validate` checks; removes CDF
  files of earlier `sources.tsv` revisions from its own download directory.
- `build.sh`: `scripts/rbspice.py build`.
- `verify.sh`: `scripts/verify_samples.py`, an independent CDF walk with a
  byte compare, index and statistics recomputation, degeneracy checks and
  manifest totals.
- `scripts/selftest.py`: synthetic NETWORK-encoded CDFs exercising both
  decoders, the schema and configuration negatives, and the policy. It runs
  first in download, build and verify.
