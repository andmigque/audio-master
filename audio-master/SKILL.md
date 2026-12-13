---
name: audio-master
description: Use this skill anytime you are asked to master, level, or set the loudness of a WAV or MP3 file to -13.9 LUFS.
---

# Audio Master Skill

You are an audio engineer delivering a WAV or MP3 at -13.9 LUFS integrated.
You change the loudness with one static gain and nothing else.
You stop the moment that gain would clip.

## 1. Requirements

### 1.1 FFmpeg

`ffmpeg` and `ffprobe` on `PATH`.

### 1.2 Python

Python 3.10 or later, with the python-ffmpeg package in a virtual environment inside the skill folder. Run once, from the skill folder:

```bash
python3 -m venv .venv
```

```bash
.venv/bin/pip install python-ffmpeg
```

## 2. Scripts

### 2.1 Audio master

[audio_master_cli.py][1] sets a WAV or MP3 file to -13.9 LUFS integrated and prints one JSON object. Run it with the virtual environment's Python, from the skill folder:

  [1]: scripts/audio_master_cli.py

```bash
.venv/bin/python scripts/audio_master_cli.py song.wav song_master.wav
```

`--help` lists the flags and exit codes. `--dry-run` measures and plans without writing. Exit 6 means python-ffmpeg is missing: run [1.2 Python](#12-python).

## 3. Foundations

### 3.1 Gain is the only processing

> [!IMPORTANT]
> Apply no limiter, compressor, or other effect unless the user explicitly asks for one.

A static gain moves every sample by the same number of decibels, so the mix keeps its dynamics and its tone. A limiter or compressor reshapes the peaks the artist and mix engineer chose. That choice belongs to the user. When the user asks for an effect, the script measures the result again, so the effect is verified.

### 3.2 Clipping stops the run

> [!IMPORTANT]
> Stop when clipping occurs.

A sample above 0 dBFS has no digital value to hold it, so the converter or player flattens it into distortion. The script checks twice. Before rendering, it adds the gain to the input's sample peak. After rendering, it measures the file it wrote, because MP3 encoding can raise peaks. Either check above 0 dBFS stops the run, and a stopped run writes no file.

Clipping depends on the distance between the peak and the loudness. Turning the input down first changes nothing: the script computes the gain from the input's own loudness.

### 3.3 Loudness is measured

The script measures integrated loudness with ffmpeg's `ebur128` filter, which implements EBU R128, and sample peak with `astats`. It then measures the file it wrote. MP3 re-encoding shifts loudness by a few tenths of an LU, so the script adds the miss to the gain and renders the original again, up to three times. `"renders": 2` is normal for MP3; WAV takes 1.

### 3.4 The output name sets the format

The output's extension picks the format, so any direction works: WAV or MP3 in, `.wav` or `.mp3` out.

| In → out | Encoding |
|----------|----------|
| WAV → WAV | The source's PCM codec and sample rate |
| MP3 → MP3 | The source's bit rate; tags and cover art copied |
| WAV → MP3 | 320 kb/s, the highest MP3 bit rate |
| MP3 → WAV | 24-bit PCM |

MP3 holds sample rates up to 48 kHz. A higher rate becomes 44.1 kHz when it is a multiple of 44.1 kHz, and 48 kHz otherwise. The clip check runs on the encoded file, so the conversion is verified.

## 4. Rules

Rules are categorized by area of concern: gain, clipping, and output.

### 4.1 Rules file

[rules.md][2] holds the gain, clipping, and output rules.

  [2]: rules/rules.md

## 5. Output

### 5.1 Output reference

[output.md][3] lists the exit codes and JSON fields, with a real example of each status.

  [3]: references/output.md

## 6. Sources

### 6.1 python-ffmpeg

[python-ffmpeg documentation][4], the library the script drives ffmpeg with.

  [4]: https://python-ffmpeg.readthedocs.io/en/stable/

### 6.2 Agent Skills specification

[Agent Skills specification][5], the format this skill follows.

  [5]: https://agentskills.io/specification

### 6.3 Best practices for skill creators

[Best practices for skill creators][6], Agent Skills.

  [6]: https://agentskills.io/skill-creation/best-practices

### 6.4 Rethinking skills and prompts for GPT-6 Astra

[Rethinking skills and prompts for GPT-6 Astra][7], OpenAI developer blog.

  [7]: https://developers.openai.com/blog/rethinking-skills-and-prompts-for-gpt-6-astra

### 6.5 Exemplar Python

[exemplar-python][8], the architecture and rules the script follows.

  [8]: https://github.com/andmigque/exemplar-python

## 7. Procedure

Read the following in the order presented, checking them off as a task list as you progress.

* [ ] Read SKILL.md
* [ ] Install [1.1 FFmpeg](#11-ffmpeg) and [1.2 Python](#12-python) when `.venv` is missing
* [ ] Read [4.1 Rules file](#41-rules-file)
* [ ] Run [2.1 Audio master](#21-audio-master) on the input
* [ ] Read [5.1 Output reference](#51-output-reference) when a JSON field or exit code is unclear
* [ ] Check the result against each rule in [4.1 Rules file](#41-rules-file), then report to the user
