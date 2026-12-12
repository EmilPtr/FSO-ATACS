-- atacs.lua
-- Gives wingman orders and sets the player's target from two text files.
-- The files go in FSO's write folder, NOT the mod folder:
--   %APPDATA%\HardLightProductions\FreeSpaceOpen\<launched mod>\data\
--   e.g. ...\FreeSpaceOpen\fsport-mediavps-4.7.2\data\
-- That's the only folder cf.deleteFile can delete from. See CLAUDE.md.
--
-- commands.txt   one order per line:  unit|order|target
--   unit   : ship ("Alpha 2"), wing ("Alpha"), or "all" (every fighter
--            and bomber the player can order, like the comm menu's
--            "All Fighters"; only if no ship or wing is named "all")
--   order  : one of the keys in ORDERS below
--   target : ship name, "mytarget" (player's current target), or empty
--   e.g.   Alpha|attack|mytarget
--          Beta 1|guard|Cargo Gamma
--   Each line is checked and run on its own.
--
-- targeting.txt  a ship name to target, e.g.  GTC Orff
--   If there are several name lines, the last one wins. The ship must be
--   targetable by hand (see isTargetable).
--   A line starting with "@" presses one of the game's own targeting keys
--   instead, e.g. @TARGET_NEXT_CLOSEST_HOSTILE (names: TARGET_KEYS below).
--   Key lines run in order, one per frame, after any name line; the game
--   then behaves exactly as if the key was pressed (its own fail beep too).
--   A line starting with "#" targets a subsystem by name: "#engine" on the
--   current target, or "#GTC Orff|engine" (targets the ship first). The
--   word is matched, letters only and case-insensitive, inside the
--   subsystem's HUD name or real name ("engine" finds "Engines" and
--   "Engine02"). Saying it again while on a match moves to the next match
--   (closest first).
--   A line "~neutral|next" (or prev, nearest) cycles through ships of that
--   relation like the "next closest hostile" key does; the game has no
--   such key for neutrals. "~hostile|...", "~friendly|..." and "~any|..."
--   (every targetable ship) work too.
--   Order within a file: ship name, then "~", then "#", then "@" keys.
--
-- Names match exactly first, then case-insensitively.
--
-- HANDOFF PROTOCOL:
--   No file = nothing to do.
--   Writer:
--   1. Write everything to commands.tmp (or targeting.tmp) and close it.
--   2. Rename it to commands.txt (or targeting.txt). The rename is atomic
--      on the same drive, so the .txt only ever appears complete.
--   3. If the .txt still exists, the game hasn't picked it up yet: wait
--      and retry. Never write into or replace an existing .txt.
--   Game, every CHECK_INTERVAL seconds of mission time:
--   1. If the .txt exists: read it, mark it as handled, run it, delete it.
--   2. Deleting is a delete/check-exists loop, DELETE_TRIES times per poll,
--      continued on later polls until the file is gone. A handled file is
--      never read or run again.
--   3. On the first poll of each mission, leftover files are deleted
--      without being read.
--   Anything invalid orders nothing: it is logged ("[atacs] ignored
--   ...") and the file is still deleted.
--
-- FEEDBACK (like the comm menu):
--   order given    : one ordered ship radios the menu's reply for that
--                    order (built-in message, with voice)
--   order refused  : one addressed ship radios "negative" (or "no target"
--                    when the order needed the player's target and there
--                    was none)
--   nobody to answer (unknown unit, bad line): the general-fail beep
--   targeting failed: the targeting keys' "target fail" beep

-- dossier.txt    WRITTEN by the game on the first poll of each mission:
--   every ship in the mission file (present or still to arrive), for the
--   voice side's model and Whisper hint. Written as dossier.tmp, then
--   renamed. The game never reads it; the voice side never deletes it.
--   mission|<mission filename>
--   player|<player ship name>
--   wing|<name>|<display name>|<friendly/hostile/neutral>
--   ship|<name>|<display name>|<wing or empty>|<relation>|<type>|<class>
--   end
--   Relation is from the player's point of view (IFF). Later waves of a
--   wing get their own ship lines ("Gamma 5" ...), copied from wave 1.

local COMMAND_FILE   = "commands.txt"
local TARGET_FILE    = "targeting.txt"
local DOSSIER_FILE   = "dossier.txt"
local DOSSIER_TMP    = "dossier.tmp"
local DATA_PATH      = "data"  -- cf path type: the data folder
local CHECK_INTERVAL = 0.2     -- seconds of mission time between polls
local PRIORITY       = 1.0     -- giveOrder uses a 0.0-2.0 scale
local DELETE_TRIES   = 10      -- delete attempts per poll before waiting for the next poll

local nextCheck = 0
local primed    = false        -- false until the first poll of a mission is done
local dossierDone = false      -- dossier written (or tried) for this mission

-- file name -> number of polls that failed to delete it.
-- A file in here has been handled (run or discarded) and must never be
-- read again; it only gets deleted.
local pendingDelete = {}

-- order word -> { constant, what the target must be, radio reply }
--   "enemy"    : required, on a different team than the ordered ship
--   "friendly" : required, on the same team as the ordered ship
--   "any"      : required, any ship
--   "form"     : optional, same team; empty = the player
--   "none"     : must be empty
-- Anything that breaks these rules is invalid: nothing is ordered, and a
-- wingman answers "negative" (see "radio replies").
-- The replies are the ones the comm menu sends (FSO hudsquadmsg.cpp).
-- guard's reply drops to "yes sir" when no enemies are present, like the
-- menu's. evade and still have no menu reply of their own: "yes sir".
local ORDERS = {
  attack  = { ORDER_ATTACK,       "enemy",    BUILTIN_MESSAGE_ATTACK_TARGET  },
  disable = { ORDER_DISABLE,      "enemy",    BUILTIN_MESSAGE_DISABLE_TARGET },
  disarm  = { ORDER_DISARM,       "enemy",    BUILTIN_MESSAGE_DISARM_TARGET  },
  guard   = { ORDER_GUARD,        "friendly", BUILTIN_MESSAGE_PROTECT_TARGET },
  evade   = { ORDER_EVADE,        "any",      BUILTIN_MESSAGE_YESSIR         },
  form    = { ORDER_FORM_ON_WING, "form",     BUILTIN_MESSAGE_FORM_ON_MY_WING },
  depart  = { ORDER_DEPART,       "none",     BUILTIN_MESSAGE_WARP_OUT       },
  still   = { ORDER_STAY_STILL,   "none",     BUILTIN_MESSAGE_YESSIR         },
}

------------------------------------------------------------------------
-- helpers
------------------------------------------------------------------------
local function log(msg)
  ba.print("[atacs] " .. msg .. "\n")
end

local function trim(s)
  return (s or ""):match("^%s*(.-)%s*$")
end

local function sameTeam(a, b)
  return a.Team.Name == b.Team.Name
end

-- friendly / hostile / neutral, from the player's team's point of view (IFF)
local function relationTo(team, playerTeam)
  if team.Name == playerTeam.Name then return "friendly" end
  if playerTeam:attacks(team) then return "hostile" end
  return "neutral"
end

------------------------------------------------------------------------
-- mission snapshot
------------------------------------------------------------------------
-- Reads mn.Ships[1], [2], ... (or mn.Wings) up to the first invalid
-- handle. This avoids relying on # for these lists.
local function validHandles(list)
  local out = {}
  local i = 1
  while true do
    local h = list[i]
    if not (h and h:isValid()) then return out end
    out[i] = h
    i = i + 1
  end
end

-- Remembers a handle under its exact name and its lowercase name.
-- If two names collide, the first one found wins.
local function addName(exact, lower, handle)
  local name = handle.Name
  if exact[name] == nil then exact[name] = handle end
  local l = name:lower()
  if lower[l] == nil then lower[l] = handle end
end

-- Exact name first, then case-insensitive (speech rarely gets case right)
local function lookup(exact, lower, name)
  return exact[name] or lower[name:lower()]
end

-- One pass over all ships and wings, done once per file that is run.
-- After that, every name lookup is a cheap Lua table lookup.
local function scanMission()
  local m = {
    player     = nil,
    ships      = validHandles(mn.Ships),
    shipExact  = {}, shipLower = {},
    wingExact  = {}, wingLower = {},
  }
  for _, s in ipairs(m.ships) do
    if not m.player and s:isPlayer() then m.player = s end
    addName(m.shipExact, m.shipLower, s)
  end
  -- any hostile ship present (the comm menu's guard reply depends on it)
  m.enemiesPresent = false
  if m.player then
    for _, s in ipairs(m.ships) do
      if not s:isDying() and m.player.Team:attacks(s.Team) then
        m.enemiesPresent = true
        break
      end
    end
  end
  for _, w in ipairs(validHandles(mn.Wings)) do
    addName(m.wingExact, m.wingLower, w)
  end
  return m
end

local function findShip(m, name)
  return lookup(m.shipExact, m.shipLower, name)
end

------------------------------------------------------------------------
-- radio replies and fail sounds
------------------------------------------------------------------------
-- Retail-style sounds.tbl entries are named by their number.
-- Game sound 28 = TARGET_FAIL (the targeting keys' "nothing there" beep);
-- interface sound 10 = GENERAL_FAIL. (FSO gamesnd.h)
local SOUND_TARGET_FAIL = "28"
local SOUND_ORDER_FAIL  = "10"

local function failSound(which)
  local ok, err = pcall(function()
    if which == SOUND_TARGET_FAIL then
      -- playGameSound takes the tbl NUMBER (matched by name), not a
      -- soundentry, and raises an error popup if it's missing; getSoundentry
      -- checks it silently first. (FSO audio.cpp; popup seen 2026-12-12)
      local e = ad.getSoundentry(which)
      if e and e:isValid() then
        ad.playGameSound(tonumber(which))
      else
        log("fail sound: game sound " .. which .. " not found")
      end
    else
      ad.playInterfaceSoundByName(which)
    end
  end)
  if not ok then log("fail sound error: " .. tostring(err)) end
end

-- One built-in radio message from one of these ships, picked at random
-- among those that may speak, like the comm menu does for a wing.
-- Returns false if nobody could send it.
local function radio(ships, msgType, subject)
  local speakers = {}
  for _, s in ipairs(ships) do
    if s:isValid() and not s:isDying() then
      local okFlag, silent = pcall(s.getFlag, s, "no-builtin-messages")
      if not (okFlag and silent) then speakers[#speakers + 1] = s end
    end
  end
  if #speakers == 0 then return false end
  local speaker = speakers[math.random(#speakers)]
  -- "No subject" must be an INVALID ship handle, not nil: nil fails FSO's
  -- argument check with an error popup (seen in game, 2026-12-12), even
  -- inside pcall. The engine treats an invalid handle as no subject.
  if not (subject and subject:isValid()) then subject = mn.Ships["<atacs no subject>"] end
  local ok, sent = pcall(mn.sendBuiltinMessage, speaker, subject, msgType)
  if not ok then log("radio error: " .. tostring(sent)) return false end
  return sent == true
end

------------------------------------------------------------------------
-- rules
------------------------------------------------------------------------
-- Fighter or bomber, by the ship type from objecttypes.tbl
local function isFighterBomber(ship)
  local cls = ship.Class
  if not (cls and cls:isValid()) then return false end
  local t = cls.Type
  if not (t and t:isValid()) then return false end
  local n = t.Name:lower()
  return n:find("fighter", 1, true) ~= nil or n:find("bomber", 1, true) ~= nil
end

-- "Alpha 2" -> { ship }, "Alpha" -> every present ship in the wing,
-- "all" -> every fighter/bomber in the mission (filtered later, like the
-- comm menu's "All Fighters"). The second result is true for "all".
local function resolveUnits(m, name)
  local ship = findShip(m, name)
  if ship then return { ship }, false end

  local units = {}
  local wing = lookup(m.wingExact, m.wingLower, name)
  if wing then
    for i = 1, #wing do
      local s = wing[i]
      if s and s:isValid() then units[#units + 1] = s end
    end
    return units, false
  end

  if name:lower() == "all" then
    for _, s in ipairs(m.ships) do
      if isFighterBomber(s) then units[#units + 1] = s end
    end
    return units, true
  end
  return units, false
end

-- Same rules as the comm menu, as far as Lua can see them: on the player's
-- team, not the player, and a member of a wing (for "all": any fighter or
-- bomber, wing or not, as resolveUnits already picked those). The
-- mission's per-ship "accepted orders" setting isn't exposed to Lua; see
-- CLAUDE.md.
local function isCommandable(ship, player, isAll)
  if ship:isPlayer() then return false end
  if not sameTeam(ship, player) then return false end
  if isAll then return true end
  local wing = ship:getWing()
  return wing ~= nil and wing:isValid()
end

-- Can the player target this ship by hand? Ships hidden from sensors can't
-- be targeted, and stealth ships can't be targeted by their enemies.
local function isTargetable(ship, player)
  if ship:isPlayer() then return false end
  if ship.HiddenFromSensors then return false end
  if ship.Stealthed and player.Team:attacks(ship.Team) then return false end
  return true
end

-- Name -> ship handle, or nil. "mytarget" only counts if it's a ship
-- (not an asteroid, debris, weapon, etc.). It is matched back to our ship
-- list by signature, so we always get a real ship handle.
local function resolveTarget(m, name)
  if name:lower() ~= "mytarget" then return findShip(m, name) end

  local t = m.player.Target
  if not (t and t:isValid() and t:getBreedName() == "Ship") then return nil end
  local sig = t:getSignature()
  for _, s in ipairs(m.ships) do
    if s:getSignature() == sig then return s end
  end
  return nil
end

------------------------------------------------------------------------
-- orders
------------------------------------------------------------------------
-- Give one ship an order. Its old orders are only removed once the new
-- one has been accepted, so a rejected order leaves the ship untouched.
local function orderShip(ship, order, target)
  local old = {}
  local orders = ship.Orders
  if orders:isValid() then
    for i = 1, #orders do old[#old + 1] = orders[i] end
  end

  if not ship:giveOrder(order, target, nil, PRIORITY) then return false end

  for _, o in ipairs(old) do
    if o:isValid() then o:remove() end
  end

  -- if the ship already had this exact order, the engine may have reused it
  -- and we just removed it; give it again on the now-empty list
  orders = ship.Orders
  if orders:isValid() and #orders == 0 then
    if not ship:giveOrder(order, target, nil, PRIORITY) then
      log(ship.Name .. " lost its orders: re-giving the order failed")
      return false
    end
  end
  return true
end

-- Checks the whole command first. Returns the plan (order, target, ships,
-- reply), or nil, the reason, and if anyone was addressed, the ships that
-- should answer and the refusal to answer with.
local function planCommand(m, unitName, verb, targetName)
  local player = m.player
  if not player then return nil, "no player ship" end

  -- ships being ordered: ones the player may command
  local addressed = {}
  local units, isAll = resolveUnits(m, unitName)
  for _, s in ipairs(units) do
    if isCommandable(s, player, isAll) then addressed[#addressed + 1] = s end
  end
  if #addressed == 0 then return nil, "no orderable ship or wing named '" .. unitName .. "'" end

  local function refuse(why, reply)
    return nil, why, addressed, reply or BUILTIN_MESSAGE_NOSIR
  end

  local spec = ORDERS[verb]
  if not spec then return refuse("unknown order '" .. verb .. "'") end
  local order, rule, reply = spec[1], spec[2], spec[3]

  -- target
  local target = nil
  if targetName ~= "" then
    if rule == "none" then return refuse(verb .. " takes no target") end
    target = resolveTarget(m, targetName)
    if not target then
      if targetName:lower() == "mytarget" then
        return refuse("no ship targeted", BUILTIN_MESSAGE_NO_TARGET)
      end
      return refuse("no ship named '" .. targetName .. "'")
    end
  elseif rule == "form" then
    target = player
  elseif rule ~= "none" then
    return refuse(verb .. " needs a target", BUILTIN_MESSAGE_NO_TARGET)
  end

  -- a ship is never ordered to act on itself
  local ships = {}
  for _, s in ipairs(addressed) do
    if not (target and s.Name == target.Name) then ships[#ships + 1] = s end
  end
  if #ships == 0 then return refuse("can't " .. verb .. " itself") end

  -- target must make sense for the order
  if target then
    local friendly = sameTeam(target, ships[1])
    if rule == "enemy" and friendly then
      return refuse("won't " .. verb .. " friendly " .. target.Name)
    end
    if (rule == "friendly" or rule == "form") and not friendly then
      return refuse("can't " .. verb .. " hostile " .. target.Name)
    end
  end

  if verb == "guard" and not m.enemiesPresent then reply = BUILTIN_MESSAGE_YESSIR end
  return { order = order, target = target, ships = ships, reply = reply }
end

local function runCommand(m, line)
  local unitName, verb, targetName = line:match("^([^|]+)|([^|]+)|?(.*)$")
  if not unitName then
    log("ignored '" .. line .. "': not unit|order|target")
    failSound(SOUND_ORDER_FAIL)
    return
  end
  unitName, verb, targetName = trim(unitName), trim(verb):lower(), trim(targetName)

  local plan, why, addressed, refusal = planCommand(m, unitName, verb, targetName)
  if not plan then
    log("ignored '" .. line .. "': " .. why)
    -- a wingman says no; if nobody was addressed, just the fail beep
    if not (addressed and radio(addressed, refusal, nil)) then failSound(SOUND_ORDER_FAIL) end
    return
  end

  local given, accepted = 0, {}
  for _, ship in ipairs(plan.ships) do
    if orderShip(ship, plan.order, plan.target) then
      given = given + 1
      accepted[#accepted + 1] = ship
    end
  end

  local desc = unitName .. ": " .. verb .. (plan.target and (" " .. plan.target.Name) or "")
  log(desc .. " (" .. given .. "/" .. #plan.ships .. " ship(s))")

  -- one reply for the whole unit, like the comm menu. The subject is the
  -- order's target, except the player (form on me).
  local subject = plan.target
  if subject and subject:isPlayer() then subject = nil end
  if given > 0 then
    if not radio(accepted, plan.reply, subject) then mn.sendPlainMessage(desc) end
  elseif not radio(plan.ships, BUILTIN_MESSAGE_NOSIR, nil) then
    failSound(SOUND_ORDER_FAIL)
  end
end

-- Every line is run on its own; an error in one doesn't stop the others.
local function runCommandLines(lines)
  local m = scanMission()
  for _, line in ipairs(lines) do
    local ok, err = pcall(runCommand, m, line)
    if not ok then log("error running '" .. line .. "': " .. tostring(err)) end
  end
end

------------------------------------------------------------------------
-- targeting
------------------------------------------------------------------------
-- Sets the player's target to the ship named on the last line.
local targetByName   -- defined below

------------------------------------------------------------------------
-- targeting keys
------------------------------------------------------------------------
-- The only keys a voice command may press: the game's targeting controls
-- (IoActionId names, matched exactly by useButtonControl).
local TARGET_KEYS = {}
for _, k in ipairs({
  "TARGET_NEXT", "TARGET_PREV",
  "TARGET_NEXT_CLOSEST_HOSTILE", "TARGET_PREV_CLOSEST_HOSTILE",
  "TARGET_NEXT_CLOSEST_FRIENDLY", "TARGET_PREV_CLOSEST_FRIENDLY",
  "TARGET_SHIP_IN_RETICLE", "TARGET_SUBOBJECT_IN_RETICLE",
  "TARGET_NEXT_SUBOBJECT", "TARGET_PREV_SUBOBJECT",
  "TARGET_NEXT_LIVE_TURRET", "TARGET_PREV_LIVE_TURRET",
  "TARGET_NEXT_BOMB", "TARGET_PREV_BOMB",
  "TARGET_CLOSEST_SHIP_ATTACKING_SELF", "TARGET_CLOSEST_SHIP_ATTACKING_TARGET",
  "TARGET_TARGETS_TARGET", "TARGET_NEWEST_SHIP", "TARGET_NEXT_ESCORT_SHIP",
  "TARGET_NEXT_UNINSPECTED_CARGO", "TARGET_PREV_UNINSPECTED_CARGO",
  "TARGET_LAST_TRANMISSION_SENDER", "TARGET_CLOSEST_REPAIR_SHIP",
  "STOP_TARGETING_SHIP", "STOP_TARGETING_SUBSYSTEM",
}) do TARGET_KEYS[k] = true end

local keyQueue    = {}   -- key names waiting to be pressed, oldest first
local lastPressAt = -1   -- mission time of the last press or release
local keyHeld     = false
local weSetMode   = false  -- we switched the game to ADDITIVE for this press

-- Script key presses only count in ADDITIVE (or OVERRIDE) button mode; the
-- engine ORs them into the player's keys (FSO keycontrol.cpp).
-- FSO 26.2.0 ADDITIVE mode is a trap (release_26_2_0 source): after the
-- merge it copies ALL the player's keys of that frame back into the script
-- buffer (lua_bi = bi), which is merged again next frame, and so on. So
-- any key stays "held" forever: the script's own key (nonstop target
-- beeps) and the PLAYER's next key (weapon cycling / dual fire hundreds of
-- times a second; both seen in game 2026-12-12). Newer FSO clears it.
-- So ADDITIVE is on for exactly ONE frame per press: set it, press, and on
-- the next frame clear the buffer and go back to NORMAL (see releaseKeys).
-- If another script had already set ADDITIVE or OVERRIDE, it's left alone.
local function pressKey(name)
  local mode = ba.setButtonControlMode()   -- no argument: just reads it
  if mode ~= "ADDITIVE" and mode ~= "OVERRIDE" then
    ba.setButtonControlMode(BUTTON_CONTROL_LUA_ADDITIVE)
    weSetMode = true
    ba.getControlInfo():clearLuaButtonInfo()   -- drop stale bits from NORMAL mode
  end
  -- DOT call, not colon: FSO's useButtonControl reads (number, string)
  -- with no self, so ":" puts the control_info where -1 should be and
  -- raises an error popup (seen in game 2026-12-12).
  ba.getControlInfo().useButtonControl(-1, name)
  log("pressed " .. name)
end

local function releaseKeys()
  local ok, err = pcall(function()
    ba.getControlInfo():clearLuaButtonInfo()
    if weSetMode then ba.setButtonControlMode(BUTTON_CONTROL_NORMAL) end
  end)
  weSetMode = false
  if not ok then log("key release error: " .. tostring(err)) end
end

-- Called every frame. A key is pressed in one frame and released on the
-- next frame of mission time: the game reads keys once per frame, before
-- this hook runs, so it sees exactly one press. Then the next key. Paused
-- = mission time stands still, so nothing is pressed or released.
local function pressQueuedKey()
  local t = mn.getMissionTime()
  if t <= lastPressAt then return end
  if keyHeld then
    releaseKeys()
    keyHeld = false
    lastPressAt = t
    return
  end
  if #keyQueue == 0 then return end
  lastPressAt = t
  keyHeld = true          -- even if the press failed: releasing is harmless
  local ok, err = pcall(pressKey, table.remove(keyQueue, 1))
  if not ok then log("key press error: " .. tostring(err)) end
end

local function queueKeys(keys)
  for _, line in ipairs(keys) do
    local k = trim(line:sub(2))
    if TARGET_KEYS[k] then
      keyQueue[#keyQueue + 1] = k
    else
      log("ignored target key '" .. line .. "': not a targeting key")
      failSound(SOUND_TARGET_FAIL)
    end
  end
end

------------------------------------------------------------------------
-- subsystems by name
------------------------------------------------------------------------
local function lettersOf(s)
  return ((s or ""):lower():gsub("[^a-z]", ""))
end

-- "#word" or "#Ship Name|word": target a subsystem whose name contains
-- word. Intact and targetable ones first, closest to the player first; if
-- the current subsystem is already one of them, the next one.
local function targetSubsystem(line)
  local body = trim(line:sub(2))
  local shipName, word = body:match("^(.-)|(.*)$")
  if not shipName then word = body end
  word = lettersOf(word)
  if word == "" then log("ignored subsystem '" .. line .. "': no name") failSound(SOUND_TARGET_FAIL) return end
  if shipName and trim(shipName) ~= "" then
    if not targetByName(trim(shipName)) then return end   -- it logged and beeped
  end

  local m = scanMission()
  local player = m.player
  if not player then log("ignored subsystem '" .. line .. "': no player ship") return end
  local ship = resolveTarget(m, "mytarget")
  if not ship then
    log("ignored subsystem '" .. line .. "': no ship targeted")
    failSound(SOUND_TARGET_FAIL) return
  end

  local intact, broken = {}, {}
  for i = 1, #ship do
    local ss = ship[i]
    if ss and ss:isValid() and ss.Targetable then
      if lettersOf(ss.NameOnHUD):find(word, 1, true) or lettersOf(ss.Name):find(word, 1, true) then
        if ss.HitpointsLeft > 0 then intact[#intact + 1] = ss else broken[#broken + 1] = ss end
      end
    end
  end
  local matches = (#intact > 0) and intact or broken
  if #matches == 0 then
    log("ignored subsystem '" .. line .. "': " .. ship.Name .. " has no '" .. word .. "' subsystem")
    failSound(SOUND_TARGET_FAIL) return
  end

  local here = player.Position
  local dist = {}
  for _, ss in ipairs(matches) do
    local ok, d = pcall(function() return ss.WorldPosition:getDistance(here) end)
    dist[ss.Name] = ok and d or 0
  end
  table.sort(matches, function(a, b) return dist[a.Name] < dist[b.Name] end)

  -- already on one of them: take the next (wraps around)
  local pick = matches[1]
  local cur = player.TargetSubsystem
  if cur and cur:isValid() then
    for i, ss in ipairs(matches) do
      if ss.Name == cur.Name then pick = matches[i % #matches + 1] break end
    end
  end

  -- Only ever assign a real subsystem: TargetSubsystem = nil clears the
  -- whole target (see CLAUDE.md). Read back to confirm.
  player.TargetSubsystem = pick
  local now = player.TargetSubsystem
  if now and now:isValid() and now.Name == pick.Name then
    log("targeted subsystem " .. pick.Name .. " (" .. pick.NameOnHUD .. ") on " .. ship.Name)
  else
    log("ignored subsystem '" .. line .. "': engine refused " .. pick.Name)
    failSound(SOUND_TARGET_FAIL)
  end
end

------------------------------------------------------------------------
-- cycling ships by relation (the game has no "next neutral" key)
------------------------------------------------------------------------
-- "~neutral|next" / "|prev" / "|nearest" (also hostile, friendly, and
-- any = every targetable ship). The
-- candidates are targetable ships of that relation that aren't dying or
-- leaving, closest to the player first, like the "next closest hostile"
-- key. next/prev step on from the current target when it's one of them;
-- otherwise next starts at the closest and prev at the farthest.
local CYCLE_RELATIONS  = { neutral = true, hostile = true, friendly = true, any = true }
local CYCLE_DIRECTIONS = { next = true, prev = true, nearest = true }

local function cycleTarget(line)
  local rel, dir = trim(line:sub(2)):lower():match("^([^|]*)|?(.*)$")
  rel, dir = trim(rel), trim(dir)
  if dir == "" then dir = "next" end
  if not (CYCLE_RELATIONS[rel] and CYCLE_DIRECTIONS[dir]) then
    log("ignored cycle '" .. line .. "': not ~neutral/hostile/friendly/any|next/prev/nearest")
    failSound(SOUND_TARGET_FAIL) return
  end

  local m = scanMission()
  local player = m.player
  if not player then log("ignored cycle '" .. line .. "': no player ship") return end
  local here = player.Position
  local list = {}
  for _, s in ipairs(m.ships) do
    if isTargetable(s, player) and not s:isDying() and not s:isDepartingWarp()
       and not s:isDepartingDockbay()
       and (rel == "any" or relationTo(s.Team, player.Team) == rel) then
      list[#list + 1] = { ship = s, dist = s.Position:getDistance(here) }
    end
  end
  if #list == 0 then
    log("ignored cycle '" .. line .. "': no " .. rel .. " ship to target")
    failSound(SOUND_TARGET_FAIL) return
  end
  table.sort(list, function(a, b) return a.dist < b.dist end)

  local idx = (dir == "prev") and #list or 1
  local cur = resolveTarget(m, "mytarget")
  if cur and dir ~= "nearest" then
    local sig = cur:getSignature()
    for i, e in ipairs(list) do
      if e.ship:getSignature() == sig then
        idx = (dir == "next") and (i % #list + 1) or ((i - 2) % #list + 1)
        break
      end
    end
  end
  targetByName(list[idx].ship.Name)   -- logs "targeted ...", or beeps
end

-- "@KEY" lines are queued; "~" cycle and "#subsystem" lines run after the
-- ship name; of the other lines, the last is a ship name.
local function runTargetLines(lines)
  local names, cycles, subs, keys = {}, {}, {}, {}
  for _, l in ipairs(lines) do
    local c = l:sub(1, 1)
    if c == "@" then keys[#keys + 1] = l
    elseif c == "#" then subs[#subs + 1] = l
    elseif c == "~" then cycles[#cycles + 1] = l
    else names[#names + 1] = l end
  end
  if #names > 0 then targetByName(names[#names]) end
  for _, l in ipairs(cycles) do cycleTarget(l) end
  for _, l in ipairs(subs) do targetSubsystem(l) end
  queueKeys(keys)
end

targetByName = function(name)
  local m = scanMission()
  local player = m.player
  if not player then log("ignored target '" .. name .. "': no player ship") return false end
  local ship = findShip(m, name)
  if not ship then
    log("ignored target '" .. name .. "': no ship by that name")
    failSound(SOUND_TARGET_FAIL) return false
  end
  if not isTargetable(ship, player) then
    log("ignored target '" .. name .. "': " .. ship.Name .. " is not targetable")
    failSound(SOUND_TARGET_FAIL) return false
  end

  -- Plain assignment is what works in game (proven 2026-12-11). Changing
  -- Target also drops the old subsystem lock: the engine's set_target_objnum
  -- clears it whenever the target changes.
  -- NEVER set TargetSubsystem = nil: in FSO that clears the whole target.
  local wanted = ship:getSignature()
  local function targetIsSet()
    local t = player.Target
    return t ~= nil and t:isValid() and t:getSignature() == wanted
  end

  player.Target = ship

  -- Safety net, not needed so far: the Target setter silently does nothing
  -- on a bad handle, so read it back and, if it didn't take, try the
  -- set-player-target SEXP. In SEXP strings !x! is the quoted string "x"
  -- and !! is a literal !, so every ! in the name is doubled. The SEXP
  -- always reports success, so only the readback below tells.
  if not targetIsSet() then
    log("Target field didn't take; trying set-player-target SEXP")
    local quotedName = "!" .. (ship.Name:gsub("!", "!!")) .. "!"
    mn.runSEXP("( set-player-target " .. quotedName .. " )")
  end

  if targetIsSet() then
    log("targeted " .. ship.Name)
    return true
  end
  log("ignored target '" .. name .. "': engine refused to target " .. ship.Name)
  failSound(SOUND_TARGET_FAIL)
  return false
end

------------------------------------------------------------------------
-- file handoff
------------------------------------------------------------------------
-- Delete, check it's gone, repeat. Gives up for this poll after
-- DELETE_TRIES attempts (so a locked file can't freeze the game) and tries
-- again next poll, until the file is gone.
-- The delete counts as done if cf.deleteFile reports success, even if
-- cf.fileExists still says the file is there: FSO caches its file list, so
-- fileExists can report a file that no longer exists. Trusting only
-- fileExists made the retry loop delete NEW commands unread.
local function deleteFile(name)
  local failedPolls = pendingDelete[name] or 0
  pendingDelete[name] = failedPolls   -- handled: never read it again
  for _ = 1, DELETE_TRIES do
    local deleted = cf.deleteFile(name, DATA_PATH)
    if deleted or not cf.fileExists(name, DATA_PATH, false) then
      if failedPolls > 0 then log(name .. " finally deleted") end
      pendingDelete[name] = nil
      return
    end
  end
  if failedPolls == 0 then
    log("could not delete " .. name .. " yet; retrying every poll")
  end
  pendingDelete[name] = failedPolls + 1
end

-- If the file exists: read it and return its trimmed, non-empty lines.
-- Returns nil if there's nothing to read (or it can't be opened yet).
-- Once a file has been opened it is marked as handled, so it will be
-- deleted and never run twice, even if something below fails.
local function readFile(name)
  if not cf.fileExists(name, DATA_PATH, false) then return nil end

  local f = cf.openFile(name, "r", DATA_PATH)
  if not (f and f:isValid()) then return nil end   -- try again next poll
  pendingDelete[name] = 0
  local ok, text = pcall(f.read, f, "*a")
  f:close()
  if not ok then
    log("could not read " .. name .. ": " .. tostring(text))
    return {}   -- treated as empty: ignored, then deleted
  end

  local lines = {}
  for l in (text or ""):gmatch("[^\r\n]+") do
    l = trim(l)
    if l ~= "" then lines[#lines + 1] = l end
  end
  return lines
end

-- One poll of one file: finish a pending delete, discard a leftover from
-- before this mission, or read, run and delete it.
local function pollFile(name, run)
  if pendingDelete[name] then   -- already handled; just finish deleting it
    deleteFile(name)
    return
  end

  if not primed then
    if cf.fileExists(name, DATA_PATH, false) then
      log("discarded leftover " .. name)
      deleteFile(name)
    end
    return
  end

  local lines = readFile(name)
  if not lines then return end

  if #lines == 0 then
    log("ignored " .. name .. ": no non-empty lines")
  else
    local ok, err = pcall(run, lines)
    if not ok then log("error running " .. name .. ": " .. tostring(err)) end
  end
  deleteFile(name)
end

------------------------------------------------------------------------
-- ship dossier (see the format at the top)
------------------------------------------------------------------------
-- "|" and line breaks would break the line format
local function field(s)
  return (tostring(s or ""):gsub("[|\r\n]", " "))
end

local function writeDossier()
  local player = scanMission().player
  if not player then log("dossier not written: no player ship") return end
  local pTeam = player.Team

  local lines = {
    "mission|" .. field(mn.getMissionFilename()),
    "player|" .. field(player.Name),
  }
  local wingsSeen = {}   -- wing name -> true
  local shipsSeen = {}   -- ship name -> true
  local nShips = 0

  local function addShip(name, display, wingName, rel, cls)
    if shipsSeen[name] then return end
    shipsSeen[name] = true
    nShips = nShips + 1
    local ctype, cname = "", ""
    if cls and cls:isValid() then ctype, cname = cls.TypeString, cls.Name end
    lines[#lines + 1] = table.concat({ "ship", field(name), field(display),
      field(wingName), rel, field(ctype), field(cname) }, "|")
  end

  for _, po in ipairs(validHandles(mn.ParsedShips)) do
    local rel = relationTo(po.Team, pTeam)
    local wing = po:getWing()
    local wingName = ""
    if wing and wing:isValid() then
      wingName = wing.Name
      if not wingsSeen[wingName] then
        wingsSeen[wingName] = true
        lines[#lines + 1] = table.concat({ "wing", field(wingName),
          field(wing.DisplayName), rel }, "|")
      end
    end
    addShip(po.Name, po.DisplayName, wingName, rel, po.ShipClass)

    -- later waves are named on from wave 1: a 4-ship wing's wave 2 is
    -- "<wing> 5".."<wing> 8". Only for ships named "<wing> <n>".
    local n = tonumber(po.Name:match("^" .. wingName:gsub("%p", "%%%0") .. " (%d+)$") or "")
    if wingName ~= "" and n and (wing.NumWaves or 1) > 1 then
      local size = wing.WaveCount or 0
      for wave = 2, wing.NumWaves do
        addShip(wingName .. " " .. (n + (wave - 1) * size), "", wingName, rel, po.ShipClass)
      end
    end
  end
  lines[#lines + 1] = "end"

  -- write the .tmp, then swap it in (rename can't replace an existing file)
  local f = cf.openFile(DOSSIER_TMP, "w", DATA_PATH)
  if not (f and f:isValid()) then log("dossier not written: can't open " .. DOSSIER_TMP) return end
  f:write(table.concat(lines, "\n") .. "\n")
  f:close()
  cf.deleteFile(DOSSIER_FILE, DATA_PATH)
  if not cf.renameFile(DOSSIER_TMP, DOSSIER_FILE, DATA_PATH) then
    log("dossier: rename failed, wrote " .. DOSSIER_FILE .. " directly")
    f = cf.openFile(DOSSIER_FILE, "w", DATA_PATH)
    if not (f and f:isValid()) then log("dossier not written: can't open " .. DOSSIER_FILE) return end
    f:write(table.concat(lines, "\n") .. "\n")
    f:close()
  end
  log("dossier: " .. nShips .. " ship(s) written for " .. mn.getMissionFilename())
end

------------------------------------------------------------------------
-- hooks
------------------------------------------------------------------------
-- Drop queued keys and never leave ADDITIVE mode on outside a mission
-- (the 26.2.0 trap, see pressKey).
local function resetKeys()
  keyQueue    = {}
  lastPressAt = -1
  if keyHeld then releaseKeys() end
  keyHeld     = false
end

engine.addHook("On Mission Start", function()
  nextCheck = 0
  primed    = false
  dossierDone = false
  resetKeys()
  -- pendingDelete is kept: a file left over from last mission still gets deleted
end)

engine.addHook("On Mission End", resetKeys)

engine.addHook("On Frame", function()
  if not mn.isInMission() then return end
  pressQueuedKey()   -- every frame, not just every poll
  local t = mn.getMissionTime()
  if t < nextCheck then return end
  nextCheck = t + CHECK_INTERVAL

  -- once per mission; a failure is logged and not retried
  if not dossierDone then
    dossierDone = true
    local ok, err = pcall(writeDossier)
    if not ok then log("dossier error: " .. tostring(err)) end
  end

  -- targeting first, so "target X" + "attack mytarget" in one poll works
  local okTarget, errTarget = pcall(pollFile, TARGET_FILE, runTargetLines)
  if not okTarget then log(TARGET_FILE .. " error: " .. tostring(errTarget)) end
  local okCommand, errCommand = pcall(pollFile, COMMAND_FILE, runCommandLines)
  if not okCommand then log(COMMAND_FILE .. " error: " .. tostring(errCommand)) end

  -- only leave the "discard leftovers" poll once it ran without errors
  if okTarget and okCommand then primed = true end
end)

log("loaded")
