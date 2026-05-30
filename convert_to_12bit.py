#!/usr/bin/env python3
"""
Batch-convert audio files to lo-fi crushed versions with configurable encode bitrate.

Pipeline: decode → optional dirty FX (saturation, acrusher, noise) → bit crush → encode.

Input:  lofi/samples/  (override with -i / --input-dir; see README.md)
Output: lofi/output/    (override with -o / --output-dir)
Presets: see README.md

Requires: ffmpeg and ffprobe on PATH.
"""

from __future__ import annotations

import argparse
import math
import os
import shutil
import struct
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Easy defaults — change these or override on the command line
# ---------------------------------------------------------------------------
BIT_DEPTH = 12  # Quantizer depth in bits (typical range: 6..12; lower = dirtier).
BITRATE = "64k"  # Encoder bitrate (typical range: 32k..128k; lower = smaller/grittier).
OUTPUT_EXT = ".mp3"
OUTPUT_CODEC = "libmp3lame"  # use "libvorbis" with OUTPUT_EXT = ".ogg"
INPUT_DIR = Path(__file__).resolve().parent / "samples"
OUTPUT_DIR = Path(__file__).resolve().parent / "output"
TARGET_SAMPLE_RATE: int | None = None  # Output sample rate Hz (typical range: 11025..44100; None = keep source).
CRUNCH_GAIN = 1.2  # Pre-quantize drive (typical range: 1.0..2.0; higher = more clipping/grit).
CRUNCH_MODE = "truncate"  # Quantize mode (typical options: "truncate" dirty / "round" smoother).

# Dirty FX defaults (used when --dirty or individual --saturation / --acrusher / --noise / --mono)
MONO = False  # True folds output to mono for vintage character (typical range: off/on).
SATURATION = False  # Enables asoftclip harmonic distortion (typical range: off/on).
SAT_VOLUME = 2.0  # Pre-drive gain into asoftclip (typical range: 1.0..3.0; higher = more bite).
SAT_THRESHOLD = 0.7  # asoftclip knee point (range: 0..1, typical range: 0.5..0.9; lower = harder clip).
SAT_PARAM = 2.0  # asoftclip curve parameter (range: 0.01..3.0, typical range: 1.0..2.5).
ACRUSHER = False  # Enables ffmpeg acrusher stage (typical range: off/on).
ACRUSHER_BITS = 6.0  # acrusher bit setting (range: 1..64, typical range: 4..12 for lofi).
ACRUSHER_SAMPLES = 2.0  # Sample-hold amount (range: 1..250, typical range: 1..8).
ACRUSHER_MIX = 1.0  # Wet/dry blend (range: 0..1, typical range: 0.5..1.0).
ACRUSHER_AA = 0.2  # Anti-alias amount (range: 0..1, typical range: 0.0..0.5; lower = dirtier).
NOISE_LEVEL = 0.0  # Pink-noise amplitude (typical range: 0.004..0.012; 0 = off).
HIGHPASS_HZ = 0.0  # High-pass cutoff in Hz; 0 disables (typical range: 40..300).
LOWPASS_HZ = 0.0  # Low-pass cutoff in Hz; 0 disables (typical range: 2000..12000).
WOW_RATE_HZ = 0.0  # Slow pitch wobble rate in Hz; 0 disables (typical range: 0.1..1.5).
WOW_DEPTH = 0.0  # Slow wobble depth; 0 disables (vibrato depth range: 0..1, typical 0.02..0.5).
FLUTTER_RATE_HZ = 0.0  # Fast pitch wobble rate in Hz; 0 disables (typical range: 4..12).
FLUTTER_DEPTH = 0.0  # Fast wobble depth; 0 disables (vibrato depth range: 0..1, typical 0.01..0.2).
COMPAND = False  # True enables dynamic squish/pump via ffmpeg compand filter.
COMPAND_ATTACK = 0.002  # Seconds; compand attacks range: 0.0001..1 (typical 0.001..0.02).
COMPAND_DECAY = 0.08  # Seconds; compand decays range: 0.001..10 (typical 0.03..0.4).
COMPAND_KNEE = 6.0  # dB soft-knee; range: 0..20 (typical 3..10).
COMPAND_GAIN = 2.0  # Output makeup gain in dB; typical range: -6..+12.
COMPAND_VOLUME = 0.0  # Initial assumed level in dB; typical range: -20..0.
COMPAND_POINTS = "-80/-80|-30/-24|-12/-18|0/-8"  # Input/output dB map; more downward slope = more squash.

# --dirty preset overrides (applied on top when flag is set)
DIRTY_PRESET = {
    "bit_depth": 8,
    "bitrate": "32k",
    "sample_rate": 22050,
    "crunch_gain": 1.5,
    "crunch_mode": "truncate",
    "mono": True,
    "saturation": True,
    "sat_volume": 2.0,
    "sat_threshold": 0.7,
    "sat_param": 2.0,
    "acrusher": True,
    "acrusher_bits": 6.0,
    "acrusher_samples": 2.0,
    "acrusher_mix": 1.0,
    "acrusher_aa": 0.2,
    "noise": 0.006,
    "highpass_hz": 90.0,
    "lowpass_hz": 7500.0,
    "wow_rate_hz": 0.35,
    "wow_depth": 0.10,
    "flutter_rate_hz": 7.0,
    "flutter_depth": 0.04,
    "compand": True,
    "compand_attack": 0.002,
    "compand_decay": 0.08,
    "compand_knee": 6.0,
    "compand_gain": 2.0,
    "compand_volume": 0.0,
    "compand_points": "-80/-80|-30/-24|-12/-18|0/-8",
}

SUPPORTED_INPUT_EXTS = {".wav", ".aiff", ".aif", ".flac", ".mp3", ".ogg", ".m4a", ".aac"}


@dataclass
class EffectOptions:
    """ffmpeg pre-crush effects applied before Python bit quantization."""

    mono: bool = False
    saturation: bool = False
    sat_volume: float = SAT_VOLUME
    sat_threshold: float = SAT_THRESHOLD
    sat_param: float = SAT_PARAM
    acrusher: bool = False
    acrusher_bits: float = ACRUSHER_BITS
    acrusher_samples: float = ACRUSHER_SAMPLES
    acrusher_mix: float = ACRUSHER_MIX
    acrusher_aa: float = ACRUSHER_AA
    noise: float = NOISE_LEVEL
    highpass_hz: float = HIGHPASS_HZ
    lowpass_hz: float = LOWPASS_HZ
    wow_rate_hz: float = WOW_RATE_HZ
    wow_depth: float = WOW_DEPTH
    flutter_rate_hz: float = FLUTTER_RATE_HZ
    flutter_depth: float = FLUTTER_DEPTH
    compand: bool = COMPAND
    compand_attack: float = COMPAND_ATTACK
    compand_decay: float = COMPAND_DECAY
    compand_knee: float = COMPAND_KNEE
    compand_gain: float = COMPAND_GAIN
    compand_volume: float = COMPAND_VOLUME
    compand_points: str = COMPAND_POINTS

    def any_enabled(self) -> bool:
        """True if any ffmpeg effect should run before quantization."""
        return (
            self.saturation
            or self.acrusher
            or self.noise > 0
            or self.highpass_hz > 0
            or self.lowpass_hz > 0
            or (self.wow_rate_hz > 0 and self.wow_depth > 0)
            or (self.flutter_rate_hz > 0 and self.flutter_depth > 0)
            or self.compand
        )


def probe_audio(path: Path) -> tuple[int, int]:
    """
    Return (sample_rate, channel_count) for the first audio stream.

    @param path - Input media file
    @returns Sample rate in Hz and number of channels
    """
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=sample_rate,channels",
            "-of",
            "csv=p=0:s=|",
            str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    sample_rate_s, channels_s = result.stdout.strip().split("|")
    return int(sample_rate_s), int(channels_s)


def pcm_duration_seconds(pcm: bytes, sample_rate: int, channels: int) -> float:
    """
    Duration of interleaved s16le PCM in seconds.

    @param pcm - Raw PCM bytes
    @param sample_rate - Sample rate in Hz
    @param channels - Channel count
    @returns Length in seconds
    """
    bytes_per_second = sample_rate * channels * 2
    return len(pcm) / bytes_per_second if bytes_per_second else 0.0


def build_filter_complex(effects: EffectOptions, duration: float, sample_rate: int) -> str:
    """
    Build an ffmpeg filter_complex for dirty-stage effects.

    @param effects - Effect toggles and parameters
    @param duration - Clip length in seconds (for anoisesrc)
    @param sample_rate - Sample rate in Hz
    @returns filter_complex string
    """
    chain: list[str] = []

    if effects.highpass_hz > 0:
        chain.append(f"highpass=f={effects.highpass_hz}")

    if effects.lowpass_hz > 0:
        chain.append(f"lowpass=f={effects.lowpass_hz}")

    if effects.wow_rate_hz > 0 and effects.wow_depth > 0:
        chain.append(f"vibrato=f={effects.wow_rate_hz}:d={effects.wow_depth}")

    if effects.flutter_rate_hz > 0 and effects.flutter_depth > 0:
        chain.append(f"vibrato=f={effects.flutter_rate_hz}:d={effects.flutter_depth}")

    if effects.compand:
        chain.append(
            "compand="
            f"attacks={effects.compand_attack}:"
            f"decays={effects.compand_decay}:"
            f"points={effects.compand_points}:"
            f"soft-knee={effects.compand_knee}:"
            f"gain={effects.compand_gain}:"
            f"volume={effects.compand_volume}"
        )

    if effects.saturation:
        chain.append(
            f"volume={effects.sat_volume},"
            f"asoftclip=threshold={effects.sat_threshold}:param={effects.sat_param}"
        )

    if effects.acrusher:
        chain.append(
            f"acrusher=bits={effects.acrusher_bits}:samples={effects.acrusher_samples}:"
            f"mix={effects.acrusher_mix}:aa={effects.acrusher_aa}:mode=log"
        )

    if not chain:
        base = "[0:a]anull[main]"
    else:
        base = f"[0:a]{','.join(chain)}[main]"

    if effects.noise > 0:
        return (
            f"{base};"
            f"anoisesrc=d={duration}:r={sample_rate}:color=pink:amplitude={effects.noise}[n];"
            f"[main][n]amix=inputs=2:duration=first:weights=1 0.35"
        )

    if chain:
        return ",".join(chain)

    return "anull"


def apply_ffmpeg_effects(
    pcm: bytes,
    sample_rate: int,
    channels: int,
    effects: EffectOptions,
) -> bytes:
    """
    Run saturation / acrusher / noise on PCM via ffmpeg.

    @param pcm - Input s16le PCM
    @param sample_rate - Sample rate in Hz
    @param channels - Channel count
    @param effects - Effect options
    @returns Processed PCM bytes
    """
    if not effects.any_enabled():
        return pcm

    duration = pcm_duration_seconds(pcm, sample_rate, channels)
    filters = build_filter_complex(effects, duration, sample_rate)

    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-f",
        "s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-i",
        "pipe:0",
        "-filter_complex",
        filters,
        "-f",
        "s16le",
        "pipe:1",
    ]

    result = subprocess.run(cmd, check=True, input=pcm, capture_output=True)
    return result.stdout


def quantize_sample(sample: int, bit_depth: int, mode: str, gain: float) -> int:
    """
    Reduce one signed 16-bit PCM sample to the target bit depth.

    @param sample - Input sample in [-32768, 32767]
    @param bit_depth - Target effective bit depth (e.g. 12)
    @param mode - "truncate" or "round"
    @param gain - Linear gain applied before quantization
    @returns Quantized sample still in 16-bit container range
    """
    boosted = max(-32768, min(32767, int(sample * gain)))
    normalized = boosted / 32768.0
    levels = 1 << bit_depth
    half = levels // 2
    scaled = normalized * half
    if mode == "truncate":
        stepped = math.trunc(scaled) / half
    else:
        stepped = round(scaled) / half
    crushed = int(stepped * 32767)
    return max(-32768, min(32767, crushed))


def crush_pcm(
    pcm: bytes,
    bit_depth: int,
    mode: str,
    gain: float,
) -> bytes:
    """
    Quantize interleaved s16le PCM to the target bit depth.

    @param pcm - Raw little-endian signed 16-bit PCM
    @param bit_depth - Target bit depth
    @param mode - Quantization mode passed to quantize_sample
    @param gain - Pre-quantize gain
    @returns Processed PCM bytes (same layout as input)
    """
    count = len(pcm) // 2
    samples = struct.unpack(f"<{count}h", pcm)
    crushed = [quantize_sample(s, bit_depth, mode, gain) for s in samples]
    return struct.pack(f"<{count}h", *crushed)


def decode_to_pcm(path: Path, sample_rate: int, channels: int) -> bytes:
    """
    Decode an audio file to interleaved s16le PCM via ffmpeg.

    @param path - Source file
    @param sample_rate - Output sample rate
    @param channels - Output channel count
    @returns Raw PCM bytes
    """
    result = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(path),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            "pipe:1",
        ],
        check=True,
        capture_output=True,
    )
    return result.stdout


def encode_pcm(
    pcm: bytes,
    sample_rate: int,
    channels: int,
    output_path: Path,
    bitrate: str,
    codec: str,
) -> None:
    """
    Encode crushed PCM to a compressed audio file.

    @param pcm - s16le PCM data
    @param sample_rate - Sample rate in Hz
    @param channels - Channel count
    @param output_path - Destination file
    @param bitrate - Encoder bitrate (e.g. "64k")
    @param codec - ffmpeg audio codec name
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            str(channels),
            "-i",
            "pipe:0",
            "-c:a",
            codec,
            "-b:a",
            bitrate,
            "-y",
            str(output_path),
        ],
        check=True,
        input=pcm,
    )


def convert_file(
    input_path: Path,
    output_path: Path,
    *,
    bit_depth: int,
    bitrate: str,
    codec: str,
    target_sample_rate: int | None,
    crunch_gain: float,
    crunch_mode: str,
    effects: EffectOptions,
) -> None:
    """
    Convert one audio file: decode → dirty FX → bit crush → encode.

    @param input_path - Source file
    @param output_path - Destination file (extension should match codec)
    @param bit_depth - Quantization bit depth
    @param bitrate - Encoder bitrate
    @param codec - ffmpeg codec
    @param target_sample_rate - Optional resample rate; None keeps source rate
    @param crunch_gain - Pre-quantize gain
    @param crunch_mode - "truncate" or "round"
    @param effects - ffmpeg pre-crush effects (mono, saturation, acrusher, noise)
    """
    sample_rate, source_channels = probe_audio(input_path)
    if target_sample_rate is not None:
        sample_rate = target_sample_rate
    channels = 1 if effects.mono else source_channels

    pcm = decode_to_pcm(input_path, sample_rate, channels)
    pcm = apply_ffmpeg_effects(pcm, sample_rate, channels, effects)
    crushed = crush_pcm(pcm, bit_depth, crunch_mode, crunch_gain)
    encode_pcm(crushed, sample_rate, channels, output_path, bitrate, codec)


def collect_inputs(input_dir: Path) -> list[Path]:
    """
    List supported audio files in a directory (non-recursive).

    @param input_dir - Folder to scan
    @returns Sorted list of input paths
    """
    return sorted(
        p
        for p in input_dir.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_INPUT_EXTS
    )


def apply_dirty_preset(args: argparse.Namespace) -> None:
    """
    Apply DIRTY_PRESET values to parsed CLI arguments.

    @param args - Parsed namespace (mutated in place)
    """
    for key, value in DIRTY_PRESET.items():
        setattr(args, key, value)


def effects_from_args(args: argparse.Namespace) -> EffectOptions:
    """
    Build EffectOptions from parsed CLI arguments.

    @param args - Parsed namespace
    @returns Effect options for convert_file
    """
    return EffectOptions(
        mono=args.mono,
        saturation=args.saturation,
        sat_volume=args.sat_volume,
        sat_threshold=args.sat_threshold,
        sat_param=args.sat_param,
        acrusher=args.acrusher,
        acrusher_bits=args.acrusher_bits,
        acrusher_samples=args.acrusher_samples,
        acrusher_mix=args.acrusher_mix,
        acrusher_aa=args.acrusher_aa,
        noise=args.noise,
        highpass_hz=args.highpass_hz,
        lowpass_hz=args.lowpass_hz,
        wow_rate_hz=args.wow_rate_hz,
        wow_depth=args.wow_depth,
        flutter_rate_hz=args.flutter_rate_hz,
        flutter_depth=args.flutter_depth,
        compand=args.compand,
        compand_attack=args.compand_attack,
        compand_decay=args.compand_decay,
        compand_knee=args.compand_knee,
        compand_gain=args.compand_gain,
        compand_volume=args.compand_volume,
        compand_points=args.compand_points,
    )


def format_effects_summary(effects: EffectOptions) -> str:
    """
    One-line summary of enabled dirty FX for console output.

    @param effects - Effect options
    @returns Human-readable summary string
    """
    parts: list[str] = []
    if effects.mono:
        parts.append("mono")
    if effects.saturation:
        parts.append(f"saturation×{effects.sat_volume}")
    if effects.acrusher:
        parts.append(f"acrusher {effects.acrusher_bits}bit")
    if effects.noise > 0:
        parts.append(f"noise {effects.noise}")
    if effects.highpass_hz > 0:
        parts.append(f"highpass {effects.highpass_hz:.0f}Hz")
    if effects.lowpass_hz > 0:
        parts.append(f"lowpass {effects.lowpass_hz:.0f}Hz")
    if effects.wow_rate_hz > 0 and effects.wow_depth > 0:
        parts.append(f"wow {effects.wow_rate_hz:.2f}Hz/{effects.wow_depth:.2f}")
    if effects.flutter_rate_hz > 0 and effects.flutter_depth > 0:
        parts.append(f"flutter {effects.flutter_rate_hz:.2f}Hz/{effects.flutter_depth:.2f}")
    if effects.compand:
        parts.append("compand")
    return ", ".join(parts) if parts else "none"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """
    Parse command-line arguments.

    @param argv - Optional argument list (defaults to sys.argv)
    @returns Parsed namespace
    """
    parser = argparse.ArgumentParser(
        description="Convert audio to crushed lo-fi files at a configurable bitrate.",
    )
    parser.add_argument(
        "-i",
        "--input-dir",
        type=Path,
        default=INPUT_DIR,
        help=f"Source folder (default: {INPUT_DIR})",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=OUTPUT_DIR,
        help=f"Output folder, created if missing (default: {OUTPUT_DIR})",
    )
    parser.add_argument(
        "--dirty",
        action="store_true",
        help="Preset: 8-bit, 32k, 22.05kHz, mono, saturation, acrusher, light hiss",
    )
    parser.add_argument(
        "-b",
        "--bitrate",
        default=BITRATE,
        help=f"Encode bitrate, e.g. 32k, 64k, 128k (default: {BITRATE})",
    )
    parser.add_argument(
        "--bit-depth",
        type=int,
        default=BIT_DEPTH,
        help=f"Quantization depth (default: {BIT_DEPTH})",
    )
    parser.add_argument(
        "--codec",
        default=OUTPUT_CODEC,
        help=f"ffmpeg audio codec (default: {OUTPUT_CODEC})",
    )
    parser.add_argument(
        "--ext",
        default=OUTPUT_EXT,
        help=f"Output file extension including dot (default: {OUTPUT_EXT})",
    )
    parser.add_argument(
        "--sample-rate",
        type=int,
        default=TARGET_SAMPLE_RATE,
        help="Optional resample rate in Hz (e.g. 22050)",
    )
    parser.add_argument(
        "--crunch-gain",
        type=float,
        default=CRUNCH_GAIN,
        help=f"Pre-quantize gain (default: {CRUNCH_GAIN})",
    )
    parser.add_argument(
        "--crunch-mode",
        choices=("truncate", "round"),
        default=CRUNCH_MODE,
        help=f"Quantize mode (default: {CRUNCH_MODE})",
    )
    fx = parser.add_argument_group("dirty FX (also enabled by --dirty)")
    fx.add_argument(
        "--mono",
        action="store_true",
        default=MONO,
        help="Fold to mono",
    )
    fx.add_argument(
        "--saturation",
        action="store_true",
        default=SATURATION,
        help="Soft clip / drive before crush (volume + asoftclip)",
    )
    fx.add_argument(
        "--sat-volume",
        type=float,
        default=SAT_VOLUME,
        help=f"Input gain before soft clip (default: {SAT_VOLUME})",
    )
    fx.add_argument(
        "--sat-threshold",
        type=float,
        default=SAT_THRESHOLD,
        help=f"asoftclip threshold (default: {SAT_THRESHOLD})",
    )
    fx.add_argument(
        "--sat-param",
        type=float,
        default=SAT_PARAM,
        help=f"asoftclip curve param (default: {SAT_PARAM})",
    )
    fx.add_argument(
        "--acrusher",
        action="store_true",
        default=ACRUSHER,
        help="ffmpeg acrusher bit/sample reducer",
    )
    fx.add_argument(
        "--acrusher-bits",
        type=float,
        default=ACRUSHER_BITS,
        help=f"acrusher bit reduction (default: {ACRUSHER_BITS})",
    )
    fx.add_argument(
        "--acrusher-samples",
        type=float,
        default=ACRUSHER_SAMPLES,
        help=f"acrusher sample hold (default: {ACRUSHER_SAMPLES})",
    )
    fx.add_argument(
        "--acrusher-mix",
        type=float,
        default=ACRUSHER_MIX,
        help=f"acrusher wet mix 0–1 (default: {ACRUSHER_MIX})",
    )
    fx.add_argument(
        "--acrusher-aa",
        type=float,
        default=ACRUSHER_AA,
        help=f"acrusher anti-alias 0–1, lower = dirtier (default: {ACRUSHER_AA})",
    )
    fx.add_argument(
        "--noise",
        type=float,
        default=NOISE_LEVEL,
        metavar="AMP",
        help=f"Pink noise amplitude, 0=off (default: {NOISE_LEVEL})",
    )
    fx.add_argument(
        "--highpass-hz",
        type=float,
        default=HIGHPASS_HZ,
        help=f"High-pass cutoff Hz, 0=off (range 0..20000, typical 40..300; default: {HIGHPASS_HZ})",
    )
    fx.add_argument(
        "--lowpass-hz",
        type=float,
        default=LOWPASS_HZ,
        help=f"Low-pass cutoff Hz, 0=off (range 0..20000, typical 2000..12000; default: {LOWPASS_HZ})",
    )
    fx.add_argument(
        "--wow-rate-hz",
        type=float,
        default=WOW_RATE_HZ,
        help=f"Slow wow rate in Hz, 0=off (range 0..20, typical 0.1..1.5; default: {WOW_RATE_HZ})",
    )
    fx.add_argument(
        "--wow-depth",
        type=float,
        default=WOW_DEPTH,
        help=f"Slow wow depth, 0=off (vibrato range 0..1, typical 0.02..0.5; default: {WOW_DEPTH})",
    )
    fx.add_argument(
        "--flutter-rate-hz",
        type=float,
        default=FLUTTER_RATE_HZ,
        help=f"Fast flutter rate in Hz, 0=off (range 0..20, typical 4..12; default: {FLUTTER_RATE_HZ})",
    )
    fx.add_argument(
        "--flutter-depth",
        type=float,
        default=FLUTTER_DEPTH,
        help=f"Fast flutter depth, 0=off (vibrato range 0..1, typical 0.01..0.2; default: {FLUTTER_DEPTH})",
    )
    fx.add_argument(
        "--compand",
        action="store_true",
        default=COMPAND,
        help="Enable ffmpeg compand dynamics stage (adds pump/squash)",
    )
    fx.add_argument(
        "--compand-attack",
        type=float,
        default=COMPAND_ATTACK,
        help=f"Compand attack seconds (range 0.0001..1, typical 0.001..0.02; default: {COMPAND_ATTACK})",
    )
    fx.add_argument(
        "--compand-decay",
        type=float,
        default=COMPAND_DECAY,
        help=f"Compand decay seconds (range 0.001..10, typical 0.03..0.4; default: {COMPAND_DECAY})",
    )
    fx.add_argument(
        "--compand-knee",
        type=float,
        default=COMPAND_KNEE,
        help=f"Compand soft-knee in dB (range 0..20, typical 3..10; default: {COMPAND_KNEE})",
    )
    fx.add_argument(
        "--compand-gain",
        type=float,
        default=COMPAND_GAIN,
        help=f"Compand makeup gain dB (typical -6..+12; default: {COMPAND_GAIN})",
    )
    fx.add_argument(
        "--compand-volume",
        type=float,
        default=COMPAND_VOLUME,
        help=f"Compand initial volume dB (typical -20..0; default: {COMPAND_VOLUME})",
    )
    fx.add_argument(
        "--compand-points",
        default=COMPAND_POINTS,
        help=f"Compand transfer points IN/OUT dB string (default: {COMPAND_POINTS})",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        default=os.cpu_count() or 1,
        help="Parallel worker count (default: CPU count; 1 = serial)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """
    Entry point: convert all files in the input directory.

    @param argv - Optional argument list
    @returns Process exit code (0 success, non-zero on error)
    """
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        print("Error: ffmpeg and ffprobe must be on PATH.", file=sys.stderr)
        return 1

    args = parse_args(argv)
    if args.dirty:
        apply_dirty_preset(args)

    effects = effects_from_args(args)

    if not args.input_dir.is_dir():
        print(f"Error: input directory not found: {args.input_dir}", file=sys.stderr)
        return 1

    inputs = collect_inputs(args.input_dir)
    if not inputs:
        print(f"No supported audio files in {args.input_dir}", file=sys.stderr)
        return 1

    args.output_dir.mkdir(parents=True, exist_ok=True)
    ext = args.ext if args.ext.startswith(".") else f".{args.ext}"
    jobs = max(1, args.jobs)

    dirty_tag = " [dirty preset]" if args.dirty else ""
    print(
        f"Converting {len(inputs)} file(s) → {args.output_dir}{dirty_tag}\n"
        f"  bit depth: {args.bit_depth}  |  bitrate: {args.bitrate}  |  "
        f"codec: {args.codec}\n"
        f"  sample rate: {args.sample_rate or 'source'}  |  "
        f"FX: {format_effects_summary(effects)}  |  "
        f"jobs: {jobs}"
    )

    print_lock = threading.Lock()
    failed = threading.Event()

    def process(src: Path) -> tuple[Path, Path] | None:
        if failed.is_set():
            return None
        dest = args.output_dir / f"{src.stem}{ext}"
        with print_lock:
            print(f"  {src.name} …", end=" ", flush=True)
        convert_file(
            src,
            dest,
            bit_depth=args.bit_depth,
            bitrate=args.bitrate,
            codec=args.codec,
            target_sample_rate=args.sample_rate,
            crunch_gain=args.crunch_gain,
            crunch_mode=args.crunch_mode,
            effects=effects,
        )
        return src, dest

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(process, src): src for src in inputs}
        for future in as_completed(futures):
            src = futures[future]
            try:
                result = future.result()
            except subprocess.CalledProcessError as exc:
                failed.set()
                with print_lock:
                    print("failed")
                    print(f"    ffmpeg error ({src.name}): {exc}", file=sys.stderr)
                continue
            if result is None:
                continue
            src_path, dest_path = result
            src_size = src_path.stat().st_size
            dest_size = dest_path.stat().st_size
            ratio = (1 - dest_size / src_size) * 100 if src_size else 0
            with print_lock:
                print(f"done ({dest_size / 1024:.1f} KiB, ~{ratio:.0f}% smaller)")

    if failed.is_set():
        return 1

    print(f"\nFinished. Output: {args.output_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
