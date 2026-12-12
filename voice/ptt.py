"""Push-to-talk voice driver for ATACS (Advanced Targeting And Communications System).

For SPECIFIC things only: target a ship by name, target a subsystem on a
ship, or give an order to specific allies. Generic targeting ("next
hostile", "nearest enemy") is left to the game's own keys.

Hold a PTT key (config.PTT_KEYS) and speak; on release the recording goes
to Whisper (speech -> text), then to the local Ollama model, which answers
in short lines:
  "O unit|order|target" -> commands.txt   (one per line)
  "T ship"              -> targeting.txt  (ship name)
  "T ship|part"         -> targeting.txt  ("#ship|stem": a subsystem)
The mission's ship dossier (dossier.py) feeds the model, the Whisper hint
and the name fixes.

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
import dossier
from prompt import EXAMPLES, ORDERS, SYSTEM_PROMPT

COMMAND_BASE = "commands"
TARGET_BASE = "targeting"


def log(msg):
    print(time.strftime("%H:%M:%S ") + msg, flush=True)


# ---------------------------------------------------------------------
# text -> commands (Ollama)
# ---------------------------------------------------------------------
# The mission's ships (see dossier.py). None until the game has written one.
DOSSIER = dossier.Watcher()


def build_messages(text):
    """System preamble + example turns + this transcript. With
    DOSSIER_IN "system" the prefix is the same for every command of a
    mission, so Ollama keeps it cached and only the transcript is new."""
    d = DOSSIER.current
    system = SYSTEM_PROMPT
    if d and config.DOSSIER_IN == "system":
        system += "\n\n" + dossier.prompt_block(d)
    messages = [{"role": "system", "content": system}]
    for said, reply in EXAMPLES:
        messages += [{"role": "user", "content": said},
                     {"role": "assistant", "content": reply}]
    if d and config.DOSSIER_IN == "call":
        text = dossier.prompt_block(d) + "\n\nRadio call: " + text
    messages.append({"role": "user", "content": text})
    return messages


def ask_model(text, num_predict=80):
    """One standalone request: preamble + this transcript only, no history.
    Returns the model's raw reply: lines like "O Alpha|form|" / "T Arjuna 2"."""
    resp = requests.post(config.OLLAMA_URL, json={
        "model": config.OLLAMA_MODEL,
        "messages": build_messages(text),
        "stream": False,
        "keep_alive": config.OLLAMA_KEEP_ALIVE,
        # num_predict: a cap in case the model rambles; 4 commands fit easily.
        # A blank line means it has started something that isn't a command.
        "options": {"temperature": 0, "num_predict": num_predict, "stop": ["\n\n"]},
    }, timeout=60)
    resp.raise_for_status()
    return resp.json()["message"]["content"]


def parse_reply(reply):
    """Model reply -> list of ("O", unit, order, target) / ("T", ship) /
    ("S", ship or "mytarget", subsystem) from "T ship|part". Lines that
    aren't one of those forms are skipped ("-" = no command)."""
    commands = []
    # a model that runs two commands together on one line ("O a|b|, O c|d|")
    reply = re.sub(r"[,;]\s*(?=[OT] [A-Za-z])", "\n", reply)
    for line in reply.splitlines():
        line = line.strip().strip("`\"'").strip()
        kind, _, rest = line.partition(" ")
        kind = kind.rstrip(":").upper()
        parts = [p.strip().lower() for p in rest.split("|")]
        if kind == "T" and (len(parts) >= 3 or (len(parts) == 2 and (
                parts[1] in ORDERS or parts[1] in ORDER_SYNONYMS))):
            kind = "O"            # "T Beta|disarm|X" / "T Alpha|form": an order with the wrong letter
        if kind == "T" and rest.count("|") == 1:
            ship, _, sub = rest.partition("|")       # "T Arjuna 2|engine": a subsystem
            commands.append(("S", ship.strip(), sub.strip()))
        elif kind == "T" and rest.strip():
            commands.append(("T", rest.strip()))
        elif kind == "O" and "|" in rest:
            unit, order, target = (rest.split("|") + [""])[:3]   # extra fields dropped
            commands.append(("O", unit.strip(), order.strip(), target.strip()))
    return commands


def warm_up_model():
    """Load the model and have it read the preamble (with this mission's
    dossier) now, so the first real command finds it cached."""
    ask_model("Um, never mind.", num_predict=1)


def check_dossier(warm=True):
    """Load a new dossier.txt if the game wrote one, and re-cache the prompt."""
    if not DOSSIER.check():
        return
    d = DOSSIER.current
    log(f"dossier: {d.mission}, {len(d.ships)} ship(s), "
        f"your wings: {', '.join(d.my_wings) or 'none'}")
    if warm:
        t0 = time.monotonic()
        try:
            warm_up_model()
            log(f"  model re-cached for this mission ({time.monotonic() - t0:.1f}s)")
        except Exception as e:
            log(f"  !! model warm-up failed: {e}")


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


# Number words that are also ordinary words. After a wing name they stay
# words when a verb or article follows: "tell Beta to attack" is the WING,
# not Beta 2. ("Beta to, attack" with a pause still becomes Beta 2.)
AMBIGUOUS_NUMBERS = {"to", "too", "for", "won", "tree"}
_FOLLOWS_AS_WORD = (
    set(ORDERS) | set(ORDER_SYNONYMS)
    | {"take", "go", "help", "cover", "watch", "get", "break", "fall", "head",
       "come", "pull", "back", "focus", "shoot", "fire", "ignore", "target",
       "the", "a", "an", "me", "us", "my", "him", "her", "it", "them", "that",
       "this", "now"}
)


def normalize_transcript(text):
    """Before the model: "alpha to" / "beta-two" -> "Alpha 2". The 1.5B
    model tends to drop the number otherwise."""
    pattern = r"\b(%s)[\s,-]+(%s)\b" % ("|".join(GREEK), "|".join(NUMBER_WORDS))

    def number(m):
        word = m.group(2).lower()
        if word in AMBIGUOUS_NUMBERS:
            nxt = re.match(r"\s+([a-z]+)", text[m.end():], flags=re.I)
            if nxt and nxt.group(1).lower() in _FOLLOWS_AS_WORD:
                return m.group(0)
        return m.group(1).capitalize() + " " + NUMBER_WORDS[word]

    text = re.sub(pattern, number, text, flags=re.I)
    # a misheard wing name opening the call: "better, disarm X" -> "Beta, ..."
    # (with a dossier the model otherwise reads "better ..." as a target command)
    text = re.sub(r"^\s*(%s)\b" % "|".join(WING_FIXES),
                  lambda m: WING_FIXES[m.group(1).lower()], text, flags=re.I)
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


# subsystem words -> the stem the game looks for inside subsystem names
SUBSYSTEMS = [
    ("engine", r"(?:subspace\s+)?(?:engines?|drives?|thrusters?|propulsion|motors?)"),
    ("weapon", r"weapons?(?:\s+systems?)?|guns?"),
    ("sensor", r"sensors?(?:\s+array)?|radar"),
    ("communication", r"comms?(?:\s+array)?|communications?(?:\s+array)?|radio"),
    ("navigation", r"nav(?:igation)?(?:\s+systems?)?"),
    ("reactor", r"reactors?|power(?:\s+(?:plant|core))?"),
    ("bridge", r"bridge"),
    ("bay", r"(?:hangar|fighter|docking|launch)\s*bays?|hangars?"),
]


def subsystem_stem(word):
    """A model-written subsystem word -> the stem the game looks for
    ("thrusters" -> "engine", "comms" -> "communication"). Unknown words
    pass through as plain letters (the game still searches for them)."""
    w = re.sub(r"[^a-z ]", " ", (word or "").lower())
    w = re.sub(r"\s+", " ", w).strip()
    w = re.sub(r"^(?:the|their|its|his|her)\s+", "", w)
    for stem, rx in SUBSYSTEMS:
        if re.fullmatch(rf"(?:{rx})(?:\s+(?:subsystem|sub\s*system|system))?", w):
            return stem
    return w.replace(" ", "")


# Sanity checks against what was actually SAID. The 1.5B model turns
# generic targeting ("target bomber", "next subsystem", "target my
# attacker") into made-up subsystem lines or orders; those are dropped.
_PART_SAID = re.compile(r"\b(?:%s)\b" % "|".join(rx for _, rx in SUBSYSTEMS))
_ORDER_SAID = re.compile(
    r"\b(?:attack|destroy|kill|engage|hit|shoot|take\s+(?:out|down)|go\s+after"
    r"|disable|cripple|immobili[sz]e|disarm"
    r"|guard|protect|defend|escort|cover|help|assist|watch"
    r"|evade|avoid|break|get\s+away"
    r"|form|regroup|rejoin|fall\s+in|follow"
    r"|depart|leave|warp|retreat|return|rtb|bug\s+out|go\s+home"
    r"|hold|stop|halt|stay|wait|still)\b", re.I)


def to_handoff(commands, said=None):
    """Parsed commands -> (command lines, targeting lines). Targeting lines
    are a ship name (only the last one is kept, like the game) and "#..."
    subsystem lines. Drops anything malformed; the game checks the rest
    (names, teams, target rules). said: the transcript; when given,
    subsystem lines need a part word in it and orders an order word."""
    order_lines, target_name, sub_lines = [], None, []
    d = DOSSIER.current
    unit_names = dossier.unit_names(d) if d else {}
    target_names = dossier.target_names(d) if d else {}
    for c in commands:
        if c[0] == "S" and re.search(r"\d", c[2]):
            # "T mytarget|juna 2" (from "target our juna 2"): a part never
            # has a number, so the "part" is really a ship name
            c = ("T", c[2])
        if c[0] == "S" and said is not None and not _PART_SAID.search(said.lower()):
            log(f"  (dropped T {c[1]}|{c[2]}: no ship part was said)")
            continue
        if c[0] == "S":
            stem = subsystem_stem(c[2])
            ship = clean_name(c[1])
            if ship.lower() in MYTARGET_WORDS:
                ship = ""
            if ship:
                ship = dossier.snap(ship, target_names)
            if stem:
                sub_lines.append(f"#{ship}|{stem}" if ship else f"#{stem}")
            continue
        if c[0] == "T":
            target = dossier.snap(clean_name(c[1]), target_names)
            if target and target.lower() not in MYTARGET_WORDS:
                target_name = target          # last one wins, like the game
            continue

        _, unit, order, target = c
        if said is not None and not _ORDER_SAID.search(said):
            log(f"  (dropped O {unit}|{order}|{target}: no order was said)")
            continue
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
        if target != "mytarget":
            target = dossier.snap(target, target_names)
        if order == "form" and d and target in d.wings:
            # "form on Alpha": a wing isn't a ship. The player's own wing
            # means the player; another wing means its first ship.
            members = [s.name for s in d.ships if s.wing == target]
            if d.player.rsplit(" ", 1)[0] == target or not members:
                target = ""
            else:
                target = members[0]
        if unit.lower() in ("all", "everyone"):
            unit = "all"     # the game orders every fighter/bomber it can
        else:
            unit = dossier.snap(unit, unit_names)
        order_lines.append(f"{unit}|{order}|{target}")
    return order_lines, ([target_name] if target_name else []) + sub_lines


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

    order_lines, target_lines = to_handoff(parse_reply(reply), text)
    if not order_lines and not target_lines:
        log("  -> no command")
        return
    # targeting first: the game reads it first in a poll, so a
    # "target X, attack it" pair resolves mytarget to X
    if target_lines:
        log(f"  -> targeting.txt: {' '.join(target_lines)}")
        if not dry_run:
            write_handoff(TARGET_BASE, target_lines)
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
    "Target Arjuna 2. Cargo Gamma. GTC Orff. Target the Orff's engines. "
    "Target their weapons, sensors, comms, navigation, reactor, bridge, "
    "hangar bay."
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

    def transcribe(self, audio, hint=WHISPER_HINT):
        self.cfg.initial_prompt = hint
        return str(self.pipe.generate(audio.tolist(), self.cfg)).strip()


def load_whisper():
    t0 = time.monotonic()
    w = OpenVinoWhisper()       # no CPU fallback: an error here stops ptt.py
    w.transcribe(np.zeros(config.SAMPLE_RATE // 2, np.float32))   # warm up the GPU
    log(f"  Whisper on the Iris Xe (OpenVINO), ready in {time.monotonic() - t0:.1f}s")
    return w


def transcribe(model, audio):
    d = DOSSIER.current
    hint = dossier.whisper_hint(d, WHISPER_HINT) if d else WHISPER_HINT
    return model.transcribe(audio, hint)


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
    check_dossier(warm=False)     # the last mission's, if any, until the game writes a new one
    try:
        warm_up_model()
    except Exception as e:
        log(f"  !! Ollama not reachable ({e}); is it running?")
    if not os.path.isdir(config.HANDOFF_DIR) and not dry_run:
        log(f"  !! handoff folder missing: {config.HANDOFF_DIR}")

    # Both threads catch everything: an uncaught error would end the thread
    # silently, and push-to-talk (or mission changes) would stop working.
    def dossier_poller():
        while True:
            time.sleep(config.DOSSIER_POLL_S)
            try:
                check_dossier()
            except Exception as e:
                log(f"  !! dossier check failed: {e}")

    threading.Thread(target=dossier_poller, daemon=True).start()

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
            try:
                handle_text(text, dry_run)
            except Exception as e:   # e.g. a handoff write refused by Windows
                log(f"  !! command failed: {e!r}")

    threading.Thread(target=worker, daemon=True).start()

    held = set()     # PTT keys down right now; recording while any is

    def on_key(event):
        key = event.name
        if event.event_type == keyboard.KEY_DOWN:
            if not held:                       # first key down starts it
                rec.start()
                log("[PTT] recording ...")
            held.add(key)                      # auto-repeat: already in the set
        elif event.event_type == keyboard.KEY_UP and key in held:
            held.discard(key)
            if held:                           # another PTT key still down
                return
            audio = rec.stop()
            secs = len(audio) / config.SAMPLE_RATE
            if secs < config.MIN_RECORD_S:
                log(f"[PTT] too short ({secs:.2f}s), ignored")
            else:
                jobs.put(audio[: int(config.MAX_RECORD_S * config.SAMPLE_RATE)])

    for k in config.PTT_KEYS:
        keyboard.hook_key(k, on_key)
    log(f"ready. hold [{' or '.join(config.PTT_KEYS)}] to talk. Ctrl+C here to quit."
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
        check_dossier(warm=False)
        for t in args.text:
            log(f'text: "{t}"')
            handle_text(t, args.dry_run)
    else:
        run_push_to_talk(args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
