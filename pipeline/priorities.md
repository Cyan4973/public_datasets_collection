# Autocollect user priorities

Read by the driver into every scout prompt.

## Campaign goal: genuinely original numeric regimes (+100 families per width)

The combined corpus now exceeds **3,400 reference families** across 8, 16, 32
and 64 bits (739 accepted local recipes plus wired downstream TRAINING and OOD
families). Every built recipe is now gated by **Strict v2**
(`tools/autocollect/strict_v2.py` via `zlsim.py gate`), matching the downstream
quantitative redundancy check (`ood_redundancy_check.py`): a candidate is
auto-rejected if all primary series satisfy `fdist < 0.15` (20-feature
`NumericFeaturesV2` RMS z-distance), `d_bf < 5%` (depth-3 OpenZL oracle best
ratio), `c_top3 < 10%` (top-3 depth-3 codec profile), and `d_gap < 3 pts` (or
both at Transformer parity `gap >= -2%`) against ANY existing family.

The main challenge of this +100/width campaign is **true statistical and
compression-regime originality**, not merely a new scientific label on an
already-saturated byte distribution:

- **Avoid saturated noisy/smooth dense float clusters (especially 32-bit and
  64-bit)**: empirical Strict v2 audits show that generic smooth/noisy dense
  `f32`/`f64` arrays compressing at `~1.14–1.38x` (random mantissa bits + bell
  exponents — e.g., generic 3D coordinates/torques/forces/field-errors/spectra/
  dense neural weights/generic PDE floats) almost always collide with existing
  families (`fdist = 0.01–0.10`, `d_bf < 3%`) and get rejected after a full build.
- **Strongly prioritize structurally distinct numeric regimes across all 4
  widths**:
  - **32-bit & 64-bit**: prioritize **native `i32`/`u32`/`i64`/`u64`** with
    real magnitude/ordering structure (fixed-point/ADC/TDC/photon/encoder/
    counter streams, financial/order-book/exchange/network/telemetry counts &
    latencies, CSR/graph/mesh/genomic offsets & positions, sparse matrix
    indices/values, quantized/tick-lattice prices/volumes, high-precision
    timestamps/intervals with real bursty/multi-regime dynamics, integer
    simulation/physics state arrays) AND **genuinely structured `f32`/`f64`**
    (sparse, piecewise-constant, low-cardinality, quantized/rounded, heavy
    runs/motifs, multi-regime, or high-compressibility `> 2x` fields — NOT
    generic `~1.2x` noisy floats).
  - **8-bit & 16-bit**: prioritize **discrete, structured, sparse, quantized,
    categorical, mask/quality/flag/status, run-heavy, motif-rich, or
    non-standard instrument regimes** (e.g. metrology/diffraction/scattering/
    chromatography/mass-spec/TDC/LiDAR/sonar/radar codes, discrete
    bioinformatics/genomics/conservation/alignment codes, symbolic/game/CAD/
    occupancy/voxel/segmentation maps, industrial/PLC/CAN/SCADA/power-grid
    register streams, structured `ieee754` `f16` or `bfloat16` tensors with
    distinct sparsity/quantization) rather than generic 8-bit grayscale photos
    or smooth 16-bit PCM/EEG/ECG/seismograms.
- **Prefer `new_modality` and `new_quantity`** (new `measurement_type` absent
  from `novelty.py --vocabulary`, or a genuinely unrepresented statistical
  process). Check `novelty.py --vocabulary` and `--list-width <W>` before
  searching.
- **One homogeneous component per series, no redundant symmetric siblings**:
  design candidates around clean single-component scalar streams (do not bundle
  interleaved `[x,y,z]`, `[re,im]`, `[I,Q]`, HWC `[R,G,B]`, or multi-column
  tables into one series; do not propose 6 statistically identical phases/axes
  when 1 representative covers the regime).
- **16-bit floats**: explicitly distinguish `float_format = "ieee754"` vs
  `float_format = "bfloat16"`.

## Secondary interest: distinct point-cloud fields from LAZ

`tools/laz/laszip.py` decodes LAZ in pure Python (LAS 1.0-1.4, point formats
0-3 and 6-8). Only propose LAZ sources that cover a genuinely uncollected field
or distinct sensor/platform regime (e.g., bathymetric/waveform/terrestrial/
mobile RGB/NIR or multi-return regimes not already covered), keeping one
homogeneous field per series.
