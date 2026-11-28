# LING 161 speech experiment

## Experiment flow

```mermaid
flowchart TD
    setup["Setup<br/>Enter subject ID, check microphone and headphones,<br/>and select the participant's assigned condition"]
    preProduction["Pre-exposure production · 12 trials<br/>Hold Space, say the displayed word, and release to save"]
    prePerception["Pre-exposure perception · 33 trials<br/>11 continuum clips × 3 repeats<br/>Press F or S to classify the final sound"]
    condition{"Assigned exposure condition"}
    control["Control<br/>8 clear final /s/ words + 8 clear final /f/ words"]
    sBiased["S-biased<br/>8 step-21 blends in /s/ words + 8 clear final /f/ words"]
    fBiased["F-biased<br/>8 clear final /s/ words + 8 step-21 blends in /f/ words"]
    exposure["Lexical decision · 64 trials<br/>16 targets + 16 shared fillers + 32 shared nonwords<br/>Press W for word or N for nonword"]
    postProduction["Post-exposure production · 12 trials<br/>Record the same words again"]
    postPerception["Post-exposure perception · 33 trials<br/>Classify the same continuum clips again"]
    results["Session outputs<br/>Trial CSV, production WAVs, and session metadata"]
    analysis["After data collection<br/>Compare pre-to-post changes in F/S judgments<br/>and final-fricative production across conditions"]

    setup --> preProduction --> prePerception --> condition
    condition --> control --> exposure
    condition --> sBiased --> exposure
    condition --> fBiased --> exposure
    exposure --> postProduction --> postPerception --> results
    results -.-> analysis
```

## Set up once

1. Open Terminal in this folder. Use Python 3 with Tkinter. Run `python3 -m tkinter` to check that a window opens, then close it.
2. Create an environment and install the two packages.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```
**If you are running on python v3+, you can run:**

```sh
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r requirements.txt
```

3. Put shared WAVs in `audio`. Keep each target word in its own folder under `targets/final-s` or `targets/final-f`.

   | Example filename | How it is used |
   | --- | --- |
   | `step01.wav`, `step02.wav`, `step03.wav` | Perception tokens. Number the continuum from /f/ toward /s/, with at least three distinct steps. |
   | `targets/final-s/lettuce/clear/` and `targets/final-s/lettuce/ambiguous/` | Clear and ambiguous versions of a final /s/ word. |
   | `targets/final-f/reef/clear/` and `targets/final-f/reef/ambiguous/` | Clear and ambiguous versions of a final /f/ word. A matched pair counts as one target trial. |
   | `filler_chair.wav` | Real-word filler shared by all groups. |
   | `nonword_teg.wav` | Nonword shared by all groups. |

   Put one playback WAV in `clear/` and one in `ambiguous/` for each word. Keep the ambiguous export’s exact filename, including the step suffix. Each word’s `praat/` folder holds its editing files and other blend steps.

   Use the same spelling for a word across tasks. Use letters, hyphens, or apostrophes in the word part. Export playback WAVs as mono, 16-bit PCM at 44.1 kHz. The script reads trial labels from filenames and checks the playback WAV contents for format and integrity.

4. Edit `production_words.txt` beside the script. Enter one word per line, with `s` or `f` before the word to label its final sound. The runner displays these words and records the participant reading them. Include a final /f/ word, a final /s/ word used in exposure, and a final /s/ word absent from exposure.

5. Generate and check the manifest.

```sh
python run_experiment.py --check
```

   The runner regenerates `manifest.json` whenever you run it without a manifest argument. Defaults are 4 seconds to respond and 3 repetitions per perception token. Missing materials trigger warnings and empty stages are skipped. To customize settings, copy the generated manifest to a separate file, edit it, and pass that filename as the first argument.

## Run a participant

Activate the environment again if you opened a new Terminal. Connect headphones and select your study microphone and headphones as the system defaults. Grant microphone access if the operating system asks.

```sh
python run_experiment.py
```

The experiment opens fullscreen. Press **Escape** to return to windowed mode. Enter an anonymous subject ID such as `P001` in the setup window. If you enter an ID already in use, the runner adds the next available suffix, such as `P001-2` or `P001-3`. Choose **Control**, **S-biased**, or **F-biased** according to your assignment list. The runner records your selection. New sessions record a materials fingerprint so you can distinguish stimulus sets during analysis. You can use a separate output folder for pilots.

In the setup window, click **Test tone** to check the headphones and **Microphone check** to record and hear a short sample. After confirming eligibility, consent, and usable audio, click **Start session**. The program uses the selected condition and presents the blocks in this order.

1. Hold **Space** until **Recording** appears. Read the word aloud once, then release **Space** to save and advance.
2. After each sound, press **F** or **S**.
3. After each exposure item, press **W** for word or **N** for nonword.
4. Repeat the hold-to-record steps for the same words.
5. Repeat the **F** or **S** task.

Each condition hears the same 64 lexical-decision items. Control hears all 16 targets with clear endings. S-biased hears the eight /s/ targets with ambiguous endings. F-biased hears the eight /f/ targets with ambiguous endings. All groups hear the same 16 fillers and 32 nonwords.

Press **Space** at each block's instructions. Pilot the full session first, including the final consonants in the recorded WAVs. Release Space after finishing the final consonant.

## Find the results

The trial CSV includes the exact WAV basename in `stimulus_filename` and its relative path in `stimulus_file`. For ambiguous exposure WAVs with a suffix such as `_v21`, `step` records the blend step.

By default, the trial file is `study_data/<subject-id>/trials.csv`, relative to the script. Pass `--output PATH` to choose a different results folder. Each participant folder contains `trials.csv`, `recordings/`, the manifest, the planned trial order, and `session.json` with the group and completion status. The study folder also contains the assignment database. Back up the study folder securely because the WAVs contain participant voices.

Reaction time is measured from the appearance of the response prompt after playback, using a software clock. Use these times as secondary measures. The primary perception outcome is the F/S choice. Review recording quality before acoustic analysis.

Closing the window early preserves logged trials and marks the session aborted. Review interrupted sessions with the study team before collecting a replacement. Assignment slots are retained. A repeated ID starts a separate session with a suffixed ID.
