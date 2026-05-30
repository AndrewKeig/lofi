# Lo-fi batch converter

Batch-convert audio files to crushed lo-fi versions.

**Pipeline:** decode → optional FX → bit crush → encode

Requires **ffmpeg** and **ffprobe** on your PATH (`brew install ffmpeg` on macOS).

---

## Quick start

```bash
cd /path/to/audio-plugins/lofi

# Drop files into samples/, then run:
python3 convert_to_12bit.py
```

Defaults: 12-bit crush · WAV (pcm_s16le) · `samples/` → `output/` · all CPU cores used in parallel.

---

## Folder layout

```
lofi/
├── convert_to_12bit.py   # script
├── samples/              # default input — drop source files here
├── output/               # default output (created automatically)
└── output-*/             # preset runs use -o output-<name>
```

---

## All flags

### Core

| Flag | Default | Description |
|------|---------|-------------|
| `-i`, `--input-dir` | `samples/` | Source folder |
| `-o`, `--output-dir` | `output/` | Destination folder (created if missing) |
| `-j`, `--jobs` | CPU count | Parallel workers (1 = serial) |
| `--bit-depth` | `12` | Quantization depth (6–12; lower = grittier) |
| `--crunch-gain` | `1.2` | Pre-quantize drive (1.0–2.0; higher = more clipping) |
| `--crunch-mode` | `truncate` | `truncate` (harsher) or `round` (smoother) |
| `--sample-rate` | source | Resample Hz (e.g. `32000`, `22050`) |
| `--codec` | `pcm_s16le` | ffmpeg audio codec |
| `--ext` | `.wav` | Output file extension |
| `-b`, `--bitrate` | `64k` | Encoder bitrate (ignored for PCM codecs) |

### Dirty FX (also enabled by `--dirty`)

| Flag | Default | Description |
|------|---------|-------------|
| `--dirty` | off | Built-in dirty preset (8-bit, 22 kHz, mono + full FX chain) |
| `--mono` | off | Fold to mono |
| `--saturation` | off | Soft-clip drive before crush |
| `--sat-volume` | `2.0` | Pre-drive gain (1.0–3.0) |
| `--sat-threshold` | `0.7` | Clip knee point (0–1; lower = harder) |
| `--sat-param` | `2.0` | Clip curve shape (0.01–3.0) |
| `--acrusher` | off | ffmpeg acrusher (bit + sample reduction) |
| `--acrusher-bits` | `6.0` | Bit setting (1–64; typical 4–12) |
| `--acrusher-samples` | `2.0` | Sample-hold amount (1–250) |
| `--acrusher-mix` | `1.0` | Wet/dry blend (0–1) |
| `--acrusher-aa` | `0.2` | Anti-alias (0–1; lower = dirtier) |
| `--noise` | `0.0` | Pink noise amplitude (0 = off; typical 0.004–0.012) |
| `--highpass-hz` | `0` | High-pass cutoff Hz (0 = off; typical 40–300) |
| `--lowpass-hz` | `0` | Low-pass cutoff Hz (0 = off; typical 2000–12000) |
| `--wow-rate-hz` | `0` | Slow pitch wobble rate Hz (0 = off; typical 0.1–1.5) |
| `--wow-depth` | `0` | Slow wobble depth (0 = off; typical 0.02–0.5) |
| `--flutter-rate-hz` | `0` | Fast pitch wobble rate Hz (0 = off; typical 4–12) |
| `--flutter-depth` | `0` | Fast wobble depth (0 = off; typical 0.01–0.2) |
| `--compand` | off | Dynamic squish/pump via ffmpeg compand |
| `--compand-attack` | `0.002` | Attack seconds (typical 0.001–0.02) |
| `--compand-decay` | `0.08` | Decay seconds (typical 0.03–0.4) |
| `--compand-knee` | `6.0` | Soft-knee dB (0–20) |
| `--compand-gain` | `2.0` | Makeup gain dB |
| `--compand-volume` | `0.0` | Initial assumed level dB |

---

## Presets

Run these from the `lofi/` directory. Each writes to a separate `-o` folder so outputs don't mix.

### Clean-ish lo-fi (WAV)

Light crush at 32 kHz. Good starting point — lo-fi but listenable.

```bash
python3 convert_to_12bit.py \
  --bit-depth 12 \
  --crunch-gain 1.1 \
  --sample-rate 32000 \
  --codec pcm_s16le \
  --ext .wav \
  -o output-clean-lofi
```

### Dirty — balanced (WAV)

Built-in `--dirty` preset: 8-bit · 22.05 kHz · mono · saturation · acrusher · light hiss · wow/flutter · compand.

```bash
python3 convert_to_12bit.py --dirty --codec pcm_s16le --ext .wav -o output-dirty-wav
```

You can still override individual FX after `--dirty` to tweak a single parameter.

### Extreme — maximum degradation (WAV)

Heavy crush, telephony sample rate, full FX stack cranked.

```bash
python3 convert_to_12bit.py \
  --bit-depth 6 \
  --crunch-gain 2.0 \
  --crunch-mode truncate \
  --sample-rate 11025 \
  --mono \
  --saturation \
  --sat-volume 3.0 \
  --sat-threshold 0.55 \
  --sat-param 2.5 \
  --acrusher \
  --acrusher-bits 4 \
  --acrusher-samples 6 \
  --acrusher-mix 1.0 \
  --acrusher-aa 0.0 \
  --noise 0.012 \
  --highpass-hz 160 \
  --lowpass-hz 4200 \
  --wow-rate-hz 0.4 \
  --wow-depth 0.2 \
  --flutter-rate-hz 9 \
  --flutter-depth 0.08 \
  --compand \
  --compand-attack 0.001 \
  --compand-decay 0.12 \
  --compand-knee 8 \
  --compand-gain 4 \
  --compand-volume -2 \
  --codec pcm_s16le \
  --ext .wav \
  -o output-extreme-wav
```

### Default (smallest files)

No extra flags — `samples/` → `output/` as 12-bit WAV.

```bash
python3 convert_to_12bit.py
```

---

## Supported input formats

`.wav` · `.aiff` · `.aif` · `.flac` · `.mp3` · `.ogg` · `.m4a` · `.aac`

Only files **directly inside** the input folder are processed (no subfolders).

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `can't open file 'convert_to_12bit.py'` | `cd` into `lofi/` first, or use the full path |
| `input directory not found` | Create `samples/` or pass `-i` pointing to an existing folder |
| `No supported audio files` | Add files with a supported extension to the input folder |
| `ffmpeg and ffprobe must be on PATH` | `brew install ffmpeg` and make sure it is on your PATH |
| Want serial processing | Pass `-j 1` to disable parallelism |
