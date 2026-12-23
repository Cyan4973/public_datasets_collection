# UVA Dataverse Donarski HDCV fast-scan cyclic voltammetry current (int16)

Source: Donarski, E. (2026), *Replication Data for: Blue Light Enhances
Background Current and Dopamine Sensitivity of Carbon-Fiber Microelectrodes
During Fast-Scan Cyclic Voltammetry*, University of Virginia Dataverse,
doi:10.18130/V3/CSSH1Y, version 1.0, **CC0 1.0** (set on the dataset version
in the Dataverse API, `latestVersion.license.rightsIdentifier = "CC0-1.0"`;
no file is restricted).

## Material

Raw HDCV acquisition files (UNC HDCV LabVIEW program) of fast-scan cyclic
voltammetry (FSCV): a carbon-fiber microelectrode in mouse nucleus accumbens
slices (C57WT, A1AKO, A2AKO, with dLight / GRAB-DA expression) or in a flow cell
("No Tissue") is driven with a -0.4 to +1.3 V triangle at 400 V/s every
100 ms, and the current is sampled at 100 kHz, giving 850 points per scan.
Conditions vary between runs: blue, green or yellow light on or off, dopamine
injections, and drug trials. They change the Faradaic and photocurrent
components on top of the same large capacitive charging background. Each
`.hdcv` file is one continuous acquisition run of 15 to 2,400 scans.

The series is the working-electrode current only. The applied waveform and
the two all-zero waveforms in the file header are not emitted.

## Format (reverse-engineered, no public spec)

Big-endian LabVIEW flattened data:

- a preamble (`i32 9990, i32 65, ...`), then `u32 L` at 0x41 and L bytes of
  INI-style config;
- `u32 3` and three LabVIEW waveforms (16-byte t0, `f64 dt=1e-5`, `u32 10000`,
  10000 × f32, variant attributes). Waveform 0 is the applied triangle and has
  the attribute `RealPoints = 850`;
- dims `u32 n_scans, u32 1, u32 850`, then `n_scans × 850` f32 current in nA,
  scan-major, running exactly to EOF.

The roughly 120 kB between the config and the current block, which the scout
saw as "unexplained", is the three waveforms. There is no trailing block in any
gain-1000 file: for all 511 of them, the file size equals config end + 120,273
+ 12 + 3,400 × n_scans. `scripts/hdcv.py` walks this structure. It requires
a unique dims triple whose payload ends at EOF, so a trailing block would be a
hard failure. `scripts/selftest_hdcv.py` checks the parser on synthetic files,
including the rejection paths, and runs at the start of every build.

## Conversion

The float32 values are an exact image of 16-bit DAQ codes through the
acquisition card's **cubic scaling polynomial**, not a pure affine map. A
per-file linear fit leaves a smooth cubic residual that reaches 0.0107 code at
|code| ~ 14,000, enough to fail a 0.01-code check (file 115668 failed the first
build with the affine model). Neighbouring distinct values always differ by an
integer number of steps (to within 0.0014 code), so the codes themselves are
unambiguous.

The build pins one polynomial for the Analog-in-0 gain-1000 channel,
`current_nA = c0 + c1*code + c2*code^2 + c3*code^3`, with
`c0 = 0.07110841831474085`, `c1 = 0.3222329302722376`,
`c2 = -4.9235537379052435e-12` and `c3 = 2.713123882687501e-15`. These come
from one least-squares fit on all 29,497 distinct (code, value) pairs of the
192 pinned files, codes -14514..15293, with no code collisions. A degree-4
term does not reduce the residual. For each distinct value the build inverts
the polynomial by Newton iteration and takes the nearest integer. It then
requires a residual `|v - P(code)| / P'(code)` under 0.01 code, a strictly
increasing value-to-code map, and int16 range. Codes are written as
little-endian int16. The observed worst residual is 0.00076 code over all
84.9 M values, which is float32 rounding.

Because the polynomial is shared, the codes are **absolute and consistent
across files**: code 0 is 0.0711 nA in every file. They match the ADC words up
to one dataset-wide constant offset, if the card's native zero differs. Each
file's linear slope (0.32223296 to 0.32223330 nA per code) is recorded in
`samples.jsonl` as a gain sanity check, along with the residual.

Gain-200 files (step 0.06441 nA) form a different lattice and are excluded.

## Selection and scope

All 574 `.hdcv` headers were probed with 8 KiB range requests
(`discover.sh`). 511 files have the standard config at Analog-in-0 gain 1000.
The other 63 are gain 200, including every file in both "PC Buffer"
directories. For each of the 16 remaining experiment-day directories,
`scripts/select_files.py` keeps the largest evenly spaced subset, in label
order so that conditions are spread, whose total fits 25,000,000 bytes.

Pinned result (`files.tsv`, sorted by datafile id, with size, Dataverse MD5
and scan count): **192 files, 363,086,436 download bytes, 99,825 scans**. The
build output is 192 samples, 84,851,250 int16 values, 169,702,500 bytes. Six of
the selected files are "No Tissue" flow-cell runs. The rest are slice
recordings.

## Running

```bash
bash staging/uva_dataverse_donarski_hdcv_fscv_carbon_fiber_current_i16/download.sh
bash staging/uva_dataverse_donarski_hdcv_fscv_carbon_fiber_current_i16/build.sh
bash staging/uva_dataverse_donarski_hdcv_fscv_carbon_fiber_current_i16/verify.sh
```

`download.sh` re-validates the dataset (DOI, title, version 1.0, CC0) and every
pinned file's metadata. It then fetches each file with resumable curl into a
`.part` file and checks its size and MD5. It also checks the HDCV structure,
the gain-1000 config and the scan count before renaming the file.
`verify.sh` re-reads the source floats independently and pairs them with the
emitted codes. The value-to-code map must be strictly increasing and have the
gain-1000 linear slope. A free per-file cubic fit must leave a residual under
0.01 code and stay within 0.01 code of the pinned polynomial over the file's
code range; the observed worst drift is 1e-5 code. The verifier's own copy of
the pinned polynomial must also leave a residual under 0.01 code. It also
checks the index and manifest totals, and rejects constant scans and files with
fewer than 100 distinct codes.
