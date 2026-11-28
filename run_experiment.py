"""Run a local LING 161 session with a versioned JSON stimulus manifest."""

import argparse
import csv
import hashlib
import json
import random
import re
import secrets
import sqlite3
import sys
import time
import wave
from pathlib import Path
from tempfile import NamedTemporaryFile

PROJECT_DIR = Path(__file__).resolve().parent
SUBJECT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}")

RECORDING_TAIL_MS = 500
ENTER_KEYS = ("return", "kp_enter")

THREE_GROUP_VERSION = "audio-v3"
CONDITIONS = (("Control", "control"), ("S-biased", "s-biased"), ("F-biased", "f-biased"))

FIELDS = (
    "participant_id", "group", "phase", "task", "trial_index", "item_id",
    "word", "target", "seen_in_exposure", "step", "variant", "stimulus_file", "stimulus_filename",
    "response", "correct", "rt_ms", "recording", "status",
)


def stimulus_files(folder, warnings):
    if not folder.is_dir():
        warnings.append(f"Missing {folder.name}/")
        return []
    return sorted(folder.glob("*"), key=lambda path: path.name.lower())


def load_production_words(path, warnings):
    if not path.is_file():
        warnings.append(f"Missing {path.name}")
        return []
    production = []
    seen = set()
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.partition("#")[0].strip()
        if not line:
            continue
        match = re.fullmatch(r"(s|f)\s+([a-z]+(?:[-'][a-z]+)*)", line.lower())
        if not match:
            warnings.append(f"{path.name}:{number}: Expected a line like 's bus' or 'f leaf'.")
            continue
        target, word = match.groups()
        if word in seen:
            warnings.append(f"{path.name}:{number}: Duplicate word {word}.")
            continue
        seen.add(word)
        production.append(dict(id=f"production_{target}_{word}", word=word, target=target))
    return production


def discover_manifest(audio_dir, warnings):
    """Build shared trials and pair clear and ambiguous recordings for each target."""
    production = load_production_words(audio_dir.parent / "production_words.txt", warnings)
    perception, exposure = [], []
    word_pattern = r"[a-z]+(?:[-'][a-z]+)*"
    for path in stimulus_files(audio_dir, warnings):
        if not path.is_file() or path.suffix.lower() != ".wav":
            continue
        stem = path.stem.lower()
        relative = f"{audio_dir.name}/{path.name}"
        if re.fullmatch(rf"production_(s|f)_{word_pattern}", stem):
            continue
        if match := re.fullmatch(r"step([0-9]+)", stem):
            perception.append(dict(id=stem, step=int(match[1]), wav=relative))
        elif match := re.fullmatch(rf"(filler|nonword)_({word_pattern})", stem):
            kind, word = match.groups()
            exposure.append(dict(id=stem, word=word, kind=kind, wav=relative))
        else:
            warnings.append(f"Ignoring unrecognized stimulus filename: {path.name}.")
    for target in ("s", "f"):
        folder = audio_dir.parent / "targets" / f"final-{target}"
        for entry in stimulus_files(folder, warnings):
            if not entry.is_dir() or entry.name.startswith("."):
                continue
            word = entry.name.lower()
            if not re.fullmatch(word_pattern, word):
                warnings.append(f"Ignoring invalid target folder: {entry.relative_to(audio_dir.parent)}")
                continue
            variants = {}
            for role, key in (("clear", "control_wav"), ("ambiguous", "experimental_wav")):
                clips = [
                    path for path in (entry / role).glob("*")
                    if path.is_file() and path.suffix.lower() == ".wav"
                ]
                location = (entry / role).relative_to(audio_dir.parent)
                if not clips:
                    warnings.append(f"Missing {location}/*.wav")
                elif len(clips) > 1:
                    raise ValueError(f"Put exactly one selected WAV in {location}/.")
                else:
                    variants[key] = clips[0].relative_to(audio_dir.parent).as_posix()
            if len(variants) == 2:
                exposure.append(dict(id=f"critical_{word}", word=word, kind="critical",
                                     target=target, **variants))
    return dict(version=THREE_GROUP_VERSION, production_seconds=2.5, response_seconds=4.0,
                perception_repeats=3, production=production, perception=perception,
                exposure=exposure)


def load_manifest(path, manifest=None, warnings=None):
    def incomplete(message):
        if warnings is None:
            raise ValueError(message)
        warnings.append(message)

    if manifest is None:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        if warnings is None and "warnings" in manifest:
            warnings = []
    if not manifest["version"]:
        raise ValueError("Supply a stimulus version.")
    for key in ("production_seconds", "response_seconds"):
        if not 0 < manifest[key] <= 60:
            raise ValueError(f"{key} must be between 0 and 60 seconds.")
    if type(manifest["perception_repeats"]) is not int or manifest["perception_repeats"] < 1:
        raise ValueError("perception_repeats must be a positive integer.")

    for task in ("production", "perception", "exposure"):
        items = manifest[task]
        if len({item["id"] for item in items}) != len(items):
            raise ValueError(f"{task} needs unique item IDs.")
    steps = {item["step"] for item in manifest["perception"]}
    for step in sorted({1, 2, 3} - steps)[:max(0, 3 - len(steps))]:
        incomplete(f"Missing audio/step{step:02d}.wav")
    if any(type(item["step"]) is not int for item in manifest["perception"]):
        raise ValueError("Continuum steps must be integers increasing from F to S.")
    production = manifest["production"]
    exposure = manifest["exposure"]
    if any(item["target"] not in {"s", "f"} for item in production):
        raise ValueError("Production targets must be s or f.")
    kinds = {item["kind"] for item in exposure}
    if kinds - {"critical", "filler", "nonword"}:
        raise ValueError("Exposure items must be critical, filler, or nonword.")
    if "critical" not in kinds and manifest["version"] != THREE_GROUP_VERSION:
        for folder in ("control-audio", "experiment-audio"):
            if not any((path.parent / folder).glob("*.wav")):
                incomplete(f"Missing {folder}/*.wav")
    if "filler" not in kinds:
        incomplete("Missing audio/filler_chair.wav")
    if "nonword" not in kinds:
        incomplete("Missing audio/nonword_teg.wav")

    exposed_words = {item["word"].strip().casefold() for item in exposure}
    seen = {
        item["word"].strip().casefold() in exposed_words
        for item in production if item["target"] == "s"
    }
    if "Missing production_words.txt" not in (warnings or []):
        if not any(item["target"] == "f" for item in production):
            incomplete("Missing final-F entry in production_words.txt")
        if True not in seen:
            incomplete("Missing exposed final-S entry in production_words.txt")
        if False not in seen:
            incomplete("Missing new final-S entry in production_words.txt")

    if manifest["version"] == THREE_GROUP_VERSION:
        target_counts = {
            target: sum(item["kind"] == "critical" and item.get("target") == target
                        for item in exposure)
            for target in ("s", "f")
        }
        for target, count in target_counts.items():
            if count != 8:
                incomplete(f"Found {count}/8 matched final-{target.upper()} exposure targets.")

    filenames = [item["wav"] for item in manifest["perception"]]
    for item in exposure:
        if item["kind"] == "critical":
            if manifest["version"] == THREE_GROUP_VERSION and item.get("target") not in {"s", "f"}:
                raise ValueError(f"{item['id']} needs a final-s or final-f target.")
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


def available_conditions(manifest):
    if manifest["version"] == THREE_GROUP_VERSION:
        return CONDITIONS
    return (("Control", "control"), ("Experiment", "experimental"))


def make_schedule(manifest, arm, seed):
    if arm not in {value for _, value in available_conditions(manifest)}:
        raise ValueError(f"Unsupported condition for this manifest: {arm}")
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
                variant, stimulus = "shared", item.get("wav")
                if critical:
                    if manifest["version"] == THREE_GROUP_VERSION:
                        ambiguous = arm == f"{item['target']}-biased"
                        variant = "ambiguous" if ambiguous else "clear"
                        stimulus = item["experimental_wav" if ambiguous else "control_wav"]
                        row["target"] = item["target"]
                        if ambiguous:
                            blend_step = re.search(r"_v([0-9]+)$", Path(stimulus).stem, re.IGNORECASE)
                            if blend_step:
                                row["step"] = int(blend_step[1])
                    else:
                        variant, stimulus = arm, item[f"{arm}_wav"]
                row.update(word=item["word"], variant=variant, stimulus_file=stimulus,
                           expected="n" if item["kind"] == "nonword" else "w")
            if "stimulus_file" in row:
                row["stimulus_filename"] = Path(row["stimulus_file"]).name
            rows.append(row)
        if rows:
            blocks.append(rows)
    return blocks


class Experiment:
    def __init__(self, root, tk, sd, np, manifest_path, manifest, audio_hashes, output, participant):
        self.root, self.sd, self.np = root, sd, np
        self.manifest_path, self.manifest, self.audio_hashes = manifest_path, manifest, audio_hashes
        self.output, self.participant = output, participant
        self.progress_label = tk.Label(root, font=("Helvetica", 16))
        self.label = tk.Label(root, font=("Helvetica", 26), wraplength=820, justify="center")
        self.label.pack(expand=True, fill="both", padx=30, pady=30)
        self.tk = tk
        self.key_footer = tk.Frame(root)
        self.key_icons = {}
        for key, filename, scale in (
            ("f", "F-key.png", 4), ("s", "S-key.png", 10),
            ("space", "Space-Bar-Key.png", 4), ("enter", "Enter-Key.png", 3),
        ):
            image = tk.PhotoImage(master=root, file=str(PROJECT_DIR / "assets" / filename))
            self.key_icons[key] = image.subsample(scale)
        self.pending = self.session = self.row = None
        self.keys = {}
        self.space_held = False
        self.space_release = None
        self.recording_stream = None
        root.title("LING 161 Speech Study")
        root.geometry("920x540")
        root.attributes("-fullscreen", True)
        root.bind("<Escape>", lambda event: root.attributes("-fullscreen", False))
        root.bind("<KeyPress>", self.keypress)
        root.bind("<KeyRelease-space>", self.release_space)
        root.bind("<FocusOut>", self.recording_focus_lost)
        root.protocol("WM_DELETE_WINDOW", self.stop)
        self.setup_panel = tk.Frame(root)
        self.setup_panel.pack(pady=(0, 30))
        tk.Label(self.setup_panel, text="Subject ID").pack()
        self.subject_entry = tk.Entry(self.setup_panel, width=28)
        self.subject_entry.pack(pady=5)
        self.subject_entry.insert(0, participant or "")
        self.condition = tk.StringVar(master=root)
        conditions = tk.Frame(self.setup_panel)
        conditions.pack(pady=5)
        for label, value in available_conditions(self.manifest):
            tk.Radiobutton(conditions, text=label, variable=self.condition, value=value).pack(side="left")
        tk.Button(self.setup_panel, text="Test tone", command=lambda: self.safely(self.tone)).pack()
        tk.Button(self.setup_panel, text="Microphone check", command=lambda: self.safely(self.mic_check)).pack()
        tk.Button(self.setup_panel, text="Start session", command=self.submit_setup).pack()
        self.setup_again()

    def submit_setup(self, event=None):
        participant = self.subject_entry.get().strip()
        if not SUBJECT_ID.fullmatch(participant):
            self.setup_again("Use a study ID such as P001 (up to 40 letters, digits, hyphens, or underscores).")
            return
        arm = self.condition.get()
        if not arm:
            self.setup_again("Select an exposure condition before starting.")
            return
        self.participant = participant
        self.setup_panel.pack_forget()
        self.root.focus_set()
        self.keys = {}
        self.safely(lambda: self.start(arm))

    def screen(self, message, keys=None, *, instructions=()):
        self.label.config(text=message)
        self.keys = keys or {}
        for row in self.key_footer.winfo_children():
            row.destroy()
        if not instructions:
            self.key_footer.pack_forget()
            return
        for instruction in instructions:
            row = self.tk.Frame(self.key_footer)
            row.pack(pady=4)
            for part in re.split(r"\{(enter|space|f|s)\}", instruction):
                if not part:
                    continue
                if part in self.key_icons:
                    label = self.tk.Label(row, image=self.key_icons[part])
                else:
                    label = self.tk.Label(row, text=part, font=("Helvetica", 18))
                label.pack(side="left", padx=3)
        self.key_footer.pack(before=self.label, side="bottom", pady=(0, 18))

    def keypress(self, event):
        key = event.keysym.lower()
        if key == "space" and (self.keys.get(key) or self.space_held):
            if self.space_release is not None:
                self.root.after_cancel(self.space_release)
                self.space_release = None
            if self.space_held:
                return "break"
            self.space_held = True
        action = self.keys.get(key)
        if action:
            self.keys = {}
            self.safely(action)
            return "break"

    def release_space(self, event):
        if self.space_held and self.space_release is None:
            # Some platforms send a release immediately before each repeat press.
            self.space_release = self.root.after_idle(self.finish_space_release)

    def finish_space_release(self):
        self.space_release = None
        self.space_held = False
        if self.recording_stream is not None:
            self.safely(self.finish_recording_hold)

    def finish_recording_hold(self):
        held_bytes = sum(map(len, self.recorded_chunks))
        if held_bytes < 2 * 44100 * 0.2:
            self.stop_recording()
            self.show_production_prompt("Recording too short.")
            return
        self.screen(f"{self.row['word']}\n\nFinishing recording…")
        self.later(RECORDING_TAIL_MS, self.save_recording)

    def recording_focus_lost(self, event):
        if event.widget != self.root:
            return
        if self.space_release is not None:
            self.root.after_cancel(self.space_release)
            self.space_release = None
        self.space_held = False
        if self.recording_stream is not None:
            self.stop_audio()
            self.show_production_prompt("Recording interrupted. Try again.")

    def stop_recording(self):
        stream = self.recording_stream
        self.recording_stream = None
        stream.close()

    def safely(self, action):
        try:
            action()
        except Exception as error:
            self.stop_audio()
            if self.session and self.session.is_dir():
                (self.session / "error.txt").write_text(str(error), encoding="utf-8")
                self.mark_session("error")
            self.progress_label.pack_forget()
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
        if self.recording_stream is not None:
            self.stop_recording()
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
            "Put on headphones and check the microphone."
            + (f"\n\n{error}" if error else ""),
            dict.fromkeys(ENTER_KEYS, self.submit_setup), instructions=("Press {enter} to start",),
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
                             audio_hashes=self.audio_hashes, recording_tail_ms=RECORDING_TAIL_MS,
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
            self.progress_label.pack_forget()
            self.mark_session("complete")
            self.screen("Session complete. Thank you!")
            return
        self.completed_trials = 0
        self.total_trials = len(rows)
        self.update_progress()
        self.progress_label.pack(before=self.label, anchor="e", padx=24, pady=(20, 0))
        self.trials = iter(rows)
        phase, task = rows[0]["phase"], rows[0]["task"]
        instructions = {
            "production": "Press and hold {space} while you say the word",
            "perception": "{f} = F     {s} = S",
            "exposure": "W = Word     N = Nonword",
        }
        self.screen(
            f"{phase.title()} · {task.title()}",
            dict.fromkeys(ENTER_KEYS, self.next_trial),
            instructions=(instructions[task], "Press {enter} to begin"),
        )

    def next_trial(self):
        self.row = next(self.trials, None)
        if self.row is None:
            self.next_block()
            return
        self.screen("+")
        self.later(450, self.present)

    def present(self):
        if self.row["task"] == "production":
            self.show_production_prompt()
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
        prompt = "{f} = F     {s} = S" if perception else "W = Word     N = Nonword"
        self.screen("Choose your response", {key: lambda key=key: self.respond(key) for key in keys},
                    instructions=(prompt,))
        self.response_start = time.perf_counter()
        self.later(round(self.manifest["response_seconds"] * 1000),
                   lambda: self.finish_trial("timeout"))

    def respond(self, key):
        rt_ms = round((time.perf_counter() - self.response_start) * 1000, 1)
        self.stop_audio()
        correct = int(key == self.row["expected"]) if "expected" in self.row else ""
        self.finish_trial("ok", response=key.upper(), correct=correct, rt_ms=rt_ms)

    def show_production_prompt(self, message=None):
        word = self.row["word"]
        self.screen(
            f"{word}\n\n{message}" if message else word,
            {"space": self.start_recording},
            instructions=("Press and hold {space} to record audio",),
        )

    def start_recording(self):
        self.recorded_chunks = []
        self.recording_overflow = False

        def capture(indata, frames, timing, status):
            self.recorded_chunks.append(bytes(indata))
            if status.input_overflow:
                self.recording_overflow = True

        self.recording_stream = self.sd.RawInputStream(
            samplerate=44100, channels=1, dtype="int16", callback=capture
        )
        self.recording_stream.start()
        self.screen(f"{self.row['word']}\n\nRecording…", instructions=("Release {space} when done",))

    def save_recording(self):
        self.stop_recording()
        if self.recording_overflow:
            self.show_production_prompt("Recording interrupted.")
            return
        samples = b"".join(self.recorded_chunks)
        word = re.sub(r"[^\w'-]+", "_", self.row["word"]).strip("_") or "word"
        stem = f"{self.row['phase']}_{word[:80]}"
        relative = Path("recordings") / f"{stem}.wav"
        suffix = 2
        while (self.session / relative).exists():
            relative = Path("recordings") / f"{stem}-{suffix}.wav"
            suffix += 1
        with wave.open(str(self.session / relative), "wb") as wav:
            wav.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
            wav.writeframes(samples)
        self.recorded_chunks.clear()
        self.finish_trial("ok", recording=str(relative))

    def log_trial(self, status, **details):
        row = {key: value for key, value in self.row.items() if key in FIELDS}
        row.update(participant_id=self.participant, group=self.metadata["group"], status=status, **details)
        with (self.session / "trials.csv").open("a", newline="", encoding="utf-8") as file:
            csv.DictWriter(file, fieldnames=FIELDS).writerow(row)
        self.row = None

    def update_progress(self):
        self.progress_label.config(text=f"{self.completed_trials}/{self.total_trials}")

    def finish_trial(self, status, **details):
        self.log_trial(status, **details)
        self.completed_trials += 1
        self.update_progress()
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
            args.manifest = folder / "manifest.json"
            warnings = []
            discovered = discover_manifest(folder / "audio", warnings)
            manifest, hashes = load_manifest(args.manifest, discovered, warnings)
            manifest["warnings"] = warnings
            for warning in warnings:
                print(f"Warning: {warning}", file=sys.stderr)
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
        if manifest.get("warnings"):
            from tkinter import messagebox

            root.withdraw()
            messagebox.showwarning("Incomplete experiment materials",
                                   "\n".join(manifest["warnings"]), parent=root)
            root.deiconify()
        Experiment(root, tk, sd, np, args.manifest, manifest, hashes, args.output, args.participant)
        root.mainloop()
    except (OSError, ValueError, TypeError, KeyError, EOFError, wave.Error, ImportError) as error:
        parser.exit(1, f"Setup error: {error}\n")


if __name__ == "__main__":
    main()
