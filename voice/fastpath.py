"""Fast path: basic targeting phrases skip the model (~0.6 s saved).

match(text, target_names) -> lines for targeting.txt, or None to send the
text to the model as usual. Only a WHOLE call that is one targeting command
matches; anything with an order in it ("...and Alpha attack it") goes to
the model.

Two kinds of result:
  - "@KEY" lines: the game presses its own targeting key (see voicecmd.lua
    TARGET_KEYS). "nearest X" first turns targeting off, so the key's
    "next closest" starts from the closest.
  - a ship name: "target <name>" when the name is in this mission's dossier.
  - "#stem" / "#Ship|stem": a subsystem by name ("target engines", "target
    the Orff's reactor"); the game finds a subsystem whose name contains
    the stem. A ship named in it must be in the dossier, else the call goes
    to the model ("Alpha disable engines" must never become a ship name).
"""
import re

import dossier

# "target", "select", "lock onto", "get me", ... (optional: "next hostile" alone works)
_VERB = (r"(?:(?:target|select|lock(?:\s+on)?(?:\s+to|\s+onto)?|get(?:\s+me)?|give\s+me"
         r"|switch(?:\s+target)?\s+to|find|grab|pick|go\s+to)\s+)?")
_ART = r"(?:(?:the|a|an|my|that|this)\s+)?"
_HOSTILE = r"(?:hostile|enemy|enemies|bandit|bogey|bogie|hostiles|bandits|bogeys)"
_FRIENDLY = r"(?:friendly|friendlies|friend|ally|allied|wingman|wingmen)"
_SHIP = r"(?:\s+(?:ship|fighter|target|one|contact))?"
_NEXT = r"(?:next|another)"
_PREV = r"(?:previous|prev|last|prior)"
_NEAR = r"(?:nearest|closest)"
_RETICLE = r"(?:reticle|reticule|crosshairs?|cross\s+hairs?|sights?|hud|center)"

# (pattern after the verb, keys). First match wins, so specific before general.
_RULES = [
    # clearing (no verb in front)
    (r"(?:clear|cancel|drop|release|lose|stop|kill|reset)\s+(?:the\s+|my\s+)?(?:subsystem|sub\s*system)(?:\s+target(?:ing)?)?",
     ["STOP_TARGETING_SUBSYSTEM"]),
    (r"(?:clear|cancel|drop|release|lose|stop|reset)\s+(?:the\s+|my\s+)?target(?:ing|s)?|untarget|no\s+target|target(?:ing)?\s+off|turn\s+off\s+targeting",
     ["STOP_TARGETING_SHIP"]),
]
_VERB_RULES = [
    # hostiles / friendlies
    (rf"{_PREV}\s+{_HOSTILE}{_SHIP}", ["TARGET_PREV_CLOSEST_HOSTILE"]),
    (rf"{_NEXT}\s+{_HOSTILE}{_SHIP}", ["TARGET_NEXT_CLOSEST_HOSTILE"]),
    (rf"(?:{_NEAR}\s+)?{_HOSTILE}{_SHIP}", ["STOP_TARGETING_SHIP", "TARGET_NEXT_CLOSEST_HOSTILE"]),
    (rf"{_PREV}\s+{_FRIENDLY}{_SHIP}", ["TARGET_PREV_CLOSEST_FRIENDLY"]),
    (rf"{_NEXT}\s+{_FRIENDLY}{_SHIP}", ["TARGET_NEXT_CLOSEST_FRIENDLY"]),
    (rf"(?:{_NEAR}\s+)?{_FRIENDLY}{_SHIP}", ["STOP_TARGETING_SHIP", "TARGET_NEXT_CLOSEST_FRIENDLY"]),
    # bombs and bombers
    (rf"{_PREV}\s+(?:bomb|bomber|bombers|bombs)", ["TARGET_PREV_BOMB"]),
    (rf"{_NEXT}\s+(?:bomb|bomber|bombers|bombs)", ["TARGET_NEXT_BOMB"]),
    (rf"(?:{_NEAR}\s+|incoming\s+)?(?:bomb|bomber|bombers|bombs)", ["STOP_TARGETING_SHIP", "TARGET_NEXT_BOMB"]),
    # subsystems and turrets (of the current target)
    (rf"(?:subsystem|sub\s*system)\s+(?:in|under|on)\s+{_ART}{_RETICLE}", ["TARGET_SUBOBJECT_IN_RETICLE"]),
    (rf"{_PREV}\s+(?:subsystem|sub\s*system)", ["TARGET_PREV_SUBOBJECT"]),
    (rf"(?:{_NEXT}\s+)?(?:subsystem|sub\s*system)s?", ["TARGET_NEXT_SUBOBJECT"]),
    (rf"{_PREV}\s+turrets?", ["TARGET_PREV_LIVE_TURRET"]),
    (rf"(?:(?:{_NEXT}|{_NEAR})\s+)?(?:live\s+)?turrets?", ["TARGET_NEXT_LIVE_TURRET"]),
    # reticle
    (rf"(?:(?:what'?s|whatever'?s|whatever\s+is|the\s+ship|ship|what\s+is|whoever'?s)\s+)?(?:in|under|on)\s+{_ART}{_RETICLE}"
     rf"|(?:{_NEAR}\s+to|{_NEAR})\s+{_ART}{_RETICLE}|{_RETICLE}(?:\s+target)?", ["TARGET_SHIP_IN_RETICLE"]),
    # attackers
    (r"(?:my\s+)?target'?s\s+(?:nearest\s+|closest\s+)?attacker", ["TARGET_CLOSEST_SHIP_ATTACKING_TARGET"]),
    (r"(?:my\s+)?target'?s\s+target", ["TARGET_TARGETS_TARGET"]),
    (rf"(?:(?:whoever'?s|who'?s|whoever\s+is|the\s+one|the\s+guy|the\s+ship|ship|what'?s)\s+)?"
     rf"(?:attacking|shooting(?:\s+at)?|firing\s+(?:at|on)|on)\s+me"
     rf"|(?:my|{_NEAR}|the)\s+attacker|my\s+(?:{_NEAR}\s+)?attacker|attacker", ["TARGET_CLOSEST_SHIP_ATTACKING_SELF"]),
    # misc
    (r"(?:newest|latest|new)\s+(?:ship|arrival|contact)", ["TARGET_NEWEST_SHIP"]),
    (rf"(?:{_NEXT}\s+)?escort(?:\s+ship)?", ["TARGET_NEXT_ESCORT_SHIP"]),
    (rf"{_PREV}\s+uninspected\s+cargo", ["TARGET_PREV_UNINSPECTED_CARGO"]),
    (rf"(?:{_NEXT}\s+)?uninspected\s+cargo", ["TARGET_NEXT_UNINSPECTED_CARGO"]),
    (r"(?:last\s+)?(?:sender|transmission|caller|speaker)|(?:who|whoever)\s+(?:just\s+)?(?:called|spoke|talked)",
     ["TARGET_LAST_TRANMISSION_SENDER"]),
    (rf"(?:{_NEAR}\s+)?(?:repair|support|rearm)\s+ship", ["TARGET_CLOSEST_REPAIR_SHIP"]),
    (rf"{_PREV}\s+(?:ship|target|contact)", ["TARGET_PREV"]),
    (rf"{_NEXT}\s+(?:ship|target|contact)", ["TARGET_NEXT"]),
]

# each rule in a group, so a "|" inside it doesn't split off the verb
_COMPILED = ([(re.compile(f"(?:{p})"), k) for p, k in _RULES]
             + [(re.compile(f"{_VERB}{_ART}(?:{p})"), k) for p, k in _VERB_RULES])

# filler Whisper often adds around a command
_LEAD = re.compile(r"^(?:(?:okay|ok|um|uh|uhh|so|alright|all\s+right|computer|now|and)\s+)+")
_TAIL = re.compile(r"(?:\s+(?:please|now|right\s+now|thanks|thank\s+you|over|go))+$")
# "target <name>": only when the name is a real ship of this mission
_NAME = re.compile(r"(?:target|select|lock(?:\s+on)?(?:\s+to|\s+onto)?|switch\s+(?:target\s+)?to)\s+"
                   r"(?:the\s+)?(?:ship\s+)?(.+)")


# spoken subsystem words -> the stem the game looks for inside subsystem names
_SUBSYSTEMS = [
    ("engine", r"(?:subspace\s+)?(?:engines?|drives?|thrusters?|propulsion|motors?)"),
    ("weapon", r"weapons?(?:\s+systems?)?|guns?"),
    ("sensor", r"sensors?(?:\s+array)?|radar"),
    ("communication", r"comms?(?:\s+array)?|communications?(?:\s+array)?|radio"),
    ("navigation", r"nav(?:igation)?(?:\s+systems?)?"),
    ("reactor", r"reactors?|power(?:\s+(?:plant|core))?"),
    ("bridge", r"bridge"),
    ("bay", r"(?:hangar|fighter|docking|launch)\s*bays?|hangars?"),
]
_SUB_ALT = "|".join(f"(?P<s{i}>{rx})" for i, (_, rx) in enumerate(_SUBSYSTEMS))
_SUB = rf"(?:{_SUB_ALT})(?:\s+(?:subsystem|sub\s*system|system))?"
_SVERB = (r"(?:target|select|lock(?:\s+on)?(?:\s+to|\s+onto)?|get(?:\s+me)?|give\s+me"
          r"|switch(?:\s+target)?\s+to|go\s+for)\s+")
_OWNER = r"(?:(?:the|their|its|his|her|that|this|that\s+ship'?s|the\s+enemy'?s|enemy)\s+)?"
# no ship: "target engines", "target their reactor"
_SUB_ONLY = re.compile(rf"(?:{_SVERB})?{_OWNER}{_SUB}")
# with a ship: "target the orff's engines", "target engines on the orff", "target orff engines"
_SUB_SHIP = [
    re.compile(rf"{_SVERB}(?:the\s+)?(?P<ship>.+?)'?s\s+{_SUB}"),
    re.compile(rf"{_SVERB}{_OWNER}{_SUB}\s+(?:on|of|from)\s+(?:the\s+)?(?P<ship>.+)"),
    re.compile(rf"{_SVERB}(?:the\s+)?(?P<ship>.+?)\s+{_SUB}"),
]


_NUMBERS = {"one": "1", "won": "1", "two": "2", "to": "2", "too": "2",
            "three": "3", "tree": "3", "four": "4", "for": "4", "five": "5",
            "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}


def _ship_name(heard, target_names):
    """Heard ship words -> a real dossier name, or None. A number word at the
    end becomes digits first ("freighter one" -> "freighter 1")."""
    words = heard.split()
    if len(words) >= 2 and words[-1] in _NUMBERS:
        words[-1] = _NUMBERS[words[-1]]
    real = dossier.snap(" ".join(words), target_names)
    return real if real.lower() in {n.lower() for n in target_names.values()} else None


def _stem(m):
    for i, (stem, _) in enumerate(_SUBSYSTEMS):
        if m.group(f"s{i}"):
            return stem
    return None


def _subsystem(t, target_names):
    m = _SUB_ONLY.fullmatch(t)
    if m:
        return ["#" + _stem(m)]
    if not target_names:
        return None
    for rx in _SUB_SHIP:
        m = rx.fullmatch(t)
        if m:
            real = _ship_name(m.group("ship"), target_names)
            if real:
                return [f"#{real}|{_stem(m)}"]
    return None


def _clean(text):
    t = text.lower().replace("-", " ")
    t = re.sub(r"[^\w\s']", " ", t)          # punctuation (keep apostrophes)
    t = re.sub(r"\s+", " ", t).strip()
    t = _LEAD.sub("", t)
    return _TAIL.sub("", t).strip()


def match(text, target_names=None):
    """Targeting phrase -> targeting.txt lines, or None (use the model)."""
    t = _clean(text)
    if not t:
        return None
    for rx, keys in _COMPILED:
        if rx.fullmatch(t):
            return ["@" + k for k in keys]
    sub = _subsystem(t, target_names)
    if sub:
        return sub
    if target_names:
        m = _NAME.fullmatch(t)
        if m:
            real = _ship_name(m.group(1), target_names)
            if real:
                return [real]
    return None
