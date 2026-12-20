# MSL Curiosity SAM gas-chromatograph raw TCD chromatograms (GC1, uint16)

Raw Level-0 thermal-conductivity-detector (TCD) traces of the gas chromatograph
(GC) in the Sample Analysis at Mars (SAM) suite on the Curiosity rover. Each
sample is one complete GC run (one SAM experiment): the gain-1 TCD ADC count
(column `GC1`) of every record of the `gc__rawxxxx` table, in file order, as
little-endian `uint16`.

- Source: NASA PDS Geosciences Node, PDS3 data set `MSL-M-SAM-2-RDR-L0-V1.0`
  (volume `mslsam_1xxx`, bundle `urn:nasa:pds:msl_sam`),
  <https://pds-geosciences.wustl.edu/msl/msl-m-sam-2-rdr-l0-v1/mslsam_1xxx/data/>
- License: NASA PDS public data under the NASA SMD open-data policy
  (<https://science.nasa.gov/researchers/science-data/science-information-policy/>):
  "It is Science Mission Directorate (SMD) policy, consistent with NASA and
  Federal policies, that information produced from SMD-funded scientific
  research activities be made publicly available." US Government work, no use
  restrictions; cite the data set (see `manifest.toml`).

## Scope

`collection_data_level0_inventory.csv` lists 65 `gc__rawxxxx` products
(EIDs 25033-25830, sols 88-4802; 51 pyrolysis `spyr`, 13 derivatization
`sder`, 1 calibration `csol`). All 65 are pinned in `sources.tsv`
(`discover.sh`, metadata only), with the file stem and version suffix taken
from the `eidNNNNN/level0/` listing (`_2` for older runs, `_1` for the five
newest), label SHA-256, and table size.

- 9 runs on GC column 1 have the label description
  `"No trap, no TCD, MXT20 (C5-C15 organics)"`. Their tables are not fetched
  (`fetch_tab=0`) because no TCD signal was recorded (probe windows: GC1 all 0,
  TCD OFFSET 4095).
- The other 56 tables (459.7 MB of ASCII) are fetched. A fixed quality rule
  drops a run when one GC1 value covers more than 50% of its records or it has
  fewer than 64 distinct values. 4 x 1,000-record probe windows per run show
  that about 19 of the 56 are dead even though their label says "TCD on": GC1
  is all zero with TCD OFFSET 4095 in most runs after sol ~1650 on columns 4
  and 6 and the later column-2 runs, or it is pinned at 65535 (e.g. EIDs 25708 and 25746).
  The drops are listed in `filtered/<id>/build_summary.json`.
- Realized build (2026-12-20): 37 live runs (GC column 5 MXT-CLP 29,
  column 2 MXT5 5, column 4 ChirasilDex 3), 5,786,290 values, 11,572,580
  bytes, median 140,550 values per run, range 0..65535. 19 runs dropped by
  the rule: 14 are essentially all zero (dominant fraction >= 0.99). 5 are
  partly live but mostly dead: EID 25242 (84% zero), 25282 (59% at 65535),
  25708 (95% at 65535), 25746 (58% zero), 25811 (79% zero). Those five are
  dropped by the fixed rule, not by hand.
- EIDs 25663 and 25673 each hold two GC segments in one table (the SCLK time
  steps backwards once and the 0.1 s / 1 s step counts are doubled). Each is
  one upstream product, so each stays one sample.

## Conversion

Tables are PDS3 fixed-length ASCII: a 46-byte header record
`TIME, GC1, GC2, GC3, "TCD OFFSET"` then `FILE_RECORDS - 1` CRLF records of
46 bytes. GC1 is bytes 15-19 (`ASCII_INTEGER`, "Raw Gain 1 TCD signal").
Each token is parsed as a decimal integer, required to be within 0..65535,
and written unchanged as little-endian `uint16`. There is no scaling, offset
removal, or gain merging. Saturated values (65535) and the zero counts at the
start and end of each run are real readings and are kept.

Sampling cadence: the SCLK `TIME` column steps mostly by 0.01 s (100 Hz), with
about 1,290 steps of 0.1 s (the first ~1,290 records) and up to ~59 steps of
1 s per run, as recorded upstream. The records are kept in file order with no
resampling. Per-run step counts are in the index (`cadence_steps`).

Not emitted:
- `GC2` and `GC3` carry the same signal at about x10 and x100 gain
  (probe: GC2/GC1 ~10.5, GC3/GC2 ~9.9) and saturate often, so they would be
  redundant sibling series.
- `TCD OFFSET` is a slowly varying offset setting, and `TIME` is the
  timestamp. Neither is a primary quantity, and no auxiliary series is
  emitted.

## Homogeneity

One instrument (the SAM GC TCD), one quantity (raw ADC counts), one gain
stage, one tick lattice (integer counts). Runs differ by GC column and
experiment type, but the TCD measurement process and units are the same. The
baselines sit at a few hundred counts, with peaks from eluting compounds and
from the column temperature program.

## Relation to existing recipes

`nasa_pds_msl_sam_tls_laser_scans_i16` uses the same PDS bundle and
directories, but different products: the `*_tls_<gas>_<nnn>` TLS laser
absorption scans (1024-point int16 laser sweeps). This recipe reads only the
`*_gc__rawxxxx` products, which hold a different instrument and quantity (a GC
detector time trace). No file is shared. `novelty.py --terms chromatograph
chromatogram tcd msl_sam` finds no local, ledger, or downstream GC family. The
only term hit downstream is `sanger_processed_dye_trace_i16` (DNA-sequencing
capillary-electrophoresis fluorescence), which is a different modality.

`zlsim.py gate` (Strict v2, 2026-12-20): verdict STRONG, not redundant, no
sibling clones, no fill or interleave warnings. Own-trained ratio 5.85 (top op
`zl.delta_int`), production geomean 5.79. Nearest neighbours by feature
distance: `adsc_q315r_sn914_diffraction_frame_u16` (fdist 0.447, d_bf 0.65),
`isd_temp` (0.483, d_bf 0.37), `smp_s36m_force_counts_i16` (0.494), all far
above the 0.15 redundancy threshold.

## Validation

- `download.sh` validates the source plan, inventory membership, label
  SHA-256 and keywords, table size (= FILE_RECORDS x 46, which rejects
  truncation), the exact header, and every record's layout and GC1 range.
  Any defect is fatal.
- `verify.sh` re-parses every table with an independent parser, re-applies
  the quality rule, compares every sample value, index row and manifest
  total, and checks the repository floors.

Scripts: `discover.sh` (metadata only), `download.sh`, `build.sh`,
`verify.sh`, plus `scripts/samgc.py` (shared by download and build),
`scripts/build_gc.py`, and `scripts/verify_gc.py`. All support `DATA_DIR`
and log to `$DATA_DIR/logs/nasa_pds_msl_sam_gc_tcd_raw_chromatogram_u16/`.
