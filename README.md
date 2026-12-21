# Audio Master

Audio Master is a ChatGPT plugin that levels a WAV or MP3 to **-13.9 LUFS integrated** with one static gain adjustment. It checks the predicted sample peak before rendering and measures the output again. If either peak exceeds 0 dBFS, it stops without saving a master.

## Quick start

Select Audio Master in ChatGPT, attach a WAV or MP3, and ask for a preview or a new file.

- “Can this track reach -13.9 LUFS without clipping? Show me the gain without rendering.”
- “Master this track to -13.9 LUFS and return an MP3.”

For local use, follow the [audio-master skill](skills/audio-master/SKILL.md). The script requires Python 3.10 or later, `python-ffmpeg`, FFmpeg and ffprobe.

## Package the plugin

Run this command from the repository root to package the committed [manifest](plugin.json), skill and license.

```bash
git archive --format=zip --output=../audio-master.zip HEAD plugin.json skills/audio-master LICENSE
```

The Python implementation follows [exemplar-python](https://github.com/andmigque/exemplar-python).

## License

[GPL-3.0](LICENSE)
