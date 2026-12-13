# Output

## 1. Exit codes

| Exit | `status` | Meaning |
|------|----------|---------|
| 0 | `ok` | Output written and verified |
| 0 | `planned` | `--dry-run`: the gain fits; nothing written |
| 2 | — | Invalid arguments; usage on standard error, no JSON |
| 3 | `clipping` | The gain would clip, or the render clipped; nothing written |
| 4 | `rejected` | Missing, unsupported, or silent input, or a refused output path or extension |
| 5 | `failed` | ffmpeg error, or output still off target after 3 renders |
| 6 | `failed` | python-ffmpeg is not installed; run SKILL.md section 1.2 |

Every status except `ok` and `planned` carries `error`, which also goes to standard error.

## 2. Fields

### 2.1 Streams

`input_stream` is the input as ffprobe reads it: `format_name`, `suffix`, `codec_name`, `bit_rate`, `sample_rate`.

`output_encoding` is how the output is written: `format_name`, `codec_name`, `bit_rate` (0 for PCM), `sample_rate`, and `copy_cover_art`.

### 2.2 Loudness

`input_loudness` and `output_loudness` hold `integrated_lufs` (EBU R128) and `sample_peak_dbfs`.

### 2.3 Plan

`plan.gain_db` is the gain applied to the original. After an MP3 correction, it includes the correction.

`plan.predicted_peak_dbfs` is the input sample peak plus the gain. A value above 0.0 is clipping, and the value is the dB of peak reduction the file needs.

### 2.4 Renders

`renders` counts the renders verification took: 1 for WAV output, usually 2 for MP3 output.

### 2.5 Order

Fields appear as the run reaches them. A run that stops early carries everything measured before it stopped.

## 3. Examples

### 3.1 ok (WAV to MP3)

```json
{
  "status": "ok",
  "input": "quiet16.wav",
  "output": "quiet16_master.mp3",
  "target_lufs": -13.9,
  "input_stream": {"format_name": "wav", "suffix": ".wav", "codec_name": "pcm_s16le", "bit_rate": 1536000, "sample_rate": 48000},
  "output_encoding": {"format_name": "mp3", "codec_name": "libmp3lame", "bit_rate": 320000, "sample_rate": 48000, "copy_cover_art": false},
  "input_loudness": {"integrated_lufs": -40.612, "sample_peak_dbfs": -30.052254},
  "plan": {"target_lufs": -13.9, "gain_db": 26.902, "predicted_peak_dbfs": -3.150254},
  "output_loudness": {"integrated_lufs": -13.9, "sample_peak_dbfs": -2.822322},
  "renders": 2
}
```

### 3.2 clipping

```json
{
  "status": "clipping",
  "input": "spiky.wav",
  "output": "spiky_master.wav",
  "target_lufs": -13.9,
  "input_stream": {"format_name": "wav", "suffix": ".wav", "codec_name": "pcm_s16le", "bit_rate": 705600, "sample_rate": 44100},
  "output_encoding": {"format_name": "wav", "codec_name": "pcm_s16le", "bit_rate": 0, "sample_rate": 44100, "copy_cover_art": false},
  "input_loudness": {"integrated_lufs": -27.75, "sample_peak_dbfs": -0.877004},
  "error": "A gain of +13.85 dB puts the sample peak at +12.97 dBFS, above 0.0 dBFS. The file needs 12.97 dB of peak reduction to reach the target; ask the user before applying a limiter",
  "plan": {"target_lufs": -13.9, "gain_db": 13.85, "predicted_peak_dbfs": 12.972996}
}
```

### 3.3 rejected

```json
{
  "status": "rejected",
  "input": "silent.wav",
  "output": "silent_master.wav",
  "target_lufs": -13.9,
  "input_stream": {"format_name": "wav", "suffix": ".wav", "codec_name": "pcm_s16le", "bit_rate": 1411200, "sample_rate": 44100},
  "output_encoding": {"format_name": "wav", "codec_name": "pcm_s16le", "bit_rate": 0, "sample_rate": 44100, "copy_cover_art": false},
  "error": "silent.wav is silent (at or below -70.0 LUFS); there is no loudness to adjust"
}
```
