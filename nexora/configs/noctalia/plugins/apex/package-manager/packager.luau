--!nonstrict
local common = require("./provider.luau")
function onQuery(text)
  common.query(text)
end
function onActivate(id)
  common.activate(id)
end
