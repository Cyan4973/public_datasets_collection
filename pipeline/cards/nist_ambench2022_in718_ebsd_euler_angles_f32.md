# AM Bench 2022 IN718 Serial-Sectioning EBSD (EMsoft Dictionary-Indexed, Refined) Crystal-Orientation Maps: Bunge Euler Angles per Pixel, Float32

- Candidate id: `nist_ambench2022_in718_ebsd_euler_angles_f32`
- Width: float32
- Quantity: Crystal orientation of each 1 µm EBSD map pixel as Bunge Euler angles (φ1, Φ, φ2 in degrees, 3 decimals). Optional second series: dictionary-indexing dot-product confidence (MAD column, 5 decimals). One 750×750 map per serial section of a laser-powder-bed-fusion IN718 (FCC Ni) build.
- Source: https://doi.org/10.18434/mds2-2767
- Resources: https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2767, https://data.nist.gov/od/ds/ark:/88434/mds2-2767/Section%20Data/EBSD_Indexed%20Sections/LEROY_0118_EBSD_1_Section_419_DI_REFINED_masked.ctf
- License: NIST public data (17 U.S.C. §105); NIST open license
- License evidence: https://www.nist.gov/open/license
- License quote: Data/works created by NIST employees that are not covered by the Standard Reference Data Act are subject to 17 U.S.C. §105 and generally are not subject to copyright protection within the United States. (RMM record license field for mds2-2767: https://www.nist.gov/open/license)
- Natural record: One '.../Section Data/EBSD_Indexed Sections/LEROY_0118_EBSD_1_Section_NNN_DI_REFINED_masked.ctf' file = one serial section's EBSD orientation map (XCells=YCells=750, 562,500 pixels). 512 sections, each about 31.8 MB of CTF text.
- Estimated samples: 28
- Estimated primary values: 47,250,000
- Estimated download bytes: 890,000,000
- Estimated primary bytes: 189,000,000
- Decode path: Pure-stdlib text parse. Skip the CTF header up to the 'Phase\tX\tY\tBands\tError\tEuler1\tEuler2\tEuler3\tMAD\tBC\tBS' line, then split tab rows and pack Euler1/2/3 (and optionally MAD) with struct '<f' in row-major scan order. A 3-decimal degree value up to 360.000 has ≤6 significant digits, so float32 holds it faithfully; compute index min/max from the stored float32.
- Novelty kind: new_quantity
- Measurement type: crystal_orientation_map
- Instrument line: SEM-EBSD serial sectioning (AFRL/NIST AM Bench), EMsoft dictionary-indexed and refined orientations
- Archive collection: NIST MIDAS Public Data Repository (data.nist.gov), AM Bench 2022 mds2-2767
- Novelty evidence: Local EBSD coverage: Kikuchi patterns (zenodo_nordif u8, zenodo_silicon u16) and the band-contrast/band-slope quality rasters zenodo_nakhlite_ebsd_band_contrast_slope_u8 (ebsd_indexing_quality_map). There are no crystal-orientation (Euler angle) fields at any width; the novelty vocabulary has no orientation-map type. novelty.py --url on mds2-2767 matches only the NIST host (another record); --terms 'AM Bench' euler ctf show no orientation family. Orientation fields are piecewise-smooth within grains, jump at grain boundaries, wrap at 0/360°, and are noisy in masked (Error=-3) regions, a distinctive statistical regime.
- Homogeneity: Single specimen (AMB2022 IN718 LEROY_0118 serial-sectioning stack), single indexing pipeline (EMsoft 5.0 dictionary indexing + refinement), identical grid (750×750, 1.0 µm step), identical CTF columns. Use only the raw 'Section Data/EBSD_Indexed Sections' files, not the 'Warped and Registered' resampled copies (same sections re-gridded = duplicates). Sample sections at even spacing (e.g. every ~18th of 512) for diversity.
- Risks: 1) Source is ASCII text, so float32 is a representation choice; precedent is nakhlite u8 from the same CTF family, but the judge may question text→f32 (3-decimal degrees fit f32 exactly enough). 2) Neighbouring serial sections are spatially correlated (1 µm apart), so even spacing is needed. 3) Download/primary ratio is about 4.7:1 because of the text format. 4) The data were authored by AFRL (US Government work) and are published under the NIST open-license statement. 5) Masked pixels (Error=-3) carry noisy Euler angles; keep them, since they are part of the native map.
- Probe evidence: RMM record lists 512 'EBSD_Indexed Sections' .ctf files of 31,752,320-31,855,405 B (16.29 GB total) plus 512 warped copies. A 3.5 KB range GET returned the CTF header: EMsoft v5_0_20220217, XCells 750, YCells 750, X/YStep 1.0, phase Ni FCC (225), columns Phase X Y Bands Error Euler1 Euler2 Euler3 MAD BC BS. Mid-file ranges at 16 MB and 31 MB show smooth in-grain rows (e.g. 64.985 5.519 219.131) and noisy masked rows (Error -3).

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_233229_067457.jsonl`).
