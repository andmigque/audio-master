# Report templates

The script prints these tables. Use them as written when reporting results.

Song names drop upload prefixes and turn underscores into spaces. Numbers have one decimal; DC offset has six. `none` in Gain means the track was copied untouched.

## Measure

```markdown
| Song | Format | Length | Sample peak dBFS | True peak dBTP | Integrated LUFS | LRA LU | RMS dBFS | Crest dB | DC offset |
|---|---|---|---|---|---|---|---|---|---|
| {song} | {MP3 48kHz 2ch} | {m:ss} | {-0.0} | {-0.0} | {-0.0} | {0.0} | {-0.0} | {0.0} | {0.000000} |
```

## Gain

```markdown
| Song | Path | Gain dB | LUFS before | LUFS after | True peak before | True peak after | Output |
|---|---|---|---|---|---|---|---|
| {song} | {WAV → WAV} | {+0.0 or none} | {-0.0} | -13.9 | {-0.0} | {-0.0} | {file name} |
```

## Stop

```text
STOPPED. Nothing was written.
- {song}: {reason}
```
