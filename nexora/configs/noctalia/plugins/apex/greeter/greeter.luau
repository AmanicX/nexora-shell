--!nonstrict
local selected = {}
local serial = 0
local mode = "view"

function onQuery(text)
  serial += 1
  local current = serial
  selected = {}
  local query = noctalia.string.trim(text)
  local action, filter = query:match("^(%S+)%s*(.*)$")
  if action ~= "view" and action ~= "select" then
    launcher.setResults(text, {{
      id = "view", title = "Preview themes",
      subtitle = "View SilentSDDM presets without applying them",
      glyph = "eye", query = "view ",
    }, {
      id = "select", title = "Select a theme",
      subtitle = "Choose a preset, then confirm wallpaper and optional colors",
      glyph = "palette", query = "select ",
    }})
    return
  end
  mode = action
  filter = noctalia.string.trim(filter):lower()
  local started = noctalia.runAsync({
    "python3", noctalia.pluginDir() .. "/backend.py", "list",
  }, function(result)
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
        table.insert(display, {
          id = row.name, title = row.title, subtitle = row.subtitle, glyph = "palette",
        })
      end
    end
    if #display == 0 then
      display[1] = { id = "empty", title = "No themes found", glyph = "search" }
    end
    launcher.setResults(text, display)
  end)
  if not started then
    launcher.setResults(text, {{ id = "error", title = "Could not start theme search", glyph = "alert-circle" }})
  end
end

function onActivate(id)
  if not selected[id] then return end
  if mode == "select" then
    local started = noctalia.runAsync({
      "python3", noctalia.pluginDir() .. "/select_window.py", id,
    })
    if not started then
      noctalia.notifyError("Greeter selection", "Could not open confirmation window")
    end
    return
  end
  noctalia.runAsync({
    "python3", noctalia.pluginDir() .. "/backend.py", "preview", id,
  }, function(result)
    if result.exitCode ~= 0 then
      noctalia.notifyError("Greeter preview", result.stderr or "Preview failed")
    end
  end)
end
