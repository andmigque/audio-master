# Rules

## 1. Gain

### 1.1 Target

#### 1.1.1 The target is -13.9 LUFS integrated.

#### 1.1.2 Apply one static gain to the original file.

#### 1.1.3 Apply a limiter or any other effect only on the user's explicit request, then run the script on the result to verify it.

## 2. Clipping

### 2.1 Stop

#### 2.1.1 Stop when the input sample peak plus the gain is above 0 dBFS.

#### 2.1.2 Stop when the rendered file's sample peak is above 0 dBFS.

#### 2.1.3 A stopped run writes no file.

### 2.2 Report

#### 2.2.1 Report the predicted peak: its value above 0 dBFS is the peak reduction the file needs.

#### 2.2.2 Leave the next step to the user.

## 3. Output

### 3.1 Files

#### 3.1.1 The output's extension sets its format: `.wav` or `.mp3`, from either input.

#### 3.1.2 The output is a new file beside the input, such as `song_master.wav`.

#### 3.1.3 Pass `--overwrite` only for a file this task created.

### 3.2 Completion

#### 3.2.1 The task is complete when the script exits 0 and the user has the input loudness, the gain, and the verified output loudness and peak.

#### 3.2.2 On exit 4, fix the output path the error names and rerun.

#### 3.2.3 Return a silent or unsupported input to the user.
