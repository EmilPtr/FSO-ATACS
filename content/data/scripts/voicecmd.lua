-- voicecmd.lua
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
--   If there are several lines, the last one wins. The ship must be
--   targetable by hand (see isTargetable).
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
--   Anything invalid does nothing in game: it is only logged
--   ("[voicecmd] ignored ...") and the file is still deleted.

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
local CONFIRM_ON_HUD = true    -- show a message when an order is given
local DELETE_TRIES   = 10      -- delete attempts per poll before waiting for the next poll

local nextCheck = 0
local primed    = false        -- false until the first poll of a mission is done
local dossierDone = false      -- dossier written (or tried) for this mission

-- file name -> number of polls that failed to delete it.
-- A file in here has been handled (run or discarded) and must never be
-- read again; it only gets deleted.
local pendingDelete = {}

-- order word -> { constant, what the target must be }
--   "enemy"    : required, on a different team than the ordered ship
--   "friendly" : required, on the same team as the ordered ship
--   "any"      : required, any ship
--   "form"     : optional, same team; empty = the player
--   "none"     : must be empty
-- Anything that breaks these rules is invalid and does nothing.
local ORDERS = {
  attack  = { ORDER_ATTACK,       "enemy"    },
  disable = { ORDER_DISABLE,      "enemy"    },
  disarm  = { ORDER_DISARM,       "enemy"    },
  guard   = { ORDER_GUARD,        "friendly" },
  evade   = { ORDER_EVADE,        "any"      },
  form    = { ORDER_FORM_ON_WING, "form"     },
  depart  = { ORDER_DEPART,       "none"     },
  still   = { ORDER_STAY_STILL,   "none"     },
}

------------------------------------------------------------------------
-- helpers
------------------------------------------------------------------------
local function log(msg)
  ba.print("[voicecmd] " .. msg .. "\n")
end

local function trim(s)
  return (s or ""):match("^%s*(.-)%s*$")
end

local function sameTeam(a, b)
  return a.Team.Name == b.Team.Name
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
  for _, w in ipairs(validHandles(mn.Wings)) do
    addName(m.wingExact, m.wingLower, w)
  end
  return m
end

local function findShip(m, name)
  return lookup(m.shipExact, m.shipLower, name)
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

-- Checks the whole command first. Returns nil and a reason (do nothing) if
-- anything about it is invalid; otherwise the order, target and ships.
local function planCommand(m, unitName, verb, targetName)
  local spec = ORDERS[verb]
  if not spec then return nil, "unknown order '" .. verb .. "'" end
  local order, rule = spec[1], spec[2]

  local player = m.player
  if not player then return nil, "no player ship" end

  -- target
  local target = nil
  if targetName ~= "" then
    if rule == "none" then return nil, verb .. " takes no target" end
    target = resolveTarget(m, targetName)
    if not target then return nil, "no ship named '" .. targetName .. "'" end
  elseif rule == "form" then
    target = player
  elseif rule ~= "none" then
    return nil, verb .. " needs a target"
  end

  -- ships being ordered: ones the player may command, not the target itself
  local ships = {}
  local units, isAll = resolveUnits(m, unitName)
  for _, s in ipairs(units) do
    if isCommandable(s, player, isAll) and not (target and s.Name == target.Name) then
      ships[#ships + 1] = s
    end
  end
  if #ships == 0 then return nil, "no orderable ship or wing named '" .. unitName .. "'" end

  -- target must make sense for the order
  if target then
    local friendly = sameTeam(target, ships[1])
    if rule == "enemy" and friendly then
      return nil, "won't " .. verb .. " friendly " .. target.Name
    end
    if (rule == "friendly" or rule == "form") and not friendly then
      return nil, "can't " .. verb .. " hostile " .. target.Name
    end
  end

  return { order = order, target = target, ships = ships }
end

local function runCommand(m, line)
  local unitName, verb, targetName = line:match("^([^|]+)|([^|]+)|?(.*)$")
  if not unitName then
    log("ignored '" .. line .. "': not unit|order|target")
    return
  end
  unitName, verb, targetName = trim(unitName), trim(verb):lower(), trim(targetName)

  local plan, why = planCommand(m, unitName, verb, targetName)
  if not plan then
    log("ignored '" .. line .. "': " .. why)
    return
  end

  local given = 0
  for _, ship in ipairs(plan.ships) do
    if orderShip(ship, plan.order, plan.target) then given = given + 1 end
  end

  local desc = unitName .. ": " .. verb .. (plan.target and (" " .. plan.target.Name) or "")
  log(desc .. " (" .. given .. "/" .. #plan.ships .. " ship(s))")
  if CONFIRM_ON_HUD and given > 0 then mn.sendPlainMessage(desc) end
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
local function runTargetLines(lines)
  local name = lines[#lines]   -- newest line wins
  local m = scanMission()
  local player = m.player
  if not player then log("ignored target '" .. name .. "': no player ship") return end
  local ship = findShip(m, name)
  if not ship then log("ignored target '" .. name .. "': no ship by that name") return end
  if not isTargetable(ship, player) then
    log("ignored target '" .. name .. "': " .. ship.Name .. " is not targetable") return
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
  else
    log("ignored target '" .. name .. "': engine refused to target " .. ship.Name)
  end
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
local function relationTo(team, playerTeam)
  if team.Name == playerTeam.Name then return "friendly" end
  if playerTeam:attacks(team) then return "hostile" end
  return "neutral"
end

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
engine.addHook("On Mission Start", function()
  nextCheck = 0
  primed    = false
  dossierDone = false
  -- pendingDelete is kept: a file left over from last mission still gets deleted
end)

engine.addHook("On Frame", function()
  if not mn.isInMission() then return end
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
