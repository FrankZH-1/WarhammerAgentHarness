local namespace = "tabletop-arena/v1"
local componentTag = "Arena Bridge Test"
local objects = {}
local cameraModes = {}
local board, session, version, lastShot
local busy = false
local sceneProtocol = 2
local ownersById, boardLines = {}, {}
local overlayVisible = false
local decision, selectedUnit, destination
local actionSent = false
local worldScale = 0.4
local surface = 1.05
local colors = {
    red = {1.0, 0.36, 0.36},
    blue = {0.31, 0.60, 1.0},
    neutral = {0.83, 0.72, 0.39},
    terrain = {0.48, 0.39, 0.29},
    noStop = {0.92, 0.43, 0.25},
    border = {0.88, 0.85, 0.70},
}

function onLoad()
    for _, object in ipairs(getObjectsWithTag(componentTag)) do
        objects[object.getGMNotes()] = object
    end
end

local function world(x, y, height)
    return {(x - board.width / 2) * worldScale, height,
            (y - board.height / 2) * worldScale}
end

local function find(key)
    local object = objects[key]
    if object and not object.isDestroyed() then return object end
    return nil
end

local function piece(key, kind, position, scale, name, color)
    local object = find(key)
    if not object then
        object = assert(spawnObject({
            type = kind, position = position, scale = scale, sound = false,
            snap_to_grid = false,
        }), "Failed to spawn " .. key)
        object.addTag(componentTag)
        object.setGMNotes(key)
        objects[key] = object
    else
        object.setPosition(position)
        object.setScale(scale)
    end
    object.setLock(true)
    object.setName(name)
    object.setColorTint(color)
    return object
end

local function closeLine(lines, points, color, height, thickness)
    local vertices = {}
    for _, point in ipairs(points) do
        table.insert(vertices, world(point[1], point[2], height))
    end
    table.insert(vertices, vertices[1])
    table.insert(lines, {points = vertices, color = color, thickness = thickness})
end

local function drawBoard(owners)
    local lines = {}
    closeLine(lines, {{0, 0}, {board.width, 0}, {board.width, board.height}, {0, board.height}},
        colors.border, surface, 0.075)
    for _, terrain in ipairs(board.terrain) do
        local color = terrain.no_stop and colors.noStop or colors.terrain
        closeLine(lines, terrain.vertices, color, surface + (terrain.height or 0) * worldScale, 0.10)
    end
    for _, point in ipairs(board.objectives) do
        local ring = {}
        for step = 0, 39 do
            local angle = step * 2 * math.pi / 40
            table.insert(ring, {
                point.center[1] + point.radius * math.cos(angle),
                point.center[2] + point.radius * math.sin(angle),
            })
        end
        closeLine(lines, ring, colors[owners[point.id]] or colors.neutral, surface, 0.065)
    end
    boardLines = lines
    overlayVisible = false
    Global.setVectorLines(lines)
end

local function placeBoard()
    local visible = {}
    local function place(key, ...)
        visible[key] = true
        return piece(key, ...)
    end
    local anchors = {
        {"origin", 0, 0, "原点"}, {"x", board.width, 0, "X轴"}, {"y", 0, board.height, "Y轴"},
    }
    for _, anchor in ipairs(anchors) do
        place("anchor/" .. anchor[1], "BlockSquare", world(anchor[2], anchor[3], surface + 0.16),
            {0.25, 0.25, 0.25}, "坐标锚点 " .. anchor[4], colors.border)
    end
    for i, terrain in ipairs(board.terrain) do
        local centerY, height = surface + 0.22, 0.48
        if type(terrain.height) == "number" then
            height = terrain.height * worldScale
            centerY = surface + height / 2
        end
        for j, block in ipairs(terrain.blocks) do
            local x0, y0, x1, y1 = block[1], block[2], block[3], block[4]
            place("terrain/" .. i .. "/" .. j, "BlockSquare",
                world((x0 + x1) / 2, (y0 + y1) / 2, centerY),
                {(x1 - x0) * worldScale, height, (y1 - y0) * worldScale},
                terrain.name, terrain.no_stop and colors.noStop or colors.terrain)
        end
    end
    for _, point in ipairs(board.objectives) do
        place("objective/" .. point.id, "Checker_white",
            world(point.center[1], point.center[2], surface + 0.05),
            {0.6, 0.45, 0.6}, point.id, colors.neutral)
    end
    local trayNames = {red = "红方阵亡区", blue = "蓝方阵亡区"}
    for side, tray in pairs(board.trays or {}) do
        place("grave/" .. side, "BlockSquare", world(tray.center[1], tray.center[2], surface - .11),
            {tray.width * worldScale, .18, tray.depth * worldScale}, trayNames[side] or (side .. " 阵亡区"), colors[side])
    end
    for key, object in pairs(objects) do
        if not visible[key] and not string.match(key, "^unit/") and not string.match(key, "^model/") then
            if not object.isDestroyed() then object.destruct() end
            objects[key] = nil
        end
    end
end

local function playerKey(player)
    local id = player.steam_id
    if id and id ~= "" and id ~= "0" then return id end
    return player.color
end

local function showCamera(player, shot)
    if not shot then return end
    player.lookAt(shot)
end

local function direct(shot)
    lastShot = shot
    local count = 0
    for _, player in ipairs(Player.getPlayers()) do
        local mode = cameraModes[playerKey(player)]
        if mode == "follow" or (mode == nil and player.host) then
            showCamera(player, shot)
            count = count + 1
        end
    end
    return count
end

local function overview()
    return {position = {0, surface, 0}, pitch = 88, yaw = 0,
            distance = board and math.max(board.width, board.height) * worldScale * 1.30 or 32}
end

function followCamera(player)
    cameraModes[playerKey(player)] = "follow"
    showCamera(player, lastShot or overview())
end

function freeCamera(player)
    cameraModes[playerKey(player)] = "free"
end

function overviewCamera(player)
    cameraModes[playerKey(player)] = "overview"
    showCamera(player, overview())
end

local function sendPlaybackControl(player, control)
    if not (player and player.host) then return end
    control.session = session or ""
    control.source = "host"
    sendExternalMessage({namespace = namespace, operation = "playback_control", body = JSON.encode(control)})
end

function togglePause(player)
    sendPlaybackControl(player, {action = "toggle_pause"})
end

function stepPlayback(player)
    sendPlaybackControl(player, {action = "step"})
end

function slowerPlayback(player)
    sendPlaybackControl(player, {action = "slower"})
end

function fasterPlayback(player)
    sendPlaybackControl(player, {action = "faster"})
end

local function clearDecision()
    decision, selectedUnit, destination = nil, nil, nil
    actionSent = false
    UI.setAttribute("arena_actions", "active", "false")
end

local function showDecision(window)
    if decision and decision.window_id == window.window_id
        and decision.feedback == window.feedback and not actionSent then return end
    decision = window
    selectedUnit, destination = nil, nil
    actionSent = false
    for index = 1, 9 do
        local button = "arena_choice_" .. index
        local label = window.labels[index]
        UI.setAttribute(button, "active", label and "true" or "false")
        if label then UI.setAttribute(button, "text", label) end
    end
    local sideNames = {red = "红方", blue = "蓝方"}
    local hint = #window.movable > 0 and "自定义移动：Tab 标记己方单位，再标记落点。" or ""
    if window.feedback ~= "" then hint = string.sub(window.feedback, 1, 135) end
    UI.setAttribute("arena_window", "text", (sideNames[window.side] or string.upper(window.side)) .. " - 请选择行动")
    UI.setAttribute("arena_selection", "text", hint)
    UI.setAttribute("arena_custom_move", "active", #window.movable > 0 and "true" or "false")
    UI.setAttribute("arena_actions", "active", "true")
end

local function sendAction(player, action)
    if not (decision and player and player.host and not actionSent) then return end
    action.session = session
    action.window_id = decision.window_id
    action.state_version = decision.state_version
    action.side = decision.side
    action.source = "host"
    sendExternalMessage({namespace = namespace, operation = "player_action", body = JSON.encode(action)})
    actionSent = true
    UI.setAttribute("arena_selection", "text", "已提交，等待规则引擎结算")
end

function chooseAction(player, value, id)
    local option = tonumber(string.match(id, "^arena_choice_(%d+)$"))
    if decision and option and decision.labels[option] then
        sendAction(player, {option = option})
    end
end

function onScriptingButtonDown(index, playerColor)
    if index >= 1 and index <= 9 then
        chooseAction(Player[playerColor], nil, "arena_choice_" .. index)
    end
end

function onPlayerPing(player, position, object)
    if not (decision and player.host and #decision.movable > 0 and not actionSent) then return end
    if object and object.hasTag(componentTag) then
        local key = object.getGMNotes()
        for _, unit in ipairs(decision.movable) do
            if key == "unit/" .. unit then
                selectedUnit, destination = unit, nil
                UI.setAttribute("arena_selection", "text", "已选中 " .. unit .. " - 请按 Tab 标记落点")
                return
            end
        end
    end
    if selectedUnit then
        destination = {position.x / worldScale + board.width / 2, position.z / worldScale + board.height / 2}
        UI.setAttribute("arena_selection", "text", string.format(
            "%s 移至 (%.2f, %.2f)", selectedUnit, destination[1], destination[2]))
    end
end

function submitCustomMove(player)
    if selectedUnit and destination then
        sendAction(player, {unit_id = selectedUnit, destination = destination})
    end
end

local function renderState(state, caption, moveId)
    local healthLabels = {}
    local moved, moveTarget
    local visibleUnits = {}
    for _, unit in ipairs(state.units) do
        local key = "unit/" .. unit.id
        visibleUnits[key] = true
        local health = unit.health .. "/" .. unit.max_health
        table.insert(healthLabels, unit.id .. " " .. health)
        local target = world(unit.position[1], unit.position[2], surface + 0.24 + (unit.elevation or 0) * worldScale)
        if unit.health == 0 then
            target = world(unit.position[1], unit.position[2], -3)
        end
        local object = find(key)
        if object and moveId == unit.id then
            object.setLock(true)
            object.setPositionSmooth(target, false, true)
            moved, moveTarget = object, target
        else
            local diameter = unit.radius * worldScale * 2
            object = piece(key, "Checker_white", target,
                {diameter, 0.95, diameter}, unit.id, colors[unit.side])
        end
        object.setDescription(health .. " HP")
    end
    for key, object in pairs(objects) do
        if string.sub(key, 1, 5) == "unit/" and not visibleUnits[key] then
            if not object.isDestroyed() then object.destruct() end
            objects[key] = nil
        end
    end
    local owners = {}
    for _, objective in ipairs(state.objectives) do
        owners[objective.id] = objective.owner
        find("objective/" .. objective.id).setColorTint(colors[objective.owner] or colors.neutral)
    end
    drawBoard(owners)
    UI.setAttribute("arena_score", "text", string.format(
        "RED %d VP  |  BLUE %d VP  |  Event %d", state.vp.red, state.vp.blue, state.version))
    local healthText = table.concat(healthLabels, "     ")
    if state.live then
        local info = state.live
        healthText = healthText .. string.format("  |  R%d/T%d %s %s  |  CP %d:%d",
            info.round, info.turn, string.upper(info.side), info.phase, info.cp.red, info.cp.blue)
    end
    UI.setAttribute("arena_health", "text", healthText)
    UI.setAttribute("arena_caption", "text", caption)
    return moved, moveTarget
end

local function objectInfo(object)
    local p, r, scale = object.getPosition(), object.getRotation(), object.getScale()
    return {guid = object.getGUID(), x = p.x, y = p.y, z = p.z, yaw = r.y, sx = scale.x, sz = scale.z,
            name = object.getName(), description = object.getDescription(), locked = object.getLock()}
end

local function scan()
    local entries = {}
    for key in pairs(objects) do
        local object = find(key)
        if object then entries[key] = objectInfo(object) end
    end
    return {
        scene_protocol = sceneProtocol, session = session, version = version or -1, objects = entries, table_name = Tables.getTable(),
        objective_changes = ownersById, status = UI.getAttribute("arena_status", "text") or "",
        score = UI.getAttribute("arena_score", "text"),
        caption = UI.getAttribute("arena_caption", "text"),
        health = UI.getAttribute("arena_health", "text"),
        camera_players = #Player.getPlayers(),
    }
end

local function reply(message, ok, data)
    sendExternalMessage({
        namespace = namespace, id = message.id, ok = ok, body = JSON.encode(data or {}),
    })
end

local function finish(message, cameraCount, snapped)
    busy = false
    local status = scan()
    status.camera_directed = cameraCount or 0
    status.animation_fallback = snapped or false
    reply(message, true, status)
end

local function isActor(key)
    return type(key) == "string" and (string.match(key, "^model/") or string.match(key, "^unit/"))
end

local function removeActor(key)
    local object = find(key)
    if object then object.destruct() end
    objects[key] = nil
end

local function updateActor(key, row, snap)
    local object = find(key)
    if not object or snap then
        object = piece(key, "Checker_white", row.position, row.scale, row.name, colors[row.side])
        object.setRotation({0, row.yaw, 0})
    else
        object.setScale(row.scale)
        object.setName(row.name)
        object.setColorTint(colors[row.side])
        object.setLock(true)
    end
    object.setDescription(row.description)
    return object
end

local lineColors = {shoot = {1,.35,.12}, fight = {1,.7,.11}, charge = {1,.31,.57},
                    spell = {.58,.36,1}, summon = {.58,.36,1}}

local function showOverlay(cue)
    local show = type(cue) == "table" and lineColors[cue.kind] ~= nil
    if not show and not overlayVisible then return end
    local lines = {}
    for _, line in ipairs(boardLines) do table.insert(lines, line) end
    if show then
        table.insert(lines, {points = {cue.source, cue.target}, color = lineColors[cue.kind], thickness = .095})
    end
    Global.setVectorLines(lines)
    overlayVisible = show
end

local function sceneAck(message, full, fallback, duplicate, directed)
    local out
    if full then
        out = scan()
    else
        out = {objects = {}, score = UI.getAttribute("arena_score", "text"),
               status = UI.getAttribute("arena_status", "text") or "",
               health = UI.getAttribute("arena_health", "text"), caption = UI.getAttribute("arena_caption", "text")}
        for key in pairs(message.upserts) do
            local object = find(key)
            if object then out.objects[key] = objectInfo(object) end
        end
    end
    out.session, out.version, out.scene_protocol = session, version, sceneProtocol
    out.removed_keys = {}
    for _, key in ipairs(message.remove_keys) do
        if not find(key) then table.insert(out.removed_keys, key) end
    end
    out.objective_changes = {}
    for id in pairs(message.objective_changes) do out.objective_changes[id] = ownersById[id] end
    out.animation_fallback, out.duplicate, out.camera_directed = fallback, duplicate, directed or 0
    reply(message, true, out)
end

local function runScene(message)
    local full = message.operation == "snapshot"
    if not full then
        if message.session ~= session then error("Send a snapshot for this session first") end
        if message.version == version then
            sceneAck(message, message.full_scan, false, true)
            return
        end
        if message.base_version ~= version or message.version ~= version + 1 then
            error("Event gap; send a snapshot")
        end
    end
    if type(message.upserts) ~= "table" or type(message.remove_keys) ~= "table"
        or type(message.objective_changes) ~= "table" or type(message.hud) ~= "table"
        or type(message.session) ~= "string" or type(message.version) ~= "number" then
        error("Invalid scene payload")
    end
    for key, row in pairs(message.upserts) do
        if not isActor(key) or type(row.position) ~= "table" or type(row.scale) ~= "table"
            or type(row.yaw) ~= "number" or row.locked ~= true or not colors[row.side] then error("Invalid actor") end
    end
    for _, key in ipairs(message.remove_keys) do
        if not isActor(key) or message.upserts[key] then error("Invalid actor removal") end
    end
    clearDecision()
    if full then
        board = message.board
        placeBoard()
        local obsolete = {}
        for key in pairs(objects) do
            if isActor(key) and not message.upserts[key] then table.insert(obsolete, key) end
        end
        for _, key in ipairs(obsolete) do removeActor(key) end
        ownersById = {}
    end
    for _, key in ipairs(message.remove_keys) do removeActor(key) end
    local animation = message.animation
    local routes, moving = {}, {}
    if not full and type(animation) == "table" then
        for _, route in ipairs(animation.routes) do
            if not message.upserts[route.key] or moving[route.key] or #route.legs == 0 then error("Invalid animation route") end
            table.insert(routes, {key = route.key, legs = route.legs, index = 1})
            moving[route.key] = true
        end
    end
    for key, row in pairs(message.upserts) do updateActor(key, row, not moving[key]) end
    local redraw = full
    for id, owner in pairs(message.objective_changes) do
        local object = assert(find("objective/" .. id), "Unknown objective")
        if ownersById[id] ~= owner then
            ownersById[id] = owner
            object.setColorTint(colors[owner] or colors.neutral)
            redraw = true
        end
    end
    if redraw then drawBoard(ownersById) end
    showOverlay(message.cue)
    for _, key in ipairs({"score", "health", "status"}) do
        UI.setAttribute("arena_" .. key, "text", message.hud[key])
    end
    UI.setAttribute("arena_caption", "text", message.caption or "")
    local shot = overview()
    if type(message.focus) == "table" then
        shot = {position = world(message.focus[1], message.focus[2], surface), pitch = 62, yaw = 0, distance = 12}
    end
    local directed = direct(shot)
    local running = true
    busy = true
    local function complete(fallback)
        if not running then return end
        running = false
        local ok, failure = pcall(function()
            if fallback then
                for key, row in pairs(message.upserts) do updateActor(key, row, true) end
            end
            session, version = message.session, message.version
            sceneAck(message, full or message.full_scan, fallback, false, directed)
        end)
        busy = false
        if not ok then reply(message, false, {error = tostring(failure)}) end
    end
    if #routes == 0 then Wait.frames(function() complete(false) end, 3); return end
    local function launch(route)
        local object = assert(find(route.key), "Animation object is missing")
        local leg = route.legs[route.index]
        object.setLock(true)
        object.setPositionSmooth(leg.position, false, true)
        object.setRotationSmooth({0, leg.yaw, 0}, false, true)
    end
    local sequential = animation.order == "sequential"
    local first = 1
    local function tick()
        if not running then return end
        local ok = pcall(function()
            local finished = true
            local last = sequential and first or #routes
            for i = first, last do
                local route = routes[i]
                if route.index <= #route.legs then
                    local object = assert(find(route.key), "Animation object is missing")
                    if not object.isSmoothMoving() then
                        route.index = route.index + 1
                        if route.index <= #route.legs then launch(route) end
                    end
                end
                if route.index <= #route.legs then finished = false end
            end
            if sequential and finished and first < #routes then
                first = first + 1
                launch(routes[first])
                finished = false
            end
            if finished then complete(false) else Wait.frames(tick, 2) end
        end)
        if not ok then complete(true) end
    end
    local ok = pcall(function()
        for i = 1, sequential and 1 or #routes do launch(routes[i]) end
    end)
    if not ok then complete(true); return end
    Wait.time(function() complete(true) end, 4)
    Wait.frames(tick, 2)
end

local function handle(message)
    if message.operation == "playback" then
        if message.session ~= session then error("Send a snapshot for this session first") end
        if type(message.button) == "string" then UI.setAttribute("arena_play_pause", "text", message.button) end
        if type(message.label) == "string" then UI.setAttribute("arena_pace", "text", message.label) end
        reply(message, true, {version = version or -1})
        return
    end
    if busy then error("Scene update is still running") end
    if message.operation == "inspect" then
        reply(message, true, scan())
        return
    end
    if message.operation == "notice" or message.operation == "window" then
        if message.session ~= session then error("Send a snapshot for this session first") end
        if message.operation == "notice" then
            clearDecision()
            UI.setAttribute("arena_caption", "text", message.text)
        else
            if message.state_version ~= version then error("Decision window does not match the table") end
            showDecision(message)
        end
        reply(message, true, {version = version})
        return
    end

    if message.scene_protocol ~= nil then
        if message.scene_protocol ~= sceneProtocol then error("Unsupported Arena scene protocol") end
        if message.operation ~= "snapshot" and message.operation ~= "advance" then error("Unknown scene operation") end
        runScene(message)
        return
    end
    if message.operation == "snapshot" then
        board = message.board
        placeBoard()
    elseif message.operation == "advance" then
        if message.session ~= session then error("Send a snapshot for this session first") end
        if message.state.version <= version then
            local status = scan()
            status.duplicate = true
            reply(message, true, status)
            return
        end
        if message.state.version ~= version + 1 then error("Event gap; send a snapshot") end
    else
        error("Unknown Arena operation")
    end

    clearDecision()
    local moved, moveTarget = renderState(message.state, message.caption, message.move_id)
    local shot = overview()
    if message.focus then
        shot = {position = world(message.focus[1], message.focus[2], surface),
                pitch = 62, yaw = 0, distance = 12}
    end
    local cameraCount = direct(shot)
    session, version = message.session, message.state.version
    busy = true
    if moved then
        Wait.condition(
            function() finish(message, cameraCount) end,
            function() return moved.isDestroyed() or not moved.isSmoothMoving() end,
            4,
            function()
                if moved.isDestroyed() then
                    renderState(message.state, message.caption, nil)
                else
                    moved.setPosition(moveTarget)
                    moved.setLock(true)
                end
                Wait.frames(function() finish(message, cameraCount, true) end, 2)
            end
        )
    else
        Wait.frames(function() finish(message, cameraCount) end, 3)
    end
end

function onExternalMessage(message)
    if message.namespace ~= namespace then return end
    local ok, detail = pcall(function()
        local decoded = JSON.decode(message.body)
        decoded.id = message.id
        decoded.operation = message.operation
        handle(decoded)
    end)
    if not ok then reply(message, false, {error = tostring(detail)}) end
end
