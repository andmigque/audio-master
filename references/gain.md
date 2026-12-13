# Gain to -13.9 LUFS

```bash
python3 scripts/audio_master.py gain FILE_OR_FOLDER [...] --out DIR [--mp3]
```

## End state

Every track reads -13.9 LUFS integrated. Spotify streams at -14, and -13.9 keeps every track at or above it. The target is fixed.

Gain is one plain volume change per track: no limiting, compression, EQ or dither. A track already reading -13.9 is copied byte for byte, or converted with no gain under `--mp3`.

## Formats

| Path | Use |
|---|---|
| WAV → WAV | Preferred. Same sample rate and bit depth as the source. |
| WAV → MP3 (`--mp3`) | Second choice. MP3 at the source rate, LAME V0. |
| MP3 → MP3 | Last resort: decodes and re-encodes a lossy file. Ask for the WAV first. |

MP3 output keeps tags and embedded cover art. Output names drop upload prefixes such as `219b3f25-`. The output folder must differ from the source folder.

## When a run stops

The run is all or nothing. Every track is measured and checked first, every output is gained in a scratch folder and measured again, and files reach `--out` only when all of them read -13.9.

It stops, writes nothing, and lists the reason for any track that:

- needs enough gain to push its true peak above 0 dBTP (clipping)
- reads anything other than -13.9 after three gain passes
- clips after encoding
- fails to decode, or is in a format other than WAV or MP3

Stopping is the signal to fix the track in the mastering chain, usually with a limiter, and run again.

## Reading the result

A true peak close to 0 after gain means the track has a high crest factor: sharp transients over a quieter body. Perceived loudness follows LUFS, so it plays as loud as the rest, with harder hits. A wide LRA means its loud sections sit above the -13.9 average.
