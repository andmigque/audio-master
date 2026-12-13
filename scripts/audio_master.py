"""Measure WAV/MP3 tracks and gain-match them to -13.9 LUFS with ffmpeg.

  audio_master.py measure FILE_OR_FOLDER [...] [--csv | --json]
  audio_master.py gain    FILE_OR_FOLDER [...] --out DIR [--mp3] [--json]

measure reads only. gain applies plain gain (the ffmpeg volume filter) so
every track reads exactly -13.9 LUFS integrated: WAV -> WAV by default,
WAV -> MP3 with --mp3, MP3 -> MP3 always. A gain run is all or nothing: if
any track cannot reach -13.9, nothing is written.
"""

import argparse
import csv
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass

TARGET_LUFS = -13.9
PEAK_LIMIT_DBTP = 0.0
GAIN_PASSES = 3
AUDIO_EXTENSIONS = (".wav", ".mp3")
UPLOAD_PREFIX = re.compile(r"^[0-9a-f]{8}-")


# ---------- records ----------


@dataclass(frozen=True)
class AudioFormatRecord:
    """The first audio stream's format, as ffprobe reports it.

    kind is "WAV" or "MP3". bit_depth is 0 for MP3, which has no fixed depth.

    >>> AudioFormatRecord("WAV", "pcm_s24le", 48000, 2, 24, 207.5)
    AudioFormatRecord(kind='WAV', codec='pcm_s24le', sample_rate=48000, channels=2, bit_depth=24, seconds=207.5)
    """

    kind: str
    codec: str
    sample_rate: int
    channels: int
    bit_depth: int
    seconds: float


@dataclass(frozen=True)
class MeasurementRecord:
    """Peak and loudness of one track, as ffmpeg's ebur128 and astats meter it.

    crest_db is the sample peak minus the RMS level.

    >>> MeasurementRecord(-2.7, -2.6, -16.2, 7.6, -18.9, 16.3, -0.000045)
    MeasurementRecord(sample_peak_dbfs=-2.7, true_peak_dbtp=-2.6, integrated_lufs=-16.2, lra_lu=7.6, rms_dbfs=-18.9, crest_db=16.3, dc_offset=-4.5e-05)
    """

    sample_peak_dbfs: float
    true_peak_dbtp: float
    integrated_lufs: float
    lra_lu: float
    rms_dbfs: float
    crest_db: float
    dc_offset: float


@dataclass(frozen=True)
class TrackRecord:
    """One audio file with its song name, format, and measurement.

    >>> audio_format = AudioFormatRecord("MP3", "mp3", 48000, 2, 0, 191.5)
    >>> measurement = MeasurementRecord(-2.7, -2.6, -16.2, 7.6, -18.9, 16.3, 0.0)
    >>> TrackRecord("in/Ho_Boi.mp3", "Ho Boi", audio_format, measurement).song
    'Ho Boi'
    """

    path: str
    song: str
    audio_format: AudioFormatRecord
    measurement: MeasurementRecord


@dataclass(frozen=True)
class GainPlanRecord:
    """The gain one track needs and where its output goes.

    >>> audio_format = AudioFormatRecord("MP3", "mp3", 48000, 2, 0, 191.5)
    >>> measurement = MeasurementRecord(-2.7, -2.6, -16.2, 7.6, -18.9, 16.3, 0.0)
    >>> track = TrackRecord("in/Ho_Boi.mp3", "Ho Boi", audio_format, measurement)
    >>> GainPlanRecord(track, 2.3, True, "out/Ho_Boi.mp3").gain_db
    2.3
    """

    track: TrackRecord
    gain_db: float
    to_mp3: bool
    output_path: str


@dataclass(frozen=True)
class GainResultRecord:
    """A gained track: the gain applied and its measurement afterwards.

    copied is True when the source already read -13.9 and was copied byte for byte.

    >>> audio_format = AudioFormatRecord("MP3", "mp3", 48000, 2, 0, 191.5)
    >>> measurement = MeasurementRecord(-2.7, -2.6, -16.2, 7.6, -18.9, 16.3, 0.0)
    >>> track = TrackRecord("in/a.mp3", "a", audio_format, measurement)
    >>> GainResultRecord(GainPlanRecord(track, 2.3, True, "out/a.mp3"), 2.3, measurement, False).copied
    False
    """

    plan: GainPlanRecord
    gain_db: float
    after: MeasurementRecord
    copied: bool


# ---------- exceptions ----------


class InputPathError(Exception):
    """Raised when an input path is neither a file nor a folder."""


class AudioReadError(Exception):
    """Raised when ffprobe or ffmpeg cannot read or write a track."""


class GainStopError(Exception):
    """Raised when one or more tracks cannot reach -13.9 LUFS. Nothing was written.

    reasons holds one line per track that stopped the run.
    """

    def __init__(self, reasons: tuple[str, ...]) -> None:
        super().__init__("\n".join(reasons))
        self.reasons = reasons


# ---------- classes ----------


class AudioFiles:
    """Find the WAV and MP3 files named on the command line."""

    @staticmethod
    def collect(paths: list[str]) -> tuple[str, ...]:
        """Return the files in paths, expanding each folder to its WAV and MP3 files.

        Raises:
            InputPathError: If a path is neither a file nor a folder.
        """
        files: list[str] = []
        for path in paths:
            if os.path.isdir(path):
                files += [
                    os.path.join(path, name)
                    for name in sorted(os.listdir(path))
                    if name.lower().endswith(AUDIO_EXTENSIONS)
                ]
            elif os.path.isfile(path):
                files.append(path)
            else:
                raise InputPathError(f"Not found: {path}")
        return tuple(files)


class TrackNames:
    """Turn file names into song names and output names."""

    @staticmethod
    def song(path: str) -> str:
        """Return the display name: upload prefix dropped, underscores to spaces.

        >>> TrackNames.song("/up/219b3f25-Ho_Boi_Remix_1.mp3")
        'Ho Boi Remix 1'
        """
        stem = os.path.splitext(os.path.basename(path))[0]
        return UPLOAD_PREFIX.sub("", stem).replace("_", " ")

    @staticmethod
    def output(path: str, extension: str) -> str:
        """Return the output file name: upload prefix dropped, new extension.

        >>> TrackNames.output("/up/219b3f25-Ho_Boi_Remix_1.mp3", ".wav")
        'Ho_Boi_Remix_1.wav'
        """
        stem = os.path.splitext(os.path.basename(path))[0]
        return UPLOAD_PREFIX.sub("", stem) + extension


class FFmpeg:
    """Run ffprobe and ffmpeg."""

    @staticmethod
    def output(command: list[str]) -> str:
        """Run command and return its standard output, where ffprobe writes JSON.

        Raises:
            AudioReadError: If the command cannot start or exits non-zero.
        """
        return FFmpeg._run(command).stdout

    @staticmethod
    def report(command: list[str]) -> str:
        """Run command and return its standard error, where ffmpeg writes filter reports.

        Raises:
            AudioReadError: If the command cannot start or exits non-zero.
        """
        return FFmpeg._run(command).stderr

    @staticmethod
    def _run(command: list[str]) -> "subprocess.CompletedProcess[str]":
        """Run command, capturing both streams as text.

        Raises:
            AudioReadError: If the command cannot start, or exits non-zero; the
                last line it printed is the message.
        """
        try:
            return subprocess.run(command, capture_output=True, text=True, check=True)
        except FileNotFoundError as error:
            raise AudioReadError(f"{command[0]} is not installed") from error
        except subprocess.CalledProcessError as error:
            lines = error.stderr.strip().splitlines() or [f"{command[0]} failed"]
            raise AudioReadError(lines[-1]) from error


class AudioProbe:
    """Read a track's format with ffprobe."""

    @staticmethod
    def read_format(path: str) -> AudioFormatRecord:
        """Return the format of the first audio stream in path.

        Raises:
            AudioReadError: If ffprobe cannot read the file or reports no audio stream.
        """
        data = FFmpeg.output([
            "ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
            "stream=codec_name,sample_rate,channels,bits_per_raw_sample,bits_per_sample"
            ":format=duration",
            "-of", "json", path,
        ])
        try:
            probe = json.loads(data)
            stream = probe["streams"][0]
            codec = stream["codec_name"]
            bits = str(stream.get("bits_per_raw_sample") or stream.get("bits_per_sample") or 0)
            return AudioFormatRecord(
                kind=AudioProbe._kind(codec),
                codec=codec,
                sample_rate=int(stream["sample_rate"]),
                channels=int(stream["channels"]),
                bit_depth=int(bits) if bits.isdigit() else 0,
                seconds=float(probe["format"]["duration"]),
            )
        except (ValueError, KeyError, IndexError) as error:
            raise AudioReadError(f"No readable audio stream: {error!r}") from error

    @staticmethod
    def _kind(codec: str) -> str:
        """Return "MP3" for mp3, "WAV" for any PCM codec, else the codec in capitals.

        >>> AudioProbe._kind("pcm_s16le")
        'WAV'
        """
        if codec == "mp3":
            return "MP3"
        if codec.startswith("pcm_"):
            return "WAV"
        return codec.upper()


class LoudnessMeter:
    """Meter peak and loudness with ffmpeg's ebur128 and astats filters."""

    @staticmethod
    def measure(path: str) -> MeasurementRecord:
        """Return the peaks, loudness, RMS, crest, and DC offset of path.

        The track is decoded to 32-bit float so overs above 0 dBFS reach the meters.

        Raises:
            AudioReadError: If ffmpeg cannot decode the file or omits a measurement.
        """
        report = FFmpeg.report([
            "ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af",
            "aformat=sample_fmts=flt,"
            "astats=measure_perchannel=none:measure_overall=Peak_level+RMS_level+DC_offset,"
            "ebur128=peak=sample+true:framelog=quiet",
            "-c:a", "pcm_f32le", "-f", "null", "-",
        ])
        summary = report[report.rfind("Summary:"):]
        peak = LoudnessMeter._read(r"Peak level dB:\s*(\S+)", report)
        rms = LoudnessMeter._read(r"RMS level dB:\s*(\S+)", report)
        return MeasurementRecord(
            sample_peak_dbfs=LoudnessMeter._read(r"Sample peak:\s*\n\s*Peak:\s*(\S+)", summary),
            true_peak_dbtp=LoudnessMeter._read(r"True peak:\s*\n\s*Peak:\s*(\S+)", summary),
            integrated_lufs=LoudnessMeter._read(r"I:\s*(\S+) LUFS", summary),
            lra_lu=LoudnessMeter._read(r"LRA:\s*(\S+) LU", summary),
            rms_dbfs=rms,
            crest_db=peak - rms,
            # + 0.0 turns -0.0 into 0.0.
            dc_offset=round(LoudnessMeter._read(r"DC offset:\s*(\S+)", report), 6) + 0.0,
        )

    @staticmethod
    def _read(pattern: str, report: str) -> float:
        """Return the number pattern captures in report; "-inf" reads as negative infinity.

        Raises:
            AudioReadError: If the report lacks the measurement.
        """
        match = re.search(pattern, report)
        if not match:
            raise AudioReadError(f"ffmpeg reported no value for {pattern!r}")
        return float(match.group(1))


class Tracks:
    """Read tracks into records."""

    @staticmethod
    def read(path: str) -> TrackRecord:
        """Return path's song name, format, and measurement.

        Raises:
            AudioReadError: If the file cannot be probed or metered.
        """
        return TrackRecord(
            path, TrackNames.song(path), AudioProbe.read_format(path), LoudnessMeter.measure(path)
        )


class GainMatcher:
    """Bring tracks to -13.9 LUFS with plain gain, all or nothing."""

    @staticmethod
    def plan(paths: tuple[str, ...], out_dir: str, wav_to_mp3: bool) -> tuple[GainPlanRecord, ...]:
        """Measure every track and return its gain plan before anything is written.

        Raises:
            GainStopError: If any track cannot be read, is neither WAV nor MP3,
                would overwrite its source, or needs gain that clips it.
        """
        plans: list[GainPlanRecord] = []
        reasons: list[str] = []
        for path in paths:
            try:
                track = Tracks.read(path)
                plans.append(GainMatcher._plan_track(track, os.path.abspath(out_dir), wav_to_mp3))
            except (AudioReadError, GainStopError) as error:
                reasons.append(f"{TrackNames.song(path)}: {error}")
        if reasons:
            raise GainStopError(tuple(reasons))
        return tuple(plans)

    @staticmethod
    def apply(plans: tuple[GainPlanRecord, ...], out_dir: str) -> tuple[GainResultRecord, ...]:
        """Gain every track in a scratch folder, verify it, then move all of them into out_dir.

        Raises:
            GainStopError: If a track fails to encode, misses -13.9 after
                GAIN_PASSES, or clips after encoding. Nothing reaches out_dir.
        """
        scratch = tempfile.mkdtemp(prefix="audio-master-")
        try:
            results = tuple(GainMatcher._gain_track(plan, scratch) for plan in plans)
            os.makedirs(out_dir, exist_ok=True)
            for result in results:
                staged = os.path.join(scratch, os.path.basename(result.plan.output_path))
                shutil.move(staged, result.plan.output_path)
            return results
        finally:
            shutil.rmtree(scratch, ignore_errors=True)

    @staticmethod
    def _plan_track(track: TrackRecord, out_dir: str, wav_to_mp3: bool) -> GainPlanRecord:
        """Return one track's gain plan.

        Raises:
            GainStopError: If the track is neither WAV nor MP3, would overwrite
                its source, or needs gain that pushes its true peak past 0 dBTP.
        """
        kind = track.audio_format.kind
        if kind not in ("WAV", "MP3"):
            raise GainStopError((f"{kind} input; WAV or MP3 only",))
        to_mp3 = kind == "MP3" or wav_to_mp3
        name = TrackNames.output(track.path, ".mp3" if to_mp3 else ".wav")
        output_path = os.path.join(out_dir, name)
        if os.path.abspath(track.path) == output_path:
            raise GainStopError(("output would overwrite the source; pick another --out folder",))
        gain = TARGET_LUFS - track.measurement.integrated_lufs
        peak_after = track.measurement.true_peak_dbtp + gain
        if peak_after > PEAK_LIMIT_DBTP:
            raise GainStopError((
                f"needs {gain:+.1f} dB, which puts the true peak at {peak_after:+.1f} dBTP (clipping)",
            ))
        return GainPlanRecord(track, gain, to_mp3, output_path)

    @staticmethod
    def _gain_track(plan: GainPlanRecord, scratch: str) -> GainResultRecord:
        """Write plan's output into scratch and return its verified result.

        A track already reading -13.9 with no format change is copied byte for byte.

        Raises:
            GainStopError: If encoding fails, the track misses -13.9 after
                GAIN_PASSES, or its true peak passes 0 dBTP.
        """
        song = plan.track.song
        staged = os.path.join(scratch, os.path.basename(plan.output_path))
        converts = plan.to_mp3 and plan.track.audio_format.kind == "WAV"
        if abs(plan.gain_db) < 0.05 and not converts:
            shutil.copy2(plan.track.path, staged)
            return GainResultRecord(plan, 0.0, plan.track.measurement, True)
        gain = plan.gain_db
        try:
            after = GainMatcher._encode(plan, staged, gain)
            for _ in range(GAIN_PASSES - 1):
                if after.integrated_lufs == TARGET_LUFS:
                    break
                gain += TARGET_LUFS - after.integrated_lufs
                after = GainMatcher._encode(plan, staged, gain)
        except AudioReadError as error:
            raise GainStopError((f"{song}: {error}",)) from error
        if after.integrated_lufs != TARGET_LUFS:
            raise GainStopError((
                f"{song}: lands at {after.integrated_lufs:.1f} LUFS after {GAIN_PASSES} passes",
            ))
        if after.true_peak_dbtp > PEAK_LIMIT_DBTP:
            raise GainStopError((
                f"{song}: true peak {after.true_peak_dbtp:+.1f} dBTP after encoding (clipping)",
            ))
        return GainResultRecord(plan, gain, after, False)

    @staticmethod
    def _encode(plan: GainPlanRecord, destination: str, gain: float) -> MeasurementRecord:
        """Write the source to destination with gain dB of plain volume and return its measurement.

        WAV keeps its codec; MP3 output is LAME V0 with tags and cover art kept.
        Both keep the source sample rate.

        Raises:
            AudioReadError: If ffmpeg fails to encode or meter the output.
        """
        command = [
            "ffmpeg", "-v", "error", "-y", "-i", plan.track.path,
            "-map", "0:a", "-map_metadata", "0",
            "-af", f"volume={gain:.2f}dB", "-ar", str(plan.track.audio_format.sample_rate),
        ]
        if plan.to_mp3:
            command += ["-map", "0:v?", "-c:v", "copy",
                        "-c:a", "libmp3lame", "-q:a", "0", "-id3v2_version", "3"]
        else:
            command += ["-c:a", plan.track.audio_format.codec]
        FFmpeg.report(command + [destination])
        return LoudnessMeter.measure(destination)


# ---------- CLI ----------

MEASURE_COLUMNS = (
    "Song", "Format", "Length", "Sample peak dBFS", "True peak dBTP",
    "Integrated LUFS", "LRA LU", "RMS dBFS", "Crest dB", "DC offset",
)
GAIN_COLUMNS = (
    "Song", "Path", "Gain dB", "LUFS before", "LUFS after",
    "True peak before", "True peak after", "Output",
)


def _format_label(audio_format: AudioFormatRecord) -> str:
    """Return a label such as "WAV 48kHz/24-bit 2ch" or "MP3 48kHz 2ch"."""
    depth = ""
    if audio_format.kind == "WAV" and audio_format.bit_depth:
        depth = f"/{audio_format.bit_depth}-bit"
    rate = f"{audio_format.sample_rate / 1000:g}kHz"
    return f"{audio_format.kind} {rate}{depth} {audio_format.channels}ch"


def _length(seconds: float) -> str:
    """Return seconds as m:ss.

    >>> _length(191.5)
    '3:11'
    """
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def _measure_cells(track: TrackRecord) -> list[str]:
    """Return one measure-table row: one decimal, six for DC offset."""
    m = track.measurement
    levels = (m.sample_peak_dbfs, m.true_peak_dbtp, m.integrated_lufs, m.lra_lu, m.rms_dbfs, m.crest_db)
    return [
        track.song, _format_label(track.audio_format), _length(track.audio_format.seconds),
        *(f"{level:.1f}" for level in levels),
        f"{m.dc_offset:.6f}",
    ]


def _gain_cells(result: GainResultRecord) -> list[str]:
    """Return one gain-table row; Gain reads "none" when the source was copied."""
    plan = result.plan
    before = plan.track.measurement
    return [
        plan.track.song,
        f"{plan.track.audio_format.kind} → {'MP3' if plan.to_mp3 else 'WAV'}",
        "none" if result.copied else f"{result.gain_db:+.1f}",
        f"{before.integrated_lufs:.1f}", f"{result.after.integrated_lufs:.1f}",
        f"{before.true_peak_dbtp:.1f}", f"{result.after.true_peak_dbtp:.1f}",
        os.path.basename(plan.output_path),
    ]


def _markdown(columns: tuple[str, ...], rows: list[list[str]]) -> str:
    """Return rows as a Markdown table under columns."""
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    return "\n".join(lines + ["| " + " | ".join(row) + " |" for row in rows])


def _measure(args: argparse.Namespace) -> int:
    """Print the measure table. Returns 1 when any file could not be read.

    Raises:
        InputPathError: If an input path is neither a file nor a folder.
    """
    tracks: list[TrackRecord] = []
    unread: list[str] = []
    for path in AudioFiles.collect(args.paths):
        try:
            tracks.append(Tracks.read(path))
        except AudioReadError as error:
            unread.append(f"Could not read {TrackNames.song(path)}: {error}")
    if args.json:
        print(json.dumps([asdict(track) for track in tracks], indent=2, ensure_ascii=False))
    elif args.csv:
        writer = csv.writer(sys.stdout)
        writer.writerow(MEASURE_COLUMNS)
        writer.writerows(_measure_cells(track) for track in tracks)
    else:
        print(_markdown(MEASURE_COLUMNS, [_measure_cells(track) for track in tracks]))
    for line in unread:
        print(line, file=sys.stderr)
    return 1 if unread else 0


def _gain(args: argparse.Namespace) -> int:
    """Gain every track to -13.9 LUFS and print the gain table. Returns 2 when the run stops.

    Raises:
        InputPathError: If an input path is neither a file nor a folder.
    """
    out_dir = os.path.abspath(args.out)
    try:
        plans = GainMatcher.plan(AudioFiles.collect(args.paths), out_dir, args.mp3)
        results = GainMatcher.apply(plans, out_dir)
    except GainStopError as error:
        print("STOPPED. Nothing was written.", file=sys.stderr)
        for reason in error.reasons:
            print(f"- {reason}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps([asdict(result) for result in results], indent=2, ensure_ascii=False))
    else:
        print(_markdown(GAIN_COLUMNS, [_gain_cells(result) for result in results]))
    return 0


def _parser() -> argparse.ArgumentParser:
    """Return the parser for the measure and gain commands."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    measure = commands.add_parser("measure", help="measure peak and loudness")
    measure.add_argument("paths", nargs="+")
    measure_output = measure.add_mutually_exclusive_group()
    measure_output.add_argument("--csv", action="store_true")
    measure_output.add_argument("--json", action="store_true")
    gain = commands.add_parser("gain", help="plain gain to -13.9 LUFS")
    gain.add_argument("paths", nargs="+")
    gain.add_argument("--out", required=True, help="output folder")
    gain.add_argument("--mp3", action="store_true", help="WAV sources come out as MP3")
    gain.add_argument("--json", action="store_true")
    return parser


def main() -> int:
    """Run the measure or gain command and return the exit status.

    Returns 0 on success, 1 when an input path is missing or a measured file
    cannot be read, and 2 when a gain run stops.
    """
    args = _parser().parse_args()
    try:
        return _measure(args) if args.command == "measure" else _gain(args)
    except InputPathError as error:
        print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
