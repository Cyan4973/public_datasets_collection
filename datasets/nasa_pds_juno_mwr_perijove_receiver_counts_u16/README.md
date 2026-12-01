# nasa_pds_juno_mwr_perijove_receiver_counts_u16

These are the raw receiver counts of the Juno Microwave Radiometer (MWR) for
full-rate Jupiter perijove hours. MWR has six receivers at 0.6, 1.25, 2.6,
5.2, 10 and 22 GHz, and R1 and R2 each report a low-gain and a high-gain
count. That gives eight count columns. Seven of them are primary series.
`R5Count` (10 GHz) is not emitted because it does not fit uint16 (see below).
One sample is one hour of one column: 36,000 contiguous 100-ms integrations stored
as little-endian uint16 in source row order.

- Source: NASA PDS Atmospheres Node, PDS3 volume `jnomwr_0100V2`
  (`JNO-J-MWR-2-EDR-V2.0`, also the PDS4 bundle `urn:nasa:pds:juno_mwr`),
  <https://atmos.nmsu.edu/PDS/data/jnomwr_0100V2/>.
- License: public NASA PDS mission data under the NASA SMD open-data policy.
  The NASA science data license page gives CC0 for NASA-led mission data that
  carries no restrictive notice, and these labels carry none. The same basis
  is used by the accepted JunoCam and InSight APSS recipes. Cite Janssen et
  al. 2017, SSR 213:139, doi:10.1007/s11214-017-0349-5.
- Scope: 68 hourly products, one per perijove pass, covering PJ1 and PJ3-PJ73
  (2016-08-27 to 2025-06-08). Orbits 2, 55, 58, 68 and 72 have no full-rate
  pass in the archive. The download is 781,470,024 bytes of CSV plus about
  165 KB of labels. The realized primary output is 7 series and 475 samples
  of 36,000 values each: 17,100,000 values and 34,200,000 bytes. There are 68
  samples per series, except R1 low gain, which has 67 because one hour is
  withheld.

## Files

| file | role |
|---|---|
| `files.tsv` | pinned inventory: dir, file, orbit, pass index/size, hour position, byte size, label MD5, label ROWS, START_TIME |
| `discover.sh`, `scripts/select_files.py` | how `files.tsv` was resolved (inventory → selection rule → labels + HEAD); not run by the pipeline |
| `download.sh` | resumable curl of 68 CSV + 68 LBL; size, label-MD5 and label-keyword promotion; full semantic parse |
| `build.sh` → `scripts/mwr_edr.py build` | count columns → uint16 samples, index, ingest stats |
| `verify.sh` → `scripts/verify_mwr.py` | independent re-parse (csv module, struct.pack), byte compare, index, withheld set and manifest checks |
| `scripts/selftest_mwr.py` | synthetic end-to-end and negative-path self-test (run by all three scripts) |

## Selection

The collection inventory `DATA/collection_data_raw_inventory.csv` lists 673
hourly products with 36,000 rows (`_R36000_`). These are the hours MWR
downlinks at the full data rate, which happens in the roughly nine-hour window
around each perijove. All other hours are decimated to fewer rows, form a
different regime, and are excluded. The rule below was fixed before any count
values were examined:

1. Group the R36000 hours into passes. A pass is a run within one orbit
   number in which consecutive hours are at most 3 h apart.
2. Keep passes of 5-10 files that span at most 10 h. This leaves 68 perijove
   passes. It drops the orbit-1 multi-day full-rate campaigns (2016-218..220
   and 2016-251..253), the 14-hour orbit-2 run (2016-275), and two isolated
   single hours in orbits 34 and 35.
3. Pass k (0-based, in time order) contributes the hour at position k mod n of
   its n-hour window. Over the 68 passes this covers every position in the
   window, from the inbound edge through closest approach to the outbound
   edge.

The other 537 hours of the kept passes are left out to save download volume.
The extraction ratio is about 5%: each 11.5 MB CSV yields 576 KB of counts,
because the rest of each row is timestamps and housekeeping fields that are
mostly empty.

## Conversion

The header is checked against the label: it must be 1,275 bytes including the
CRLF, with 147 unique names. Each count column is then found by header name:
`R1_1Count`, `R1_2Count`, `R2_1Count`, `R2_2Count`, `R3Count`, `R4Count`
and `R6Count` (fields 140-145 and 147 of `MWR_EDR_V04.FMT`, all
ASCII_INTEGER). `R5Count` (field 146) is skipped. Only `pktType == 0` (science) rows are used. Every count must
match `^[0-9]{1,10}$`. Values are written unscaled as uint16.

The calibration integrations stay in the stream. The internal-load view and
the noise-diode states (`RecvrConfig` 1-9, roughly every sixth integration)
are part of how the instrument produces its data. `RecvrConfig` itself is not
emitted, and neither are timestamps or housekeeping fields. Their per-file
distributions are recorded in `filtered/<id>/ingest_stats.json`.

## Missing values and range

- Rows with `pktType != 0` are dropped and counted.
- `pktType == 0` rows with any empty count field are dropped and counted. All
  seven series drop the same rows, so they stay time-aligned.
- More than 1% dropped rows in a file is fatal.
- A data row count different from the label `ROWS` is fatal. So are a
  field-count mismatch, a non-integer count, or any size, MD5 or label
  mismatch.
- The label gives no bit depth. A (file, column) sample whose maximum exceeds
  65535 is therefore withheld, never clipped, and recorded in
  `ingest_stats.json`. More than 10% withheld samples in any series is fatal.
- In the realized build, no rows were dropped and no time gaps were counted
  in any of the 68 files. Only one sample was withheld: R1 low gain for PJ54
  (`MWR54DR2023250110000`). Its `R1_1Count` peaks at 156,099, with 285 rows
  above 65535. The other 67 R1 low-gain hours stay at or below 60,910.

### Why R5 is not a series

The EDR publishes the counts as 10-byte ASCII integers and gives no bit
depth. Over the full build, R5 counts run from 36,002 to 70,543. They exceed
65535 in 34 of the 68 hours (about 600 to 1,200 rows each, the hottest
noise-diode calibration states), and the excess grows over the mission as the
receiver gain drifts. R5 is therefore not a uint16 quantity. Withholding half
its hours would bias the series toward early orbits, and emitting it as
uint32 would make a hollow series that barely touches bit 16. It is left out.
The seven emitted columns stay within 8,922-60,910, apart from the withheld
PJ54 hour.
- Time steps outside 0.09-0.11 s are counted in the index (`time_gaps`) but
  are not fatal.
- `verify.sh` re-applies the same policy from its own parse. It rejects
  samples with fewer than 1,000 values, fewer than 32 distinct values, a
  single value covering more than 50% of rows, or zero variance. The floor
  was 100 distinct values before the build. Three hours at the edge of the
  perijove window (PJ18, PJ23, PJ71) have only 63-92 distinct values on the
  high-gain R1 and R2 paths, because those paths see mostly cold sky plus a
  few calibration levels. They still carry 3.3-4.6 bits of entropy, and no
  value covers more than 30% of rows, so they are kept.

## Homogeneity

The data come from one instrument with fixed 100-ms integrations, one product
line (EDR V02) and one data-rate regime (full-rate R36000 hours). Each series
holds a single receiver and gain path, so receivers and gains are never mixed.
Counts are dimensionless receiver output on an integer lattice.

The content varies with perijove geometry. The orbit precesses northward over
the mission, and the selection covers different positions in the perijove
window. The spin modulation and the calibration cycle are present in every
sample.

## Novelty

Before this recipe there was no Juno MWR recipe and no spacecraft
microwave-radiometer count recipe (`novelty.py`). The nearest u16 relatives
are:
- `noaa20_atms_sdr_microwave_brightness_temperature_u16`: calibrated, scaled
  brightness temperatures on an Earth scan grid;
- `nasa_pds_lro_diviner_edr_detector_counts_u16`: thermal-IR thermopile
  counts.

Juno is otherwise represented only by SPICE orbits (f64) and JunoCam (u8). One
risk remains: the smooth spin-modulated counts might come out close to
another smooth u16 detector-count family under zlsim.
