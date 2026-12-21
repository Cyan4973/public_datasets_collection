# MAVEN IUVS (Imaging Ultraviolet Spectrograph, LASP; NASA PDS Atmospheres iuvs_raw_bundle, NASA-led mission data CC0): Level-1A Apoapse Disk-Imaging MUV Channel Raw Detector DN Cubes, Onboard-Binned and Decompressed to a ~12-Significant-Bit Lattice, One L1A FITS File per Sample, Native Big-Endian Int32

- Candidate id: `nasa_pds_maven_iuvs_l1a_apoapse_muv_raw_dn_i32`
- Width: int32
- Quantity: Raw MUV (180-340 nm) DN per onboard spectral x spatial bin per integration (apoapse disk scans). Every value is even, values in [2^k, 2^(k+1)) are multiples of about 2^(k-11), and the night/day distribution is bimodal.
- Source: https://pds-atmospheres.nmsu.edu/PDS/data/PDS4/MAVEN/iuvs_raw_bundle/
- Resources: https://pds-atmospheres.nmsu.edu/PDS/data/PDS4/MAVEN/iuvs_raw_bundle/l1a/disk/, https://pds-atmospheres.nmsu.edu/PDS/data/PDS4/MAVEN/iuvs_raw_bundle/l1a/disk/2019/03/mvn_iuv_l1a_apoapse-orbit08629-muv_20190301T000925_v13_r01.fits, https://science.data.nasa.gov/about/license
- License: CC0-1.0 (NASA Science Data license, NASA-led mission)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. The in-file header asks for acknowledgement and PI contact, a courtesy rather than a restriction.
- Natural record: One IUVS L1A observation file (apoapse MUV; darks, FUV and other modes excluded). The primary HDU is an int32 cube [integration][spatial][spectral], e.g. 384,104 values.
- Estimated samples: 120
- Estimated primary values: 45,000,000
- Estimated download bytes: 400,000,000
- Estimated primary bytes: 180,000,000
- Decode path: Plain FITS with the stdlib: header blocks to END, BITPIX=32, data at byte 2880, '>i' unpacked and re-emitted little-endian. BLANK=-1 fill counted. Discovery from Apache listings, filtered on XUV='MUV' and BIN_TBL.
- Novelty kind: new_source
- Measurement type: raw_space_frame
- Instrument line: MAVEN IUVS MUV channel, apoapse disk imaging
- Archive collection: nasa_pds_atmospheres
- Novelty evidence: No IUVS recipe in datasets/, staging/, the ledger, the registry or downstream (novelty --terms iuvs apoapse finds none). The 32-bit raw-frame families are linear counts; this is a decompressed log-lattice.
- Homogeneity: One channel, one mode, one unit, product version v13_r01. Pin the dominant BIN_TBL. One file per month, 2014-2025.
- Risks: Binning-table changes, variable sample sizes, possible .gz files, slow server, courtesy header text.
- Probe evidence: Range GET returned 206. Decoded orbit 08629: min 166, max 533,760, p50 33,160, 26,443 distinct, zlib 1.86x, lzma 2.53x, trailing zeros grow with octave. Echelle mode is hollow (max 22k).

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_144516_937859.jsonl`).
