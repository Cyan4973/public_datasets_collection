# NIST mds2-4306 Atom-Probe Tomography of Fe/Ni Oxides: Per-Ion ATO Fields (float32)

Eight per-ion float32 fields de-interleaved from 30 native CAMECA ATO
reconstructions in the NIST Public Data Repository record
[mds2-4306](https://doi.org/10.18434/mds2-4306), "Atom probe tomography data
for FeO, alpha-Fe2O3, Fe3O4, NiO, and NiFe2O4" (version 1.0.0, record modified
2026-09-25).

Atom-probe tomography field-evaporates a needle-shaped specimen one ion at a
time with laser pulses. Each detected ion yields a time of flight, a
detector hit position, the standing voltage at the time of detection, a
mass-to-charge ratio and, after reconstruction, a real-space 3-D position.
The ATO file stores one 14-float record per ion, in detection order.

## Source and credit

- Record: `ark:/88434/mds2-4306`, NERDm API
  `https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-4306`. The API lists
  every file with its size and SHA-256.
- Files: `https://data.nist.gov/od/ds/mds2-4306/...`, which redirects to the
  `nist-oar-cache` S3 mirror.
- Authors: Daniel K. Schreiber and Karen Kruska (Pacific Northwest National
  Laboratory), Sergio Lozano-Perez (University of Oxford), Ann N. Chiaramonti
  (NIST, contact). The data were collected in 2013-2015 at PNNL and EMSL, with
  U.S. DOE Office of Science (BES, PNNL FWP 56909) funding. EMSL is a DOE
  Office of Science user facility. NIST published the data.
- Citation: D.K. Schreiber, K. Kruska, S. Lozano-Perez, and A.N. Chiaramonti
  (2026), Atom probe tomography data for FeO, Fe2O3, Fe3O4, NiO, and NiFe2O4,
  Version 1.0, National Institute of Standards and Technology,
  https://doi.org/10.18434/mds2-4306.
- Related papers: Schreiber et al., Appl. Phys. Lett. 105, 244106 (2014),
  doi:10.1063/1.4904802; Gault et al., New J. Phys. 18, 033031 (2016),
  doi:10.1088/1367-2630/18/3/033031.

## License

- The NERDm record field `license` is `https://www.nist.gov/open/license`, and
  `accessLevel` is `public`.
- The NIST open-license page says that data created by NIST employees fall
  under 17 U.S.C. §105 and are generally not subject to copyright protection
  in the United States.
- ReadMe.txt item 7: "This data is publicly available according to the NIST
  statements of copyright, fair use and licensing". Item 8 lists no access or
  use restrictions ("None").
- Caveat: authorship is mixed (PNNL/DOE, Oxford, NIST). The NIST record
  license is the license statement that governs this distribution. Keep the
  citation above.

## Selection (homogeneity)

Only the **HR** platform is used: the CAMECA LEAP 4000X HR, a laser-pulsed
reflectron instrument, IVAS 3.8 reconstructions. The 52 **Si** ATO files are
excluded: they come from a straight-flight-path instrument, so their ToF and
mass scale is different.

The HR population has 214 ATO files, 5.87 GB in total. Each ATO is a
distinct acquisition segment with one experimental condition (laser pulse
energy, detection rate, base temperature). Per the ReadMe, one RHIT run can
hold several segments, each reconstructed as its own version `vNN`. The
versions are therefore distinct ion sets, not re-reconstructions of the same
ions.

Rule, implemented in `scripts/apt_ato.py discover` and reproduced by
`discover.sh`:

1. For each oxide, list the HR ATO files named in `<oxide>-HR.csv` with a
   size of at most 60,000,000 bytes. This rule excludes only `R31_03406-v02`
   (469 MB) and `R31_03419-v05` (113 MB).
2. Sort them by (laser PE, detection rate, temperature, name).
3. Take 6 evenly spaced ranks.

Result: 30 files, 6 per oxide, covering laser pulse energies from 0.03 to
258 pJ. Total download is 814,834,630 bytes (814,762,496 for the ATO files
plus the ReadMe and 5 CSVs).

| Oxide | Reconstruction | Specimen | Laser PE (pJ) | Det. rate (%) | T (K) | Ions |
|---|---|---|---|---|---|---|
| FeO | R31_03419-v04 | KKruska_6x6_Array1: M2 | 0.2 | 0.25 | 40 | 855045 |
| FeO | R31_03419-v03 | KKruska_6x6_Array1: M2 | 0.4 | 0.25 | 40 | 766878 |
| FeO | R31_03418-v06 | KKruska_6x6_Array1: M2 | 2 | 0.25 | 40 | 900035 |
| FeO | R31_03418-v05 | KKruska_6x6_Array1: M2 | 4 | 0.25 | 40 | 787600 |
| FeO | R31_03418-v03 | KKruska_6x6_Array1: M2 | 16 | 0.25 | 40 | 745250 |
| FeO | R31_03418-v02 | KKruska_6x6_Array1: M2 | 32 | 0.25 | 40 | 697359 |
| Fe2O3 | R31_04419-v05 | DKS_V3-05: M1 | 0.1 | 0.3 | 40 | 202606 |
| Fe2O3 | R31_04424-v02 | DKS_V3-05: M3 | 0.7 | 0.3 | 40 | 363418 |
| Fe2O3 | R31_04423-v04 | DKS_V3-05: M3 | 7 | 0.3 | 40 | 361990 |
| Fe2O3 | R31_04426-v07 | DKS_V3-05: M3 | 30 | 0.3 | 40 | 388537 |
| Fe2O3 | R31_04423-v02 | DKS_V3-05: M3 | 40 | 0.3 | 40 | 371940 |
| Fe2O3 | R31_04426-v03 | DKS_V3-05: M3 | 150 | 0.3 | 40 | 389312 |
| Fe3O4 | R31_04540-v04 | DKS_V3-05: M11 | 0.1 | 0.3 | 40 | 367376 |
| Fe3O4 | R31_04541-v02 | DKS_V3-05: M11 | 1.2 | 0.6 | 40 | 338648 |
| Fe3O4 | R31_04539-v05 | DKS_V3-05: M11 | 5 | 0.3 | 40 | 347387 |
| Fe3O4 | R31_04539-v04 | DKS_V3-05: M11 | 10 | 0.3 | 40 | 326835 |
| Fe3O4 | R31_04573-v03 | DKS_V3-05: M11 | 20 | 0.3 | 80 | 337095 |
| Fe3O4 | R31_04541-v08 | DKS_V3-05: M11 | 40 | 0.9 | 40 | 308670 |
| NiO | R31_03774-v07 | DKS_V3-01: M2 | 0.03 | 0.3 | 40 | 480987 |
| NiO | R31_03774-v02 | DKS_V3-01: M2 | 0.75 | 0.3 | 40 | 415676 |
| NiO | R31_03775-v03 | DKS_V3-01: M2 | 4 | 0.3 | 40 | 412419 |
| NiO | R31_03772-v04 | DKS_V3-01: M2 | 12 | 0.3 | 40 | 472492 |
| NiO | R31_05121-v02 | DKS_V2-26: M3 | 40 | 0.4 | 120 | 567271 |
| NiO | R31_03737-v04 | DKS_V3-01: M4 | 258 | 0.3 | 40 | 463714 |
| NiFe2O4 | R31_03408-v06 | Kkruska_V2-1: M12 | 0.05 | 0.25 | 40 | 214300 |
| NiFe2O4 | R31_03642-v03 | Kkruska_V2-1: M11 | 0.4 | 0.3 | 40 | 489205 |
| NiFe2O4 | R31_04821-v06 | DKS_V3-Trevorite: M5 | 2.4 | 0.4 | 40 | 349130 |
| NiFe2O4 | R31_03407-v03 | Kkruska_V2-1: M12 | 16 | 0.25 | 40 | 800933 |
| NiFe2O4 | R31_03448-v10 | Kkruska_V2-1: M14 | 32 | 0.25 | 40 | 788095 |
| NiFe2O4 | R31_03448-v07 | Kkruska_V2-1: M14 | 256 | 0.25 | 40 | 239123 |

The selection holds 14,549,326 ions.

## Conversion

ATO layout per the ReadMe:

- an 8-byte header made of two little-endian int32 values, `0` and the
  format version `3`
- then one record of 14 little-endian float32 values per ion

`download.sh` checks each file's size and SHA-256 against the RMM record. It
also checks the header `(0, 3)`, that `(size - 8) % 56 == 0`, and that the
first 1,000 records are finite and plausible.

`build.sh` de-interleaves the populated columns and writes each one
bit-for-bit as raw little-endian float32: one sample per (ATO file, column),
in ion detection order.

| Series | ATO column | Unit |
|---|---|---|
| `apt_px_angstrom_f32` | 1 Px | Å |
| `apt_py_angstrom_f32` | 2 Py | Å |
| `apt_pz_angstrom_f32` | 3 Pz | Å |
| `apt_mass_to_charge_da_f32` | 4 Mass | Da |
| `apt_vdc_kv_f32` | 7 Vdc | kV |
| `apt_tof_us_f32` | 8 ToF | µs |
| `apt_detector_x_cm_f32` | 9 Xdtc | cm |
| `apt_detector_y_cm_f32` | 10 Ydtc | cm |

Dropped columns:

- The ReadMe marks columns 5 (ClusterID), 11 (MCP amplitude),
  12 (VdcShankAngle) and 13-14 (FourierR/I) "Not used". The build **asserts**
  that they are all zero in every file and fails otherwise. Range probes on
  six files across all five oxides found them all zero.
- Column 6, PulseNb, is a monotone pulse counter stored as float32. It loses
  integer precision above 2^24, and values reach about 1.6e7 in the probes.
  It is a proxy counter, not a measurement, so it is dropped. Its per-file
  min and max are recorded in `filtered/<id>/ingest_stats.json`.

Missing values: none are expected. Any NaN or infinity, a bad header or
alignment, a non-zero "Not used" column, or a constant sample fails the
recipe.

Realized output: 8 series × 30 samples = 240 samples. Each series holds
58,197,304 bytes, so the primary output totals 465,578,432 bytes. The median
sample has about 388,000 values. The sample index rows carry oxide,
reconstruction, specimen, laser PE, detection rate, temperature, source
SHA-256, min/max, distinct count and sample SHA-256.

`verify.sh` re-derives each sample independently with `struct.iter_unpack`
over the 14-float records. It compares bytes and the index fields, re-checks
the source SHA-256 and the zero columns, rejects constant, low-cardinality
or duplicate samples, and checks the manifest totals.

## Notes and caveats

- Novelty: `tools/autocollect/novelty.py` finds no atom-probe or
  field-evaporation material in local recipes, the registry, the ledger or
  the downstream corpus. Its only hits are substring noise on "ato". The
  closest local material: `wwpdb_atom_coords_f32` holds atomic coordinates in
  Å, which may resemble Px/Py/Pz. Mass-to-charge (spiky isotope and
  charge-state peaks), ToF and the quantized detector hit positions are the
  distinctive series.
- Vdc is a slowly ramped, stepwise control reading: long runs of identical
  values, with roughly 6-24 distinct values per 2,000 ions in the probes. It
  is a genuine measured quantity, but it compresses far better than the
  other series.
- Realized build, Vdc: 99.2% of values equal the previous value. The
  distinct/value ratio per sample is 0.03-0.5%, with ranges of 2.66-8.57 kV.
- Xdtc/Ydtc sit on a fine detector lattice of about 800-900 distinct values
  per 2,000 ions. Realized distinct/value ratio per sample: 0.13-0.55%.
- Mass and ToF have a small near-zero tail of noise or unranged hits:
  0.7% of Mass values and 2.7% of ToF values are below 0.5. They are kept
  as-is.
- Realized distinct/value ratios: Px/Py about 99%, Pz 97-99%, Mass 46-84%,
  ToF 18-51%.
- PulseNb maxima in the build reach about 16,777,1xx, just under 2^24. This
  is consistent with the counter saturating or wrapping at the float32
  integer limit, which is another reason to drop it.
- Within each oxide, several selected segments come from the same specimen
  tip (consecutive segments at different laser PE). They are disjoint ion
  sets.
- Version 1.0.0 is the only published version, according to ReadMe item 18.
