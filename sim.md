# Custom throttle

A hand-built throttle for FreeSpace 2 Open, made to be used together with
ATACS. Voice handles the specific things: named ships, named subsystems
and wingman orders. The throttle handles the fast, generic controls that
voice is too slow for in a dogfight. The main flight stick handles firing,
and countermeasures are on the mouse.

Match speed is deliberately not bound anywhere: it defeats the point of
having a real throttle lever.

## Hardware

| Part | Where | Used for |
|---|---|---|
| Potentiometer | Throttle lever | Throttle (speed) |
| 4 buttons | Handle, one under each finger | Most common actions |
| Thumb stick | End of the lever | Flick to switch weapons, press for afterburner |
| 3 rotary encoders with push | | Energy (ETS) |
| Toggle switch | | Auto-targeting |
| 4x4 keypad | | Almost everything else |

## Throttle

| Input | Game control | Notes |
|---|---|---|
| Pot | Throttle axis, **absolute** | All the way back is stop, all the way forward is full speed. Bind it as an axis, not as keys. |

## Finger buttons

| Finger | Action |
|---|---|
| Index | Target ship in reticle |
| Middle | Target next closest hostile |
| Ring | Target closest ship attacking you |
| Pinky | ATACS push-to-talk (hold) |

## Thumb stick

| Input | Game control |
|---|---|
| Flick up | Cycle primary weapon forward (`.`) |
| Flick down | Cycle primary weapon backward (`,`) |
| Flick left | Cycle secondary weapon (`/`) |
| Flick right | Cycle number of missiles fired, single/double (`Shift+/`) |
| Press and hold | Afterburner |

With two primary banks, cycling goes through 1, 2 and both linked, so
flick down undoes a flick up.

## Encoders

| Encoder | Turn | Push |
|---|---|---|
| Left: weapons | Weapon energy up/down | Transfer shield energy to weapons |
| Middle: shields | Shield energy up/down | Equalize ETS |
| Right: engines | Engine energy up/down | Transfer weapon energy to shields |

## Keypad

The shield keys form a cross, so they can be found without looking.

| | Col 1 | Col 2 | Col 3 | Col 4 |
|---|---|---|---|---|
| **Row 1** | Previous subsystem | **Shields front** | Target bomb/bomber | Next live turret |
| **Row 2** | **Shields left** | **Equalize shields** | **Shields right** | Next subsystem |
| **Row 3** | Target's target | **Shields rear** | Next escort ship | Subsystem in reticle |
| **Row 4** | Previous closest hostile | Next friendly | Call rearm | Warp out |

The comm menu is left out: it needs number keys, and voice covers orders.

## Auto-target switch

The game only has an auto-target *toggle*, so every flip of the switch, in
either direction, sends one short press. The switch and the game can end up
out of step, and flipping again won't fix that: press the keyboard's
auto-target key once to resync.

## Building notes

- **Bind in the game:** Options → Controls. A USB HID joystick is the
  cleanest choice, so the pot is a real axis and not a stepped key.
- **Flicks:** register a flick when the stick passes a threshold (around
  70–80% of its travel), then wait until it's back near the center before
  accepting the next one.
- **Short presses:** send each flick, encoder step and switch flip as a
  press of around 50 ms. The game reads buttons once per frame, so a press
  that's too short can be missed.
- **No flicks during afterburner:** ignore flicks while the stick is
  pressed in, and until it's back near the center after release. Otherwise
  a thumb that leans while burning switches weapons.
- **Push-to-talk:** ATACS listens for a keyboard key (Space by default,
  `PTT_KEYS` in `voice/config.py`), not for joystick buttons. The pinky
  button has to send Space: either the board is a joystick and a keyboard
  at once, or a tool like JoyToKey maps it. Send key down on press and key
  up on release. Keep Space unbound in the game's controls. Presses shorter
  than 0.3 s are ignored.
- **Pot:** a little smoothing and a small deadzone at both ends make sure
  the lever can reach exactly 0% and 100%.
