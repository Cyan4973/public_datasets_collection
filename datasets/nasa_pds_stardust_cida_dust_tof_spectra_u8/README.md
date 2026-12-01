# Stardust CIDA dust-impact time-of-flight traces (uint8)

The Cometary and Interstellar Dust Analyzer (CIDA) on NASA's Stardust spacecraft
was an impact-ionization reflectron time-of-flight (TOF) mass spectrometer.
When a dust grain hit its silver target plate, the ions produced flew
through a reflectron to a multiplier. The multiplier output (high- and
low-gain amplifiers, "straight" and "delayed" acquisition paths) and the
target-plate charge signal were digitized by an 8-bit AD converter into
8192-row event tables. This recipe collects those raw AD traces for every
science event in the two archive volumes.

- Source: NASA PDS Small Bodies Node, volumes
  - `SDCIDA_0001`, data set `SDU-C/D-CIDA-1-EDF/HK-V1.0`: cruise 1999-2004 and
    the 81P/Wild 2 flyby (2004-01-02);
  - `SDCIDA_0002`, data set `SDU-C/D-CIDA-2/3-NEXT-TEMPEL1-V1.0`: Stardust-NExT
    cruise 2005-2011 and the 9P/Tempel 1 flyby (2011-02-15).
- Files: the whole-volume tarballs `DOWNLOAD/sdcida_000{1,2}.tgz` (8.9 MB and
  51.5 MB, MD5 pinned and cross-checked against `DOWNLOAD/MD5SUM`), and
  `index/index.{tab,lbl}` of each volume. Total download: 61,237,199 bytes.
- Rights: NASA science data license (science.data.nasa.gov/about/license).
  Observational data from a NASA-led mission are CC0 unless marked otherwise.
  Stardust and Stardust-NExT are JPL-led Discovery missions, and no label,
  catalog, readme or errata file carries a restrictive notice. Also cited: the
  NASA SMD scientific information policy. The CIDA hardware is German-built
  (Kissel, MPE), but the archive is NASA PDS. Cite both data set citations in
  `manifest.toml`.

## Selection

Science events only: index `TARGET_NAME` `81P/WILD 2 (1978 A2)`,
`INTERSTELLAR PARTICLES` (CIDA-1: `DATA/EDFASCII/...`, 31 + 45 = 76 EDFs), or
`9P/TEMPEL 1 (1867 G1)`, `INTERSTELLAR PARTICLES` (NExT: `DATA/TEMPEL1/`,
`DATA/ISP/`, 80 + 37 = 117 EDFs). The 1,047 `NON SCIENCE` frames (test
frames, reboots, electronic noise, per the dataset.cat), calibration and
housekeeping tables are excluded. Each product's label `TARGET_NAME` must
equal the index value. Note that, per the dataset.cat, science events "may or
may not contain spectra resulting from actual particle hits". They are the
archive's science set, not a curated list of confirmed impacts.

## Source format

Each EDF is a PDS3 product with an attached label and three ASCII tables
(header, geometry, event). The event table is located through the 1-based
`^EVENT_TABLE = n<BYTES>` pointer and holds 8192 CRLF rows:

- CIDA-1: `ROW_BYTES = 17`, 4 `ASCII_INTEGER` I3 columns `HIGH_DIRECT`,
  `HIGH_DELAYED`, `LOW_DIRECT`, `LOW_DELAYED` ("AD-data", `MISSING_CONSTANT
  -1`). The "DIRECT" columns are the hardware "straight" channels (header
  fields `HI_SENS_STRAIGHT`, `LO_SENS_STRAIGHT`).
- NExT: `ROW_BYTES = 92`, 5 AD columns `TARGET`, `HIGH_STRAIGHT`,
  `HIGH_DELAYED`, `LOW_STRAIGHT`, `LOW_DELAYED`, then derived picocoulomb
  `ASCII_REAL` charge columns, a saturation flag and an approximate mass
  estimate. The derived columns are not used.

## Samples and channel policy

One sample = one (event, channel type) trace, file
`<series>/<volume>_<product_id>.bin`, one byte per AD code, values unchanged.
Five primary series, kept separate because baselines and roles differ (high
and low gain sit near 15 DN, the target near 120-220 DN):

| series | CIDA-1 source | NExT source | length |
|---|---|---|---|
| `cida_high_straight_u8` | HIGH_DIRECT | HIGH_STRAIGHT | 8192 |
| `cida_high_delayed_u8` | HIGH_DELAYED | HIGH_DELAYED | 8192 |
| `cida_low_straight_u8` | LOW_DIRECT (rows 4096-8191 if carrier) | LOW_STRAIGHT (idem) | 8192 or 4096 |
| `cida_low_delayed_u8` | LOW_DELAYED (rows 4096-8191 if carrier) | LOW_DELAYED (idem) | 8192 or 4096 |
| `cida_target_u8` | rows 0-4095 of the carrier low column | TARGET rows 0-4095 | 4096 |

The target signal. The NExT `cida_event.fmt` states that the target AD data
"have been removed from the first 4096 rows of either the LOW_DELAYED COLUMN
or the LOW_STRAIGHT COLUMN and replaced with the MISSING_CONSTANT (-1)" and
put into `TARGET`, whose last 4096 rows are always -1 (half rate). CIDA-1 was
archived before that convention, so its carrier column still holds both. The
CIDA-1 header field `FDAQ_TARGET` ("target signal enabled on low delayed
channel") flags them. Probes confirmed it: with all four channels active
(1999-2001 cruise) LOW_DELAYED rows 0-4095 sit at 124-216 DN and rows
4096-8191 at 15-30 DN. In the single-board encounter configuration (delayed
channels off), the same pattern is in LOW_DIRECT. The recipe applies the
NExT split to CIDA-1 when `FDAQ_TARGET = 1`:

- carrier = LOW_DELAYED if active, else LOW_DIRECT;
- the split is kept only if the carrier's rows 0-4095 have a median of at
  least 30 DN. The threshold is calibrated on the NExT archive's own split:
  separated TARGET halves have medians of 34-230 DN, and the non-carrier
  low-gain rows 0-4095 have medians of at most 16 DN. `verify.sh` fails if
  that separation ever breaks. On the realized build the check passes for
  all 76 CIDA-1 events. Three 2001-2004 events have carrier halves at only
  33-57 DN, against 15-16 DN for low gain. An earlier 64 DN threshold
  wrongly dropped them. Otherwise neither half of that column is emitted (counter
  `cida1_split_check_failed`);
- on NExT the same carrier rule is evaluated against the archive's own split.
  `verify.sh` fails on any disagreement (`rule_mismatch`).

Missing values (-1) and dropped traces:

- whole-column -1 (NExT) or a constant column (CIDA-1 zeros) means the channel
  was off, and the trace is skipped;
- -1 is removed only as the documented 4096-row blocks: TARGET rows
  4096-8191, and rows 0-4095 of the NExT low column the target was moved out
  of. Any other -1 pattern drops that trace (counted). -1 is never written as
  255;
- values outside -1..255, a row count other than 8192, or a table length
  other than 8192 x ROW_BYTES are fatal;
- traces whose most common value exceeds 95% of values (near-dead channels)
  are dropped (counted).

`samples.jsonl` records, per sample: volume, tar member, product id, target
name, ion mode, start time, source column, source row range, `FDAQ_TARGET`,
min, max, distinct values, mode value and mode share.
`filtered/<id>/build_summary.json` holds every policy counter and per-series
totals.

## Expected character

These are baseline-dominated traces with sharp ion peaks. Probe statistics:
mode share 0.04-0.80 per trace (the high-gain baseline at 15-16 DN dominates
quiet traces), 26-170 distinct values. Scope is small by nature: 193 events,
4,612,096 bytes of primary output in 755 samples (realized:
high_straight 138, high_delayed 144, low_straight 138, low_delayed 142,
target 193). The instrument returned only these science
frames.

## Verification

`verify.sh` (scripts/verify.py) re-reads the tarballs in random-access mode,
parses labels line by line, slices the AD fields with `START_BYTE`/`BYTES`
from each directory's `cida_event.fmt` (instead of comma splitting), checks
CRLF at every `ROW_BYTES` boundary, re-applies the policy and byte-compares
every sample. It also checks SHA-256, min/max, non-constancy, the exact
sample set, the manifest totals per series and the repository floors.

`scripts/cida.py selftest` (run by build.sh) exercises the label parser,
the 1-based pointer, both carrier configurations, the split-check fallback,
NExT -1 handling and the fatal paths on synthetic products.
