# lofi — batch audio bit-crusher

Python CLI that converts audio files to lo-fi crushed versions.
Pipeline: decode → optional dirty FX → bit crush → encode (all via ffmpeg).

## Setup

```bash
brew install ffmpeg   # required — ffmpeg and ffprobe must be on PATH
python3 --version     # needs 3.10+ (uses match/type hints)
```

No virtual environment or dependencies needed — stdlib only.

## Running

```bash
# Drop files in samples/, then:
python3 convert_to_12bit.py

# Common presets:
python3 convert_to_12bit.py --dirty -o output-dirty
python3 convert_to_12bit.py --bit-depth 8 --sample-rate 22050 -o output-8bit
```

Supported input: `.wav .aiff .aif .flac .mp3 .ogg .m4a .aac`
Output goes to `output/` by default (created automatically).

## Architecture

Single-file script: `convert_to_12bit.py`

Key functions and their roles:
- `main()` — CLI entry point, orchestrates parallel workers
- `convert_file()` — per-file pipeline: decode → FX → crush → encode
- `decode_to_pcm()` / `encode_pcm()` — ffmpeg stdin/stdout pipe wrappers
- `apply_ffmpeg_effects()` — runs dirty FX chain via `filter_complex`
- `build_filter_complex()` — constructs the ffmpeg filter string from `EffectOptions`
- `crush_pcm()` / `quantize_sample()` — Python-level bit-depth quantization
- `EffectOptions` dataclass — all FX parameters passed through the pipeline

The `--dirty` flag applies `DIRTY_PRESET` overrides after arg parsing, so individual flags still override it.

## Key constants (top of file)

Defaults live at the top of the script and are all overridable via CLI flags:
- `BIT_DEPTH = 12` — quantization depth
- `CRUNCH_GAIN = 1.2` — pre-quantize drive
- `CRUNCH_MODE = "truncate"` — `truncate` (harsher) or `round` (smoother)
- `OUTPUT_CODEC = "pcm_s16le"` — use `libmp3lame` + `.mp3` ext for compressed output
- `DIRTY_PRESET` dict — full preset applied by `--dirty`

## Testing

No test suite yet. Quick smoke test:

```bash
python3 -m py_compile convert_to_12bit.py   # syntax check
python3 convert_to_12bit.py --help           # arg parsing
```

For a real run, drop a short audio file in `samples/` and run the default command.

## Folder layout

```
lofi/
├── convert_to_12bit.py   # entire implementation
├── samples/              # input files (gitkeep'd, not committed)
├── output/               # created on first run (gitignored)
└── output-*/             # named preset runs via -o flag
```

## Common tasks

**Add a new FX stage:** add a constant at the top, a field to `EffectOptions`, an `argparse` argument in `parse_args()`, wire it in `effects_from_args()`, and implement it in `build_filter_complex()` or `apply_ffmpeg_effects()`.

**Change default bit depth:** edit `BIT_DEPTH` at the top of the file.

**Add a new preset:** add a dict like `DIRTY_PRESET` and a `--preset-name` flag that calls a similar `apply_*_preset()` function before `effects_from_args()`.
