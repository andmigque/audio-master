---
name: audio-master
description: Measure peak and loudness of WAV/MP3 tracks with ffmpeg, and gain-match them to -13.9 LUFS. Use when preparing mastering chains or leveling a release's tracks.
---

# Audio Master

Measures tracks and levels them with plain gain. Every gained track ends at -13.9 LUFS integrated. The skill applies no effects; mastering decisions stay with the artist.

Script: `scripts/audio_master.py` (needs ffmpeg, ffprobe, Python 3).

| Task | Read |
|---|---|
| Measure tracks | `references/measure.md` |
| Gain tracks to -13.9 LUFS | `references/gain.md` |
| Report tables | `references/report-template.md` |

## References

Written for this skill.

- `references/measure.md`: measurements and what each tells you
- `references/gain.md`: the -13.9 rule, formats, when a run stops
- `references/report-template.md`: Markdown tables for every report

## Sources

Written by others, copied in.

- `sources/rethinking-skills-and-prompts-for-gpt-6-astra.md`: OpenAI, guidance on short descriptions and progressive disclosure that shaped this skill's layout
