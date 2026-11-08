"""Run a local LING 161 session with a versioned JSON stimulus manifest."""

import argparse
import csv
import hashlib
import json
import random
import re
import secrets
import sqlite3
import time
import wave
from pathlib import Path
from tempfile import NamedTemporaryFile

PROJECT_DIR = Path(__file__).resolve().parent
SUBJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")

FIELDS = (
    "participant_id", "group", "phase", "task", "trial_index", "item_id",
    "word", "target", "seen_in_exposure", "step", "variant", "stimulus_file",
    "response", "correct", "rt_ms", "recording", "status",
)


def discover_manifest(audio_dir):
    """Build shared trials and pair critical WAVs across the two condition folders."""
    if not audio_dir.is_dir():
        raise ValueError(f"Create {audio_dir} and add the labeled WAV files.")
    production, perception, exposure = [], [], []
    critical = {}
    word_pattern = r"[a-z]+(?:[-'][a-z]+)*"
    for path in sorted(audio_dir.iterdir(), key=lambda path: path.name.lower()):
        if not path.is_file() or path.suffix.lower() != ".wav":
            continue
        stem = path.stem.lower()
        relative = f"{audio_dir.name}/{path.name}"
        if match := re.fullmatch(rf"production_(s|f)_({word_pattern})", stem):
            target, word = match.groups()
            production.append(dict(id=stem, word=word, target=target))
        elif match := re.fullmatch(r"step([0-9]+)", stem):
            perception.append(dict(id=stem, step=int(match[1]), wav=relative))
        elif match := re.fullmatch(rf"(filler|nonword)_({word_pattern})", stem):
            kind, word = match.groups()
            exposure.append(dict(id=stem, word=word, kind=kind, wav=relative))
        else:
            raise ValueError(f"Unrecognized stimulus filename: {path.name}. See README.md.")
    for arm, folder in (("control", "control-audio"), ("experimental", "experiment-audio")):
        condition_dir = audio_dir.parent / folder
        if not condition_dir.is_dir():
            raise ValueError(f"Create {condition_dir} and add the condition WAV files.")
        for path in sorted(condition_dir.iterdir(), key=lambda path: path.name.lower()):
            if not path.is_file() or path.suffix.lower() != ".wav":
                continue
            word = path.stem.lower()
            if not re.fullmatch(word_pattern, word):
                raise ValueError(f"Use the target word as the filename: {folder}/{path.name}")
            item = critical.setdefault(word, dict(id=f"critical_{word}", word=word, kind="critical"))
            key = f"{arm}_wav"
            if key in item:
                raise ValueError(f"Duplicate critical word: {folder}/{path.name}")
            item[key] = f"{folder}/{path.name}"
    for word, item in critical.items():
        if "control_wav" not in item or "experimental_wav" not in item:
            raise ValueError(f"Add {word}.wav to both control-audio and experiment-audio.")
    exposure.extend(critical.values())
    return dict(version="audio-v2", production_seconds=2.5, response_seconds=4.0,
                perception_repeats=3, production=production, perception=perception,
                exposure=exposure)


def load_manifest(path, manifest=None):
    if manifest is None:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    if not manifest["version"]:
        raise ValueError("Supply a stimulus version.")
    for key in ("production_seconds", "response_seconds"):
        if not 0 < manifest[key] <= 60:
            raise ValueError(f"{key} must be between 0 and 60 seconds.")
    if type(manifest["perception_repeats"]) is not int or manifest["perception_repeats"] < 1:
        raise ValueError("perception_repeats must be a positive integer.")

    for task in ("production", "perception", "exposure"):
        items = manifest[task]
        if not items or len({item["id"] for item in items}) != len(items):
            raise ValueError(f"{task} needs nonempty items with unique IDs.")
    if len({item["step"] for item in manifest["perception"]}) < 3:
        raise ValueError("Supply at least three distinct perception steps.")
    if any(type(item["step"]) is not int for item in manifest["perception"]):
        raise ValueError("Continuum steps must be integers increasing from F to S.")
    if {item["target"] for item in manifest["production"]} != {"s", "f"}:
        raise ValueError("Label production targets s or f and include both.")
    exposure = manifest["exposure"]
    if {item["kind"] for item in exposure} != {"critical", "filler", "nonword"}:
        raise ValueError("Exposure needs critical words, fillers, and nonwords.")
    exposed_words = {item["word"].strip().casefold() for item in exposure}
    seen = {
        item["word"].strip().casefold() in exposed_words
        for item in manifest["production"] if item["target"] == "s"
    }
    if seen != {True, False}:
        raise ValueError("Include both exposed and new final-s production words.")

    filenames = [item["wav"] for item in manifest["perception"]]
    for item in exposure:
        if item["kind"] == "critical":
            if item["control_wav"] == item["experimental_wav"]:
                raise ValueError(f"{item['id']} needs distinct exposure variants.")
            filenames.extend((item["control_wav"], item["experimental_wav"]))
        else:
            filenames.append(item["wav"])

    audio_hashes = {}
    for filename in sorted(set(filenames)):
        audio_path = path.parent / filename
        with wave.open(str(audio_path), "rb") as wav:
            if (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) != (1, 2, 44100):
                raise ValueError(f"{filename} must be mono, 16-bit PCM, 44.1 kHz WAV.")
            if not wav.getnframes() or len(wav.readframes(wav.getnframes())) != 2 * wav.getnframes():
                raise ValueError(f"{filename} is empty or truncated.")
        audio_hashes[filename] = hashlib.sha256(audio_path.read_bytes()).hexdigest()
    return manifest, audio_hashes


def reserve_assignment(output, participant_id, arm):
    """Reserve one slot permanently, including for sessions that stop early."""
    with sqlite3.connect(output / "assignments.sqlite3") as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS sessions (participant TEXT PRIMARY KEY, arm TEXT)")
        session_id = participant_id
        suffix = 2
        while (output / session_id).exists() or db.execute(
            "SELECT 1 FROM sessions WHERE participant = ? COLLATE NOCASE", (session_id,)
        ).fetchone():
            session_id = f"{participant_id}-{suffix}"
            suffix += 1
        db.execute("INSERT INTO sessions VALUES (?, ?)", (session_id, arm))
    return session_id


def make_schedule(manifest, arm, seed):
    rng = random.Random(seed)
    exposed = {item["word"].strip().casefold() for item in manifest["exposure"]}
    blocks = []
    for phase, task in (
        ("pre", "production"), ("pre", "perception"), ("exposure", "exposure"),
        ("post", "production"), ("post", "perception"),
    ):
        items = list(manifest[task])
        if task == "perception":
            items *= manifest["perception_repeats"]
        rng.shuffle(items)
        rows = []
        for index, item in enumerate(items, 1):
            row = dict(phase=phase, task=task, trial_index=index, item_id=item["id"])
            if task == "production":
                row.update(word=item["word"], target=item["target"],
                           seen_in_exposure=int(item["word"].strip().casefold() in exposed))
            elif task == "perception":
                row.update(step=item["step"], stimulus_file=item["wav"])
            else:
                critical = item["kind"] == "critical"
                row.update(word=item["word"], variant=arm if critical else "shared",
                           stimulus_file=item[f"{arm}_wav"] if critical else item["wav"],
                           expected="n" if item["kind"] == "nonword" else "w")
            rows.append(row)
        blocks.append(rows)
    return blocks


class Experiment:
    def __init__(self, root, tk, sd, np, manifest_path, manifest, audio_hashes, output, participant):
        self.root, self.sd, self.np = root, sd, np
        self.manifest_path, self.manifest, self.audio_hashes = manifest_path, manifest, audio_hashes
        self.output, self.participant = output, participant
        self.label = tk.Label(root, font=("Helvetica", 26), wraplength=820, justify="center")
        self.label.pack(expand=True, fill="both", padx=30, pady=30)
        self.pending = self.session = self.row = None
        self.keys = {}
        root.title("LING 161 Speech Study")
        root.geometry("920x540")
        root.attributes("-fullscreen", True)
        root.bind("<Escape>", lambda event: root.attributes("-fullscreen", False))
        root.bind("<KeyPress>", self.keypress)
        root.protocol("WM_DELETE_WINDOW", self.stop)
        self.setup_panel = tk.Frame(root)
        self.setup_panel.pack(pady=(0, 30))
        tk.Label(self.setup_panel, text="Subject ID").pack()
        self.subject_entry = tk.Entry(self.setup_panel, width=28)
        self.subject_entry.pack(pady=5)
        self.subject_entry.insert(0, participant or "")
        self.subject_entry.bind("<Return>", self.submit_setup)
        self.condition = tk.StringVar(master=root)
        conditions = tk.Frame(self.setup_panel)
        conditions.pack(pady=5)
        for label, value in (("Control", "control"), ("Experiment", "experimental")):
            tk.Radiobutton(conditions, text=label, variable=self.condition, value=value).pack(side="left")
        tk.Button(self.setup_panel, text="Test tone", command=lambda: self.safely(self.tone)).pack()
        tk.Button(self.setup_panel, text="Microphone check", command=lambda: self.safely(self.mic_check)).pack()
        tk.Button(self.setup_panel, text="Start session", command=self.submit_setup).pack()
        self.setup_again()

    def submit_setup(self, event=None):
        participant = self.subject_entry.get().strip()
        if not SUBJECT_ID.fullmatch(participant):
            self.setup_again("Enter a study ID such as P001 (up to 40 letters, digits, hyphens, or underscores).")
            return
        arm = self.condition.get()
        if not arm:
            self.setup_again("Select Control or Experiment before starting.")
            return
        self.participant = participant
        self.setup_panel.pack_forget()
        self.root.focus_set()
        self.keys = {}
        self.safely(lambda: self.start(arm))

    def screen(self, message, keys=None):
        self.label.config(text=message)
        self.keys = keys or {}

    def keypress(self, event):
        action = self.keys.get(event.keysym.lower())
        if action:
            self.keys = {}
            self.safely(action)
            return "break"

    def safely(self, action):
        try:
            action()
        except Exception as error:
            self.stop_audio()
            if self.session and self.session.is_dir():
                (self.session / "error.txt").write_text(str(error), encoding="utf-8")
                self.mark_session("error")
            self.screen(f"Session stopped\n\n{error}\n\nClose this window.")

    def later(self, milliseconds, action):
        def callback():
            self.pending = None
            self.safely(action)
        self.pending = self.root.after(milliseconds, callback)

    def stop_audio(self):
        if self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None
        self.sd.stop()

    def tone(self):
        self.setup_panel.pack_forget()
        self.screen("Headphone check")
        samples = self.np.arange(22050) / 44100
        tone = (0.08 * self.np.sin(2 * self.np.pi * 440 * samples)).astype("float32")
        self.sd.play(tone, 44100)
        self.later(650, self.setup_again)

    def setup_again(self, error=None):
        self.screen(
            "Operator setup\n\nConfirm eligibility and consent. "
            "Put on headphones and check the microphone." + (f"\n\n{error}" if error else ""),
        )
        self.setup_panel.pack(pady=(0, 30))
        self.subject_entry.focus_set()

    def mic_check(self):
        self.setup_panel.pack_forget()
        self.screen("Speak now for the microphone check.")
        samples = self.sd.rec(88200, 44100, channels=1, dtype="int16")
        def replay():
            if self.sd.wait():
                raise RuntimeError("The microphone check dropped audio.")
            self.screen("Playing back the microphone check.")
            self.sd.play(samples, 44100)
            self.later(2200, self.setup_again)
        self.later(2200, replay)

    def start(self, arm):
        self.sd.check_input_settings(channels=1, dtype="int16", samplerate=44100)
        self.sd.check_output_settings(channels=1, dtype="int16", samplerate=44100)
        self.output.mkdir(parents=True, exist_ok=True)
        fingerprint = hashlib.sha256(json.dumps(
            [self.manifest, self.audio_hashes], sort_keys=True
        ).encode()).hexdigest()
        self.participant = reserve_assignment(self.output, self.participant, arm)
        session = self.output / self.participant
        session.mkdir()
        seed = secrets.token_hex(16)
        schedule = make_schedule(self.manifest, arm, seed)
        self.blocks = iter(schedule)
        self.metadata = dict(participant_id=self.participant, group=arm, seed=seed,
                             stimulus_version=self.manifest["version"], materials_fingerprint=fingerprint,
                             audio_hashes=self.audio_hashes,
                             input_device=str(self.sd.query_devices(kind="input")["name"]),
                             output_device=str(self.sd.query_devices(kind="output")["name"]))
        self.session = session
        self.mark_session("in_progress")
        (session / "recordings").mkdir()
        (session / "manifest.json").write_text(json.dumps(self.manifest, indent=2), encoding="utf-8")
        (session / "schedule.json").write_text(json.dumps(schedule, indent=2), encoding="utf-8")
        with (session / "trials.csv").open("x", newline="", encoding="utf-8") as file:
            csv.DictWriter(file, fieldnames=FIELDS).writeheader()
        self.next_block()

    def mark_session(self, status):
        self.metadata["status"] = status
        temporary = self.session / "session.tmp"
        temporary.write_text(json.dumps(self.metadata, indent=2), encoding="utf-8")
        temporary.replace(self.session / "session.json")

    def next_block(self):
        rows = next(self.blocks, None)
        if rows is None:
            self.mark_session("complete")
            self.screen("Session complete. Thank you!")
            return
        self.trials = iter(rows)
        phase, task = rows[0]["phase"], rows[0]["task"]
        instructions = {
            "production": "Read each word aloud once as soon as it appears.",
            "perception": "After each sound, press F if you heard F or S if you heard S.",
            "exposure": "After each sound, press W for an English word or N for a nonword.",
        }
        self.screen(f"{phase.title()} · {task.title()}\n\n{instructions[task]}\n\nPress Space to begin.",
                    {"space": self.next_trial})

    def next_trial(self):
        self.row = next(self.trials, None)
        if self.row is None:
            self.next_block()
            return
        self.screen("+")
        self.later(450, self.present)

    def present(self):
        if self.row["task"] == "production":
            frames = round(44100 * self.manifest["production_seconds"])
            self.samples = self.sd.rec(frames, 44100, channels=1, dtype="int16")
            self.screen(self.row["word"])
            self.later(round(1000 * self.manifest["production_seconds"]), self.save_recording)
            return

        with wave.open(str(self.manifest_path.parent / self.row["stimulus_file"]), "rb") as wav:
            samples = self.np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
        self.sd.play(samples, 44100)
        self.screen("Listen")
        self.later(round(len(samples) / 44.1), self.open_response)

    def open_response(self):
        if self.sd.wait():
            self.finish_trial("playback_error")
            return
        perception = self.row["task"] == "perception"
        keys = ("f", "s") if perception else ("w", "n")
        prompt = "F = F     S = S" if perception else "W = Word     N = Nonword"
        self.screen(prompt, {key: lambda key=key: self.respond(key) for key in keys})
        self.response_start = time.perf_counter()
        self.later(round(self.manifest["response_seconds"] * 1000),
                   lambda: self.finish_trial("timeout"))

    def respond(self, key):
        rt_ms = round((time.perf_counter() - self.response_start) * 1000, 1)
        self.stop_audio()
        correct = int(key == self.row["expected"]) if "expected" in self.row else ""
        self.finish_trial("ok", response=key.upper(), correct=correct, rt_ms=rt_ms)

    def save_recording(self):
        dropped_audio = self.sd.wait()
        relative = Path("recordings") / f"{self.row['phase']}_{self.row['trial_index']:04d}.wav"
        with wave.open(str(self.session / relative), "wb") as wav:
            wav.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
            wav.writeframes(self.samples.astype("<i2", copy=False).tobytes())
        self.finish_trial("recording_error" if dropped_audio else "ok", recording=str(relative))

    def log_trial(self, status, **details):
        row = {key: value for key, value in self.row.items() if key in FIELDS}
        row.update(participant_id=self.participant, group=self.metadata["group"], status=status, **details)
        with (self.session / "trials.csv").open("a", newline="", encoding="utf-8") as file:
            csv.DictWriter(file, fieldnames=FIELDS).writerow(row)
        self.row = None

    def finish_trial(self, status, **details):
        self.log_trial(status, **details)
        self.next_trial()

    def stop(self):
        self.stop_audio()
        if self.session and self.metadata["status"] == "in_progress":
            if self.row is not None:
                self.log_trial("aborted")
            self.mark_session("aborted")
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, nargs="?", help="optional manually maintained manifest")
    parser.add_argument("--check", action="store_true", help="validate study materials without opening the app")
    parser.add_argument("--participant", help="prefill the subject ID field")
    parser.add_argument("--output", type=Path, default=PROJECT_DIR / "study_data", help="results folder (default: study_data beside the script)")
    args = parser.parse_args()
    try:
        if args.manifest is None:
            folder = PROJECT_DIR
            args.manifest = folder / "manifest.generated.json"
            discovered = discover_manifest(folder / "audio")
            manifest, hashes = load_manifest(args.manifest, discovered)
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as file:
                json.dump(manifest, file, indent=2)
                file.write("\n")
            Path(file.name).replace(args.manifest)
            print(f"Generated {args.manifest.name}.")
        else:
            manifest, hashes = load_manifest(args.manifest)
        if args.check:
            print(f"Validated {manifest['version']} and {len(hashes)} audio files.")
            return
        if args.participant is not None and not SUBJECT_ID.fullmatch(args.participant):
            parser.error("--participant must be a study ID of 1–40 letters, digits, hyphens or underscores")
        import tkinter as tk
        import numpy as np
        import sounddevice as sd

        root = tk.Tk()
        Experiment(root, tk, sd, np, args.manifest, manifest, hashes, args.output, args.participant)
        root.mainloop()
    except (OSError, ValueError, TypeError, KeyError, EOFError, wave.Error, ImportError) as error:
        parser.exit(1, f"Setup error: {error}\n")


if __name__ == "__main__":
    main()
