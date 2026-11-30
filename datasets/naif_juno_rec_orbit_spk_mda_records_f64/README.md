# Juno reconstructed orbit (NAIF SPK type 1) MDA records, float64

This recipe collects the reconstructed trajectory of the Juno spacecraft
(NAIF ID -61) around Jupiter, in the form the JPL Juno Navigation Team
delivers it: SPK data type 1, whose segments are sequences of JPL DPODP
"modified difference array" (MDA) integrator records. Each kept SPK segment
becomes one sample.

| series | role | per sample | content |
|---|---|---|---|
| `juno_spk_type1_mda_record_f64` | primary | N x 71 | MDA records, bit-exact copies of the stored doubles |
| `juno_spk_type1_record_epoch_f64` | auxiliary | N | record epochs (TDB s past J2000) |

Realized scope (from the pin tables): 85 files, 280 segments, 249,720 records,
141,840,960 primary bytes (17,730,120 values). N ranges from 23 to 1,474,
median 959.5, so the median sample holds about 68,000 values. Coverage runs
from 2016-04-13 (Jupiter approach) to 2026-05-18. Download: 157,927,424
bytes.

## MDA record layout (SPICE spke01.f / spkr01.f)

| words | field | notes |
|---|---|---|
| 1 | TL | reference epoch, TDB seconds past J2000 |
| 2-16 | G(15) | step-size function vector; the first KQMAX1-1 entries are positive, the unused tail is padded with -1.0 (98.3% of padding words) or 0.0 (1.7%). The 0.0 padding is file-bounded: every record of the first seven files (juno_rec_160312_160522_160614 through juno_rec_170228_170422_170427, 2016-03 to 2017-04, 5,084 records) and no record of any later file |
| 17-22 | REFPOS/REFVEL interleaved | x, vx, y, vy, z, vz (km, km/s), Jupiter barycenter, J2000 |
| 23-67 | DT(15,3) | modified divided-difference table, column-major (x, then y, then z), first row the acceleration term, up to 2.3e-2 km/s^2 near perijove, higher orders falling to ~1e-24 (smallest non-zero magnitude 4.4e-25), exact 0.0 above order KQ+1 |
| 68 | KQMAX1 | maximum integration order + 1 (integer stored as a double) |
| 69-71 | KQ(3) | integration order per component (integers stored as doubles) |

After the N records, a type-1 segment stores N epochs, then floor(N/100)
directory epochs (every 100th epoch), then N. The epochs are emitted as an
auxiliary series. The directory and N are validated and not emitted: they
are bookkeeping. TL usually equals the record epoch, but not always (19 of
23 records in the smallest segment). Realized build statistics
(`segment_stats.json`): TL equals the record epoch in 238,490 of 249,720
records. All 249,720 records have exact 0.0 DT entries above order KQ+1.
244,636 records pad G with -1.0. The other 5,084 pad G with 0.0 (44,963
words); verify accepts only 0.0 or -1.0 there.

Zero share: because the integration orders are low (KQMAX1 is 3 to 8 for most
records; the most common is KQMAX1 = 4, KQ = 3,3,3), most DT words are
structural zeros. 0.0 fills 41.3% of all primary words: 41.4% in the median
sample, 52.6% at most (`juno_rec_160312_160522_160614_s00`, 2016 approach).
Three 2016 samples (2016-04 to 2016-11) exceed 50%. The high early shares follow the G
padding convention: the first seven files (2016-03 to 2017-04) pad G with 0.0
in every record, and every later file pads with -1.0. This is an early
export-convention change by the same generator. The seven highest zero
shares in the corpus (47.0% to 52.6%) are all samples from those seven files,
whose nine samples range from 41.0% to 52.6%. These zeros are format-mandated,
not fill or no-data. Verify checks that they sit only in structural positions,
caps the zero share at 60%, and runs the >50% single-value dominance check on
the non-structural words. There the worst case is 4.4% (the order word 3.0).

## Source and rights

- NASA PDS Juno SPICE archive `JNO-J/E/SS-SPICE-6-V1.0`, volume `JNOSP_1000`,
  `data/spk/` on the NAIF server. `spkinfo.txt`: "juno_rec_BEG_END_DEL: SPK
  files covering the reconstructed JUNO trajectory from BEG to END, created
  on DEL." The PDS labels give `PRODUCER_ID = "JUNO NAV/JPL"` and
  `PRODUCT_VERSION_TYPE = ACTUAL`.
- License: NASA science data license page
  (https://science.data.nasa.gov/about/license): "Unless the data file is
  marked with a restrictive notice or license, data that is provided from a
  NASA-led mission including observations, engineering, calibration, and
  auxiliary data are licensed as Creative Commons Zero." Juno is NASA-led
  (New Frontiers), and the labels carry no restrictive notice. The NAIF rules
  (https://naif.jpl.nasa.gov/naif/rules.html) say: "SPICE kernels placed on
  the NAIF server may be downloaded and used by anyone" and "Redistribution
  of SPICE kernels distributed by NAIF is permitted as long as they have not
  been modified." The emitted arrays are extracts, not kernels. The accepted
  `naif_mro_sc_bus_attitude_ck_f64` recipe is handled the same way (as
  to rights only; its series layout differs).
- Not used: the operational merged `pub/naif/JUNO/kernels/spk/juno_rec_orbit.bsp`.
  It is LTL-IEEE, overlaps the PDS files, and changes over time.

## Selection

`discover.sh` (authoring time, range GETs only) reads the volume MD5 table
`index/checksum.tab`, which lists 95 `data/spk/juno_rec_*.bsp` files. For each
file it fetches the DAF file record (with its object size) and every summary
record. `scripts/discover.py` then writes:

- `sources.tsv`: the 85 files that hold at least one kept segment, with
  size, MD5, FWARD/BWARD/FREE, summary count and kept count;
- `segments.tsv`: the 280 kept segments (type 1, target -61, center 5
  Jupiter barycenter, frame 1 J2000), with ordinal, summary record, word
  range, ET coverage and N.

Scope decisions:

- Single center. Discovery dropped the 23 cruise segments centered on the Sun
  (center 10) and the 3 Earth-flyby segments (center 399), together with
  the ten 2011-2016 files that hold only those. Their scale and dynamics
  differ (heliocentric, ~1e8 km).
- Also dropped: type-1 segments for the Galilean satellites (targets
  501-505, 20 in total) and every type-2/3 Chebyshev segment (planets,
  moons, barycenters). Those are DE/JUP-style ephemerides of other bodies,
  with the same Chebyshev representation as the existing
  `nasa_naif_de440s_spk_coefficients_f64` family (no zlsim distance measured
  for them; they are simply outside this recipe's single-target scope).
- Overlaps. Consecutive deliveries overlap by about 300 s at their edges.
  The overlapping parts belong to different OD arcs, and no two kept
  segments share a span. Build and verify would emit a byte-identical MDA
  block only once; none is expected.
- Archive growth. The volume grows with each PDS release. Files added after
  the 2026-11-12 checksum table are out of scope until re-pinned.

## Scripts

- `download.sh`: resumable `curl -C -` of the 85 pinned files. A file is
  rejected unless its size and PDS MD5 match. It must also pass the
  structural checks of `scripts/download_check.py`: DAF/SPK BIG-IEEE, ND=2,
  NI=6, FTP string, and a summary chain followed forward with every PREV
  back-link checked, ending at BWARD, with the pinned summary count. The
  kept descriptors must match `segments.tsv`, and every kept segment must
  pass the full type-1 validation. Realized SHA-256 values go to
  `checksums.sha256`.
- `build.sh`: runs `scripts/selftest.py`, then `scripts/build.py`. The
  self-test uses synthetic DAF files in both byte orders, with comment
  records, a two-record summary chain of 30 summaries, mixed segment types,
  type-1 lengths around the 100-record directory boundary, and corruption
  cases. The build writes samples, `samples.jsonl` (with role, shape,
  min/max, sha256, source file, segment ordinal, ET coverage) and
  `filtered/<id>/segment_stats.json`.
- `verify.sh`: an independent struct-based reader that does not import the
  build modules. It re-checks MD5 and SHA-256, the summary chain, the pinned
  descriptors and every type-1 invariant, rebuilds each sample and compares
  bytes. It also checks index fields, min/max and non-constant samples. It
  checks that structural words hold only 0.0 (DT tail) or 0.0/-1.0 (G
  padding), caps the zero share of a sample at 60%, checks value dominance
  (no value above 50%) on the non-structural words, and checks floors and the
  manifest totals.

## Validation constraints (fatal in build and verify)

- Length 72N + floor(N/100) + 1, consistent with the trailing N.
- Epochs strictly increasing, last epoch >= descriptor end, first epoch <=
  descriptor end. The directory equals every 100th epoch.
- All words finite. KQMAX1 is an integer in 2..16, and each KQ is an integer
  in 1..KQMAX1-1.
- The reference position lies more than 66,000 km from the Jupiter
  barycenter: Jupiter's polar radius (66,854 km) minus a margin for the
  barycenter-to-center offset. The equatorial radius (71,492 km) is not used
  because Juno's late-mission perijoves are at high northern latitude over the
  oblate planet; the smallest reference radius is 71,388 km, in juno_rec_250524_250626_250708.bsp.

## Known caveats

- The record interleaves heterogeneous fields: epochs ~5e8-8e8 s, reference positions
  from 71,388 km (perijove) to 8.1e6 km after orbit insertion and up to 4.8e7 km during the 2016 approach, speeds from 0.53 to 58.9 km/s, difference terms from 2.3e-2 down to 4.4e-25,
  -1.0 padding, zeros and small integers. This is the native record layout,
  not a local remap. The whole record is kept intact as the generator writes
  it because the KQMAX1/KQ order words fix where the DT zeros and the G
  padding fall; splitting the fields would separate that structure from the
  words that define it. Accepted precedents for mixed-field native record
  matrices are `pglib_opf_matpower_cases_numeric` (`bus_matrix_f64` and
  `branch_matrix_f64` rows mixing IDs, types, loads and voltages) and
  `robomimic_v15_mujoco_sim_states_f64` ([time, qpos, qvel] state vectors).
- Novelty: `tools/autocollect/zlsim.py gate`, run after the build, gave the
  verdict OK (not redundant). The nearest family is
  `pglib_opf_matpower_cases_numeric:bus_matrix_f64` at distance 0.0735
  (compression loss 0.127).
