# MSL and Mars 2020 localized rover surface positions (NAIF SPK type 9), X, float64

Mars-centred body-fixed X coordinate (km, frame IAU_MARS) of every localized
rover state in the NAIF surface rover-location SPK kernels of Curiosity (MSL)
and Perseverance (Mars 2020). The recipe emits one little-endian float64 sample
per kernel and one series per rover.

| series | kernels | sols | states (values) | bytes | site, X range |
|---|---|---|---|---|---|
| `msl_rover_position_x_f64` | 26 | 0-4967 | 99,849 | 798,792 | Gale, about -2490 to -2486 km |
| `m2020_rover_position_x_f64` | 17 | 0-1979 | 61,500 | 492,000 | Jezero, about 699 to 702 km |

Realized output is about 1.29 MB (161,349 values). That is the whole documented
scope: every `*_surf_rover_loc_*` kernel in both archives as of 2026-12-20. The
material is modest in size because the source is small, not because the recipe
truncates it.

## Source

- MSL: `https://naif.jpl.nasa.gov/pub/naif/pds/data/msl-m-spice-6-v1.0/mslsp_1000/data/spk/`
  (PDS3 volume MSLSP_1000). 26 kernels `msl_surf_rover_loc_SSSS_EEEE_v1.bsp`
  from `0000_2003` (2.7 MB, an SPKMERGE of the first 2003 sols) to `4843_4967`,
  plus their `.lbl` labels.
- M2020: `https://naif.jpl.nasa.gov/pub/naif/pds/pds4/mars2020/mars2020_spice/spice_kernels/spk/`
  (PDS4 bundle `urn:nasa:pds:mars2020_spice`). 17 kernels
  `m2020_surf_rover_loc_SSSS_EEEE_v1.bsp`, `0000_0089` to `1859_1979`, plus
  their `.xml` labels, which carry `file_size` and `md5_checksum`.
- Every listed kernel is `v1`. No `v2` exists, so no pinned file is superseded.
- Download: 16,627,712 kernel bytes plus about 110 KB of labels.

The kernel comments say NAIF made each file with `msl_rover_loc2spk.pl` /
`m2020_rover_loc2spk.pl`, which ran MKSPK (`INPUT_DATA_TYPE = 'STATES'`, metres,
`OUTPUT_SPK_TYPE = 9`, `POLYNOM_DEGREE = 1`) on a bulk query of the OPGS
PLACES server's `localized_interp` view. Each file holds the rover track
(target -76 / -168) and one segment per localization site (targets
-76501... / -168501...). The site segments are skipped.

## License

- NASA science data policy (https://science.data.nasa.gov/about/license,
  checked 2026-12-20): "Unless the data file is marked with a restrictive
  notice or license, data that is provided from a NASA-led mission including
  observations, engineering, calibration, and auxiliary data are licensed as
  Creative Commons Zero."
- NAIF rules (https://naif.jpl.nasa.gov/naif/rules.html): "SPICE kernels
  placed on the NAIF server may be downloaded and used by anyone",
  redistribution of unmodified kernels is permitted, and "No fees or licensing
  are required."
- This is the same rights basis as the accepted NAIF recipes.

## Decode

`scripts/spk_rover.py` is a pure-stdlib DAF/SPK reader:

- It reads the file record: `DAF/SPK`, ND=2, NI=6, LOCFMT, FWARD/BWARD and the
  FTP string. LOCFMT is `BIG-IEEE` for all MSL kernels and for M2020 sols
  0-299, and `LTL-IEEE` for later M2020 kernels, so the byte order is read from
  each file rather than assumed.
- It walks the whole summary chain.
- It selects every segment whose target is the rover. Each such segment must
  be centre 499, frame 10014 (IAU_MARS), type 9.

Each type-9 segment is laid out as N states `[x, y, z, vx, vy, vz]`, then N
epochs, then floor((N-1)/100) directory epochs, then the degree and N. N is
read from the last double, and the recipe checks:

- the length equation;
- that epochs never decrease;
- the epoch directory;
- that the descriptor coverage lies inside the epoch span;
- degree 1;
- velocities exactly 0.0;
- radius between 3300 and 3450 km.

**Deviation from the screener note "exactly one rover segment per kernel".**
The real kernels do not match that note:

- 32 kernels hold one rover segment.
- 10 kernels hold two.
- `msl_surf_rover_loc_0000_2003` holds five, because a type-9 segment holds at
  most 9999 states.

Sorted by start epoch, the segments abut exactly: each `et_begin` equals the
previous `et_end`, and the boundary state, epoch included, is stored in both
segments. The recipe pins the exact rover-segment count and descriptors per
kernel in `segments.tsv` and fails on any difference. It concatenates the
segments in time order and keeps the shared boundary state twice, as stored.
Repeated stop states are kept too: no deduplication anywhere.

The emitted value is state word 1 (x), copied bit-exactly. It is byte-swapped
to little-endian when the file is big-endian, with no arithmetic. Values sit
on a 1e-9 km lattice, MKSPK's m→km conversion of micrometre-resolution PLACES
positions, with binary rounding noise. None of the probed values is
float32-exact, so float64 is the native width.

## Homogeneity and scope choices

- **Two series, not one.** MSL (X ≈ -2487 km) and M2020 (X ≈ 700 km) differ in
  sign, binary exponent and leading digits, so each rover gets its own series.
  Each clears the floors on its own: MSL has a median of about 2,100 values per
  kernel, M2020 about 3,370.
- **X only.** Y and Z are symmetric sibling components of the same position,
  so only one representative component is emitted. Velocities are identically
  zero, and epochs are not emitted.
- **Sample sizes.** The `0000_2003` kernel is far bigger than the rest (45,403
  states against 541-7,578). It is kept whole, because it is one natural record.

## Files

- `sources.tsv`: one row per kernel. It pins name, sol range, version, size,
  M2020 MD5, SHA-256, LOCFMT, FWARD/BWARD, segment count,
  rover-segment count, total N and label SHA-256.
- `segments.tsv`: one row per rover segment, with start/end word, N, degree,
  and `et_begin`/`et_end` as exact `repr` values.
- `discover.sh` + `scripts/discover.py`: the metadata-only discovery that
  produced both tables, using listings and byte-range reads only.
- `download.sh`: resumable whole-file curl of the 43 kernels and labels. Every
  kernel is fully validated (`scripts/download_check.py check-kernel`) before
  it is accepted. The script records `checksums.sha256`.
- `build.sh`: runs the synthetic self-test (`scripts/selftest.py`, both byte
  orders, single- and multi-segment tracks, corruption cases), then
  `scripts/build.py`. Outputs:
  - `samples/<id>/<series>/<kernel stem>.bin`
  - `index/<id>/samples.jsonl`
  - `filtered/<id>/kernel_stats.json`
- `verify.sh`: an independent struct-based re-decode of every kernel. It
  checks:
  - sample bytes exactly;
  - index fields;
  - manifest counts and sizes;
  - median ≥ 1000;
  - ≥ 10,000 values in total;
  - no constant or degenerate samples (every kernel needs ≥ 100 distinct
    values);
  - per-series fill fraction, reported only.

## Checksums

- **M2020.** Every kernel is checked against its archive MD5. SHA-256 is
  pinned for all 17 (two measured while authoring, 15 pinned from the first
  realized download on 2026-12-20 after passing their MD5).
- **MSL.** PDS3 publishes no checksum. SHA-256 is pinned for all 26 (one
  measured while authoring, 25 pinned from the first realized download on
  2026-12-20).
- **All kernels.** Size, header, every rover descriptor, N and the epoch
  bounds are pinned for every kernel.

## Known caveats

- The material is small (about 1.29 MB), and the recipe already takes the whole
  population.
- It uses the same NAIF MSL/M2020 PDS archives as the accepted
  `naif_msl_m2020_rsm_mast_gimbal_quaternion_f64`. The kernel files (`spk/`,
  not `ck/`) and the quantity (rover surface positions, not mast quaternions)
  differ.
- The series are run-heavy, because every stop is stored at least twice.
- Nearest accepted modality: `comma2k19_global_pose_ecef_positions_f64` (Earth
  body-fixed car positions, f64, large offset plus small steps). Here the
  positions are sparse localization fixes (stop/drive states, not a dense
  20 Hz pose stream), with exact repeats at every stop and MKSPK's
  metre-to-km decimal lattice. The other NAIF SPK recipes,
  `naif_juno_rec_orbit_spk_mda_records_f64` and
  `nasa_naif_de440s_spk_coefficients_f64`, store orbit or ephemeris
  coefficients, not surface fixes.
