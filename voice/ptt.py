"""Push-to-talk voice driver for VoiceCommandPipeReader.

Hold PTT_KEY and speak; on release the recording goes to Whisper (speech ->
text), then to the local Ollama model (text -> JSON commands), and the
result is written to the game's handoff files:
  kind "order"  -> commands.txt   (unit|order|target, one per line)
  kind "target" -> targeting.txt  (ship name)

Usage (from the mod folder):
  voice\\.venv\\Scripts\\python voice\\ptt.py                 # push to talk
  voice\\.venv\\Scripts\\python voice\\ptt.py --text "Alpha, form on my wing"
  voice\\.venv\\Scripts\\python voice\\ptt.py --text "..." --dry-run
"""
import argparse
import os
import queue
import re
import sys
import threading
import time

import numpy as np
import requests

import config
from prompt import EXAMPLES, ORDERS, SYSTEM_PROMPT

COMMAND_BASE = "commands"
TARGET_BASE = "targeting"


def log(msg):
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


# ---------------------------------------------------------------------
# text -> commands (Ollama)
# ---------------------------------------------------------------------
# System preamble + example turns: identical in every request, so Ollama
# keeps them cached and only the new transcript has to be processed.
FEW_SHOT = [{"role": "system", "content": SYSTEM_PROMPT}]
for _said, _reply in EXAMPLES:
    FEW_SHOT += [{"role": "user", "content": _said},
                 {"role": "assistant", "content": _reply}]


def ask_model(text):
    """One standalone request: preamble + this transcript only, no history.
    Returns the model's raw reply: lines like "O Alpha|form|" / "T Arjuna 2"."""
    resp = requests.post(config.OLLAMA_URL, json={
        "model": config.OLLAMA_MODEL,
        "messages": FEW_SHOT + [{"role": "user", "content": text}],
        "stream": False,
        "keep_alive": config.OLLAMA_KEEP_ALIVE,
        # num_predict: a cap in case the model rambles; 4 commands fit easily.
        # A blank line means it has started something that isn't a command.
        "options": {"temperature": 0, "num_predict": 80, "stop": ["\n\n"]},
    }, timeout=60)
    resp.raise_for_status()
    return resp.json()["message"]["content"]


def parse_reply(reply):
    """Model reply -> list of ("O", unit, order, target) / ("T", ship).
    Lines that aren't one of the two forms are skipped ("-" = no command)."""
    commands = []
    # a model that runs two commands together on one line ("O a|b|, O c|d|")
    reply = re.sub(r"[,;]\s*(?=[OT] [A-Za-z])", "\n", reply)
    for line in reply.splitlines():
        line = line.strip().strip("`\"'").strip()
        kind, _, rest = line.partition(" ")
        kind = kind.rstrip(":").upper()
        if kind == "T" and rest.strip():
            commands.append(("T", rest.strip()))
        elif kind == "O" and "|" in rest:
            unit, order, target = (rest.split("|") + [""])[:3]   # extra fields dropped
            commands.append(("O", unit.strip(), order.strip(), target.strip()))
    return commands


def warm_up_model():
    """Load the model into memory now so the first command isn't slow."""
    requests.post(config.OLLAMA_URL, json={
        "model": config.OLLAMA_MODEL, "messages": [],
        "keep_alive": config.OLLAMA_KEEP_ALIVE,
    }, timeout=120).raise_for_status()


NUMBER_WORDS = {
    "one": "1", "won": "1", "two": "2", "to": "2", "too": "2", "three": "3",
    "tree": "3", "four": "4", "for": "4", "five": "5", "six": "6",
    "seven": "7", "eight": "8", "nine": "9", "ten": "10",
}
MYTARGET_WORDS = {
    "mytarget", "my target", "my_target", "my current target", "target",
    "the target", "it", "him", "her", "that", "that ship", "this one",
}
ME_WORDS = {"me", "my wing", "myself", "player", "the player", "my ship",
            "on me", "on my wing", "on my wings", "up on me", "my position"}
GREEK = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta",
         "theta", "iota", "kappa"]
# Whisper mishearings of wing names, fixed in the unit field only
WING_FIXES = {"alfa": "Alpha", "elfa": "Alpha", "better": "Beta",
              "beater": "Beta", "data": "Beta", "gamer": "Gamma",
              "gama": "Gamma", "copper": "Kappa"}
# The model sometimes writes the spoken verb instead of one of the 8 orders
ORDER_SYNONYMS = {
    "destroy": "attack", "kill": "attack", "engage": "attack", "hit": "attack",
    "cripple": "disable", "immobilize": "disable",
    "protect": "guard", "defend": "guard", "escort": "guard", "cover": "guard",
    "avoid": "evade",
    "regroup": "form", "formation": "form", "rejoin": "form", "follow": "form",
    "leave": "depart", "warp": "depart", "retreat": "depart", "return": "depart",
    "rtb": "depart",
    "stop": "still", "hold": "still", "halt": "still", "stay": "still", "wait": "still",
}
UNIT_SUFFIXES = {"wing", "wings", "squad", "squadron", "team", "flight",
                 "group"}


def normalize_transcript(text):
    """Before the model: "alpha to" / "beta-two" -> "Alpha 2". The 1.5B
    model tends to drop the number otherwise."""
    pattern = r"\b(%s)[\s,-]+(%s)\b" % ("|".join(GREEK), "|".join(NUMBER_WORDS))
    text = re.sub(pattern, lambda m: m.group(1).capitalize() + " "
                  + NUMBER_WORDS[m.group(2).lower()], text, flags=re.I)
    # "cover me" / "protect me": the only way to guard the player is to form
    # on them; say so outright, the 1.5B model turns it into "guard mytarget"
    return re.sub(r"\b(cover|protect|guard|escort|defend|watch over|stay with)\s+me\b",
                  "form on me", text, flags=re.I)


def clean_unit(unit):
    """"Alpha squad" -> "Alpha", "better" -> "Beta"."""
    words = clean_name(unit).split()
    while len(words) > 1 and words[-1].lower() in UNIT_SUFFIXES:
        words.pop()
    if words and words[0].lower() in WING_FIXES:
        words[0] = WING_FIXES[words[0].lower()]
    return " ".join(words)


def clean_name(name):
    """Tidy a unit/target name: no separators the game format uses, number
    words after a name become digits ("Alpha two" -> "Alpha 2")."""
    name = re.sub(r"[|\r\n]", " ", name or "")
    name = re.sub(r"(?<=[A-Za-z])-(?=\d)", " ", name)     # Alpha-2 -> Alpha 2
    words = name.split()
    if len(words) >= 2 and words[-1].lower() in NUMBER_WORDS:
        words[-1] = NUMBER_WORDS[words[-1].lower()]
    return " ".join(words)


def to_handoff(commands):
    """Parsed commands -> (command lines, target name or None). Drops anything
    malformed; the game checks the rest (names, teams, target rules)."""
    order_lines, target_name = [], None
    for c in commands:
        if c[0] == "T":
            target = clean_name(c[1])
            if target and target.lower() not in MYTARGET_WORDS:
                target_name = target          # last one wins, like the game
            continue

        _, unit, order, target = c
        target = clean_name(target)
        order = order.lower()
        order = ORDER_SYNONYMS.get(order, order)
        unit = clean_unit(unit)
        if order not in ORDERS or not unit:
            continue
        if target.lower() in MYTARGET_WORDS:
            target = "mytarget"
        if target.lower() in ME_WORDS:
            target = ""                       # only "form" accepts no target
        if order in ("depart", "still"):
            target = ""
        if order == "guard" and not target:
            order = "form"                    # "cover me": guarding the player = form on them
        if order in ("attack", "disable", "disarm", "evade") and not target:
            target = "mytarget"               # "Alpha, attack!" means the player's target

        units = config.ALL_WINGS if unit.lower() in ("all", "everyone") else [unit]
        for u in units:
            order_lines.append(f"{u}|{order}|{target}")
    return order_lines, target_name


# ---------------------------------------------------------------------
# handoff files (see CLAUDE.md "Handoff protocol")
# ---------------------------------------------------------------------
def write_handoff(base, lines):
    """Write X.tmp (cleared first), then rename it to X.txt. Never touches
    an existing X.txt: waits for the game to take it, up to WAIT_FOR_GAME_S."""
    txt = os.path.join(config.HANDOFF_DIR, base + ".txt")
    tmp = os.path.join(config.HANDOFF_DIR, base + ".tmp")
    deadline = time.monotonic() + config.WAIT_FOR_GAME_S

    while True:
        if not os.path.exists(txt):
            # "w" truncates: the .tmp is cleared before anything is written.
            # UTF-8 without BOM, \n line endings (the game can't read UTF-16).
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.truncate(0)
                f.write("\n".join(lines) + "\n")
            try:
                os.rename(tmp, txt)    # same folder = atomic; fails if txt exists
                return True
            except FileExistsError:
                pass                   # game hadn't taken the old one after all
        if time.monotonic() > deadline:
            log(f"  !! {base}.txt still waiting after {config.WAIT_FOR_GAME_S:.0f}s "
                f"(game not running / not in a mission?) - command dropped")
            return False
        time.sleep(0.1)


def handle_text(text, dry_run=False):
    text = normalize_transcript(text.strip())
    if not text:
        log("  (heard nothing)")
        return
    t0 = time.monotonic()
    try:
        reply = ask_model(text)
    except Exception as e:
        log(f"  !! model request failed: {e}")
        return
    log(f"  model ({time.monotonic() - t0:.2f}s): {reply.strip()!r}")

    order_lines, target_name = to_handoff(parse_reply(reply))
    if not order_lines and not target_name:
        log("  -> no command")
        return
    # targeting first: the game reads it first in a poll, so a
    # "target X, attack it" pair resolves mytarget to X
    if target_name:
        log(f"  -> targeting.txt: {target_name}")
        if not dry_run:
            write_handoff(TARGET_BASE, [target_name])
    if order_lines:
        for line in order_lines:
            log(f"  -> commands.txt:  {line}")
        if not dry_run:
            write_handoff(COMMAND_BASE, order_lines)


# ---------------------------------------------------------------------
# speech -> text (Whisper)
# ---------------------------------------------------------------------
WHISPER_HINT = (
    "FreeSpace radio. Alpha, Beta, Gamma, Delta wing. Alpha 2, Beta 3. "
    "Attack my target. Form on my wing. Disable, disarm, guard, depart. "
    "Target Arjuna 2. Cargo Gamma. GTC Orff."
)


class OpenVinoWhisper:
    """Whisper base.en (fp16) on the Iris Xe via OpenVINO."""

    def __init__(self):
        import openvino_genai
        self.pipe = openvino_genai.WhisperPipeline(
            config.OV_WHISPER_DIR, config.OV_DEVICE, CACHE_DIR=config.OV_CACHE_DIR)
        self.cfg = self.pipe.get_generation_config()
        self.cfg.max_new_tokens = 64          # a radio call, not a speech
        self.cfg.return_timestamps = False
        self.cfg.initial_prompt = WHISPER_HINT   # without it: "Arjuna two" -> "our Juna too"

    def transcribe(self, audio):
        return str(self.pipe.generate(audio.tolist(), self.cfg)).strip()


def load_whisper():
    t0 = time.monotonic()
    w = OpenVinoWhisper()       # no CPU fallback: an error here stops ptt.py
    w.transcribe(np.zeros(config.SAMPLE_RATE // 2, np.float32))   # warm up the GPU
    log(f"  Whisper on the Iris Xe (OpenVINO), ready in {time.monotonic() - t0:.1f}s")
    return w


def transcribe(model, audio):
    return model.transcribe(audio)


# ---------------------------------------------------------------------
# push to talk
# ---------------------------------------------------------------------
class Recorder:
    """The mic stream stays open; audio is only kept while the key is held,
    so the first syllable isn't lost to stream start-up."""

    def __init__(self):
        import sounddevice as sd
        self.lock = threading.Lock()
        self.recording = False
        self.chunks = []
        self.stream = sd.InputStream(samplerate=config.SAMPLE_RATE, channels=1,
                                     dtype="float32", callback=self._callback)
        self.stream.start()

    def _callback(self, indata, frames, time_info, status):
        with self.lock:
            if self.recording:
                self.chunks.append(indata[:, 0].copy())

    def start(self):
        with self.lock:
            self.chunks = []
            self.recording = True

    def stop(self):
        with self.lock:
            self.recording = False
            chunks, self.chunks = self.chunks, []
        return np.concatenate(chunks) if chunks else np.zeros(0, np.float32)


def run_push_to_talk(dry_run):
    import keyboard

    log("loading Whisper base.en ...")
    whisper = load_whisper()
    log(f"loading {config.OLLAMA_MODEL} ...")
    try:
        warm_up_model()
    except Exception as e:
        log(f"  !! Ollama not reachable ({e}); is it running?")
    if not os.path.isdir(config.HANDOFF_DIR) and not dry_run:
        log(f"  !! handoff folder missing: {config.HANDOFF_DIR}")

    rec = Recorder()
    jobs = queue.Queue()

    def worker():
        while True:
            audio = jobs.get()
            secs = len(audio) / config.SAMPLE_RATE
            t0 = time.monotonic()
            try:
                text = transcribe(whisper, audio)
            except Exception as e:
                log(f"  !! transcription failed: {e}")
                continue
            log(f'heard ({secs:.1f}s audio, {time.monotonic() - t0:.1f}s): "{text}"')
            handle_text(text, dry_run)

    threading.Thread(target=worker, daemon=True).start()

    held = False

    def on_key(event):
        nonlocal held
        if event.event_type == keyboard.KEY_DOWN and not held:   # ignore auto-repeat
            held = True
            rec.start()
            log("[PTT] recording ...")
        elif event.event_type == keyboard.KEY_UP and held:
            held = False
            audio = rec.stop()
            secs = len(audio) / config.SAMPLE_RATE
            if secs < config.MIN_RECORD_S:
                log(f"[PTT] too short ({secs:.2f}s), ignored")
            else:
                jobs.put(audio[: int(config.MAX_RECORD_S * config.SAMPLE_RATE)])

    keyboard.hook_key(config.PTT_KEY, on_key)
    log(f"ready. hold [{config.PTT_KEY}] to talk. Ctrl+C here to quit."
        + ("  (DRY RUN: nothing is written)" if dry_run else ""))
    log(f"handoff folder: {config.HANDOFF_DIR}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        log("bye")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--text", action="append",
                    help="skip the mic: send this text instead (repeatable)")
    ap.add_argument("--dry-run", action="store_true",
                    help="print what would be written, write nothing")
    args = ap.parse_args()

    if args.text:
        for t in args.text:
            log(f'text: "{t}"')
            handle_text(t, args.dry_run)
    else:
        run_push_to_talk(args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
