# Measure

```bash
python3 scripts/audio_master.py measure FILE_OR_FOLDER [...]
```

A folder measures every `.wav` and `.mp3` in it. Output is the measure table in `report-template.md`; `--csv` and `--json` give the same columns for other tools. Measuring reads the files and leaves them untouched.

| Measurement | Unit | What it tells you |
|---|---|---|
| Format | | Container, sample rate, bit depth (WAV), channels |
| Length | m:ss | Duration |
| Sample peak | dBFS | Highest sample. Above 0 means the file clips. |
| True peak | dBTP | Peak between samples, 4x oversampled (ITU-R BS.1770). The number a limiter ceiling is set against. |
| Integrated | LUFS | Loudness of the whole track (EBU R128). This is what sets perceived loudness and what streaming services normalize to. |
| LRA | LU | Loudness range: how far the loud and quiet sections sit apart |
| RMS | dBFS | Average level |
| Crest | dB | Sample peak minus RMS. High means sharp transients; low means heavy compression. |
| DC offset | | Signal offset from zero. Well away from 0 wants a high-pass. |

One ffmpeg pass per file, decoded to 32-bit float so overs above 0 dBFS reach the meters: `ebur128` for loudness and peaks, `astats` for RMS, crest and DC.
