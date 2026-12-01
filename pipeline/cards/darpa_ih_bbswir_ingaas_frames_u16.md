# DARPA Invisible Headlights Off-Road Navigation Dataset (Kitware, CC BY 4.0), April 2021 Campaign: Broadband SWIR (InGaAs) Camera Raw Frames 1280x1024, Native UInt16 Counts

- Candidate id: `darpa_ih_bbswir_ingaas_frames_u16`
- Width: uint16
- Quantity: Raw short-wave-infrared broadband camera digital counts (uint16, ~11 significant bits, observed 192..1641) per pixel of 1280x1024 frames from a vehicle-mounted off-road sensor rig
- Source: https://registry.opendata.aws/darpa-invisible-headlights/
- Resources: https://ihdataset-01.s3.us-east-2.amazonaws.com/?list-type=2&prefix=IHTest_202104_DistStA/, https://ihdataset-01.s3.us-east-2.amazonaws.com/IHTest_202104_DistStA/Path0_DistStA/Path0_BBSWIR_DistStA/IHTest_202104_Path0_Step1_BBSWIR_DistStA.hdr, https://ihdataset-01.s3.us-east-2.amazonaws.com/IHTest_202104_DistStA/Path0_DistStA/Path0_BBSWIR_DistStA/IHTest_202104_Path0_Step1_BBSWIR_DistStA.raw
- License: CC BY 4.0 (Distribution Statement A: approved for public release, unlimited)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/darpa-invisible-headlights.yaml
- License quote: License: "This work is licensed under CC BY 4.0. This dataset was developed with funding from the Defense Advanced Research Projects Agency (DARPA). Distribution Statement A: Approved for public release. Distribution is unlimited."
- Natural record: One camera frame (one BSQ band) of a BBSWIR collect: 1280x1024 uint16 = 1,310,720 values; take one mid-sequence frame per selected collect file so frames are not near-duplicates.
- Estimated samples: 128
- Estimated primary values: 167,772,160
- Estimated download bytes: 335,600,000
- Estimated primary bytes: 335,544,320
- Decode path: Pure stdlib: fetch each pinned ENVI .hdr (require samples=1280, lines=1024, data type=12, interleave=BSQ, byte order=0, header offset=0), then byte-range GET exactly one frame (offset = k*2,621,440) from the .raw and emit it as uint16 LE. Pin keys, sizes, ETags and frame indices; verify frame length and value range.
- Novelty kind: new_modality
- Measurement type: swir_camera_frame
- Instrument line: DARPA Invisible Headlights vehicle sensor rig, broadband SWIR InGaAs camera (1280x1024)
- Archive collection: aws_open_data_darpa_invisible_headlights
- Novelty evidence: novelty.py --url ihdataset-01: no matches; terms swir/ingaas only hit unrelated SPHEREx f32 and Venere NIR hyperspectral. No SWIR (0.9-1.7 um InGaAs) broadband camera imagery exists locally or downstream. Existing 16-bit camera families are visible/NIR CMOS (TUM VI, P4M NIR, HDR+ Bayer), LWIR T-linear thermal (FLIR Vue) and space detectors. --type swir_camera_frame: 0 matches.
- Homogeneity: Restrict to the IHTest_202104 campaign and the BBSWIR sensor only (388 .raw files across 29 paths). All checked headers are 1280x1024, data type 12, BSQ. Do not mix in other campaigns: the 202108 broadband MWIR files are triplicated, rescaled 844-level products, so those processing chains differ.
- Risks: zlsim: low-contrast natural scenes (frame p1-p99 about 348-722 or 473-977 DN, temporal noise ~17 DN, zlib ~0.53-0.56) may be compression-equivalent to existing u16 camera-frame families (TUM VI, NIRCam ramps, HDR+). The camera model and bit depth are not documented in the headers. Some files are very large (up to 13 GB), so range reads are mandatory. Treat as moderate-risk.
- Probe evidence: Anonymous S3 listing of 45,941 keys under IHTest_202104_DistStA/ found 388 BBSWIR .raw files (266 x 474,480,640 B = 181 frames, 74 x 471,859,200, 40 x 789,053,440, plus a few large). Header (Path0 Step1): samples 1280, lines 1024, bands 181, data type 12, BSQ, byte order 0. Range-read frame 90 of Path0_Step1: min 192, p1 473, median 838, p99 977, max 1641, 988 distinct, zlib 0.564. Frames 60/61 of Path0_Step1_Collect4: median 630, 685-689 distinct, 87% of pixels differ between consecutive frames (not duplicated), zlib 0.534.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_173858_603922.jsonl`).
