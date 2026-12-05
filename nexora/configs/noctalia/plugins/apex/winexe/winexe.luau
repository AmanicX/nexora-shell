--!nonstrict
local pending = {}
local serial = 0

function onQuery(text)
  serial += 1
  local current = serial
  pending = {}
  local query = noctalia.string.trim(text)
  local mode, term = query:match("^(%S+)%s*(.*)$")
  if mode == "add" then
    launcher.setResults(text, {{
      id = "add", title = "Add Windows app",
      subtitle = "Choose an .exe and test it with Wine first",
      glyph = "brand-windows",
    }})
    return
  end
  if mode ~= "remove" then
    launcher.setResults(text, {
      { id = "mode:add", title = "Add Windows app",
        subtitle = "Test an .exe before creating a shortcut", glyph = "brand-windows", query = "add " },
      { id = "mode:remove", title = "Remove Windows app",
        subtitle = "Remove a shortcut created by /winexe", glyph = "trash", query = "remove " },
    })
    return
  end
  launcher.setResults(text, {{ id = "loading", title = "Loading Windows apps…", glyph = "loader" }})
  local started = noctalia.runAsync({
    "python3", noctalia.pluginDir() .. "/backend.py", "--list", term,
  }, function(result)
    if current ~= serial then return end
    if result.exitCode ~= 0 then
      launcher.setResults(text, {{ id = "error", title = "Could not list Windows apps",
        subtitle = result.stderr or "", glyph = "alert-circle" }})
      return
    end
    local ok, rows = pcall(noctalia.json.decode, result.stdout)
    if not ok or type(rows) ~= "table" then
      launcher.setResults(text, {{ id = "error", title = "Invalid app list", glyph = "alert-circle" }})
      return
    end
    local display = {}
    for index, row in ipairs(rows) do
      local key = "remove:" .. index
      pending[key] = { id = row.id, name = row.name }
      table.insert(display, { id = key, title = row.name,
        subtitle = "Remove launcher (keeps .exe and Wine data)", glyph = "trash" })
    end
    if #display == 0 then
      display[1] = { id = "empty", title = "No /winexe apps found", glyph = "search" }
    end
    launcher.setResults(text, display)
  end)
  if not started then
    launcher.setResults(text, {{ id = "error", title = "Could not search apps", glyph = "alert-circle" }})
  end
end

function onActivate(id)
  if id == "mode:add" or id == "mode:remove" then return end
  local args = {
    "python3", noctalia.pluginDir() .. "/window.py",
    noctalia.getColor("primary") or "#D95757",
  }
  if id ~= "add" then
    local selection = pending[id]
    if not selection then return end
    table.insert(args, "remove")
    table.insert(args, selection.id)
    table.insert(args, selection.name)
  end
  local started = noctalia.runAsync(args)
  if not started then
    noctalia.notifyError("Windows app", "Could not open confirmation window")
  end
end
