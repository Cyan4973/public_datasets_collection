# MESSENGER MLA orbital RDR ground returns: radius and time of flight (float64)

Per-trigger **ground returns** of the MESSENGER Mercury Laser Altimeter (MLA),
taken from the NASA PDS Geosciences MLA Reduced Data Record tables
(volume `MESSMLA_2101`, data set `MESS-E/V/H-MLA-3/4-CDR/RDR-DATA-V2.0`,
release 16, 2017-05-12; row format `MLASCIRDR.FMT` V8.2).

| series | source column | unit / lattice | typical range |
|---|---|---|---|
| `ground_radius_km_f64` (primary) | 3 `RADIUS` (F9.4) | km, 1e-4 km (0.1 m) | realized 2,434.1704-2,443.4196 km |
| `ground_tof_ns_f64` (primary) | 15 `TIME_OF_FLIGHT` / `TOF_ns_ET` (F11.1) | ET ns, 0.1 ns | realized 41,118.6-12,019,412.0 ns (the low end is from the 2015 low-altitude campaign) |

One sample per orbit table and series. Each sample holds the kept rows in
source (time) order, written as raw little-endian IEEE-754 float64.

## Scope

`discover.sh` resolves `sources.tsv` from metadata only: the PDS4 collection
inventory (3,284 orbital science RDR tables, 2011-03-29 .. 2015-04-30, 31.2 GB),
the volume checksum table `index/md5.tab`, the volume `index/index.tab`
(mission phase), and the 50 month directory listings (served sizes).

- Tables are sorted by name, which is time order.
- Tables served at under 1,000,000 bytes are excluded: 25 short tables of up
  to about 4,300 rows. That leaves 3,259.
- Every 10th table is taken, starting at 0-based position 5. This gives
  **326 tables** from 2011-03-31 to 2015-04-29: 59 MERCURY ORBIT, 83 YEAR 2,
  88 YEAR 3, 84 YEAR 4, 12 YEAR 5. Download size is 3,085,539,470 bytes plus
  326 labels of about 2.8 KB each.

Every table and label is pinned by served size and volume MD5. The fmt file
is pinned by SHA-256.

## Realized output (build 2026-12-17)

- 326 tables read, 13,415,063 rows. Kept: 4,095,401 ground rows. Dropped:
  9,281,465 noise rows, 38,190 A/B/C rows and 7 undocumented-CHANID rows.
- 3 tables are skipped because they keep fewer than 1,000 ground rows:
  `mlascirdr1302160020` (258), `mlascirdr1405041017` (138) and
  `mlascirdr1504120039` (834).
- 323 samples per series, 4,094,171 values per series (median 12,446 per
  sample) and 32,753,368 bytes per series: 65,506,736 primary bytes in all.
- Strict v2 (`tools/autocollect/strict_v2.py gate`) reports verdict OK, with
  no cross-family and no sibling clones:
  - radius: nearest neighbour is GRAV-D gravity (fdist 0.29);
  - TOF: nearest neighbour is natural_earth geometry (fdist 0.19), and LAGEOS
    SLR TOF is not among the nearest.

## Row policy

Each RDR row is one RMU trigger of an 8 Hz laser shot. The SIS and
`rdr_ds.cat` classify triggers by `CHANID`: "A Boolean value consists of
CHANID/5, where 1=noise and 0=ground". Noise triggers are uniformly spread
range-gate detections (about 2/3 of rows in the probe tables, with radii
anywhere in a ~40 km window). They are not surface measurements, and the SIS
says noise returns are "ignored by the subsequent Science geolocation
software". The policy is therefore:

- keep `CHANID` 0, 1, 2, 3, 4 (ground returns: ch1 high threshold, ch1 low,
  ch2 low, ambiguous, ch3 low);
- drop `CHANID` 5-9 (noise triggers);
- drop `CHANID` A/B/C (ground triggers with invalid transmit pulse width,
  `STARTPLS_WIDTH` 99.9, "highly degraded range accuracy"); any 0-4 row with
  `STARTPLS_WIDTH` 99.9 is also dropped (none were seen in the probes);
- drop single-letter `CHANID` codes D-Z, which MLASCIRDR.FMT does not
  document. The served data contain them: `mlascirdr1105051925` row 57224
  has `CHANID` `E` with `STARTPLS_WIDTH` 99.9, between noise triggers. They
  are never ground codes, so they are counted (`undocumented_chanid_dropped`)
  and dropped;
- skip tables that keep fewer than 1,000 rows (counted; verify applies the
  same rule).

Per-table dropped counts go to the index. The checks below are fatal and are
never used as filters:

- a kept radius outside 2380..2480 km;
- a kept TOF outside 1e3..2e7 ns;
- any other `CHANID` token (empty, lowercase or multi-character);
- any size, MD5, label or row-structure mismatch.

The high/low-threshold channel-1 pairs of one shot are kept as published, so
two nearly equal consecutive values are normal.

## Conversion

- **Build** (`scripts/mla_rdr.py`): splits each 230-byte row on commas, applies
  `float()` to the decimal text (correctly rounded), and packs the result as
  `<d`.
- **Verify** (`scripts/verify_samples.py`) is independent of the build:
  - it reads `START_BYTE`/`BYTES` from the downloaded `mlascirdr.fmt`;
  - it checks that every data row has its 23 commas and its CRLF exactly at
    the fmt column boundaries (a whole-file byte-mask comparison);
  - it slices the fixed-width fields and converts them with
    `int(digits) / 10**k`;
  - it requires `'%9.4f'` / `'%11.1f'` of each value to reproduce the source
    text;
  - it compares every sample byte for byte and checks index fields (min/max
    from the stored float64), manifest totals, and degeneracy (no constant
    samples; distinct values at least 20% of values and at least 500).

Width: RADIUS needs 8 significant digits on a 1e-4 km lattice (the float32
step at 2,440 is 2.4e-4). TOF needs 9 digits on a 0.1 ns lattice (the float32
step at 1e7 is 1 ns). Float64 is the representation a reader of these ASCII
tables produces. A fixed-point int32 encoding would be a local re-encoding,
not the published form.

`RANGE` (column 11) is computed from the TOF, so it is not emitted.
Longitude, latitude, ephemeris time and the spacecraft geometry columns are
not emitted.

## Novelty, honestly

- The nearest local family is `nasa_pds_lola_rdr_spot_radius_range_i32`:
  LRO LOLA per-spot lunar radius and range, published as **int32 mm** in a
  binary RDR. This recipe covers the same modality (orbital laser-altimeter
  geolocated radius), but for a different body, instrument, archive format,
  lattice and width (64-bit).
- `ilrs_edc_lageos1_fullrate_slr_time_of_flight_f64` is ground-to-satellite
  laser ranging TOF in seconds. The MLA TOF is a spacecraft-to-planet
  altimeter TOF in ns. Strict v2 decides whether the two are clones; if
  `ground_tof_ns_f64` is flagged as a clone of it, or as a sibling clone of
  the radius series, it should be dropped.
- `orex_ola_l2_lidar_point_xyz_f64` (OSIRIS-REx OLA Bennu XYZ) is the other
  64-bit laser-altimetry family.

## License

NASA SMD open scientific data policy ("information produced from SMD-funded
scientific research activities be made publicly available"). This is a public
NASA PDS archive with no stated restriction, the same basis as the accepted
LOLA RDR and MESSENGER GRS/MAG/NS recipes.

## Files

- `discover.sh`, `scripts/discover_helper.py`: regenerate `sources.tsv`.
- `download.sh`: liveness range-GET; fmt, label and table fetches (resumable
  `curl -C -` with stall detection, no `--max-time` on tables); semantic
  validation before each rename.
- `build.sh` → `scripts/mla_rdr.py build`; `verify.sh` →
  `scripts/verify_samples.py`.
- Logs go to `$DATA_DIR/logs/nasa_pds_messenger_mla_rdr_ground_radius_tof_f64/`.
