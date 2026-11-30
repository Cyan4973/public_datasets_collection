# TASVideos Published Nintendo 64 Tool-Assisted Speedruns (CC BY 2.0): Native Int8 Per-Frame Analog Control-Stick X/Y Deflection of Controller 1, One Sample per Published Movie, Int8

- Candidate id: `tasvideos_n64_tas_analog_stick_i8`
- Width: int8
- Quantity: N64 analog control-stick deflection, signed 8-bit X and Y axis values (about -128..127) entered once per video frame (60 Hz), controller port 1, interleaved X,Y per frame
- Source: https://tasvideos.org/Movies-N64
- Resources: https://tasvideos.org/api/v1/publications?systems=N64&pageSize=100&currentPage=1, https://tasvideos.org/530M?handler=Download, https://tasvideos.org/3243M?handler=Download, https://tasvideos.org/SiteLicense
- License: CC-BY-2.0
- License evidence: https://tasvideos.org/SiteLicense
- License quote: All content on the site is under the Creative Commons Attribution 2.0 license. (The site itself is GPLv3.) [SiteRules adds: 'The license used for Movies and User Files requires attribution.']
- Natural record: One published TAS movie file: the per-frame input log of controller 1 over the whole run, emitted as an interleaved int8 X,Y stream (2 values per frame). Mupen64-rr .m64: 1024-byte header, then 4 bytes per frame per active controller (2 button bytes, int8 X, int8 Y). BizHawk .bk2: zip member 'Input Log.txt', one '|..| X, Y,buttons|' line per frame.
- Estimated samples: 90
- Estimated primary values: 33,000,000
- Estimated download bytes: 15,000,000
- Estimated primary bytes: 33,000,000
- Decode path: download.sh: curl the TASVideos API JSON (systems=N64, pageSize=100, 2 pages, about 105 current publications), then curl each '<id>M?handler=Download' (a zip wrapping the .m64 or .bk2, 7-300 KB each). build: stdlib zipfile. For .m64, check the 'M64\x1a' magic, read the controller count/flags at 0x15/0x20, step 4*ncontrollers bytes per frame from 0x400, take bytes 2-3 of controller 1 as struct 'b'. For .bk2, open the inner zip and parse 'Input Log.txt', taking the first two comma fields of the P1 group as int. Skip .gzm/.bkm (3 movies). Drop movies whose stick stream is more than about 98% zeros as degenerate.
- Novelty kind: new_modality
- Measurement type: game_controller_analog_input
- Instrument line: nintendo64_controller_analog_stick
- Archive collection: tasvideos.org_publications
- Novelty evidence: novelty.py --url https://tasvideos.org/ found no URL matches and no recipe, registry, ledger or downstream term hits for tasvideos/joystick/bizhawk. --type game_controller_analog_input has 0 members. The nearest types are flight_controller_actuator_command (PX4 f32 normalized autopilot output) and ui_pointer_trace (f32 mouse traces). Statistics differ from everything held: frame-locked step/hold signals with ±127/-128 saturation plateaus, symmetric magic angles (±65, ±89) and long neutral runs.
- Homogeneity: One device encoding: the N64 controller's native signed 8-bit stick axes, identical in both emulator file formats (m64 binary, bk2 text of the same int8). One generation process: frame-by-frame TAS input on a 60 Hz frame clock. Controller 1 only. Do not mix in GameCube DTM (uint8 centred at 128) or other systems.
- Risks: (1) Zero-dominance: measured zero fractions are 53-66% for X and 56-87% for Y (MK64 66%/87%, SM64 1-key 57%/56%, GoldenEye 53%/59%); the judge may flag a dominant value, so drop near-all-zero movies (Tetrisphere is 100% zero). (2) Rule-2 reading: these are authored control inputs, but they are genuine stick-deflection magnitudes consumed by the console. (3) Multi-controller m64 files (GoldenEye has 2) need the correct frame stride from the header. (4) Download URLs are site handlers, so pin publication ids, file names, sizes and SHA. (5) Record per-publication authors from the API for CC BY attribution.
- Probe evidence: API pages 1-3 (pageSize=100) returned 105 current N64 publications: 62 bk2, 40 m64, 2 bkm, 1 gzm, 17,738,365 frames in total, the largest 1.41M frames. Fetched 4 small movie zips (7-85 KB) to validate decoding. 530 Tetrisphere m64: magic M64\x1a v3, 27,087 frames, all zero. 3243 Mario Kart 64 bk2: 73,999 frames, X range -128..127, zero 66%. 4490 SM64 bk2: 15,539 frames, zero 57%. 1750 GoldenEye m64: 2 controllers, zero 53%. The download handler returns application/octet-stream with filename <name>.zip. SiteLicense was fetched live on 2026-11-30.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_152831_358386.jsonl`).
