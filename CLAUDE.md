# ATACS (Advanced Targeting And Communications System)

Renamed 2026-12-12 from VoiceCommandPipeReader / "FreeSpace Port Voice
Commands". The script is now `atacs.lua` (was `voicecmd.lua`) and the
log tag `[atacs]` (was `[voicecmd]`; older logs and the verbatim log
lines below were written with the old tag). The Knossos mod id, folder
name and `mod_flag` are still `VoiceCommandPipeReader`. GitHub:
https://github.com/EmilPtr/FSO-ATACS

FreeSpace 2 Open mod (Knossos.NET, FSO 26.2.0) for giving wingman orders and
selecting targets by voice.

Pipeline: Whisper (speech → text) → small local Ollama model (text → command
lines) → writer drops a file in FSO's write folder → `content/data/scripts/atacs.lua`
polls, issues, deletes. Both sides are built and work in game (2026-12-12).

## Layout

Knossos dev mode: files live in the `content` package folder. That package
folder is what goes on FSO's `-mod` list; a mod with no package is silently
left off `-mod`. The package must be saved in mod.json for this to work.

- `content/data/tables/atacs-sct.tbm` loads the script on game init.
- `content/data/scripts/atacs.lua` holds all game-side logic.
- `scripting.lua` is the FSO-generated Lua API reference (from the
  `-output_script_lua` flag in mod.json). Search it for any API question.
- `commands.txt` and `targeting.txt` exist only while a command is waiting,
  and live in the handoff folder below, never in the mod folder. The game
  also writes `dossier.txt` there (see Formats); it stays.
- `voice/`: the push-to-talk side (see "Voice side").

## Handoff folder (learned in testing, 2026-12-11)

- `cf.deleteFile(name, "data")` only deletes in FSO's write folder:
  `%APPDATA%\HardLightProductions\FreeSpaceOpen\<launched mod folder>\data\`.
  When launching FS Port that's `...\FreeSpaceOpen\fsport-mediavps-4.7.2\data\`.
  It changes if a different mod is launched or the mod version changes.
- A command file in the mod folder can be read but never deleted.
- `cf.fileExists` caches mod-folder files: after a mod-folder file was
  removed by hand, it still reported the file as existing for the rest of
  the session. So the delete loop also counts `cf.deleteFile` returning true
  as success. Before that fix, a stale "pending delete" flag made the loop
  delete new commands unread, with no log line.
- Proven: the script loads, sees files created mid-mission, and resolves
  ship names (the mission's internal names match the HUD in sm1-08a).

## Player targeting (learned from FSO source, 2026-12-11)

- `ship.TargetSubsystem = nil` CLEARS THE WHOLE TARGET (the setter's else
  branch calls `set_target_objnum(aip, -1)`). Never do it. Changing
  `Target` already drops the old subsystem (`set_target_objnum` calls
  `set_targeted_subsys(aip, NULL, -1)` on a target change).
- Setting `player.Target` silently does nothing if the argument isn't a
  valid handle. The script reads it back and falls back to the SEXP
  `mn.runSEXP("( set-player-target !Ship Name! )")`. In SEXP strings,
  `!x!` means `"x"` and `!!` means a literal `!`. The SEXP always reports
  success, so only the readback tells whether it worked.
- `clear-player-target` (0 args) also exists.
- Proven in game (2026-12-11): voice targeting of "Beta 3" and "Cargo
  Gamma" works through the plain `player.Target = ship` assignment, and the
  target held for 10 polls. The SEXP fallback was never needed; it stays as
  a safety net together with the readback. The temporary DIAG logging used
  to prove this has been removed from the script.

## Handoff protocol

- No file means there is nothing to do.
- Writer: write `X.tmp`, close it, rename it to `X.txt`. If `X.txt` still
  exists, wait and retry. Never write into or replace an existing `X.txt`.
- Game: polls every 0.2s of mission time, reads `X.txt`, marks it as
  handled, issues it, then deletes it. Deletion is a delete/check loop (10
  tries per poll, retried each poll until the file is gone); a handled file
  is never read or run twice, even if running it raised an error.
- On the first poll of each mission, leftover files are deleted without
  being read.

## Formats

- `commands.txt`: one command per line, `unit|order|target`. Unit is a ship,
  a wing, or `all`: every fighter/bomber (ship type name contains
  "fighter" or "bomber") on the player's team except the player, in a wing
  or not, like the comm menu's "All Fighters". `all` is only used if no
  ship or wing has that name. Target is a ship name, `mytarget`, or empty. Several lines are
  allowed, for example one sentence that holds two orders.
- `targeting.txt`: a ship name. If there are several name lines, the last
  wins. A line `@KEY` instead presses one of the game's own targeting keys
  (whitelist `TARGET_KEYS` in atacs.lua: IoActionId names such as
  `TARGET_NEXT_CLOSEST_HOSTILE`, `STOP_TARGETING_SHIP`). Key lines run in
  order, one per frame of mission time, after any name line. How (FSO
  source, 2026-12-12): `ba.setButtonControlMode(BUTTON_CONTROL_LUA_ADDITIVE)`
  once (script presses are ignored in NORMAL mode; another script's
  OVERRIDE is left alone), then `ba.getControlInfo().useButtonControl(-1,
  NAME)` (exact, case-sensitive IoActionId name). DOT call, not colon: the
  engine reads `(number, string)` with no self, so `:` gives an error
  popup (seen in game). `clearLuaButtonInfo` takes no arguments, so `:` is
  harmless there. The engine ORs it into
  the player's keys and runs the same code as a real key press, including
  its own fail beep.
  A line `#stem` / `#Ship Name|stem` targets a subsystem by name
  (2026-12-12): the ship first if given, then a subsystem of the current
  target whose `NameOnHUD` or `Name` (letters only, lowercase) contains the
  stem. Intact + `Targetable` ones first, closest to the player first;
  saying it again while on a match moves to the next. Set with
  `player.TargetSubsystem = ss` (only ever a real subsystem) and read back.
  A line `~relation|direction` (2026-12-12; relation neutral/hostile/
  friendly via `relationTo` = IFF, or `any` = no relation check, direction next/prev/nearest) cycles
  ships in Lua: targetable, not dying/departing, sorted by distance;
  next/prev step from the current target if it's in the list, else next
  = closest, prev = farthest; then `targetByName`. Neutrals have no game
  key, so this is the only way. The fast path also uses it for "nearest
  hostile/friendly": pressing `STOP_TARGETING_SHIP` first (the old way)
  makes FSO's `hud_cease_targeting` print "Deactivating targeting system"
  and turn auto-targeting off (user saw the message on every call).
  "Target bomber" is now just `TARGET_NEXT_BOMB`, no stop key.
  Name lines run first, then `~`, then `#` lines, then `@` keys are queued.
  **FSO 26.2.0 ADDITIVE mode is a trap**
  (read in the release_26_2_0 source): after merging, it copies ALL of the
  player's keys of that frame back into the script buffer (`lua_bi = bi`),
  which is merged again the next frame, forever. In game this gave nonstop
  target beeps (the script's key) and, worse, the PLAYER's next keys stuck
  on (weapon cycling + dual fire hundreds of times a second). Newer FSO
  master clears the buffer instead. So ADDITIVE is on for exactly ONE frame
  per press: switch to ADDITIVE, press; next frame of mission time
  `clearLuaButtonInfo()` and back to `BUTTON_CONTROL_NORMAL`; the next
  queued key a frame after that. Never leave ADDITIVE on. Note the engine's typo:
  `TARGET_LAST_TRANMISSION_SENDER`.
- `dossier.txt`: written BY THE GAME on the first poll of each mission
  (`.tmp`, then `cf.renameFile`; written directly if the rename fails).
  In game the rename has always failed so far, and the direct write works;
  not investigated.
  Every parsed ship (present or still to arrive) as
  `ship|name|display|wing|relation|type|class`, plus `mission|`, `player|`,
  `wing|name|display|relation` lines, ending with `end`. Relation is
  friendly/hostile/neutral via the player's IFF. Later waves get generated
  names (`<wing> n+WaveCount` ...). The voice side never deletes it.
- Orders: attack, disable, disarm (enemy target); guard (friendly target);
  evade (any target); form (optional friendly target, defaults to the
  player); depart, still (no target).
- An invalid command of any kind orders nothing, logs one
  `[atacs] ignored ...` line, and the file is still deleted. This
  includes bad targeting lines and empty files.
- Feedback (2026-12-12), copied from the comm menu (FSO
  `hudsquadmsg.cpp`): one built-in radio message per command line from a
  random ordered ship (`mn.sendBuiltinMessage`; ships with
  `no-builtin-messages` are skipped). Replies: attack/disable/disarm →
  ATTACK/DISABLE/DISARM_TARGET, guard → PROTECT_TARGET (YESSIR if no
  enemy is present, like the menu), form → FORM_ON_MY_WING, depart →
  WARP_OUT, evade/still → YESSIR. Refused → NOSIR from an addressed ship,
  or NO_TARGET when `mytarget`/a required target is missing. No ship to
  answer → interface sound "10" (GENERAL_FAIL). Failed voice targeting →
  game sound "28" (TARGET_FAIL, the targeting keys' beep). Retail-style
  sounds.tbl entries are named by their number. The old plain HUD message
  is now only a fallback when no radio message could be sent.
  `mn.sendBuiltinMessage(sender, subject, type)`: subject NEVER nil (FSO's
  argument check rejects it with an error popup, even inside pcall,
  despite the docs). For "no subject" pass an invalid ship handle
  (`mn.Ships["<nonexistent name>"]`); the engine treats it as none.
  `ad.playGameSound(n)` takes the tbl NUMBER (looked up as the name "n"),
  not a soundentry; passing one, or a missing number, gives an error popup.
  Check `ad.getSoundentry("n"):isValid()` first (silent).
  `ad.playInterfaceSoundByName("10")` also pops up an error if the name
  is missing, and there's no silent check for interface sounds.
- Names match exactly first, then case-insensitively. Ships and wings are
  scanned once per file that is run, not once per lookup.

## Deferred: known issues to come back to

- **Neutral and Unknown teams.** "Enemy" and "friendly" are currently
  same-team / different-team checks. Cargo, navbuoys etc. are often on a
  neutral or Unknown team, so `guard` on them is rejected and `attack` on
  neutrals is allowed. Fix: use `player.Team:attacks(target.Team)` (IFF) in
  `planCommand`.
- **Display names.** Lua matches only the internal `ship.Name`; the HUD can
  show a different `ship.DisplayName`. Handled on the voice side: the
  dossier lists both, and ptt.py maps a heard display name to the internal
  one. Don't add DisplayName matching in Lua unless that changes.
- **Dying and departing ships.** They can still be ordered, and can still be
  used as targets. Fix if needed: skip `isDying()`, `isDepartingWarp()` and
  `isDepartingDockbay()`.
- **Byte-order mark.** A UTF-8 BOM at the start of the file breaks the first
  line's unit name. The writer should avoid it; stripping it in Lua is a
  one-line fallback.
- **UTF-16 output.** PowerShell `>` writes UTF-16, which the script can't
  parse. The writer must write UTF-8 without a BOM.
- **Atomic rename.** `X.tmp` must sit in the same folder (same drive) as
  `X.txt`, or the rename becomes a copy and is no longer atomic.
- **Paused game.** Commands given while paused stay queued and run on
  unpause. This is intended; the user is fine with it.
- **Writer: start each .tmp fresh.** Every new write to `X.tmp` clears the
  existing `X.tmp` first, then writes.

## Approximations and gaps in current rules

- **Commandable ships.** These are ships on the player's team, in a wing,
  and not the player (for `all`: any fighter/bomber, wing or not). The mission's per-ship "accepted orders" (FRED Player
  Orders) is not exposed in the Lua API as far as was found, so ships the
  designer locked can still be ordered.
- **Targetable ships.** Voice targeting refuses `HiddenFromSensors` ships and
  hostile `Stealthed` ships. Nebula sensor range is not checked. Command
  targets (e.g. `Alpha|attack|X`) are not checked for targetability.

## Voice side (`voice/`, started 2026-12-11)

Lives outside `content/`, so FSO never sees it. Python 3.12 venv in
`voice/.venv` (openvino-genai, sounddevice, keyboard, requests, numpy;
pinned in `voice/requirements.txt`). Run `voice\run.bat`, or
`voice\.venv\Scripts\python voice\ptt.py [--text "..."] [--dry-run]`.

- `config.py`: PTT keys (only `space` since 2026-12-12; Caps Lock was
  dropped at the user's request; the user unbound Space in the game's
  controls for this), handoff folder, Whisper and
  Ollama settings, dossier placement.
- `prompt.py`: the long system preamble plus ~23 few-shot examples, sent
  as user/assistant turns of the SAME request (the user asked for no memory
  between requests; every request sends exactly these turns, then the new
  call). Real turns made the 1.5B model far more accurate than examples
  inside the system text, and they're a fixed prefix, so Ollama caches them.
- Model output (the user asked for the smallest structured output, no
  JSON): one line per command. `O unit|order|target` = wingman order,
  `T ship` = target command, `T ship|part` = subsystem target, `-` =
  nothing usable. About 5-8 tokens instead
  of ~22 for JSON. `num_predict` 80 and stop at a blank line.
- `ptt.py`: hold the key → record (mic stream always open, audio kept only
  while held) → release → Whisper `base.en` → one `/api/chat` call (temperature 0) → `T` goes
  to `targeting.txt`, `O` to `commands.txt`. Targeting is written first.
  Each write clears `X.tmp`, writes UTF-8 without BOM, renames to `X.txt`,
  and never overwrites a `.txt` that's still waiting (gives up after 5 s).
- Python fixes for the 1.5B model's slips (tested): before the model,
  "alpha to" → "Alpha 2" (but not when to/too/for/won/tree is directly
  followed by a verb or article: "tell Beta to attack" is the wing;
  "Beta to, attack" still becomes Beta 2; 2026-12-12) and "cover/protect/guard me" → "form on me";
  after it, two commands run together on one line are split, extra `|`
  fields dropped, order synonyms mapped (escort → guard, ...), unit
  suffixes (wing/squad/...) stripped, misheard wing names fixed (better →
  Beta, gamer → Gamma), "on me" targets emptied, "all"/"everyone" → one
  `all` line (the game expands it), form on a wing → the player
  if it's the player's wing, else the wing's first ship (seen in game:
  `all|form|Alpha`), guard with no target → form, attack/disable/disarm/evade
  with no target → `mytarget`.
- Whisper runs on the Iris Xe iGPU: OpenVINO GenAI `WhisperPipeline`,
  model `OpenVINO/whisper-base.en-fp16-ov` in `voice/models/` (fp16; the
  user said NOT to use quantized int8/int4 variants), GPU kernels cached in
  `voice/models/ov-cache` (first start ~50 s, then ~4 s). It needs
  `initial_prompt` (the hint): without it "Arjuna two" → "our Juna too".
  No CPU fallback: the user had faster-whisper, its packages and its
  `base.en` model removed (2026-12-11). If the GPU can't load, ptt.py stops.
  Whisper on disk: ~620 MB (model 148 MB, kernel cache 204 MB, OpenVINO
  libs ~270 MB).
- **All timings below were measured ON BATTERY** (Balanced power plan, ~19%
  charge at the end), so the CPU and iGPU were likely throttled. Re-measure
  on mains power before comparing.
- **On mains power (2026-12-11, Balanced plan): ~0.75 s** key release to
  file written (min 0.66, max 0.86): Whisper 0.17 s, model 0.58 s, all 9
  spoken test commands correct. Whisper starts in 1.5 s. Battery ~1.2 s.
- Latency (i7-13700H, no NVIDIA GPU), measured from key release to file
  written: ~1.25 s (Whisper on the iGPU ~0.32 s, model ~0.9 s). History:
  ~4.5 s (small.en + JSON) → ~2.0 s (base.en CPU + line format) → ~1.25 s.
  GPU numbers were measured with FSO NOT running; the game also renders on
  the Iris Xe, so check live for slower Whisper or frame hitches.
- Ollama stays on the CPU with its default thread count: `num_thread`
  4/6/8/10/14 were all slower (0.83 s default). Vulkan on the Iris Xe
  (needs `OLLAMA_VULKAN=1` AND `OLLAMA_IGPU_ENABLE=1` on the server, else
  the iGPU is dropped) ran 100% on the GPU at 0.78 s: only 6% faster and it
  would compete with the game, so not used. The user's Ollama was put back
  as a plain `ollama serve` without those variables.
- Smaller model tested and rejected (2026-12-11), scored on 22 phrases
  with known answers: qwen2.5:1.5b (Q4_K_M) 22/22, 0.94 s avg;
  qwen2.5:0.5b (Q4_K_M) 15/22, 0.48 s; qwen2.5:0.5b-instruct-q2_K 14/22,
  0.39 s. The 0.5B misses are harmful, not just ignored: "better wing
  return to base" → Delta departs; ship names invented from the examples
  (GTT Elysium); targeting phrases dropped. Going below 4-bit barely helps
  speed on this CPU. Stay on qwen2.5:1.5b.
- Measured and rejected for Whisper (CPU, faster-whisper, before it was
  removed): small.en (2.9 s), tiny.en (0.4 s
  but mishears names), beam 5 vs 1 (same speed), more than 8 threads
  (slower, E-cores), Whisper hint length (no effect). Use `127.0.0.1`,
  never `localhost`: on Windows, localhost added 2 s per request (IPv6 tried
  first). Whisper's cost is mostly fixed (it always encodes a 30 s window).
- Tested 2026-12-11: 22 typed phrases (16 old + 6 not in the examples) in
  dry run, all correct after the fixes; TTS-spoken WAVs went through
  Whisper → model correctly. Live push-to-talk with the mic in game
  (2026-12-11): the user reports it "works like a charm". No timings or
  frame-hitch checks were taken during that run.
- **Fast path** (`voice/fastpath.py`, 2026-12-12): a whole call that is
  one targeting-KEY command skips the model (saves ~0.6 s) and writes
  `@KEY` lines. Covers next/previous/nearest hostile and friendly, bomb or
  bomber, turret, subsystem (next/prev/in reticle), ship in reticle, my
  attacker, target's attacker, target's target, newest ship, escort,
  uninspected cargo, last sender, repair ship, next/prev ship, clear target,
  clear subsystem. Whisper often mishears "reticle" (user, 2026-12-12):
  `_RETICLE` also takes radical/radicle, ridicule, article, particle,
  vertical, retical... (guessed variants, the real ones weren't logged).
  Also next/prev/nearest neutral (`~neutral|...`; "natural" too), and
  plain "target" / "next" / "previous" / "cycle targets" = the T key
  (`TARGET_NEXT`/`TARGET_PREV`); "nearest ship" / "target anything" =
  `~any|nearest`.
  "Nearest hostile/friendly/neutral" = `~x|nearest` (see Formats). Anything else goes to the model. Tested on 35 typed
  phrases (35/35).
  **User's decision (2026-12-12): targeting a specific ship or subsystem by
  name is NOT on the fast path**; the model does it. (It briefly was, with
  dossier-checked names; removed.)
- Subsystem targeting via the model: `T ship|part` (`T mytarget|part` =
  the current target), parsed to `#ship|stem` / `#stem` lines; part words
  map to stems in `fastpath.subsystem_stem` (engines/drive/thrusters →
  `engine`, weapons/guns → `weapon`, sensors/radar → `sensor`,
  comms/radio → `communication`, nav → `navigation`, reactor/power →
  `reactor`, bridge, hangar/fighter bay → `bay`). A "part" with a digit is
  really a ship name (`T mytarget|juna 2` from "target our juna 2").
  Wingmen told to hit a part get an order on the ship (engines → disable,
  weapons → disarm, else attack). A separate `S` line kind was tried first
  and rejected: the model ignored it and two old phrases broke (15/21);
  `T ship|part` is what the model writes on its own. Tests with the
  sample dossier: 21/21 (15 old + 6 subsystem) and 8/8 more unseen
  name/subsystem phrases ("the Poseidon's bridge" → `#GTFr Poseidon|bridge`,
  "thrusters" → engine).
- Ship dossier (`voice/dossier.py`, 2026-12-12): ptt.py checks
  `dossier.txt` every 1 s and, on a new one, re-caches the model prompt in
  the background (~4.8 s, once per mission). Used three ways: the ship
  list in the prompt, the mission's names added to the Whisper hint, and
  snapping heard names to real ones after the model (same digits required,
  letters >= 0.7 alike; also maps HUD display names to internal names).
  `config.DOSSIER_IN` picks the placement. Measured on 15 phrases with a
  hand-made sm1-08a-style dossier: no dossier 8/15; `"call"` (list before
  each transcript) 10/15, 0.54 s; `"system"` (in the preamble) 15/15,
  0.60 s. **Default and choice: `"system"`.** Two fixes it needed: a
  misheard wing name opening the call ("better, ...") is fixed before the
  model, and a `T` line containing `|` is parsed as an `O` line.
  Works in game (user, 2026-12-12). Later-wave names weren't checked
  specifically.

## Status (end of session 2026-12-11)

Proven in game (FS Port, simulator mission sm1-08a, debug build):
- Voice targeting: `Beta 3` and `Cargo Gamma` via `targeting.txt`. The plain
  `player.Target` assignment worked; the SEXP fallback never fired.
- Wingman orders: `Beta|guard|Cargo Gamma` via `commands.txt` logged
  `Beta: guard Cargo Gamma (3/3 ship(s))`, and the HUD confirmation showed
  in the top-left message area. This exercised wing resolution,
  `isCommandable`, the friendly-target rule, `giveOrder` and order
  replacement.
- Walking `mn.Ships[i]` / `mn.Wings[i]` until an invalid handle works.
- All temporary diagnostic code has been removed.

**THE GAME-SIDE BRIDGE IS DONE AND WORKS.** Final test run (same mission;
commands written by hand to the write folder with the tmp+rename protocol,
each picked up and deleted within ~1–2 s). Log lines, verbatim:
```
[atacs] Alpha: form Alpha 1 (2/2 ship(s))
[atacs] Alpha: attack Arjuna 2 (2/2 ship(s))
[atacs] Beta: attack Arjuna 2 (3/3 ship(s))
[atacs] ignored 'Gamma|attack|mytarget': no orderable ship or wing named 'Gamma'
[atacs] ignored 'Delta|attack|mytarget': no orderable ship or wing named 'Delta'
[atacs] ignored 'Beta|attack|Cargo Gamma': won't attack friendly Cargo Gamma
```
- `Alpha|form|`: no target defaults to the player; the player (Alpha 1)
  is left out of its own wing's order (2/2 = Alpha 2 and 3).
- One file with four `<wing>|attack|mytarget` lines and a hostile targeted:
  `mytarget` resolved via `getSignature()`, enemy-target rule passed, each
  line ran on its own, and lines for wings that don't exist were only
  logged. The attack replaced Alpha's earlier form order.
- `Beta|attack|Cargo Gamma` (friendly target): rejected with one log line,
  no HUD message, and Beta kept its previous order.
- sm1-08a has only Alpha and Beta as player-commandable wings.
- The user chose to skip testing `depart` (a "none"-rule order); its code
  path is the same as form/attack apart from the "takes no target" check.

## Action items (set by the user 2026-12-11)

1. **Ship dossier.** Done 2026-12-12, works in game (see Voice side).
2+3. **Regex fast path + basic targeting commands**, combined by the user.
   Built 2026-12-12 (see Formats and Voice side); works in game (user,
   2026-12-12), including subsystem targeting by name and the
   `On Mission End` key release.
4. **Audiovisual feedback** when a command is carried out or ignored.
   Done 2026-12-12, works in game (see Formats).
5. **`all` unit in Lua.** Done 2026-12-12, works in game (see Formats);
   `ALL_WINGS` is gone.

Decided, don't revisit: depart/still won't be tested (the user is confident
they work). The handoff path stays hardcoded; the user will make a separate
version for plain FS2.

## Untested

- later-wave ship names in the dossier
- the `set-player-target` SEXP fallback (never needed so far)
- "none"-rule orders (depart, still): skipped by choice
- the `"On Mission Start"` hook name (polling has worked across missions,
  but not verified directly)

Debug: debug build in Knossos; grep `[atacs]` in
`%APPDATA%\HardLightProductions\FreeSpaceOpen\data\fs2_open.log`.
