# Juno reconstructed-orbit SPK type-1 MDA records float64 development

## Outcome

Accepted `naif_juno_rec_orbit_spk_mda_records_f64`, the reconstructed trajectory of the Juno spacecraft (NAIF ID -61) around Jupiter. It is stored in the form the JPL Juno Navigation Team delivers it: SPK data type 1, whose segments are sequences of JPL DPODP "modified difference array" (MDA) integrator records. Each kept SPK segment is one sample.

This family differs from `nasa_naif_de440s_spk_coefficients_f64`. That recipe holds planetary Chebyshev (type-2) coefficients. This one holds spacecraft orbit-determination integrator state: step-size vectors, reference state, a divided-difference table and integration orders. It also differs from `naif_mro_sc_bus_attitude_ck_f64`, which holds attitude quaternions and rates. zlsim measured breadth as OK.

Two documentation-only repair cycles corrected the precedent claims, the zlsim neighbour and the measured figures (DT range, coverage start, radius extremes, zero-share samples). The scripts, pins and sample bytes did not change across the repairs.

## Source and rights

- Source: NASA PDS Juno SPICE archive `JNO-J/E/SS-SPICE-6-V1.0`, volume `JNOSP_1000`, `data/spk/juno_rec_*.bsp` on naif.jpl.nasa.gov
- Files: 85 of the 95 archived `juno_rec` kernels: those holding at least one kept segment, `juno_rec_160312_160522_160614.bsp` .. `juno_rec_260416_260518_260522.bsp`. The ten 2011-2016 cruise-only files are not downloaded.
- Download bytes: 157,927,424
- Pins: per-file size and the MD5 from the volume `index/checksum.tab` (PRODUCT_CREATION_TIME 2026-11-12), DAF file-record words, summary count, and the full kept-segment descriptors (`sources.tsv`, `segments.tsv`). The realized SHA-256 values are recorded in `checksums.sha256`.
- License: CC0-1.0. Per the NASA science data license page, data from NASA-led missions, "including observations, engineering, calibration, and auxiliary data", are CC0 unless a file carries a restrictive notice. Juno is a NASA New Frontiers mission. The PDS labels and in-kernel comments carry no restrictive notice (PRODUCER_ID "JUNO NAV/JPL", PRODUCT_VERSION_TYPE ACTUAL). Under the NAIF rules, kernels "may be downloaded and used by anyone", and SPICE data publication is not restricted under ITAR. The emitted arrays are extracts, not redistributed kernels; `naif_mro_sc_bus_attitude_ck_f64` uses the same basis.

## Shape and conversion

Each natural record is one SPK type-1 segment: one orbit-determination arc piece for body -61. The keep rule is type 1, target -61, center 5 (Jupiter barycenter), frame 1 (J2000). The following are excluded and counted at discovery:

- 23 Sun-centred cruise segments and 3 Earth-flyby segments
- 20 Galilean-satellite type-1 segments
- all type-2/3 Chebyshev segments

A retained sample is the segment's N x 71 MDA record block, record-major. Each record holds, in order:

- TL
- G(15), with the unused tail padded with -1.0, or 0.0 in every record of the first seven files
- REFPOS/REFVEL interleaved
- DT(15,3), column-major
- KQMAX1 and KQ(3)

The stored big-endian IEEE-754 doubles are byte-swapped to little-endian and otherwise copied bit-exactly. The segment's N record epochs form a separate auxiliary series. The floor(N/100) epoch directory and the trailing N word are validated and not emitted.

Build and verify both enforce these invariants:

- the type-1 length formula 72N + floor(N/100) + 1
- strictly increasing epochs that cover the descriptor
- a directory equal to every 100th epoch
- finite words
- integer orders: KQMAX1 in 2..16, each KQ in 1..KQMAX1-1
- reference position more than 66,000 km from the barycenter
- the structural-zero / padding positions

## Accepted output

- Kernels validated: 85 (MD5- and size-pinned)
- Primary samples: 280 (one per segment), no duplicates
- Records: 249,720
- Primary values: 17,730,120
- Primary bytes: 141,840,960
- Auxiliary (record epochs): 280 samples, 1,997,760 bytes
- Segment N: 23 to 1,474, median 959.5. Median sample: 68,124.5 values. Smallest sample: 1,633 values.
- Coverage: 2016-04-13 (Jupiter approach) to 2026-05-18, continuous. Consecutive deliveries overlap by at most 305 s; there are no gaps.
- Zero share: 41.3% overall, 41.4% median, 52.6% max (`juno_rec_160312_160522_160614_s00`). The zeros are structural: DT entries above order KQ+1, plus the early-file G padding.
- TL equals the record epoch in 238,490 of 249,720 records.
- zlsim gate: OK. Own ratio 3.33. Nearest family is `local:pglib_opf_matpower_cases_numeric:bus_matrix_f64` at distance 0.0734, loss 0.127.

## Judge checks

- **Gate:** I ran `tools/autocollect/gate.py`: PASS, no warnings.
- **Verify:** I ran `verify.sh` myself: PASS, with the same figures as the driver's run.
- **Independent decode:** I wrote my own minimal DAF summary walker in /tmp and decoded `juno_rec_200629_200822_200826.bsp` (3 kept segments) and `juno_rec_160522_160729_160909.bsp` (2). All five match the stored samples byte for byte.
- **Field ranges across all 280 samples (stdlib struct):**
  - TL: 5.138e8 to 8.324e8 s
  - G: valid entries 1.2e-4 to 1.21e5 s. Padding is -1.0 in 2,574,377 words (98.3%) and 0.0 in 44,963 words, exactly in the seven files `juno_rec_160312_160522_160614` .. `juno_rec_170228_170422_170427`.
  - Radius: 71,387.9 km to 4.80e7 km (8.10e6 km after orbit insertion).
  - Speed: 0.532 to 58.94 km/s.
  - Non-zero DT: 2.3157e-2 down to 4.394e-25, with row maxima falling from 2.3e-2 to 4.3e-13.
  - KQMAX1: 3 to 15, mode 4.
  - No NaN, negative-zero or subnormal values.
- **Duplicates and dominance:** all 249,720 records are unique (MD5 per record). The worst single-value share among non-structural words is 4.43% (the order word 3.0).
- **Scope:** I enumerated every summary in the 85 downloaded kernels. All 280 (-61, 5, 1, 1) descriptors are kept. The only other Juno descriptor is one Sun-centred approach segment. The 20 satellite type-1 segments and all Chebyshev segments are excluded as documented. The sum of pinned file sizes equals 157,927,424.
- **Documentation:** every figure in the manifest and README matches my measurements, after the second repair.
- **Rights:** I opened the NASA license page and the NAIF rules page myself. I fetched one PDS label and read the DAF comment area of the same kernel; neither has a restrictive notice.
- **Scripts:** no credentials anywhere. build.sh and verify.sh read only local `.data/` files.
- **Novelty:**
  - `novelty.py --url`: same-host matches only, to the MRO CK and DE440s archives (different products).
  - `--type/--instrument/--archive`: 0 matches.
  - Vocabulary: there is no reconstructed-spacecraft-trajectory family.
  - `novelty_kind = new_quantity`, not new_modality, because the DE440s ephemeris-coefficient family exists.
