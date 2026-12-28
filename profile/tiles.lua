--[[
	Makes the tiles of a Waypack with Tilemaker, chapter 3 of the format

	The types of the items are chosen like in Navit's maptool, on which this is based (navit/maptool/osm.c).
	Copyright 2005 - 2026 Navit Team
	This program is free software; you can redistribute it and/or modify it under the terms of the GNU General Public
	License version 2 as published by the Free Software Foundation.
]]--

-- The folder with the tables
local folder = os.getenv("WAYPACK_PROFILE") or "."

-- Areas that are smaller than this at a zoom are left out there, in pixels of the screen
local MIN_AREA = 3
local MIN_BUILDING = 2
-- A whole country has so many small fields that they are only noise on the map
local OVERVIEW = 8
local MIN_AREA_OVERVIEW = 6
-- So short a culvert doesn't count at the lower levels, otherwise a stream would be cut at each road that it flows under
local MIN_CULVERT = 10
local MAX_ZOOM = 14
-- What is higher or has more floors than anything on earth is a mistake
local MAX_HEIGHT = 1000
local MAX_LEVELS = 200
local MAX_SPEED = 200
-- The country of the region, for the signs beside its roads
local COUNTRY = os.getenv("WAYPACK_COUNTRY") or ""
-- Navit uses the next one for the zooms between these. Tiles for each zoom would nearly double the size of the map.
-- They have to be the same as in waypack/tiles.py.
local LEVELS = { 14, 12, 10, 8, 6, 4, 2, 0 }

-- The lines of a table without the comments
local function lines_of(name)
	local ret = {}
	for line in io.lines(folder .. "/" .. name) do
		if line ~= "" and line:sub(1, 1) ~= "#" then table.insert(ret, line) end
	end
	return ret
end

-- The tags with names, in the languages of the region and in the ones of Navit
local function names_in(languages)
	local ret, known = {}, {}
	for language in languages:gmatch("%S+") do
		if not known[language] then table.insert(ret, "name:" .. language) end
		known[language] = true
	end
	return ret
end
local OTHER_NAMES = names_in(os.getenv("WAYPACK_LANGUAGES") or "")
local TOWN_NAMES = names_in((os.getenv("WAYPACK_LANGUAGES") or "") .. " " .. table.concat(lines_of("languages.txt"), " "))

local LAYERS = {
	street = "street", ramp = "street", highway = "street", roundabout = "street", living = "street",
	footway = "street", cycleway = "street", bridleway = "street", path = "street", steps = "street",
	track = "street", hiking = "street", bus = "street",
}

-- What a rule is for says what its items are: lines of rules.txt that begin with n or ? make points
local is_point = {}
for line in io.lines(folder .. "/rules.txt") do
	local item_type = line:match("^[n?] %S+%s+(%S+)$")
	if item_type then is_point[item_type] = true end
end

local function layer_of(name, kind)
	local first = name:match("^[^_]+")
	if name:find("_label") then return "place" end
	if name == "house_number" then return "housenumber" end
	if kind == "point" then return "poi" end
	if kind == "line" then return first == "water" and "waterway" or LAYERS[first] or "line" end
	if name == "poly_building" then return "building" end
	if name:find("^poly_water") or name == "poly_reservoir" or name == "poly_basin" then return "water" end
	return "area"
end

-- levels.txt is what the format promises: the first level of each type, and the first one with its name
local types = {}
for line in io.lines(folder .. "/levels.txt") do
	local name, level, name_level = line:match("^([%w_]+) (%d+) (%S+)$")
	if name then
		local is_place = name:find("_label") ~= nil
		local kind = name:find("^poly_") and "area" or (is_point[name] or is_place) and "point" or "line"
		types[name] = {
			name = name, kind = kind, layer = layer_of(name, kind),
			zoom = tonumber(level), name_zoom = tonumber(name_level), is_border = name:find("^border_") ~= nil,
		}
	end
end

-- A list of rules for each key. The other tags of a rule are only looked at if there is this one.
local rules = { n = {}, w = {}, p = {} }
local function add_rule(list, tags, item_type)
	local rule = { tags = tags, type = types[item_type] or error("levels.txt doesn't have " .. item_type) }
	if not list[tags[1].key] then list[tags[1].key] = {} end
	table.insert(list[tags[1].key], rule)
end
for line in io.lines(folder .. "/rules.txt") do
	local what, condition, item_type = line:match("^([nw?]) (%S+)%s+(%S+)$")
	if what then
		local tags = {}
		for key, value in condition:gmatch("([^,=]+)=([^,]+)") do
			table.insert(tags, { key = key, value = value, any = value == "*" })
		end
		if what == "w" then
			add_rule(rules.w, tags, item_type)
		else
			add_rule(rules.n, tags, item_type)
			if what == "?" then add_rule(rules.p, tags, item_type) end
		end
	end
end

-- networks.txt has the kinds of road numbers of each country
local networks = {}
for _, line in ipairs(lines_of("networks.txt")) do
	local country, classes, number, network = line:match("^(%u%u) (%S+)%s+(%S+)%s+(%S+)$")
	if not country then error("networks.txt has a wrong line: " .. line) end
	if country == COUNTRY then
		local rule = { number = "^" .. number:gsub("%p", "%%%0"):gsub("%%#", "%%d+") .. "$", network = network }
		for class in classes:gmatch("[^,]+") do
			rule[class] = true
		end
		table.insert(networks, rule)
	end
end

-- buildings.txt has what a kind of building says about its height
local buildings = {}
for _, line in ipairs(lines_of("buildings.txt")) do
	local class, values = line:match("^(%S+)%s+(.+)$")
	for value in values:gmatch("%S+") do
		buildings[value] = class
	end
end

-- What alerts.py has found out about cameras, school zones and light rails: {n123 = { direction = "270" }}
local facts = {}
for line in io.lines(os.getenv("WAYPACK_ALERTS") or error("WAYPACK_ALERTS has to be the file of alerts.py")) do
	local object, name, value = line:match("^([nw]%d+)\t(%S+)\t(.+)$")
	if not object then error("the file of alerts.py has a wrong line: " .. line) end
	if not facts[object] then facts[object] = {} end
	facts[object][name] = value
end

local function keys_of(...)
	local found, ret = {}, {}
	for _, list in ipairs({ ... }) do
		for key in pairs(list) do
			if not found[key] then table.insert(ret, key) end
			found[key] = true
		end
	end
	return ret
end
node_keys = keys_of(rules.n)
way_keys = keys_of(rules.w, rules.p)

local function find(key)
	local value = Find(key)
	if value == "yes" or value == "true" then return "1" end
	if value == "no" or value == "false" then return "0" end
	return (value:gsub("%s", "_"))
end

-- The types of the rules that fit best
local function matches(list)
	local values, best, ret = {}, 0, {}
	local function value_of(key)
		if values[key] == nil then values[key] = find(key) end
		return values[key]
	end
	for key, candidates in pairs(list) do
		if value_of(key) ~= "" and not (key == "building" and value_of(key) == "0") then
			for _, rule in ipairs(candidates) do
				local score = 0
				for _, tag in ipairs(rule.tags) do
					local value = value_of(tag.key)
					if value == "" or not (tag.any or value == tag.value) then
						score = -1
						break
					end
					score = score + (tag.any and 2 or 4)
				end
				if score > best then
					best = score
					ret = {}
				end
				if score > 0 and score == best and rule.type then ret[rule.type.name] = rule.type end
			end
		end
	end
	return ret
end

local function text(key, value)
	if value ~= "" then Attribute(key, value) end
end

-- The layer of Tilemaker for a level. All of them are written into the same layer of the map.
local function layer_at(item, level)
	return level == MAX_ZOOM and item.layer or item.layer .. level
end

-- A number without a sign. Mappers also write a comma instead of the point, but three digits behind it can mean thousands.
local function number_of(value)
	if value:find("^%d+,%d%d?$") then value = value:gsub(",", ".") end
	return value:find("^%d*%.?%d+$") and tonumber(value) or nil
end

local UNITS = {
	[""] = 1, m = 1, meter = 1, meters = 1, metre = 1, metres = 1, cm = 0.01,
	ft = 0.3048, feet = 0.3048, foot = 0.3048, ["'"] = 0.3048,
}

-- A height in meters. What can't be understood or can't be true is left out, a guess would look like a fact.
local function meters(value)
	local feet, inches = value:match("^%s*(%d+)'%s*(%d+)\"?%s*$")
	local number, unit = value:match("^%s*([%d.,]+)%s*([%a']*)%s*$")
	local ret
	if feet then
		ret = tonumber(feet) * 0.3048 + tonumber(inches) * 0.0254
	elseif number and UNITS[unit] and number_of(number) then
		ret = number_of(number) * UNITS[unit]
	end
	ret = ret and math.floor(ret * 10 + 0.5) / 10
	return ret and ret > 0 and ret <= MAX_HEIGHT and ret or nil
end

local function floors(value)
	local ret = number_of(value)
	return ret and ret > 0 and ret <= MAX_LEVELS and ret or nil
end

-- A speed in km/h, which mph are converted to
local function speed(value)
	local number, unit = value:match("^%s*([%d.]+)%s*(.-)%s*$")
	number = number and number_of(number)
	if not number or not (unit == "" or unit == "km/h" or unit == "mph") then return nil end
	number = math.floor(number * (unit == "mph" and 1.609344 or 1) + 0.5)
	return number > 0 and number <= MAX_SPEED and number or nil
end

local function write_name(item, level)
	if not item.name_zoom or level < item.name_zoom then return end
	local name, place = Find("name"), Find("place")
	text("name", name)
	for _, key in ipairs((place == "city" or place == "town") and TOWN_NAMES or OTHER_NAMES) do
		local other = Find(key)
		if other ~= name then text(key, other) end
	end
end

-- How long something is on the screen. One pixel is a unit of the map at zoom 14, which is 0.62 m in Wales.
local function pixels(meters, level)
	return meters * 1.6 / 2 ^ (MAX_ZOOM - level)
end

-- Whether an area is large enough for a level
local function is_visible(size, level, building)
	if level == MAX_ZOOM then return true end
	return pixels(math.sqrt(size), level) >= (building and MIN_BUILDING or level <= OVERVIEW and MIN_AREA_OVERVIEW or MIN_AREA)
end

-- What the relations of a way say about it: the highest border, and the networks of the routes by their numbers.
-- Borders on water are left out, like the one that goes around an island in the sea. An area that belongs to a country
-- isn't its border, only ways are.
local function read_relations()
	local border, routes = nil, {}
	while true do
		local relation = NextRelation()
		if not relation then break end
		if FindInRelation("boundary") == "administrative" then
			if FindInRelation("admin_level") == "2" then
				border = "border_country"
			else
				border = border or "border_state"
			end
		else
			-- Two routes with the same number and different networks: nobody knows which of them the road is
			local number, network = FindInRelation("ref"):gsub("%s", ""), FindInRelation("network")
			routes[number] = (routes[number] or network) == network and network or ""
		end
	end
	if border and (OsmType() ~= "way" or find("maritime") == "1" or Find("natural") == "coastline") then border = nil end
	return types[border], routes
end

-- The kind of a road number, see networks.txt
local function network_of(number, routes)
	number = number:gsub("%s", "")
	local class = Find("highway")
	for _, rule in ipairs(networks) do
		if rule[class] and number:find(rule.number) then return rule.network end
	end
	return routes[number] or ""
end

-- The numbers of a road, and the network of each one in the same order. It is empty where nobody knows it.
local function read_numbers(routes)
	local numbers, found, known = {}, {}, {}
	local function add(tag, needs_network)
		for number in Find(tag):gmatch("[^;]+") do
			number = number:match("^%s*(.-)%s*$")
			local network = network_of(number, routes)
			if number ~= "" and not known[number] and (network ~= "" or not needs_network) then
				known[number] = true
				table.insert(numbers, number)
				table.insert(found, network)
			end
		end
	end
	add("ref", false)
	add("int_ref", true)
	local list = table.concat(found, ";")
	return table.concat(numbers, ";"), list:find("[^;]") and list or ""
end

-- Whether a level crossing has barriers or gates. Nearly everybody uses crossing:barrier for it.
local function barrier()
	local value, gate = Find("crossing:barrier"):lower(), Find("barrier")
	local has_gate = gate == "gate" or gate == "lift_gate" or gate == "swing_gate"
	-- if the two tags contradict each other nobody knows it
	if value == "no" or value == "none" then return has_gate and "" or "no" end
	if value == "" then
		if has_gate then return "yes" end
		value = Find("level_crossing"):lower()
	end
	for _, word in ipairs({ "yes", "full", "half", "gate", "barrier", "separate" }) do
		if value:find(word, 1, true) then return "yes" end
	end
	return ""
end

-- What only a few points, streets and railways have, so that a driver can be told about them in time
local function write_alerts(item)
	local known = facts[OsmType():sub(1, 1) .. Id()] or {}
	if item.name == "poi_level_crossing" then
		text("barrier", barrier())
	elseif item.name == "tec_common" then
		local limit, direction = tonumber(known.maxspeed), tonumber(known.direction)
		if limit then AttributeNumeric("maxspeed", limit) end
		if direction then AttributeNumeric("direction", direction) end
		text("enforcement", known.enforcement or "")
	elseif item.layer == "street" then
		text("hazard", known.hazard or "")
		text("hours", known.hours or "")
	elseif item.name:find("^rail") then
		local service = Find("service")
		if service == "yard" or service == "siding" then Attribute("service", service) end
		if item.name == "rail_light" and known.tram then AttributeBoolean("tram", true) end
	end
end

local function write_street(level, ref, network)
	if level >= 10 then
		text("ref", ref)
		text("network", network)
	end
	if level < MAX_ZOOM then return end
	local oneway, junction = find("oneway"), Find("junction")
	if oneway == "1" then
		AttributeNumeric("oneway", 1)
	elseif oneway == "-1" then
		AttributeNumeric("oneway", -1)
	end
	if junction == "roundabout" or junction == "circular" then AttributeBoolean("roundabout", true) end
	if find("toll") == "1" then AttributeBoolean("toll", true) end
	local lanes, limit = tonumber(Find("lanes"):match("^%d+$")), speed(Find("maxspeed"))
	if lanes and lanes >= 1 and lanes < 20 then AttributeNumeric("lanes", lanes) end
	if limit then AttributeNumeric("maxspeed", limit) end
end

-- The format goes from -5 to 5. Large stations have a few more floors, for them the lowest or highest layer is nearer to
-- the truth than none, which would mean the ground.
local function write_layer()
	local layer = tonumber(Find("layer"):match("^[+-]?%d+$"))
	if layer and layer ~= 0 and math.abs(layer) < 20 then
		AttributeNumeric("layer", math.max(-5, math.min(5, layer)))
	end
end

-- For water, tunnel=culvert is even more common than tunnel=yes
local function is_underground(item, level)
	local tunnel = find("tunnel")
	if item.layer ~= "waterway" then return tunnel == "1" end
	if tunnel ~= "1" and tunnel ~= "culvert" and tunnel ~= "flooded" then return false end
	return level == MAX_ZOOM or pixels(Length(), level) >= MIN_CULVERT
end

-- What is above or below other things
local function write_height(item, level)
	-- it is drawn in another way at all levels
	if is_underground(item, level) then AttributeBoolean("tunnel", true) end
	if level < MAX_ZOOM then return end
	local bridge = find("bridge")
	if bridge ~= "" and bridge ~= "0" then AttributeBoolean("bridge", true) end
	write_layer()
end

local function write_building()
	-- the lower end only if it is below the upper one, otherwise one of them is wrong
	local function write_range(top, top_value, bottom, bottom_value)
		if top_value then AttributeNumeric(top, top_value) end
		if bottom_value and not (top_value and bottom_value >= top_value) then AttributeNumeric(bottom, bottom_value) end
	end
	write_range("height", meters(Find("height")), "min_height", meters(Find("min_height")))
	write_range("levels", floors(Find("building:levels")), "min_level", floors(Find("building:min_level")))
	text("building", buildings[Find("building")] or "")
	write_layer()
end

local function write_point(item, add_layer)
	for _, level in ipairs(LEVELS) do
		if level < item.zoom then break end
		add_layer(layer_at(item, level))
		Attribute("type", item.name)
		if item.name == "house_number" then
			text("housenumber", Find("addr:housenumber"))
			-- Navit shows it instead of the number
			text("name", Find("name"))
		else
			write_name(item, level)
			if level == MAX_ZOOM then write_alerts(item) end
		end
	end
end

-- maptool puts the number of inhabitants into the type of a town
local function town_type(item)
	local kind = item.name:match("^(%a+_label)")
	local population = tonumber(Find("population"))
	if item.layer ~= "place" or not kind or not population then return item end
	local step = "0e0"
	for digits = 0, 7 do
		for _, first in ipairs({ 1, 2, 5 }) do
			local limit = first * 10 ^ digits
			if population >= limit and limit <= 1e7 then step = first .. "e" .. digits end
		end
	end
	return types[kind .. "_" .. step] or item
end

function node_function()
	for _, item in pairs(matches(rules.n)) do
		write_point(town_type(item), function(layer) Layer(layer, false) end)
	end
end

-- The borders, and for countries without rules in networks.txt the numbered routes
function relation_scan_function()
	if Find("boundary") == "administrative" then
		if Find("admin_level"):find("^[234]$") then Accept() end
	elseif #networks == 0 and Find("route") == "road" and Find("ref") ~= "" and Find("network"):find("^[^;]+$") then
		Accept()
	end
end

function way_function()
	local closed = IsClosed()
	local border, routes = read_relations()
	local items = matches(rules.w)
	if border then items[border.name] = border end
	-- A garage in a car park or a museum in a ruin is a building as well, although another rule fits better to it
	if closed and Find("building") ~= "" and find("building") ~= "0" then items.poly_building = types.poly_building end
	for _, item in pairs(items) do
		if item.kind == "line" and not (item.is_border and find("maritime") == "1") then
			local ref, network
			if item.layer == "street" then ref, network = read_numbers(routes) end
			for _, level in ipairs(LEVELS) do
				if level < item.zoom then break end
				Layer(layer_at(item, level), false)
				Attribute("type", item.name)
				write_name(item, level)
				if ref then write_street(level, ref, network) end
				write_height(item, level)
				if level == MAX_ZOOM then write_alerts(item) end
			end
		elseif item.kind == "area" and closed then
			local building = item.name == "poly_building"
			local size = Area()
			for _, level in ipairs(LEVELS) do
				if level < item.zoom or not is_visible(size, level, building) then break end
				Layer(layer_at(item, level), true)
				Attribute("type", item.name)
				if not building then
					write_name(item, level)
				elseif level == MAX_ZOOM then
					write_building()
				end
			end
		end
	end
	if closed then
		for _, item in pairs(matches(rules.p)) do
			if item.kind == "point" then
				write_point(item, function(layer) LayerAsCentroid(layer) end)
			end
		end
	end
end

-- The sea comes from a file with areas that sea.py has made
function attribute_function(attributes, layer)
	return { type = "poly_water_tiled" }
end
