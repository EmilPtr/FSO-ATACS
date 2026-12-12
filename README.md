# ATACS: Advanced Targeting And Communications System

A FreeSpace 2 Open mod.

Give wingman orders and pick targets by voice in FreeSpace 2 Open
(tested with FS Port on FSO 26.2.0). Hold **Space**, speak, release:

> "Alpha, attack my target." · "Beta, protect Cargo Gamma." ·
> "Everyone form on me." · "Target the nearest bomber." ·
> "Next subsystem." · "Target their engines." · "Target Arjuna 2." ·
> "Clear target."

Wingmen answer over the radio, with voice, exactly as they do for the
comm menu; refused orders get a "negative", and failed targeting gets the
game's own fail beep.

Everything runs locally. There is no cloud service and no account.

## How it works

```
mic ──► Whisper (speech → text, on the GPU via OpenVINO)
          │
          ├─ targeting-key phrase? ───► regex fast path ─┐
          │                                                 │
          └─ anything else ──► local LLM (Ollama,           │
                               qwen2.5:1.5b) → command lines│
                                                            ▼
                         commands.txt / targeting.txt in FSO's write folder
                                                            │
                         atacs.lua (in game) polls, runs, deletes
```

- **Game side** (`content/`): a Lua script that polls for the two
  handoff files every 0.2 s of mission time, checks each command (is that
  ship yours, is the target hostile, ...), gives the orders, and deletes
  the files. At mission start it writes `dossier.txt`, a list of every
  ship in the mission, for the voice side.
- **Voice side** (`voice/`): a Python push-to-talk app. It uses the
  dossier so the model and Whisper know this mission's ship names, and
  snaps misheard names ("our Juna 2") to real ones ("Arjuna 2").

About 0.6–0.8 s from releasing the key to the order landing; targeting
phrases on the fast path ("next hostile", "clear target", ...) skip the
model and are near-instant; targeting a ship or subsystem by name goes
through the model.

## Requirements

- Windows, FreeSpace 2 Open 26.2.0 via [Knossos.NET](https://github.com/KnossosNET/Knossos.NET)
  (other versions untested; see *Known limits*)
- Python 3.12
- [Ollama](https://ollama.com) with `qwen2.5:1.5b`
- An Intel GPU for Whisper (OpenVINO, `GPU` device). Developed on an
  Iris Xe; there is no CPU fallback as configured.
- A microphone

## Setup

1. **Install the mod.** Put this folder in your Knossos library under
   `FS2/` (e.g. `...\KnossosNET\FreespaceOpen\FS2\VoiceCommandPipeReader-1.0.0`).
   It's a dev-mode mod with one package, `content`. Make sure it ends up in
   FSO's `-mod` list next to the mod you play (e.g. FS Port), for example
   by adding it as a dependency or launching it with FS Port's packages.
   (The folder still carries the original mod id, `VoiceCommandPipeReader`.)
   You'll see `[atacs] loaded` in `fs2_open.log` (debug build) when it
   works.

2. **Ollama.**
   ```
   ollama pull qwen2.5:1.5b
   ollama serve
   ```

3. **Python environment** (from the mod folder):
   ```
   py -3.12 -m venv voice\.venv
   voice\.venv\Scripts\pip install -r voice\requirements.txt
   ```

4. **Whisper model** (`base.en`, fp16 OpenVINO build) into
   `voice\models\whisper-base.en-fp16-ov`:
   ```
   git lfs install
   git clone https://huggingface.co/OpenVINO/whisper-base.en-fp16-ov voice\models\whisper-base.en-fp16-ov
   ```
   The first start compiles GPU kernels (~50 s) into `voice\models\ov-cache`;
   later starts take a few seconds.

5. **Check `voice\config.py`**, especially `HANDOFF_DIR`: it must be FSO's
   write folder *for the mod you launch*, e.g.
   `%APPDATA%\HardLightProductions\FreeSpaceOpen\fsport-mediavps-4.7.2\data`.
   The game script can only delete files there.

6. **Unbind Space** in the game's controls (or change `PTT_KEYS` in
   `config.py`). The app listens to the key globally but doesn't block it,
   so the game still sees every press.

## Use

Start Ollama, then run `voice\run.bat` (before or during a mission) and
wait for `ready. hold [space] to talk.` Then play: hold Space, speak,
release.

Testing without the game or a mic:
```
voice\.venv\Scripts\python voice\ptt.py --text "Alpha, attack my target" --dry-run
```

## What you can say

**Orders** (to a wing, a ship, or everyone):

| Order | Examples |
|---|---|
| attack | "Alpha, attack my target", "Beta 2, destroy Arjuna 1" |
| disable | "Alpha, disable my target" (engines) |
| disarm | "Beta, take out its weapons" |
| guard | "Beta, protect Cargo Gamma" |
| evade | "Alpha 3, get away from the Taurvi" |
| form | "Alpha, form on my wing", "cover me", "form on Beta 1" |
| depart | "Beta, return to base" |
| still | "Gamma 1, hold position" |

"All ships" / "everyone" orders every fighter and bomber you can command,
like the comm menu's *All Fighters*. Several orders in one breath work:
"Beta, attack Arjuna 2, and Alpha, form on my wing." Full sentences work
too: "Tell Beta to attack my target" orders the Beta wing (say "Beta 2"
for the single ship).

**Targeting** (key phrases press the game's own targeting keys; names go
through the model):

| You say | Does |
|---|---|
| "next / previous hostile", "nearest enemy" | cycles or picks the closest hostile |
| "next / nearest friendly" | same for friendlies |
| "target", "next", "next target", "previous", "cycle targets" | next / previous ship of any kind, like the T key |
| "nearest ship", "target anything" | the closest targetable ship of any kind |
| "next / previous / nearest neutral" | same for neutral ships (cargo, civilians, ...); the game has no key for this, so ATACS does it |
| "target bomber", "next bomber" | hostile bombs and bombers |
| "target turret", "next turret" | live turrets on your target |
| "next / previous subsystem", "subsystem in my reticle" | subsystems |
| "target engines", "target their weapons", "target the Orff's reactor", "target sensors on Freighter 1" | a subsystem by name (engines, weapons, sensors, comms, navigation, reactor, bridge, hangar); say it again for the next one |
| "what's in my reticle" | ship in reticle |
| "target my attacker", "my target's attacker", "my target's target" | |
| "newest ship", "escort", "uninspected cargo", "the sender", "repair ship" | |
| "clear target", "clear subsystem" | turns targeting off |
| "target Arjuna 2" | that ship by name |

## Files

```
content/data/tables/atacs-sct.tbm   loads the script at game start
content/data/scripts/atacs.lua      all game-side logic
voice/run.bat                       starts the push-to-talk app
voice/ptt.py                        push-to-talk app (Whisper + model + writer)
voice/fastpath.py                   regex fast path for targeting keys
voice/dossier.py                    mission ship list: prompt, hint, name snapping
voice/prompt.py                     the model's instructions and examples
voice/config.py                     settings
scripting.lua                       FSO's generated Lua API reference
CLAUDE.md                           detailed dev notes and engine findings
```

The handoff format (`commands.txt`: `unit|order|target` per line;
`targeting.txt`: a ship name, `@TARGETING_KEY`, `~neutral|next`, or
`#subsystem` / `#Ship Name|subsystem`) is documented at the top
of `atacs.lua` and in `CLAUDE.md`, if you want to drive it from
something else.

## Known limits

- Built and tested against FSO **26.2.0**. It works around a 26.2.0 bug in
  scripted key presses; other versions may behave differently.
- The mission's per-ship "accepted orders" settings aren't visible to Lua,
  so ships the mission designer locked can still be ordered.
- Team checks are same-team / other-team, so neutral ships (cargo,
  buoys) can't be guarded and can be attacked.
- The handoff folder is hardcoded per launched mod (`config.py`).

## Debugging

Use a debug build in Knossos and search `fs2_open.log`
(`%APPDATA%\HardLightProductions\FreeSpaceOpen\data\`) for `[atacs]`:
every order, refusal and key press is logged. The voice app prints what
Whisper heard, what the model answered, and what was written.
