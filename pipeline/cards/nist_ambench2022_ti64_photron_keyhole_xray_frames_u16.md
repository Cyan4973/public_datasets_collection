# Asynchronous AM Bench 2022 (NIST mds2-2525): High-Speed Synchrotron X-ray Imaging of Laser Melting Keyholes in Ti-6Al-4V — Raw Photron FASTCAM SA-Z Frames (50 kfps, 12-bit MSB-aligned), Native UInt16

- Candidate id: `nist_ambench2022_ti64_photron_keyhole_xray_frames_u16`
- Width: uint16
- Quantity: Raw high-speed X-ray transmission (scintillator-coupled) camera intensity codes during laser spot and scan melting of Ti-6Al-4V; 12-bit effective depth, MSB-aligned in 16-bit words (all values multiples of 16)
- Source: https://data.nist.gov/od/id/mds2-2525
- Resources: https://data.nist.gov/rmm/records?@id=ark:/88434/mds2-2525, https://data.nist.gov/od/ds/mds2-2525/Scan%20on%20Bare%20Metal_XrayImages_Raw.zip, https://data.nist.gov/od/ds/mds2-2525/Spot%20on%20Bare%20Metal_XrayImages_Raw.zip
- License: NIST open license (US Government work); RMM record license https://www.nist.gov/open/license, accessLevel public
- License evidence: https://www.nist.gov/open/license
- License quote: Pursuant to title 17 United States Code Section 105, works of NIST employees are not subject to copyright protection in the United States. (RMM record mds2-2525: "license": "https://www.nist.gov/open/license")
- Natural record: One raw camera frame (one uncompressed 16-bit TIFF in the zip): 1024x400 (scan run, 451 frames) or 640x600 (spot run, 451 frames).
- Estimated samples: 902
- Estimated primary values: 357,918,400
- Estimated download bytes: 389,361,224
- Estimated primary bytes: 715,836,800
- Decode path: Pure stdlib: download the two pinned Raw zips (210,482,529 and 178,878,695 bytes), parse the zip central directory, inflate each .tif (deflate, raw zlib), read the little-endian TIFF IFD (256/257 width/height, 258=16, 259=1 uncompressed, 100 strips with StripOffsets array, first strip at byte 8, contiguous), and write W*H uint16 unchanged. Skip .cih and Thumbs.db. Assert BitsPerSample 16, Compression 1, frame byte size 820146/768946.
- Novelty kind: new_modality
- Measurement type: high_speed_synchrotron_xray_imaging
- Instrument line: photron_fastcam_saz_xray_keyhole
- Archive collection: data.nist.gov/mds2-2525
- Novelty evidence: novelty.py --url https://data.nist.gov/od/id/mds2-2525 --terms keyhole photron 'x-ray imaging' absorptance: no recipe, registry, ledger, or downstream match ('photron' matches only fairmast_rba_photron_fast_camera_u8, a visible tokamak camera at 8 bits). No high-speed synchrotron X-ray imaging of melt dynamics exists in the corpus; the nearest are projection_radiograph (medical CR/mammography) and am_meltpool_monitoring_image (visible coaxial camera, u8). Proposed measurement_type high_speed_synchrotron_xray_imaging (novelty.py --type: 0 members).
- Homogeneity: Same camera (FASTCAM SA-Z 2100K, 50,000 fps, 1/400000 s shutter, 12-bit MSB-aligned), same X-ray setup and material (Ti-6Al-4V bare plate), same date series. Two runs with different ROI geometry (1024x400 scan, 640x600 spot), but the same DN scale (p1 ~6200-6650, median ~9330, p99 ~43500-48600).
- Risks: Only two experiments, so the 902 frames are highly temporally correlated. 12-bit MSB-aligned codes may make zlsim match it to tumvi_euroc_1024_cam_frames_u16 / cirad P4M raw frames or projection radiographs. The beamline isn't verified in my probes (README not read). The record's processed zips must be excluded (Raw only). URL spaces must be percent-encoded exactly as the RMM downloadURL (unencoded URLs return HTML). Weaker of the two candidates.
- Probe evidence: RMM record lists 28 files, 526 MB total, license nist open. Range-read the tail of both Raw zips: 453 entries (451 .tif of 820,146 bytes + .cih + Thumbs.db) and 452 entries (451 .tif of 768,946 bytes + Thumbs.db), all deflate. Inflated .cih: 'Camera Type : FASTCAM SA-Z type 2100K-M-64GB', 'Record Rate(fps) : 50000', 'Image Width : 1024', 'Image Height : 400', 'Color Bit : 16', 'EffectiveBit Depth : 12', 'EffectiveBit Side : Higher'. Frame 200 (scan): min 2400, p1 6656, p50 9344, p99 48608, max 65520, 3662 distinct, all %16==0. Frame 226 (spot, 640x600): p1 6192, p50 9328, p99 43520, max 47440.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_135311_659803.jsonl`).
