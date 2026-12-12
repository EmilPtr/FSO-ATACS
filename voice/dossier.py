"""The mission's ship dossier, written by the game (voicecmd.lua) to
dossier.txt in the handoff folder on the first poll of each mission.

It's used three ways:
  - prompt_block(): the ship list for the model (placement: config.DOSSIER_IN)
  - whisper_hint(): mission names for Whisper's initial prompt
  - snap():         a heard name -> the real name it's closest to

Missing or half-written file = no dossier; the previous one is kept.
"""
import difflib
import os
import re
from dataclasses import dataclass, field

import config

PATH = os.path.join(config.HANDOFF_DIR, "dossier.txt")


@dataclass
class Ship:
    name: str
    display: str
    wing: str
    relation: str      # friendly / hostile / neutral (from the player's view)
    type: str          # class type, e.g. Fighter, Cruiser, Cargo
    cls: str


@dataclass
class Dossier:
    mission: str = ""
    player: str = ""
    wings: dict = field(default_factory=dict)    # name -> relation
    ships: list = field(default_factory=list)    # Ship, player left out

    @property
    def my_wings(self):
        """Wings the player can order (friendly)."""
        return [w for w, rel in self.wings.items() if rel == "friendly"]

    def names(self, relation=None):
        return [s.name for s in self.ships if relation in (None, s.relation)]


def parse(text):
    """dossier.txt text -> Dossier, or None if it isn't complete."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if not lines or lines[-1] != "end":
        return None
    d = Dossier()
    for line in lines[:-1]:
        kind, *f = line.split("|")
        if kind == "mission" and f:
            d.mission = f[0]
        elif kind == "player" and f:
            d.player = f[0]
        elif kind == "wing" and len(f) >= 3:
            d.wings[f[0]] = f[2]
        elif kind == "ship" and len(f) >= 6:
            d.ships.append(Ship(*f[:6]))
    d.ships = [s for s in d.ships if s.name != d.player]
    return d


class Watcher:
    """Re-reads dossier.txt when its modified time changes. check() is a
    single os.stat when nothing changed."""

    def __init__(self, path=PATH):
        self.path = path
        self.mtime = None
        self.current = None

    def check(self):
        """Returns True if a new dossier was loaded."""
        try:
            mtime = os.stat(self.path).st_mtime_ns
        except OSError:
            return False                  # keep the last one
        if mtime == self.mtime:
            return False
        try:
            with open(self.path, encoding="utf-8", errors="replace") as f:
                d = parse(f.read())
        except OSError:
            return False
        if d is None:
            return False                  # mid-write: try again next check
        self.mtime, self.current = mtime, d
        return True


# ---------------------------------------------------------------------
# model prompt
# ---------------------------------------------------------------------
def _label(s):
    """'GTC Orff' or 'GTC Orff (HUD: Orff)' when the HUD shows another name."""
    if s.display and s.display != s.name:
        return f"{s.name} (HUD: {s.display})"
    return s.name


def _group(ships):
    """Every name in full (no "Arjuna 1-4" ranges): the 1.5B model copies
    names it can see far better than it expands ranges."""
    return ", ".join(_label(s) for s in ships)


def prompt_block(d):
    hostile = [s for s in d.ships if s.relation == "hostile"]
    friendly = [s for s in d.ships if s.relation == "friendly"]
    neutral = [s for s in d.ships if s.relation == "neutral"]
    out = [
        "=====================================================================",
        "THIS MISSION'S SHIPS",
        "=====================================================================",
        "These are the only ships in this mission. Every unit and every ship",
        "name you write must be one of the names below, written exactly as",
        "listed (the name before any brackets). If the text has a name that",
        "sounds like one of these, write the listed name. The examples use",
        "other ship names; this list is the real one.",
        f"The player flies {d.player}.",
        "Wings the player can order: " + (", ".join(d.my_wings) or "none"),
    ]
    if friendly:
        out.append("Friendly ships: " + _group(friendly))
    if hostile:
        out.append("Hostile ships: " + _group(hostile))
    if neutral:
        out.append("Neutral ships: " + _group(neutral))
    return "\n".join(out)


# ---------------------------------------------------------------------
# Whisper hint
# ---------------------------------------------------------------------
def whisper_hint(d, base, max_chars=700):
    """base hint + the mission's names. Wing members are covered by the wing
    name plus one numbered example, so the hint stays short (Whisper reads
    at most ~224 tokens of it)."""
    names = []
    seen_wings = set()
    for s in d.ships:
        if s.wing:
            if s.wing in seen_wings:
                continue
            seen_wings.add(s.wing)
        names.append(s.display if s.display and s.display != s.name else s.name)
    hint = base + " " + ", ".join(names) + "."
    return hint[:max_chars]


# ---------------------------------------------------------------------
# snapping heard names to real ones
# ---------------------------------------------------------------------
def _split(name):
    """'Arjuna 2' -> ('arjuna', '2'). The number part must match exactly:
    'Alpha 3' must never snap to 'Alpha 2'."""
    digits = " ".join(re.findall(r"\d+", name))
    letters = re.sub(r"[^a-z]", "", name.lower())
    return letters, digits


def unit_names(d):
    """Spoken form -> real name, for the unit field: friendly wings and
    friendly ships."""
    out = {w: w for w in d.my_wings}
    for s in d.ships:
        if s.relation == "friendly":
            out[s.name] = s.name
            if s.display:
                out.setdefault(s.display, s.name)
    return out


def target_names(d):
    """Spoken form -> real name, for targets: every ship, by its name and by
    the name the HUD shows."""
    out = {}
    for s in d.ships:
        out[s.name] = s.name
        if s.display:
            out.setdefault(s.display, s.name)
    return out


def snap(name, names, cutoff=0.7):
    """A heard name -> the real name it's closest to, or unchanged.
    `names` maps spoken forms to real names. Exact (case-insensitive) first;
    then the same numbers and letters at least `cutoff` alike
    ("our Juna 2" -> "Arjuna 2", "Cargo Gama" -> "Cargo Gamma")."""
    if not name:
        return name
    low = name.lower()
    for form, real in names.items():
        if form.lower() == low:
            return real
    letters, digits = _split(name)
    best, best_ratio = None, cutoff
    for form, real in names.items():
        f_letters, f_digits = _split(form)
        if f_digits != digits:
            continue
        r = difflib.SequenceMatcher(None, letters, f_letters).ratio()
        if r > best_ratio:
            best, best_ratio = real, r
    return best or name
