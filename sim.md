# Custom throttle lever

A hand-built throttle for FreeSpace 2 Open, made to be used together with
ATACS. Voice handles the specific things: named ships, named subsystems
and wingman orders. The throttle handles the fast, generic controls that
voice is too slow for in a dogfight.

## Hardware

| Part | Where | Used for |
|---|---|---|
| Potentiometer | Throttle lever | Throttle (speed) |
| 4 buttons | Handle, one under each finger (index, middle, ring, pinky) | Targeting |
| Flick stick | Under the thumb | Toggles and weapons, one action per flick direction |

## Throttle

| Input | Game control | Notes |
|---|---|---|
| Pot | Throttle axis, **absolute** | Lever position = speed: all the way back is stop, all the way forward is full speed. Bind it as an axis, not as keys. |

## Finger buttons: targeting

| Finger | Game control | Why |
|---|---|---|
| Index | Target ship in reticle | The most-used key, on the strongest finger: whatever you're pointing at. |
| Middle | Target next closest hostile | Nearest enemy, and cycles from there. |
| Ring | Target closest ship attacking you | The threat on your tail. |
| Pinky | Target next hostile bomb or bomber | Escort missions and torpedo interception. |

## Thumb flicks: toggles and weapons

| Flick | Game control | Why |
|---|---|---|
| Up | Cycle primary weapon | Switch guns. |
| Down | Cycle secondary weapon | Switch missiles. |
| Left | Toggle auto-targeting | When your target dies, the game picks the next closest hostile. |
| Right | Toggle auto speed matching | Keeps your speed matched to your target. |

Weapons go on up/down because you switch them often in a fight, and the
two toggles go on left/right because you set them once and rarely touch
them again.

## How the pieces work together

- **Auto-targeting (thumb left)** means the middle-finger button is
  mostly for picking your first target or skipping one.
- **Auto speed matching (thumb right)** follows your target. With it on,
  the index button alone puts you on the tail of whatever you're
  pointing at.
- **Ring, then index or middle:** react to whoever is shooting you, then
  go back to your own target.
- **Voice (ATACS, push-to-talk on Space)** covers everything else:
  "target the Orff's engines", "target Cargo Gamma", "Alpha, attack my
  target", "Beta, protect the Poseidon".

## Not on the throttle

These are left out on purpose. Use voice or the keyboard:

| Control | Use instead |
|---|---|
| Friendly ships, capital ships, cargo | Voice, by name |
| Subsystems | Voice: "target their engines / weapons / reactor ..." |
| Live turrets | Keyboard. If you fly bombers against capital ships a lot, consider swapping the pinky (bomb/bomber) for next live turret. |
| Neutral ships | Nothing: the game has no key for cycling them, and ATACS no longer does it. |
| Clear target | Rarely needed: a new target replaces the old one. |

## Building notes

- **Bind in the game:** Options → Controls. The device shows up as a
  game controller if it presents itself as a USB HID joystick (axis and
  buttons), or as keys if it sends keystrokes. A HID joystick is the
  cleaner choice: the pot becomes a real axis, not a stepped key.
- **Flicks:** register a flick when the stick passes a threshold (around
  70–80% of its travel) in one direction, then wait until it's back near
  the center before accepting the next one. That way a single flick is
  one press, and a diagonal or a slow drift isn't read as two flicks.
- **Flicks as button presses:** send each flick as a short button press
  (around 50 ms down, then up). The game reads buttons once per frame, so
  a press that's too short can be missed.
- **Pot:** a little smoothing and a small deadzone at both ends make sure
  the lever can reach exactly 0% and 100%.
