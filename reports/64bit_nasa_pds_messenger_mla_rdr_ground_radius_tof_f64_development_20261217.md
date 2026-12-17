# MESSENGER MLA RDR ground radius and time of flight float64 development

## Outcome

Accepted `nasa_pds_messenger_mla_rdr_ground_radius_tof_f64`: per-return ground triggers of the MESSENGER Mercury Laser Altimeter (MLA), taken from the NASA PDS Geosciences MLA Reduced Data Record tables. There are two primary float64 series, one sample per orbit table:

- `ground_radius_km_f64`: planetocentric radius of each laser bounce point (RADIUS, F9.4 km, 0.1 m lattice).
- `ground_tof_ns_f64`: two-way laser time of flight, corrected for zero-range delay (TIME_OF_FLIGHT, F11.1 ET ns, 0.1 ns lattice).

Closest local family: `nasa_pds_lola_rdr_spot_radius_range_i32` (LRO LOLA lunar radius and range, int32 mm, binary RDR). This recipe is the same modality, orbital laser-altimeter geolocated returns, but for a different body, instrument, archive product and source format, at 64-bit. Novelty kind: `new_content_same_modality`. Strict v2 verdict: OK.

## Source and rights

- Volume `MESSMLA_2101`, data set `MESS-E/V/H-MLA-3/4-CDR/RDR-DATA-V2.0`, release 16 (2017-05-12), row structure `MLASCIRDR.FMT` V8.2.
  - fmt file: 11,915 bytes, SHA-256 `9265b34d…a9ee9`.
- Host: `https://pds-geosciences.wustl.edu/messenger/mess-e_v_h-mla-3_4-cdr_rdr-data-v2/messmla_2101/rdr_radr/`.
- Pinning: each of the 326 tables and labels is pinned by served size and by its MD5 from the volume `index/md5.tab`.
- Download: 3,085,539,470 table bytes plus about 0.9 MB of labels.
- Rights:
  - NASA Science Mission Directorate open scientific data policy: "information produced from SMD-funded scientific research activities be made publicly available".
  - The volume `aareadme.txt` says "The data may be used for research and publication" and states no restriction.
  - This is the same basis as the accepted LOLA RDR, MESSENGER GRS/MASCS/NS/MAG and OSIRIS-REx OLA recipes.
- Access is anonymous HTTPS with no credentials. The data contain no personal data.

## Shape and conversion

**Scope rule** (`discover.sh`):
1. Take the 3,284 orbital RDR tables of the PDS4 collection inventory, sorted by name (time order).
2. Keep tables of at least 1,000,000 served bytes: 3,259 remain.
3. Take every 10th table from 0-based position 5: 326 tables, 2011-03-31..2015-04-29.
   - By phase: 59 MERCURY ORBIT, 83 YEAR 2, 88 YEAR 3, 84 YEAR 4, 12 YEAR 5.

**Row policy:** keep a row if CHANID is 0-4 (ground triggers per MLASCIRDR.FMT) and STARTPLS_WIDTH is not 99.9. Dropped rows:
- CHANID 5-9: noise triggers, per `rdr_ds.cat` ("CHANID/5, where 1=noise"). Their radii scatter over about 2,419-2,549 km, whereas ground radii are about 2,435-2,442 km.
- CHANID A/B/C: invalid transmit pulse width.
- Undocumented single-letter codes.

Tables that keep fewer than 1,000 ground rows are skipped. The radius band (2,380-2,480 km) and the TOF band (1e3-2e7 ns) are fatal checks, not filters.

**Conversion:** the decimal text of columns 3 and 15 is converted to the nearest IEEE-754 binary64 and packed little-endian, with rows in source order.
- RANGE is not emitted, because it is derived from TOF.
- Geometry and time columns are not emitted.
- float64 is required: float32 would change the published decimal for about 59% of radius values and about 49% of TOF values.

## Accepted output

| | |
|---|---|
| Tables read | 326 (13,415,063 rows) |
| Ground rows kept | 4,095,401 |
| Dropped: noise | 9,281,465 |
| Dropped: A/B/C | 38,190 |
| Dropped: undocumented | 7 |
| Tables skipped (< 1,000 ground rows) | 3: `mlascirdr1302160020` (258), `mlascirdr1405041017` (138), `mlascirdr1504120039` (834) |
| Samples per series | 323 |
| Values per series | 4,094,171 (min 1,103, median 12,446, max 28,933 per sample) |
| Bytes per series | 32,753,368 |
| Primary total | 8,188,342 values, 65,506,736 bytes |
| Radius realized range | 2,434.1704-2,443.4196 km |
| TOF realized range | 41,118.6-12,019,412.0 ns (low end from the 2015 low-altitude campaign) |
| Verify concat SHA-256 | `2a477bbbf92b259f8dddd0c45862b69ed2b75aadc9bf6db69dcdb42ab0447e1b` |

Strict v2 results:

| Series | Nearest family | fdist | d_bf | gap_pct | best_bf |
|---|---|---|---|---|---|
| Radius | `noaa_ngs_gravd_airborne_full_field_gravity_f64` | 0.2885 | 1.52 | +2.39% | 5.10 |
| TOF | `tr_train:natural_earth_10m_geometry_f64` | 0.1874 | 0.37 | -2.91% | 3.48 |

There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I ran it myself; VERIFY OK, exit 0. The verifier is independent of the build:
  - it slices fields at byte offsets read from the fmt file and checks a comma/CRLF mask;
  - it converts with exact integer arithmetic and checks a text round-trip;
  - it compares every sample byte for byte;
  - it re-checks the index and the manifest totals.
- `build.sh` reads only local files.
- Bytes: I inspected 5 samples across all phases with `struct`.
  - Values are physically plausible (Mercury mean radius 2,439.4 km; TOF follows the eccentric orbit).
  - Both lattices are exact, with 0 off-lattice values.
  - Per-sample distinct-value ratio is at least 0.59 for radius and at least 0.97 for TOF. All sample hashes are unique.
  - Paired high/low-threshold triggers of one shot appear as near-equal consecutive values. This is the published per-trigger structure.
- CHANID tallies in 3 raw tables confirm that the noise/ground split matches the fmt definitions.
- Rights: I opened the NASA SMD policy page and the volume aareadme myself. No credentials appear in any script.
- Novelty:
  - `novelty.py --url`: no URL match.
  - `--type laser_range --instrument messenger_mla_mercury_laser_altimeter --archive pds-geosciences.wustl.edu/messenger`: 0 matches for instrument line and for archive collection.
  - The modality is known (LOLA i32, OLA f64 XYZ), so the label is `new_content_same_modality`.
- Cross-checks: counts agree between `sources.tsv`, `build_stats.json`, the index, the manifest and the verify output.
