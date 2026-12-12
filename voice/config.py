"""Settings for the push-to-talk voice driver. Edit these, then restart ptt.py."""
import os

# Push-to-talk key, as the `keyboard` library names it: "caps lock",
# "right ctrl", "f13", "x", "num 0", ... Hold to talk, release to send.
PTT_KEY = "caps lock"

# FSO's write folder for the LAUNCHED mod. It's the only folder the game
# script can delete from (see CLAUDE.md). Change it if you launch a
# different mod or the FS Port version changes.
HANDOFF_DIR = os.path.join(
    os.environ["APPDATA"], "HardLightProductions", "FreeSpaceOpen",
    "fsport-mediavps-4.7.2", "data",
)

# If the game hasn't picked up the previous file after this many seconds
# (game closed, paused in a menu, ...), the new command is dropped.
WAIT_FOR_GAME_S = 5.0

# Wings that "all ships" / "everyone" expands to. Wings that aren't in the
# current mission are just logged as ignored by the game.
ALL_WINGS = ["Alpha", "Beta", "Gamma", "Delta"]

# Speech to text: Whisper base.en, fp16 (not quantized), on the Iris Xe
# iGPU via OpenVINO. ~0.32 s per 2-3 s clip. The first start ever compiles
# GPU kernels (~50 s); they're cached in OV_CACHE_DIR, so later starts take
# ~4 s. There is no CPU fallback: if the GPU can't load, ptt.py stops.
_HERE = os.path.dirname(os.path.abspath(__file__))
OV_WHISPER_DIR = os.path.join(_HERE, "models", "whisper-base.en-fp16-ov")
OV_CACHE_DIR = os.path.join(_HERE, "models", "ov-cache")
OV_DEVICE = "GPU"

# Local model (Ollama). Each request is standalone: no chat history is sent.
# 127.0.0.1, not "localhost": on Windows, localhost tries IPv6 first and
# adds ~2 s to every request.
OLLAMA_URL = "http://127.0.0.1:11434/api/chat"
OLLAMA_MODEL = "qwen2.5:1.5b"
OLLAMA_KEEP_ALIVE = "30m"   # keep the model loaded between commands
# Ollama runs on the CPU with its own thread choice: measured fastest
# (0.83 s; num_thread 4/6/8/10/14 were all slower). On the Iris Xe via
# Vulkan it was only 6% faster (0.78 s) and would compete with the game for
# the GPU, so it isn't used.

# Ship dossier (dossier.txt, written by the game at mission start).
# Where its ship list goes in the model request:
#   "system": appended to the system preamble. It changes once per mission,
#             so Ollama re-caches the prefix once (ptt.py does that right
#             away in the background), then costs nothing per command.
#   "call":   put in front of each transcript. The preamble and examples
#             stay cached forever, but the list is re-read on every command.
DOSSIER_IN = "system"
DOSSIER_POLL_S = 1.0        # how often ptt.py checks dossier.txt for a new mission

# Recording
SAMPLE_RATE = 16000         # what Whisper expects
MIN_RECORD_S = 0.3          # shorter presses are ignored
MAX_RECORD_S = 30.0
