# PANGAEA SIMBA ice mass-balance buoy thermistor-chain temperatures (int16, 1/16 degC)

**Material.** SAMS SIMBA-type autonomous sea-ice mass-balance buoys hang a
vertical chain of digital thermistors (DS28EA00-type, 12-bit, 0.0625 degC
LSB, usually 2 cm spacing, 120-260 sensors) through the air, snow, sea ice and
upper ocean, and record a full chain profile, usually every 6 h. PANGAEA
publishes one "Temperature measurements from ..." table per buoy deployment
(AWI meereisportal 2012-2022 Arctic and Weddell Sea buoys, MOSAiC 2019-2020,
Chinese PRIC landfast-ice buoys in Prydz Bay (DS20xx, ZS20xx), and NPI
buoys). All are CC-BY-4.0.

**Scope.** All 96 datasets whose titles match exactly
`Temperature measurements from SIMBA-type sea ice mass balance buoy <name>` or
`Temperature measurements from the sea ice mass balance SIMBA <name>`, found
through the PANGAEA search JSON on 2026-12-16 (`discover.sh`) and pinned by
DOI in `datasets.tsv`. Excluded: heating-induced temperature-difference
datasets (a different quantity: the DTC 26 "after the heating cycle" tables
and the parent "Temperature and heating-induced temperature difference"
bundles), the 2025 CONTRASTS derived snow/ice products, and radiation station
2019R9. Download is about 141.5 MB of text (all 96 files).

**Lattice exclusion (found at build time).** 11 of the 96 datasets are not
emitted (`excluded.tsv`): 2019T47, 2019T56, 2019T63, 2019T64, 2019T65,
2019T68, 2019T70, 2019T72, 2020T75, 2020T79 (PANGAEA.940349-940735) and
ZS2013b (950128). In these, 0.15-4.0% of the cells are exact multiples of
1/32 degC, and 2020T79 also has 1/64-1/128 multiples. Such cells occur in most
profiles of each table. They are processed or averaged values, not native
sensor words, so `code = 16*T` is not an integer. Masking them would replace
real data with the sentinel, and moving those datasets to a 1/32 scale would
mix scales and overflow int16 on the ±2047 degC error words. Both choices are
worse than excluding the datasets. `build.sh` and `verify.sh` both recompute
the criterion: every listed dataset must have more than 0.1% off-lattice cells
and every emitted dataset at most 0.1%. 2020T74 is emitted with 25 masked
cells (0.02%).

**Realized output.** 85 samples, 14,468,632 int16 values, 28,937,264 bytes
(median 150,240 values per sample). Sample size ranges from 9,360 B to
1,119,840 B. Chain length is 240 for 46
samples and 241 for 31; the others are 108, 120, 208, 239, 251, 260 and
270 (x2). 3,802 distinct codes. The most common codes are -30/-31/-29
(the freezing point of sea water), at 8.7%, 8.3% and 8.1%. About 1.6% of the values
are native fault/error words (>50 degC or <-62.5 degC).

**Sample = one buoy deployment.** The full profile × thermistor table, written
row-major (profile by profile, thermistor 1..N in each profile). This is the
published layout. N and the row count are recorded per sample in `samples.jsonl`
(`sample_shape`, `thermistor_count`, thermistor numbering, time span).

**Conversion.** `code = round(16 * T_degC)` gives the sensor's native integer
word. PANGAEA prints exact multiples of 0.0625 with 4 decimals. Some datasets
round them to 3 decimals (e.g. -1.812 for -1.8125), and some large error words
are printed with 2 significant decimals (e.g. 1679.38 for 1679.375, rounded half
to even). A cell counts as on-lattice when `|16*T - code| <= 0.085`. The largest
rounding error, 0.005 degC, is 0.08 code units, so neighbouring lattice points
cannot be confused. In probes of 9 files (1.5 M cells) no cell was off-lattice
under this rule.

**Missing values and faults.**
- Empty cells → `-32768` (INT16_MIN): 7,666 cells (0.053%), mostly in DS2015
  and DS2016.
- Off-lattice cells → `-32768` as well (25 cells, all in 2020T74). For a
  dataset not listed in `excluded.tsv`, more than 0.1% is fatal.
- The sensor's own 0x8000 word (-2048.000 degC, "no valid reading") is
  -32768 natively and is written unchanged (8 cells in 2014T16, 2015T23,
  2016T40, 2016T44, 2018T46). So -32768 uniformly means "no valid reading".
  `samples.jsonl` counts the three cases separately (`missing_cells`,
  `off_lattice_cells_masked`, `native_minus2048_cells`).
- Thermistor columns that are empty in every row, and rows where every
  thermistor cell is empty, are dropped and recorded.
- **Stale repeated profiles are dropped.** A row whose emitted int16 code
  vector is identical to the immediately preceding kept row of the same
  dataset is dropped and counted per sample (`rows_dropped_stale_repeat`).
  After a chain fails or freezes, the buoy keeps retransmitting its last
  thermistor profile while the GPS position keeps updating. For example,
  2019T59 repeats one profile 1,200 times after a reset at row 39, and
  2016T37, 2015T23, 2014T8 and 2019T57 drop 308, 289, 218 and 196 rows. In
  total 3,443 rows (827,235 values) are dropped. `time_first`/`time_last`
  are the first and last kept rows. The off-lattice exclusion criterion
  above is computed over all non-empty rows, before this drop. `verify.sh`
  applies the same rule independently and also asserts that no sample has
  two consecutive byte-identical profile rows.
- Native fault words are kept unchanged, never clamped: 85.0 degC (1360,
  the DS28EA00 power-on value), -272.x / -112.x / -128.x degC, and ±2047.x degC
  (codes near ±32760).

**Integrity.** PANGAEA has no checksums and ignores Range requests, so
`download.sh` fetches whole files, spaces requests ~1.5 s apart, and retries
on 429/503. It checks each file with `scripts/simba_check.py`:
- the citation DOI, title and buoy name
- the CC-BY-4.0 license line
- at least 100 `T tech [°C] (Thermistor k)` columns
- rectangular rows
- the count of non-empty non-geocode cells, which must equal the PANGAEA
  "data points" figure pinned in `datasets.tsv` (exact on all 9 probed files)

It then records each file's size and SHA-256 in `downloads/<id>/sha256.tsv`.
`build.sh` (float parse) and `verify.sh` (independent exact `Fraction` parse)
both check that ledger. `verify.sh` requires byte equality and rejects
degenerate, majority-missing or duplicated samples.

**Layout caveat.** Row-major order gives a strong period of N values (one
profile). That is the real structure of the record. Column-major (one
thermistor's time series) would be an equally valid view, but it is not the
published one.

Files: `datasets.tsv` (pins), `download.sh`, `build.sh`, `verify.sh`,
`excluded.tsv` (off-lattice exclusions), `discover.sh` (documentation only), `scripts/simba_check.py`,
`scripts/simba_build.py`, `scripts/simba_verify.py`, `scripts/discover.py`.
