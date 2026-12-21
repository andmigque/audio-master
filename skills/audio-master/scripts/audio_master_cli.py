# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "python-ffmpeg>=2.0.12,<3",
# ]
# ///
"""Set the integrated loudness of a WAV or MP3 file to -13.9 LUFS with one gain change.

The script measures the input, computes the gain that moves its integrated
loudness to the target, and stops before writing anything when that gain
would push the sample peak above 0 dBFS. It applies no limiter, compressor,
or other effect: the only processing is a single static gain. After the
render it measures the new file again and keeps it only when the loudness
lands on target and the peak stays at or below 0 dBFS.

Every run prints one JSON object to standard output.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

EXIT_OK = 0
EXIT_USAGE = 2
EXIT_CLIPPING = 3
EXIT_INPUT_REJECTED = 4
EXIT_RENDER_FAILED = 5
EXIT_MISSING_DEPENDENCY = 6

try:
    from ffmpeg import FFmpeg, FFmpegError
except ImportError as error:
    # Printed here, outside main: the import fails before main is defined, so
    # main cannot report it. The report keeps the JSON-on-stdout contract.
    _INSTALL = "python3 -m venv .venv && .venv/bin/pip install python-ffmpeg"
    print(f"python-ffmpeg is missing ({error}). Install it: {_INSTALL}", file=sys.stderr)
    print(json.dumps({
        "status": "failed",
        "error": f"python-ffmpeg is missing ({error}). From the skill folder, run: "
        f"{_INSTALL}, then run the script with .venv/bin/python",
    }, indent=2))
    sys.exit(EXIT_MISSING_DEPENDENCY)

TARGET_LUFS = -13.9
CLIP_CEILING_DBFS = 0.0
LOUDNESS_TOLERANCE_LU = 0.1
MAX_RENDER_ATTEMPTS = 3
SILENCE_FLOOR_LUFS = -70.0

# Container name as ffprobe reports it, mapped to the file suffix it needs.
SUPPORTED_FORMATS = {"wav": ".wav", "mp3": ".mp3"}
MP3_SAMPLE_RATES = frozenset({8000, 11025, 12000, 16000, 22050, 24000, 32000, 44100, 48000})
MP3_DEFAULT_BIT_RATE = 320000
WAV_DEFAULT_CODEC = "pcm_s24le"


@dataclass(frozen=True)
class AudioStreamRecord:
    """The container and first audio stream of a file, as ffprobe reports them.

    >>> AudioStreamRecord(format_name="wav", suffix=".wav", codec_name="pcm_s16le",
    ...     bit_rate=1411200, sample_rate=44100).sample_rate
    44100
    """

    format_name: str
    suffix: str
    codec_name: str
    bit_rate: int
    sample_rate: int


@dataclass(frozen=True)
class EncodingRecord:
    """How the output is encoded. bit_rate is 0 for PCM, which has no bit rate setting.

    >>> EncodingRecord(format_name="mp3", codec_name="libmp3lame", bit_rate=320000,
    ...     sample_rate=48000, copy_cover_art=False).bit_rate
    320000
    """

    format_name: str
    codec_name: str
    bit_rate: int
    sample_rate: int
    copy_cover_art: bool


@dataclass(frozen=True)
class LoudnessRecord:
    """Integrated loudness in LUFS (EBU R128) and sample peak in dBFS.

    >>> LoudnessRecord(integrated_lufs=-18.2, sample_peak_dbfs=-3.1)
    LoudnessRecord(integrated_lufs=-18.2, sample_peak_dbfs=-3.1)
    """

    integrated_lufs: float
    sample_peak_dbfs: float


@dataclass(frozen=True)
class GainPlanRecord:
    """The gain that moves a file to the target and the peak that gain produces.

    >>> GainPlanRecord(target_lufs=-13.9, gain_db=4.3, predicted_peak_dbfs=1.2)
    GainPlanRecord(target_lufs=-13.9, gain_db=4.3, predicted_peak_dbfs=1.2)
    """

    target_lufs: float
    gain_db: float
    predicted_peak_dbfs: float


@dataclass(frozen=True)
class RenderResultRecord:
    """The gain that was kept, the verified loudness of its render, and how many renders it took.

    >>> RenderResultRecord(plan=GainPlanRecord(-13.9, 4.3, -1.2),
    ...     output_loudness=LoudnessRecord(-13.9, -1.2), attempts=1).attempts
    1
    """

    plan: GainPlanRecord
    output_loudness: LoudnessRecord
    attempts: int


@dataclass(frozen=True)
class CommandRecord:
    """The command line, converted to typed values.

    >>> CommandRecord(source=Path("a.wav"), output=Path("b.wav"), overwrite=False, dry_run=False)
    CommandRecord(source=PosixPath('a.wav'), output=PosixPath('b.wav'), overwrite=False, dry_run=False)
    """

    source: Path
    output: Path
    overwrite: bool
    dry_run: bool


class UnsupportedInputError(Exception):
    """Raised when the input is not a WAV or MP3 file, or the output suffix does not match it."""


class ProbeError(Exception):
    """Raised when ffprobe cannot read the input file or finds no audio stream."""


class MeasurementError(Exception):
    """Raised when ffmpeg cannot measure a file's loudness, or the file is silent."""


class ClippingError(Exception):
    """Raised when the gain needed to reach the target would clip.

    Attributes:
        plan: The gain plan that would clip.
    """

    def __init__(self, message: str, plan: GainPlanRecord):
        """Store the message and the plan that would clip.

        Args:
            message: Why the run stopped.
            plan: The gain plan whose predicted peak exceeds the ceiling.

        Raises:
            Nothing.
        """
        super().__init__(message)
        self.plan = plan


class RenderError(Exception):
    """Raised when ffmpeg fails to write the gain-adjusted file."""


class VerificationError(Exception):
    """Raised when the rendered file stays off the target loudness after every render.

    Attributes:
        measured: The loudness of the rendered file.
    """

    def __init__(self, message: str, measured: LoudnessRecord):
        """Store the message and the measurement that failed.

        Args:
            message: Which check failed.
            measured: The loudness and peak of the rendered file.

        Raises:
            Nothing.
        """
        super().__init__(message)
        self.measured = measured


class AudioProbe:
    """Read the container and first audio stream of a file with ffprobe."""

    @staticmethod
    def probe(path: Path) -> AudioStreamRecord:
        """Return the container and first audio stream of a WAV or MP3 file.

        Args:
            path: The file to probe.

        Returns:
            The container name, its file suffix, the audio codec, the bit rate,
            and the sample rate.

        Raises:
            ProbeError: If ffprobe fails or the file has no audio stream.
                The original error is chained as the cause.
            UnsupportedInputError: If the container is neither WAV nor MP3.
        """
        command = FFmpeg(executable="ffprobe").input(
            path,
            v="error",
            print_format="json",
            show_format=None,
            show_streams=None,
            select_streams="a:0",
        )
        try:
            report = json.loads(command.execute())
            stream = report["streams"][0]
            format_name = report["format"]["format_name"]
        except (FFmpegError, json.JSONDecodeError) as error:
            raise ProbeError(f"Cannot probe {path}: {error}") from error
        except (KeyError, IndexError) as error:
            raise ProbeError(f"No audio stream in {path}") from error
        if format_name not in SUPPORTED_FORMATS:
            raise UnsupportedInputError(
                f"{path} is '{format_name}'; only WAV and MP3 are supported. "
                "Convert it to WAV first."
            )
        return AudioStreamRecord(
            format_name=format_name,
            suffix=SUPPORTED_FORMATS[format_name],
            codec_name=stream["codec_name"],
            bit_rate=int(stream.get("bit_rate", 0)),
            sample_rate=int(stream["sample_rate"]),
        )


class LoudnessMeter:
    """Measure integrated loudness and sample peak with ffmpeg's ebur128 and astats filters."""

    _FILTER = (
        "ebur128=framelog=quiet:metadata=1,"
        "astats=metadata=1:measure_perchannel=none:measure_overall=Peak_level,"
        "ametadata=mode=print:file=-"
    )
    _LOUDNESS_KEY = "lavfi.r128.I"
    _PEAK_KEY = "lavfi.astats.Overall.Peak_level"

    @classmethod
    def measure(cls, path: Path) -> LoudnessRecord:
        """Return the integrated loudness and sample peak of the file's first audio stream.

        Args:
            path: The file to measure.

        Returns:
            The integrated loudness in LUFS and the sample peak in dBFS.

        Raises:
            MeasurementError: If ffmpeg fails, prints no measurement, or the
                file is silent. The original error is chained as the cause.
        """
        command = (
            FFmpeg()
            .option("hide_banner")
            .option("nostats")
            .input(path)
            .output("-", map="0:a:0", af=cls._FILTER, f="null")
        )
        try:
            report = command.execute().decode()
        except FFmpegError as error:
            raise MeasurementError(f"Cannot measure {path}: {error.message}") from error
        values = cls._last_values(report)
        try:
            loudness = LoudnessRecord(
                integrated_lufs=float(values[cls._LOUDNESS_KEY]),
                sample_peak_dbfs=float(values[cls._PEAK_KEY]),
            )
        except (KeyError, ValueError) as error:
            raise MeasurementError(f"ffmpeg printed no loudness for {path}") from error
        if loudness.integrated_lufs <= SILENCE_FLOOR_LUFS:
            raise MeasurementError(
                f"{path} is silent (at or below {SILENCE_FLOOR_LUFS} LUFS); there is no loudness to adjust"
            )
        return loudness

    # Private because it parses one ffmpeg text format that only measure() produces.
    @staticmethod
    def _last_values(report: str) -> dict[str, str]:
        """Return the last value printed for each metadata key.

        Both filters print running totals per frame, so the last value of a
        key covers the whole file.

        Args:
            report: The ametadata print output, one "key=value" per line.

        Returns:
            Each key mapped to its final value.

        Raises:
            Nothing: lines without "=" are skipped.
        """
        return dict(
            line.split("=", 1) for line in report.splitlines() if "=" in line
        )


class GainPlanner:
    """Compute the gain that reaches the target loudness and refuse gains that clip."""

    @staticmethod
    def plan(loudness: LoudnessRecord, target_lufs: float) -> GainPlanRecord:
        """Return the gain that moves the measured loudness to the target.

        Args:
            loudness: The measured input.
            target_lufs: The integrated loudness to reach.

        Returns:
            The target, the gain in dB, and the sample peak that gain produces.

        Raises:
            ClippingError: If the predicted peak is above 0 dBFS.
        """
        return GainPlanner._checked(
            loudness, target_lufs, target_lufs - loudness.integrated_lufs
        )

    @staticmethod
    def correct(
        plan: GainPlanRecord, source: LoudnessRecord, rendered: LoudnessRecord
    ) -> GainPlanRecord:
        """Return the plan with its gain moved by the amount the render missed the target.

        Lossy encoding can shift loudness, so the miss measured on the
        rendered file is added to the gain applied to the original source.

        Args:
            plan: The plan the last render used.
            source: The measured input.
            rendered: The measured render.

        Returns:
            The corrected plan.

        Raises:
            ClippingError: If the corrected gain puts the peak above 0 dBFS.
        """
        gain_db = plan.gain_db + plan.target_lufs - rendered.integrated_lufs
        return GainPlanner._checked(source, plan.target_lufs, gain_db)

    # Private because every plan must pass the clip check, so callers go through plan() or correct().
    @staticmethod
    def _checked(loudness: LoudnessRecord, target_lufs: float, gain_db: float) -> GainPlanRecord:
        """Return a plan for the gain, refusing it when the peak would clip.

        Args:
            loudness: The measured input.
            target_lufs: The integrated loudness to reach.
            gain_db: The gain to apply.

        Returns:
            The target, the gain, and the sample peak that gain produces.

        Raises:
            ClippingError: If the predicted peak is above 0 dBFS.
        """
        plan = GainPlanRecord(
            target_lufs=target_lufs,
            gain_db=gain_db,
            predicted_peak_dbfs=loudness.sample_peak_dbfs + gain_db,
        )
        if plan.predicted_peak_dbfs > CLIP_CEILING_DBFS:
            raise ClippingError(
                f"A gain of {gain_db:+.2f} dB puts the sample peak at "
                f"{plan.predicted_peak_dbfs:+.2f} dBFS, above {CLIP_CEILING_DBFS:.1f} dBFS. "
                f"The file needs {plan.predicted_peak_dbfs - CLIP_CEILING_DBFS:.2f} dB of peak "
                "reduction to reach the target; ask the user before applying a limiter",
                plan,
            )
        return plan


class OutputEncoding:
    """Choose how the output is encoded from the input stream and the output suffix."""

    @classmethod
    def choose(cls, stream: AudioStreamRecord, output: Path) -> EncodingRecord:
        """Return the encoding for the output file.

        Same format in and out keeps the source's encoding. WAV to MP3 encodes
        at 320 kb/s. MP3 to WAV writes 24-bit PCM.

        Args:
            stream: The probed input.
            output: The output path; its suffix names the format.

        Returns:
            The output format, codec, bit rate, sample rate, and whether cover
            art is copied.

        Raises:
            UnsupportedInputError: If the output suffix is neither .wav nor .mp3.
        """
        suffixes = {suffix: name for name, suffix in SUPPORTED_FORMATS.items()}
        suffix = output.suffix.lower()
        if suffix not in suffixes:
            raise UnsupportedInputError(
                f"Output must end in .wav or .mp3; received '{output.suffix}'"
            )
        if suffixes[suffix] == "mp3":
            return cls._mp3(stream)
        return cls._wav(stream)

    # Private because choose() is the one entry point that validates the suffix.
    @staticmethod
    def _mp3(stream: AudioStreamRecord) -> EncodingRecord:
        """Return the MP3 encoding for the input.

        MP3 keeps the source bit rate when the source is MP3, else 320 kb/s.
        MP3 holds sample rates up to 48 kHz, so a higher rate becomes 44.1 kHz
        when it is a multiple of 44.1 kHz, and 48 kHz otherwise.

        Args:
            stream: The probed input.

        Returns:
            The MP3 encoding.

        Raises:
            Nothing.
        """
        from_mp3 = stream.format_name == "mp3"
        sample_rate = stream.sample_rate
        if sample_rate not in MP3_SAMPLE_RATES:
            sample_rate = 44100 if sample_rate % 44100 == 0 else 48000
        return EncodingRecord(
            format_name="mp3",
            codec_name="libmp3lame",
            bit_rate=stream.bit_rate if from_mp3 and stream.bit_rate > 0 else MP3_DEFAULT_BIT_RATE,
            sample_rate=sample_rate,
            copy_cover_art=from_mp3,
        )

    # Private because choose() is the one entry point that validates the suffix.
    @staticmethod
    def _wav(stream: AudioStreamRecord) -> EncodingRecord:
        """Return the WAV encoding for the input.

        WAV keeps the source's PCM codec when the source is WAV, else 24-bit PCM.

        Args:
            stream: The probed input.

        Returns:
            The WAV encoding.

        Raises:
            Nothing.
        """
        from_wav = stream.format_name == "wav"
        return EncodingRecord(
            format_name="wav",
            codec_name=stream.codec_name if from_wav else WAV_DEFAULT_CODEC,
            bit_rate=0,
            sample_rate=stream.sample_rate,
            copy_cover_art=False,
        )


class GainRenderer:
    """Write a copy of a file with one static gain applied and nothing else."""

    @classmethod
    def render(
        cls, source: Path, destination: Path, encoding: EncodingRecord, plan: GainPlanRecord
    ) -> None:
        """Write the source to the destination with the planned gain.

        The audio keeps its channel layout and tags. MP3 to MP3 also keeps
        cover art.

        Args:
            source: The input file.
            destination: The file to write; an existing file is replaced.
            encoding: The output format, codec, bit rate, and sample rate.
            plan: The gain to apply.

        Raises:
            RenderError: If ffmpeg fails. The original error is chained.
        """
        command = (
            FFmpeg()
            .option("y")
            .option("hide_banner")
            .option("nostats")
            .input(source)
            .output(
                destination,
                cls._codec_options(encoding),
                af=f"volume={plan.gain_db:.6f}dB:precision=double",
                ar=encoding.sample_rate,
                f=encoding.format_name,
            )
        )
        try:
            command.execute()
        except FFmpegError as error:
            raise RenderError(f"Cannot write {destination}: {error.message}") from error

    # Private because the codec choice only matters to render().
    @staticmethod
    def _codec_options(encoding: EncodingRecord) -> dict[str, str | list[str]]:
        """Return the ffmpeg stream mapping and codec options for the encoding.

        Args:
            encoding: The output encoding.

        Returns:
            The stream map, the audio codec, the bit rate when the codec has
            one, and a copy of the cover art when the encoding keeps it.

        Raises:
            Nothing.
        """
        options: dict[str, str | list[str]] = {"map": ["0:a:0"], "codec:a": encoding.codec_name}
        if encoding.bit_rate > 0:
            options["b:a"] = str(encoding.bit_rate)
        if encoding.copy_cover_art:
            options.update({"map": ["0:a:0", "0:v?"], "codec:v": "copy"})
        return options


class OutputVerifier:
    """Check that a rendered file reached the target without clipping."""

    @staticmethod
    def check_peak(measured: LoudnessRecord, plan: GainPlanRecord) -> LoudnessRecord:
        """Return the measurement when the rendered file does not clip.

        Args:
            measured: The loudness of the rendered file.
            plan: The plan the file was rendered from.

        Returns:
            The same measurement.

        Raises:
            ClippingError: If the rendered sample peak is above 0 dBFS.
        """
        if measured.sample_peak_dbfs > CLIP_CEILING_DBFS:
            raise ClippingError(
                f"The rendered file clips: sample peak {measured.sample_peak_dbfs:+.2f} dBFS",
                plan,
            )
        return measured

    @staticmethod
    def on_target(measured: LoudnessRecord, plan: GainPlanRecord) -> bool:
        """Return whether the rendered loudness is within the tolerance of the target.

        Args:
            measured: The loudness of the rendered file.
            plan: The plan the file was rendered from.

        Returns:
            True when the miss is at most LOUDNESS_TOLERANCE_LU.

        Raises:
            Nothing.
        """
        return abs(measured.integrated_lufs - plan.target_lufs) <= LOUDNESS_TOLERANCE_LU


class CalibratedRender:
    """Render, measure, and correct the gain until the output lands on target."""

    @staticmethod
    def run(
        source: Path,
        staging: Path,
        encoding: EncodingRecord,
        before: LoudnessRecord,
        plan: GainPlanRecord,
    ) -> RenderResultRecord:
        """Render the source with the planned gain and correct it for encoder drift.

        WAV lands on target in one render. MP3 encoding can move loudness
        by a few tenths of an LU, so each miss is added to the gain and the
        original source is rendered again, up to MAX_RENDER_ATTEMPTS times.

        Args:
            source: The input file.
            staging: The file each render writes to.
            encoding: The output encoding.
            before: The measured input.
            plan: The first gain plan.

        Returns:
            The kept plan, the verified output loudness, and the render count.

        Raises:
            ClippingError: If a corrected gain or a rendered file clips.
            RenderError: If ffmpeg fails to write or measure the rendered file.
            VerificationError: If the output is still off target after the
                last attempt.
        """
        for attempt in range(1, MAX_RENDER_ATTEMPTS + 1):
            GainRenderer.render(source, staging, encoding, plan)
            try:
                measured = OutputVerifier.check_peak(LoudnessMeter.measure(staging), plan)
            except MeasurementError as error:
                raise RenderError(f"Cannot measure the render: {error}") from error
            if OutputVerifier.on_target(measured, plan):
                return RenderResultRecord(plan, measured, attempt)
            if attempt < MAX_RENDER_ATTEMPTS:
                plan = GainPlanner.correct(plan, before, measured)
        raise VerificationError(
            f"The rendered file is {measured.integrated_lufs:.2f} LUFS after "
            f"{MAX_RENDER_ATTEMPTS} renders, more than {LOUDNESS_TOLERANCE_LU} LU "
            f"from the {plan.target_lufs} LUFS target",
            measured,
        )


class StagedOutput:
    """Hold the render in a hidden file beside the output until it passes verification."""

    def __init__(self, output: Path):
        """Name the staging file for an output path.

        Args:
            output: Where the verified file goes.

        Raises:
            Nothing.
        """
        self._output = output
        self._staging = output.with_name(f".{output.stem}.partial{output.suffix}")

    @property
    def path(self) -> Path:
        """Return the staging file path that ffmpeg writes to.

        Returns:
            The hidden staging path in the output's directory.

        Raises:
            Nothing.
        """
        return self._staging

    def commit(self) -> Path:
        """Move the staging file to the output path.

        Returns:
            The output path.

        Raises:
            OSError: If the move fails.
        """
        os.replace(self._staging, self._output)
        return self._output

    def discard(self) -> None:
        """Delete the staging file so a failed run leaves nothing behind.

        Raises:
            Nothing: a missing staging file is already discarded.
        """
        self._staging.unlink(missing_ok=True)


class CommandLine:
    """Convert command-line arguments into a CommandRecord."""

    @staticmethod
    def parse(argv: list[str]) -> CommandRecord:
        """Return the command line as typed values.

        Args:
            argv: The arguments after the program name.

        Returns:
            The input path, output path, and the overwrite and dry-run flags.

        Raises:
            SystemExit: With status 2 when the arguments are invalid; argparse
                writes the usage to standard error.
        """
        parser = argparse.ArgumentParser(
            description=f"Set a WAV or MP3 file to {TARGET_LUFS} LUFS integrated with one gain "
            "change. Stops without writing if the gain would clip. Prints one JSON object.",
            formatter_class=argparse.RawDescriptionHelpFormatter,
            epilog=(
                "exit codes:\n"
                f"  {EXIT_OK}  ok: output written and verified (or --dry-run plan fits)\n"
                f"  {EXIT_USAGE}  invalid arguments\n"
                f"  {EXIT_CLIPPING}  clipping: the gain would clip or the render clipped; "
                "nothing written\n"
                f"  {EXIT_INPUT_REJECTED}  input rejected: missing, unsupported, silent, "
                "or bad output path\n"
                f"  {EXIT_RENDER_FAILED}  render failed: ffmpeg error or output off target after "
                f"{MAX_RENDER_ATTEMPTS} renders\n"
                f"  {EXIT_MISSING_DEPENDENCY}  python-ffmpeg is not installed\n"
                "\nexamples:\n"
                "  audio_master_cli.py song.wav song_master.wav\n"
                "  audio_master_cli.py song.wav song_master.mp3\n"
                "  audio_master_cli.py --dry-run song.mp3 song_master.mp3\n"
                "  audio_master_cli.py --overwrite song.mp3 song_master.mp3"
            ),
        )
        parser.add_argument("input", type=Path, help="WAV or MP3 file to read")
        parser.add_argument("output", type=Path, help="file to write: .wav or .mp3")
        parser.add_argument(
            "--overwrite", action="store_true", help="replace the output file if it exists"
        )
        parser.add_argument(
            "--dry-run", action="store_true", help="measure and plan the gain, write nothing"
        )
        arguments = parser.parse_args(argv)
        return CommandRecord(
            source=arguments.input,
            output=arguments.output,
            overwrite=arguments.overwrite,
            dry_run=arguments.dry_run,
        )


class OutputPolicy:
    """Refuse output paths that would overwrite the input or an existing file."""

    @staticmethod
    def check(command: CommandRecord, stream: AudioStreamRecord) -> None:
        """Accept the output path, or raise the reason it is refused.

        Args:
            command: The input and output paths and the overwrite flag.
            stream: The probed input, which names the suggested output suffix.

        Raises:
            UnsupportedInputError: If the output is the input, or the output
                exists without --overwrite.
        """
        if command.output.resolve() == command.source.resolve():
            raise UnsupportedInputError(
                "Output must be a different file from the input; choose a new name such as "
                f"{command.source.stem}_master{stream.suffix}"
            )
        if command.output.exists() and not command.overwrite:
            raise UnsupportedInputError(
                f"{command.output} exists; pass --overwrite to replace it"
            )


def main() -> int:
    """Master the input to the target loudness, print a JSON report, and return the exit status.

    The JSON report goes to standard output on every run. A failure also
    writes its reason to standard error.

    Returns:
        0 when the output is written and verified or the dry-run plan fits,
        3 when the run stopped for clipping, 4 when the input or output path
        is rejected, 5 when the render fails.

    Raises:
        SystemExit: With status 2 when the arguments are invalid.
    """
    command = CommandLine.parse(sys.argv[1:])
    staged = StagedOutput(command.output)
    report = {
        "status": "ok",
        "input": str(command.source),
        "output": str(command.output),
        "target_lufs": TARGET_LUFS,
    }
    exit_status = EXIT_OK
    try:
        stream = AudioProbe.probe(command.source)
        report.update(input_stream=asdict(stream))
        encoding = OutputEncoding.choose(stream, command.output)
        OutputPolicy.check(command, stream)
        report.update(output_encoding=asdict(encoding))
        before = LoudnessMeter.measure(command.source)
        report.update(input_loudness=asdict(before))
        plan = GainPlanner.plan(before, TARGET_LUFS)
        report.update(plan=asdict(plan))
        if command.dry_run:
            report.update(status="planned")
        else:
            result = CalibratedRender.run(command.source, staged.path, encoding, before, plan)
            staged.commit()
            report.update(plan=asdict(result.plan),
                          output_loudness=asdict(result.output_loudness),
                          renders=result.attempts)
    except ClippingError as error:
        staged.discard()
        report.update(status="clipping", error=str(error), plan=asdict(error.plan))
        exit_status = EXIT_CLIPPING
    except VerificationError as error:
        staged.discard()
        report.update(status="failed", error=str(error),
                      output_loudness=asdict(error.measured))
        exit_status = EXIT_RENDER_FAILED
    except (UnsupportedInputError, ProbeError, MeasurementError) as error:
        report.update(status="rejected", error=str(error))
        exit_status = EXIT_INPUT_REJECTED
    except (RenderError, OSError) as error:
        staged.discard()
        report.update(status="failed", error=str(error))
        exit_status = EXIT_RENDER_FAILED
    if exit_status != EXIT_OK:
        print(report["error"], file=sys.stderr)
    print(json.dumps(report, indent=2))
    return exit_status


if __name__ == "__main__":
    sys.exit(main())
