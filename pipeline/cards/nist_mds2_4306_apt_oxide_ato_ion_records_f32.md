# NIST/PNNL Atom-Probe Tomography of Fe/Ni Oxides (CAMECA LEAP 4000X HR): Per-Ion Reconstructed Position, Mass-to-Charge, Time-of-Flight and Detector Hit Coordinates, Native Float32 ATO

- Candidate id: `nist_mds2_4306_apt_oxide_ato_ion_records_f32`
- Width: float32
- Quantity: Per detected field-evaporated ion: reconstructed real-space x,y,z (Å), corrected mass-to-charge ratio (Da), raw time of flight (µs), detector hit position X/Y (cm), standing voltage Vdc (kV) and pulse-number index. Builder should keep the 7-9 populated columns as separate homogeneous per-field series and drop the 4-5 columns the README marks 'Not used' (all zero).
- Source: https://doi.org/10.18434/mds2-4306
- Resources: https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-4306, https://data.nist.gov/od/ds/mds2-4306/ReadMe.txt, https://data.nist.gov/od/ds/mds2-4306/Fe2O3%20HR%20Data%2FFe2O3%20-%20HR%20ATO%2FR31_04419-v04.ato, https://data.nist.gov/od/ds/mds2-4306/Fe2O3-HR.csv
- License: NIST public data (17 U.S.C. §105, not subject to US copyright); NIST open license
- License evidence: https://www.nist.gov/open/license
- License quote: Data/works created by NIST employees that are not covered by the Standard Reference Data Act are subject to 17 U.S.C. §105 and generally are not subject to copyright protection within the United States. (Record license field: https://www.nist.gov/open/license; ReadMe: 'This data is publicly available according to the NIST statements of copyright, fair use and licensing'.)
- Natural record: One .ato file = the reconstruction of one (specimen, laser-pulse-energy / detection-rate) acquisition segment of a LEAP run. The CSV maps each version vNN to a distinct laser PE, e.g. R31_04418 v02=40 pJ, v03=20 pJ, v04=10 pJ, so versions are distinct ion sets, not re-reconstructions. Layout: 8-byte header (version 3) + N×14 little-endian float32.
- Estimated samples: 36
- Estimated primary values: 105,000,000
- Estimated download bytes: 840,000,000
- Estimated primary bytes: 420,000,000
- Decode path: Pure stdlib: struct.unpack('<2i') header, then struct.unpack_from('<14f') per 56-byte record (or array('f') + slicing). (size-8) % 56 == 0 was confirmed (19,665,080 B → 351,162 ions). Emit each populated column per file as a little-endian float32 series. Probe decode of the first records gave sensible values, e.g. mass 15.99/16.0 Da (O+), Vdc 6.684 kV, ToF ~1.14 µs, detector XY within ±1.3 cm.
- Novelty kind: new_modality
- Measurement type: atom_probe_ion_reconstruction
- Instrument line: CAMECA LEAP 4000X HR laser-pulsed reflectron atom probe (IVAS 3.8 reconstructions)
- Archive collection: NIST MIDAS Public Data Repository (data.nist.gov), mds2-4306
- Novelty evidence: novelty.py --terms 'atom probe' ato oxide: no recipe, registry, ledger or downstream matches. The URL matches only the NIST host (nist_ammt_overhang_x16_meltpool_camera_u8 uses another record, mds2-2309). Atom-probe tomography (field-evaporation time-of-flight mass spectrometry with 3-D reconstruction) is absent from novelty.py --vocabulary at every width. Mass-to-charge sits on discrete isotope/charge-state peaks (16, 8, 18.6, 28 Da...), and that distribution resembles nothing in the corpus.
- Homogeneity: Restrict to the HR platform (LEAP 4000X HR reflectron; 38 runs, 214 ATO files, 5.87 GB) and exclude the 12 straight-flight-path 'Si' runs (LEAP 3000X Si), whose ToF/mass scale differs. Same IVAS export and same 14-column format throughout. Oxides FeO/Fe2O3/Fe3O4/NiO/NiFe2O4 with varied laser PE and temperature are within one measurement regime. Keep each column as its own series rather than an interleaved record stream.
- Risks: 1) Pulse-number index is a monotone counter stored as float32; it may be proxy-like, so the builder can drop it or keep it as auxiliary. 2) The data were collected at PNNL/EMSL (DOE) and published by NIST under its open-license statement; the NIST record license field covers them, but authorship is mixed. 3) The HR ATO total (5.87 GB) is far over the cap, so take about 36 files spread across the five oxides and laser energies (median file 23 MB). 4) Ion positions in Å are smooth-ish point-cloud coordinates, but the mass/ToF/detector series give clear byte-level distinctness.
- Probe evidence: RMM API record lists 214 HR .ato (790+832+467+1627+2151 MB) plus 12 Si runs, each with a .sha256. A 4 KB range GET on R31_04419-v04.ato returned HTTP 206; the header decoded as (0,3) and the records as plausible 14-float rows. ReadMe.txt gives the column definitions; Fe2O3-HR.csv maps versions to laser PE / detection rate / temperature.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_233229_067457.jsonl`).
