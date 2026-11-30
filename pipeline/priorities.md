# Autocollect user priorities

Read by the driver into every scout prompt.

## Campaign goal: genuinely new data nature (+50 families per width)

The corpus already has 520+ accepted recipes across 8, 16, 32 and 64 bits.
The primary difficulty and top priority for this campaign is **genuine
cross-domain novelty**: new physical phenomena, sensing modalities,
scientific/industrial/engineering instruments, simulation classes, or
structural data-generating processes whose numeric behavior is truly
different from what is already collected.

- Strongly prefer `new_modality` and `new_quantity` (new `measurement_type`
  absent from `novelty.py --vocabulary`, or a genuinely distinct physical /
  statistical regime).
- Avoid proposing "different samples from an already-covered kind of data":
  do **not** chase yet another LLM hidden-state or video VAE latent cache,
  another standard hydrophone / seismogram / EEG / ECG / MRI / CT scan,
  another Sentinel / MODIS / NOAA gridded weather/ocean product of an
  already-collected variable class, or another column/slice of a source
  already represented in `datasets/`.
- Check `python3 tools/autocollect/novelty.py --vocabulary` and
  `--list-width <W>` carefully before searching; actively seek
  underrepresented or absent domains (e.g., industrial/manufacturing/metrology
  sensors, robotics/control/actuators, particle/nuclear/plasma/accelerator
  detectors, crystallography/scattering/spectrometry/chromatography,
  hydrology/glaciology/geodesy/subsurface geophysics, acoustics/ultrasound/
  radar/sonar/RF outside already-mined archives, power-grid/battery/thermal/
  structural monitoring, materials/CFD/FEM/molecular/astrophysics simulations,
  biologging/ecology/agriculture, discrete/event/timing/network/systems
  telemetry with genuine magnitude meaning).
- For 16-bit floats, remember to explicitly identify IEEE 754 binary16
  (`float_format = "ieee754"`) vs bfloat16 (`float_format = "bfloat16"`).

## Secondary interest: distinct point-cloud fields from LAZ

`tools/laz/laszip.py` decodes LAZ in pure Python (LAS 1.0-1.4, point formats
0-3 and 6-8; about 60,000 points/s). Several aerial LiDAR fields are already
collected (classification u8, return number u8, scan angle i8/i16, intensity
u16, X/Z i32, GPS time f64), so only propose LAZ sources that cover a
genuinely uncollected field or distinct sensor/platform regime (for example
mobile/terrestrial/photogrammetric RGB or NIR channels, waveform/bathymetric
regimes, or multi-return geometry not already represented). Keep one
homogeneous field and sensor regime per family.
