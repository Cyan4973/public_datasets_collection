# EMPIAR-10017 Beta-Galactosidase Cryo-EM Micrographs from an FEI Falcon II Integrating Detector (4096x4096 frame-averaged MRC mode 2), Native Float32

- Candidate id: `empiar_10017_falcon_integrated_micrograph_f32`
- Width: float32
- Quantity: Frame-averaged integrating-mode electron intensity per detector pixel of a single-particle cryo-EM micrograph (MRC mode 2 float32, 4096x4096). Values are about 60,000-80,000 with shot noise (sd about 2,800) and a weak particle contrast.
- Source: https://www.ebi.ac.uk/empiar/EMPIAR-10017/
- Resources: https://ftp.ebi.ac.uk/empiar/world_availability/10017/data/, https://ftp.ebi.ac.uk/empiar/world_availability/10017/data/Falcon_2012_06_12-14_33_35_0.mrc, https://www.ebi.ac.uk/empiar/api/entry/EMPIAR-10017/, https://www.ebi.ac.uk/empiar/faq
- License: CC0-1.0
- License evidence: https://www.ebi.ac.uk/empiar/faq
- License quote: All data in EMPIAR is freely and publicly available to the global community under the CC0 license (quoted, and re-verified at download, by the accepted empiar_10511_k2_counting_movie_frames_u8 recipe)
- Natural record: One complete micrograph MRC file: 1024-byte header plus 4096x4096 float32 (16,777,216 values, 67,108,864 bytes of data).
- Estimated samples: 13
- Estimated primary values: 218,103,808
- Estimated download bytes: 872,415,744
- Estimated primary bytes: 872,415,744
- Decode path: Pure stdlib. Read the 1024-byte MRC header (nx, ny, nz = 4096, 4096, 1; mode = 2; nsymbt = 0) and copy the following nx*ny*4 bytes as little-endian float32. The header is verified by range GET: (4096, 4096, 1, 2, …), dmin 2302.0, dmax 89751.8, dmean 70866.9.
- Novelty kind: new_quantity
- Measurement type: cryoem_integrated_micrograph
- Instrument line: fei_falcon2_integrating_detector
- Archive collection: ftp.ebi.ac.uk/empiar
- Novelty evidence: There is no cryo-EM or TEM micrograph family at 32 bits. The existing EM families are empiar_10511_k2_counting_movie_frames_u8 (sparse electron-counting frames, 8-bit, zlsim WEAK), zenodo_tem_tilt_series_i16 (tem_image, 16-bit) and SEM BSE slices (8/16-bit). This is integrating-detector (Falcon II, 2012) frame-averaged data: dense, high-mean float intensities with a very different value regime. novelty.py --url matches EMPIAR only at host/path level (other entries). No registry or ledger hits for 10017.
- Homogeneity: A single entry, a single detector (Falcon II), the same session/date family (Falcon_2012_06_12-*), identical 4096x4096 mode-2 geometry, and one specimen (beta-galactosidase). Take an evenly spaced subset of the 84 micrographs (e.g. 13), not the 84 coordinate files or any particle stacks.
- Risks: (1) Novelty is the weakest of this set: arguably the same EM-imaging modality as tem_image and em_counting_frame, only a new detector regime and width. (2) Byte risk: a noisy float field around a constant mean could sit close to another dense noisy f32 image family (e.g. calibrated sky image or MRI) under zlsim. Values also show odd repeats: in one 64K-value window one value occurs 1728 times, probably defect-pixel replacement, so report the most-common-value fraction. (3) Only 84 records exist, so about 13 samples are capped by the 1 GB limit, not by availability. (4) The entry is 5.3 GB in total, so download.sh must fetch an explicit pinned file list only.
- Probe evidence: The EMPIAR API for EMPIAR-10017 lists imageset 'Beta-galactosidase micrographs + coordinates' as MRC, 32 BIT FLOAT, 84 images, 4096x4096, 5.3 GB. The FTP directory listing shows 84 .mrc files of 64M. HEAD Content-Length is 67109888. Range GET of header bytes 0-1023 gave mode 2. Range GET of 256 KB inside the data gave floats of 59675-80188 (mean 70691, sd 2814). Total probe transfer was under 1 MB.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_002715_176519.jsonl`).
