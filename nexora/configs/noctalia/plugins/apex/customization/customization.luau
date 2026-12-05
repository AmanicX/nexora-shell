--!nonstrict
local selected = {}
local serial = 0
local area = ""
local action = ""

local function sibling(name)
  return noctalia.pluginDir() .. "/../" .. name .. "/"
end

function onQuery(text)
  serial += 1
  local current = serial
  selected = {}
  local query = noctalia.string.trim(text)
  local choice, rest = query:match("^(%S+)%s*(.*)$")
  if choice ~= "greeter" and choice ~= "terminal" then
    launcher.setResults(text, {
      { id = "category:greeter", title = "Greeter", subtitle = "Preview or choose the login screen",
        glyph = "palette", query = "greeter " },
      { id = "category:terminal", title = "Terminal", subtitle = "Browse Oh My Posh prompt themes",
        glyph = "terminal", query = "terminal " },
    })
    return
  end
  local mode, filter = rest:match("^(%S+)%s*(.*)$")
  if choice == "greeter" and mode ~= "view" and mode ~= "select" then
    launcher.setResults(text, {
      { id = "greeter:view", title = "Preview greeter themes",
        subtitle = "See SilentSDDM presets without applying", glyph = "eye", query = "greeter view " },
      { id = "greeter:select", title = "Choose greeter theme",
        subtitle = "Preview first, then confirm any change", glyph = "palette", query = "greeter select " },
    })
    return
  end
  if choice == "terminal" and mode ~= "preview" and mode ~= "select" then
    launcher.setResults(text, {
      { id = "terminal:preview", title = "Preview terminal themes",
        subtitle = "Show the prompt in Kitty without changing it", glyph = "eye", query = "terminal preview " },
      { id = "terminal:select", title = "Choose terminal theme",
        subtitle = "Preview in Kitty, then apply for new Zsh sessions", glyph = "terminal", query = "terminal select " },
    })
    return
  end
  area, action = choice, mode
  filter = noctalia.string.trim(filter):lower()
  local backend = choice == "greeter" and sibling("greeter") .. "backend.py"
    or noctalia.pluginDir() .. "/terminal_theme.py"
  launcher.setResults(text, {{ id = "loading", title = "Loading themes…", glyph = "loader" }})
  local started = noctalia.runAsync({ "python3", backend, "list" }, function(result)
    if current ~= serial then return end
    if result.exitCode ~= 0 then
      launcher.setResults(text, {{ id = "error", title = "Could not list themes",
        subtitle = result.stderr or "", glyph = "alert-circle" }})
      return
    end
    local ok, rows = pcall(noctalia.json.decode, result.stdout)
    if not ok or type(rows) ~= "table" then
      launcher.setResults(text, {{ id = "error", title = "Invalid theme list", glyph = "alert-circle" }})
      return
    end
    local display = {}
    for _, row in ipairs(rows) do
      if row.name:lower():find(filter, 1, true) then
        selected[row.name] = true
        table.insert(display, { id = row.name, title = row.title,
          subtitle = row.subtitle, glyph = choice == "greeter" and "palette" or "terminal" })
      end
    end
    if #display == 0 then display[1] = { id = "empty", title = "No themes found", glyph = "search" } end
    launcher.setResults(text, display)
  end)
  if not started then
    launcher.setResults(text, {{ id = "error", title = "Could not start theme search",
      glyph = "alert-circle" }})
  end
end

function onActivate(id)
  if not selected[id] then return end
  if area == "greeter" then
    if action == "select" then
      if not noctalia.runAsync({ "python3", sibling("greeter") .. "select_window.py", id }) then
        noctalia.notifyError("Greeter", "Could not open confirmation window")
      end
    else
      noctalia.runAsync({ "python3", sibling("greeter") .. "backend.py", "preview", id }, function(result)
        if result.exitCode ~= 0 then
          noctalia.notifyError("Greeter preview", result.stderr or "Preview failed")
        end
      end)
    end
    return
  end
  local args = action == "select"
    and { "python3", noctalia.pluginDir() .. "/terminal_select.py", id }
    or { "kitty", "-e", "python3", noctalia.pluginDir() .. "/terminal_theme.py", "preview", id }
  if not noctalia.runAsync(args) then
    noctalia.notifyError("Terminal theme", "Could not open theme preview")
  end
end
