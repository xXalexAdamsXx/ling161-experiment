# LING 161 speech experiment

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

3. Put shared WAVs in `audio`. Put matched critical exposure WAVs in `control-audio` and `experiment-audio`, using the same word filename in both folders.

   | Example filename | How it is used |
   | --- | --- |
   | `step01.wav`, `step02.wav`, `step03.wav` | Perception tokens. Number the continuum from /f/ toward /s/, with at least three distinct steps. |
   | `control-audio/bus.wav` and `experiment-audio/bus.wav` | The same target word with normal /s/ in Control and ambiguous /s/–/f/ in Experiment. |
   | `filler_chair.wav` | Real-word filler shared by both groups. |
   | `nonword_teg.wav` | Nonword shared by both groups. |
   | `production_s_bus.wav`, `production_s_ice.wav`, `production_f_leaf.wav` | Labels for the words participants read. These WAVs are never played. Include final /s/ and /f/ words and both exposed and new final /s/ words. |

   Use the same spelling for a word across tasks. Use letters, hyphens, or apostrophes in the word part. Export playback WAVs as mono, 16-bit PCM at 44.1 kHz. The script reads trial labels from filenames and checks the playback WAV contents for format and integrity.

4. Generate and check the manifest.

```sh
python run_experiment.py --check
```

   The runner regenerates `manifest.generated.json` whenever you run it without a manifest argument. Defaults are 2.5 seconds of recording, 4 seconds to respond, and 3 repetitions per perception token. To customize settings, copy the generated manifest to a separate file, edit it, and pass that filename as the first argument.

## Run a participant

Activate the environment again if you opened a new Terminal. Connect headphones and select your study microphone and headphones as the system defaults. Grant microphone access if the operating system asks.

```sh
python run_experiment.py
```

The experiment opens fullscreen. Press **Escape** to return to windowed mode. Enter an anonymous subject ID such as `P001` in the setup window. If you enter an ID already in use, the runner adds the next available suffix, such as `P001-2` or `P001-3`. Choose **Control** or **Experiment** according to your assignment list. The runner records your selection. New sessions record a materials fingerprint so you can distinguish stimulus sets during analysis. You can use a separate output folder for pilots.

In the setup window, click **Test tone** to check the headphones and **Microphone check** to record and hear a short sample. After confirming eligibility, consent, and usable audio, click **Start session**. The program uses the selected condition and presents the blocks in this order.

1. Read each displayed word aloud once.
2. After each sound, press **F** or **S**.
3. After each exposure item, press **W** for word or **N** for nonword.
4. Read the displayed words aloud again.
5. Repeat the **F** or **S** task.

Press **Space** at each block's instructions. Pilot the full session first, including the final consonants in the recorded WAVs. The example timings are starting values. Use a short recording window that still captures the entire spoken word.

## Find the results

By default, the trial file is `study_data/<subject-id>/trials.csv`, relative to the script. Pass `--output PATH` to choose a different results folder. Each participant folder contains `trials.csv`, `recordings/`, the manifest, the planned trial order, and `session.json` with the group and completion status. The study folder also contains the assignment database. Back up the study folder securely because the WAVs contain participant voices.

Reaction time is measured from the appearance of the response prompt after playback, using a software clock. Use these times as secondary measures. The primary perception outcome is the F/S choice. Review recording quality before acoustic analysis.

Closing the window early preserves logged trials and marks the session aborted. Review interrupted sessions with the study team before collecting a replacement. Assignment slots are retained. A repeated ID starts a separate session with a suffixed ID.
