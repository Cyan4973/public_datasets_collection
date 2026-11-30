# nmrXiv P156 (Herbarumin/Stagonolide Lactone Derivatives) Bruker TopSpin Processed 2-D NMR Spectra (COSY/HSQC/HMBC/NOESY 2rr), Native Little-Endian Int32

- Candidate id: `nmrxiv_p156_bruker_2d_processed_2rr_i32`
- Width: int32
- Quantity: Real part of processed two-dimensional NMR frequency-domain spectra (TopSpin 2rr, DTYPP=0 int32, scaled by 2^NC_proc), one F1×F2 matrix per experiment: homo- and heteronuclear correlation peaks on a noise floor.
- Source: https://nmrxiv.org/project/P156
- Resources: https://nmrxiv.org/api/v1/list/projects?page=2&per_page=100, https://s3.uni-jena.de/nmrxiv/production/archive/f358a381-1bec-45db-947c-b02c8478178f/chemistry-of-herbarumin-i-stagonolide-a-and-structurally-related-phytotoxic-ten-membered-lactones-oxidative-cleavage-stereospecific-epoxidation-transannulation-and-dimerization.zip
- License: CC-BY-4.0
- License evidence: https://nmrxiv.org/project/P156
- License quote: nmrXiv API project record NMRXIV:P156 (DOI 10.57992/nmrxiv.p156, is_public=true, is_published=true): license {"title": "Creative Commons Attribution 4.0 International (CC BY 4.0)", "spdx_id": "CC-BY-4.0", "url": "https://creativecommons.org/licenses/by/4.0/legalcode"}
- Natural record: One pdata/1/2rr member (one 2-D experiment) of the project ZIP. 93 are 4,194,304 B (1024×1024 int32) and 36 are 8,388,608 B.
- Estimated samples: 129
- Estimated primary values: 173,000,000
- Estimated download bytes: 525,000,000
- Estimated primary bytes: 692,000,000
- Decode path: Same proven pattern as nmrxiv_p90 (ZIP EOCD + central directory by range, then each member's exact byte range, raw DEFLATE via zlib, CRC check). P156 is a 1.32 GB ZIP with 6,215 entries. Parse the matching procs/proc2s JCAMP text for BYTORDP (0 = LE), DTYPP (0 = int32), SI/XDIM and NC_proc. Decode with struct/array('i'). Optionally de-tile the Bruker XDIM submatrices into row-major order, or keep native order.
- Novelty kind: new_quantity
- Measurement type: nmr_2d_spectrum
- Instrument line: Bruker Avance NMR spectrometers, TopSpin-processed 2rr (COSY/HSQC/HMBC/NOESY)
- Archive collection: nmrXiv (FSU Jena) project archives on s3.uni-jena.de, NMRXIV:P156
- Novelty evidence: Local NMR coverage is only nmrxiv_p90_bruker_1h_fid_f64: raw 1-D time-domain FIDs, float64, from another project archive. novelty.py --url on the P156 archive shows only a same-host path match to P90's different ZIP; --terms 2rr herbarumin gives no matches; there is no NMR family at 32-bit locally or downstream. Processed 2-D frequency-domain spectra (sparse cross-peaks, t1-noise ridges, large dynamic range) are a different data-generating process from decaying FIDs.
- Homogeneity: One project, one lab, one spectrometer workflow (TopSpin processing). All members are 2rr int32 LE (DTYPP=0, BYTORDP=0 verified on an HSQC member). Mix by type: 33 HMBC, 33 COSY, 32 HSQC, 18 NOESY, a few DIPSI/ROESY/HMQC. If the judge wants tighter homogeneity, keep only COSY+HSQC+HMBC (98 files) or a single type; all share the int32 scaling regime.
- Risks: 1) NC_proc scaling varies per spectrum (-10 in the probe), so absolute magnitudes vary, but the payload is still native integers. 2) The XDIM submatrix tiling must be handled consistently (native order is defensible). 3) Same archive host as an accepted f64 FID recipe, but a different project ZIP and a different quantity. 4) Magnitude-mode (HMBC/COSY) and phase-sensitive (HSQC/NOESY) spectra differ in sign statistics; consider separate series per experiment class.
- Probe evidence: ZIP central directory read by range: 129 2rr members, 692 MB uncompressed, 520.5 MB compressed. One HSQC member ('Compound 10/HSQC/pdata/1/2rr') was range-fetched and inflated: 4,194,304 B. Its procs give BYTORDP=0, DTYPP=0, NC_proc=-10, SI=1024, XDIM=1024. LE int32 values span -17,339,316 .. 292,885,780; 91.7% have |v| ≥ 2^16 and only 0.0002% are zero, so the upper bytes are used.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_233229_067457.jsonl`).
