--!nonstrict
local M = {}
local categories = {
  install = {
    { id = "repo", title = "Official packages", subtitle = "Search pacman repositories", glyph = "package" },
    { id = "aur", title = "AUR packages", subtitle = "Search the AUR with paru or yay", glyph = "package-import" },
    { id = "tui", title = "Terminal apps", subtitle = "Browse curated TUI packages", glyph = "terminal" },
    { id = "web", title = "Web app", subtitle = "Create a desktop launcher for a website", glyph = "world" },
    { id = "winexe", title = "Windows app", subtitle = "Test an .exe with Wine before adding it", glyph = "brand-windows" },
  },
  remove = {
    { id = "packages", title = "Packages", subtitle = "All installed packages, including AUR", glyph = "package-export" },
    { id = "tui", title = "Installed terminal apps", subtitle = "Installed curated TUI packages", glyph = "terminal" },
    { id = "web", title = "Installed web apps", subtitle = "Web apps made by this plugin", glyph = "world" },
    { id = "winexe", title = "Windows apps", subtitle = "Remove registered shortcuts; keep .exe and Wine data", glyph = "brand-windows" },
  },
}
local pending = {}
local serial = 0

local function codeDir()
  return noctalia.pluginDir() .. "/backend.py"
end
local function winexeDir()
  return noctalia.pluginDir() .. "/../winexe/"
end

local function setRows(text, rows)
  launcher.setResults(text, rows)
end

function M.query(text, legacyText)
  serial += 1
  local thisSerial = serial
  pending = {}
  local legacy = legacyText ~= nil
  local oldMode = text
  if legacy then text = legacyText end
  local query = noctalia.string.trim(text)
  local mode, rest = query:match("^(%S+)%s*(.*)$")
  if legacy then
    mode = oldMode
    rest = query
  end
  if not categories[mode] then
    setRows(text, {
      { id = "mode:install", title = "Install", subtitle = "Packages, terminal, web, and Windows apps",
        glyph = "package-import", query = "install " },
      { id = "mode:remove", title = "Remove", subtitle = "Installed apps and AUR packages",
        glyph = "package-export", query = "remove " },
    })
    return
  end
  local category, term = rest:match("^(%S+)%s*(.*)$")
  local found = false
  for _, item in ipairs(categories[mode]) do
    if item.id == category then found = true end
  end
  if not found then
    -- A bare name after the prefix searches the main package source directly.
    if #rest >= 2 then
      category = mode == "install" and "repo" or "packages"
      term = rest
      found = true
    end
  end
  if not found then
    local rows = {}
    for _, item in ipairs(categories[mode]) do
      table.insert(rows, {
        id = "category:" .. item.id, title = item.title,
        subtitle = item.subtitle, glyph = item.glyph,
        -- Launcher retains the active prefix when a result drills in.
        query = (legacy and "" or mode .. " ") .. item.id .. " ",
      })
    end
    setRows(text, rows)
    return
  end
  if category == "web" and mode == "install" then
    setRows(text, {{
      id = "create:web", title = "Create web app",
      subtitle = "Enter name and HTTPS URL in the confirmation panel", glyph = "world",
    }})
    return
  end
  if category == "winexe" then
    if mode == "install" then
      setRows(text, {{ id = "create:winexe", title = "Add Windows app",
        subtitle = "Choose an .exe and test it with Wine first", glyph = "brand-windows" }})
      return
    end
    setRows(text, {{ id = "loading", title = "Loading Windows apps…", glyph = "loader" }})
    local started = noctalia.runAsync({ "python3", winexeDir() .. "backend.py", "--list", term }, function(result)
      if thisSerial ~= serial then return end
      if result.exitCode ~= 0 then
        setRows(text, {{ id = "error", title = "Could not list Windows apps",
          subtitle = result.stderr or "", glyph = "alert-circle" }})
        return
      end
      local ok, rows = pcall(noctalia.json.decode, result.stdout)
      if not ok or type(rows) ~= "table" then
        setRows(text, {{ id = "error", title = "Invalid app list", glyph = "alert-circle" }})
        return
      end
      local display = {}
      for index, row in ipairs(rows) do
        local key = "winexe:" .. index
        pending[key] = { mode = "remove", category = "winexe",
          identifier = row.id, name = row.name }
        table.insert(display, { id = key, title = row.name,
          subtitle = "Remove launcher (keeps .exe and Wine data)", glyph = "brand-windows" })
      end
      if #display == 0 then display[1] = { id = "empty", title = "No Windows apps found", glyph = "search" } end
      setRows(text, display)
    end)
    if not started then
      setRows(text, {{ id = "error", title = "Could not search apps", glyph = "alert-circle" }})
    end
    return
  end
  if category == "aur" and mode == "install" and #term < 2 then
    setRows(text, {{ id = "hint", title = "Type at least 2 characters",
      subtitle = "Search " .. category .. " packages", glyph = "search" }})
    return
  end

  setRows(text, {{ id = "loading", title = "Searching…", glyph = "loader" }})
  local started = noctalia.runAsync({ "python3", codeDir(), "search", mode, category, term }, function(result)
    if thisSerial ~= serial then return end
    if result.exitCode ~= 0 then
      setRows(text, {{ id = "error", title = "Search failed",
        subtitle = result.stderr or "", glyph = "alert-circle" }})
      return
    end
    local ok, rows = pcall(noctalia.json.decode, result.stdout)
    if not ok or type(rows) ~= "table" then
      setRows(text, {{ id = "error", title = "Invalid search response", glyph = "alert-circle" }})
      return
    end
    local display = {}
    for index, row in ipairs(rows) do
      local id = "item:" .. index
      pending[id] = { mode = mode, category = category, name = row.name,
        subtitle = row.subtitle }
      local glyph = "package"
      if category == "tui" then glyph = "terminal" end
      if category == "web" then glyph = "world" end
      table.insert(display, { id = id, title = row.name,
        subtitle = row.subtitle, glyph = glyph })
    end
    if #display == 0 then
      display[1] = { id = "empty", title = "No results", glyph = "search" }
    end
    setRows(text, display)
  end)
  if not started then
    setRows(text, {{ id = "error", title = "Could not start search", glyph = "alert-circle" }})
  end
end

function M.activate(id, legacyId)
  if legacyId then id = legacyId end
  local selected = pending[id]
  if id == "create:web" then
    selected = { mode = "install", category = "web", name = "", subtitle = "" }
  end
  if id == "create:winexe" or (selected and selected.category == "winexe") then
    local args = { "python3", winexeDir() .. "window.py",
      noctalia.getColor("primary") or "#D95757" }
    if id ~= "create:winexe" then
      table.insert(args, "remove")
      table.insert(args, selected.identifier)
      table.insert(args, selected.name)
    end
    if not noctalia.runAsync(args) then
      noctalia.notifyError("Windows app", "Could not open confirmation window")
    end
    return
  end
  if selected then
    local dir = noctalia.pluginDataDir()
    local payload = noctalia.json.encode(selected)
    if not dir or not payload then
      noctalia.notifyError("Package manager", "Could not open installer window")
      return
    end
    local started = noctalia.runAsync({
      "python3", noctalia.pluginDir() .. "/installer_window.py",
      payload, dir,
      noctalia.getConfig("enable_changes") == true and "true" or "false",
      noctalia.getColor("primary") or "#D95757",
      "#0B0E13",
      noctalia.getColor("on_surface") or "#FFFFFF",
    })
    if not started then
      noctalia.notifyError("Package manager", "Could not start installer window")
    end
  end
end

return M
