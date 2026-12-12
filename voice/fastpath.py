"""Fast path: basic targeting phrases skip the model (~0.6 s saved).

match(text) -> targeting.txt lines, or None to send the text to the model
as usual. Only a WHOLE call that is one targeting command matches:
  - "@KEY": the game presses its own targeting key ("next hostile",
    "target bomber", "clear target"; see atacs.lua TARGET_KEYS).
  - "~relation|direction": atacs.lua cycles ships itself. Used for
    neutrals (no game key) and for "nearest hostile/friendly": the old way,
    pressing STOP_TARGETING_SHIP first, made the game print "Deactivating
    targeting system" and turn auto-targeting off.

Targeting a specific ship or subsystem by name is NOT done here (the user's
choice, 2026-12-12): the model handles it. This file only keeps
subsystem_stem(), which turns the model's subsystem word into the stem the
game searches for.
"""
import re

# "target", "select", "lock onto", "get me", ... (optional: "next hostile" alone works)
_VERB = (r"(?:(?:target|select|lock(?:\s+on)?(?:\s+to|\s+onto)?|get(?:\s+me)?|give\s+me"
         r"|switch(?:\s+target)?\s+to|find|grab|pick|go\s+to)\s+)?")
_ART = r"(?:(?:the|a|an|my|that|this)\s+)?"
_HOSTILE = r"(?:hostile|enemy|enemies|bandit|bogey|bogie|hostiles|bandits|bogeys)"
_FRIENDLY = r"(?:friendly|friendlies|friend|ally|allied|wingman|wingmen)"
# Whisper often writes "natural" for "neutral"
_NEUTRAL = r"(?:neutral|neutrals|natural|naturals|nutral|non\s*-?\s*hostile)"
_SHIP = r"(?:\s+(?:ship|fighter|target|one|contact))?"
_NEXT = r"(?:next|another)"
_PREV = r"(?:previous|prev|last|prior)"
_NEAR = r"(?:nearest|closest)"
_ANY = r"(?:ship|target|contact|one|thing)"
# "reticle" plus how Whisper mishears it (radical, ridicule, article, ...)
_RETICLE = (r"(?:reticles?|reticules?|retic(?:al|le|ule)s?|ret+ical|rectical|radicals?|radicles?"
            r"|redical|ratical|ridicule|ridicules|article|particle|vertical"
            r"|crosshairs?|cross\s+hairs?|sights?|hud|center)")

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
    (rf"(?:{_NEAR}\s+)?{_HOSTILE}{_SHIP}", ["~hostile|nearest"]),
    (rf"{_PREV}\s+{_FRIENDLY}{_SHIP}", ["TARGET_PREV_CLOSEST_FRIENDLY"]),
    (rf"{_NEXT}\s+{_FRIENDLY}{_SHIP}", ["TARGET_NEXT_CLOSEST_FRIENDLY"]),
    (rf"(?:{_NEAR}\s+)?{_FRIENDLY}{_SHIP}", ["~friendly|nearest"]),
    # neutrals: the game has no key for them; atacs.lua cycles them itself
    (rf"{_PREV}\s+{_NEUTRAL}{_SHIP}", ["~neutral|prev"]),
    (rf"{_NEXT}\s+{_NEUTRAL}{_SHIP}", ["~neutral|next"]),
    (rf"(?:{_NEAR}\s+)?{_NEUTRAL}{_SHIP}", ["~neutral|nearest"]),
    # bombs and bombers
    (rf"{_PREV}\s+(?:bomb|bomber|bombers|bombs)", ["TARGET_PREV_BOMB"]),
    (rf"{_NEXT}\s+(?:bomb|bomber|bombers|bombs)", ["TARGET_NEXT_BOMB"]),
    (rf"(?:{_NEAR}\s+|incoming\s+)?(?:bomb|bomber|bombers|bombs)", ["TARGET_NEXT_BOMB"]),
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
    # any ship, like the T key (TARGET_NEXT): "target", "next", "cycle targets"
    (rf"{_PREV}(?:\s+{_ANY})?", ["TARGET_PREV"]),
    (rf"{_NEXT}(?:\s+{_ANY})?|cycle(?:\s+(?:the\s+)?targets?)?|target", ["TARGET_NEXT"]),
    (rf"{_NEAR}\s+{_ANY}|(?:{_NEAR}\s+)?any(?:thing|one|\s+ship|\s+target)|something", ["~any|nearest"]),
]

# each rule in a group, so a "|" inside it doesn't split off the verb
_COMPILED = ([(re.compile(f"(?:{p})"), k) for p, k in _RULES]
             + [(re.compile(f"{_VERB}{_ART}(?:{p})"), k) for p, k in _VERB_RULES])

# filler Whisper often adds around a command
_LEAD = re.compile(r"^(?:(?:okay|ok|um|uh|uhh|so|alright|all\s+right|computer|now|and)\s+)+")
_TAIL = re.compile(r"(?:\s+(?:please|now|right\s+now|thanks|thank\s+you|over|go))+$")


# subsystem words -> the stem the game looks for inside subsystem names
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


def subsystem_stem(word):
    """A model-written subsystem word -> the stem the game looks for
    ("thrusters" -> "engine", "comms" -> "communication"). Unknown words
    pass through as plain letters (the game still searches for them)."""
    w = re.sub(r"[^a-z ]", " ", (word or "").lower())
    w = re.sub(r"\s+", " ", w).strip()
    w = re.sub(r"^(?:the|their|its|his|her)\s+", "", w)
    for stem, rx in _SUBSYSTEMS:
        if re.fullmatch(rf"(?:{rx})(?:\s+(?:subsystem|sub\s*system|system))?", w):
            return stem
    return w.replace(" ", "")


def _clean(text):
    t = text.lower().replace("-", " ")
    t = re.sub(r"[^\w\s']", " ", t)          # punctuation (keep apostrophes)
    t = re.sub(r"\s+", " ", t).strip()
    t = _LEAD.sub("", t)
    return _TAIL.sub("", t).strip()


def match(text):
    """Targeting-key phrase -> "@KEY" lines, or None (use the model)."""
    t = _clean(text)
    if not t:
        return None
    for rx, keys in _COMPILED:
        if rx.fullmatch(t):
            return [k if k.startswith("~") else "@" + k for k in keys]
    return None
