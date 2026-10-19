-- rgb showcase 2: sparse updates for a 4 ring rgb arc
--
-- only touches leds that actually change: scenes draw into a level buffer, commit()
-- diffs it against what the rings show and writes just those leds with arc_led,
-- and arc_refresh only runs on frames where something changed. the firmware sends a
-- ring only if one of its leds changed, so a frame where one hand moves costs one
-- ring. scenes are built to change a handful of leds per frame.
--
-- the pot boards show one color per ring at 16 levels: each ring has its own color,
-- at most one ring color is sent per frame (arc_ring_color blocks ~10ms).
--
-- scenes: clock -> fireflies -> rain, dissolving between them
-- any key:    next scene
-- turn ring:  sparks along that ring
--
-- drives the frame loop with metro_set/metro_event directly, so it does not
-- depend on lib.lua's metro (and replaces lib.lua's metro_event while running)

local N = arc_count()
local FPS = 30
local SCENE_TIME = 25
local STATS = true -- print fps, leds and rings sent per frame every 5 s
local DISSOLVE = 6 -- leds turned off per frame when a scene ends

local floor, abs, rand = math.floor, math.abs, math.random
local min, max = math.min, math.max
math.randomseed(floor(get_time() * 1000) % 1000000) -- lua integers are 32 bit here

-- colors

local function hsv(h, s, v)
  h = (h % 1) * 6
  local i = floor(h)
  local f = h - i
  local p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
  if i == 0 then return v, t, p
  elseif i == 1 then return q, v, p
  elseif i == 2 then return p, v, t
  elseif i == 3 then return p, q, v
  elseif i == 4 then return t, p, v
  end
  return v, p, q
end

local function hex(r, g, b)
  return (floor(r * 255 + 0.5) << 16) | (floor(g * 255 + 0.5) << 8) | floor(b * 255 + 0.5)
end

local want_color, sent_color = {}, {}
local next_ring = 1
local colors_sent = 0

local function ring_hue(n, h, s)
  want_color[n] = hex(hsv(h, s or 1, 1))
end

-- one changed ring color per frame, round robin
local function push_color()
  for _ = 1, N do
    local n = next_ring
    next_ring = next_ring % N + 1
    if want_color[n] and want_color[n] ~= sent_color[n] then
      arc_ring_color(n, want_color[n])
      sent_color[n] = want_color[n]
      colors_sent = colors_sent + 1
      return
    end
  end
end

-- level buffer: want is what the scene drew, shown is what the rings show

local want, shown = {}, {}
for i = 1, N * 64 do want[i], shown[i] = 0, 0 end

local function wrap(x) return (x - 1) % 64 + 1 end

local function set(n, x, z)
  want[(n - 1) * 64 + wrap(x)] = z
end

local function get(n, x)
  return want[(n - 1) * 64 + wrap(x)]
end

-- writes the changed leds, at most limit of them. returns leds and rings written
local function commit(limit)
  local leds, rings, touched = 0, 0, {}
  for i = 1, N * 64 do
    if want[i] ~= shown[i] then
      if limit and leds >= limit then break end
      local n = (i - 1) // 64 + 1
      arc_led(n, (i - 1) % 64 + 1, want[i])
      shown[i] = want[i]
      leds = leds + 1
      if not touched[n] then touched[n], rings = true, rings + 1 end
    end
  end
  if leds > 0 then arc_refresh() end
  return leds, rings
end

-- sparks: turning a ring drops a spark where its turn has got to, it fades out

local sparks = {}
local turn = {}
for n = 1, N do turn[n] = 0 end

local function sparks_step(frame)
  if frame % 2 ~= 0 then return end
  for i = #sparks, 1, -1 do
    local s = sparks[i]
    s.z = s.z - 3
    set(s.n, s.x, max(s.z, 0))
    if s.z <= 0 then table.remove(sparks, i) end
  end
end

-- clock: every ring is a hand with a short tail, each at its own speed, so most
-- frames move one hand and change 3 or 4 leds

local hands = {}

local function draw_hand(n, x, on)
  set(n, x, on and 15 or 0)
  set(n, x - 1, on and 5 or 0)
  set(n, x - 2, on and 1 or 0)
end

local clock = {name = "clock"}
function clock.init()
  for n = 1, N do
    hands[n] = {x = 1 + (n - 1) * 16, every = 2 + n * 3, next = n}
    ring_hue(n, (n - 1) / N)
    draw_hand(n, hands[n].x, true)
  end
end
function clock.step(frame)
  for n = 1, N do
    local h = hands[n]
    if frame >= h.next then
      h.next = frame + h.every
      draw_hand(n, h.x, false)
      h.x = wrap(h.x + 1)
      draw_hand(n, h.x, true)
    end
  end
end

-- fireflies: a few leds glow up and fade out at random spots, every 3 s one ring
-- takes a new color

local flies = {}

local fireflies = {name = "fireflies"}
function fireflies.init()
  flies = {}
  for n = 1, N do ring_hue(n, 0.15 + rand() * 0.2, 0.8) end
end
function fireflies.step(frame)
  if frame % (FPS * 3) == 0 then
    ring_hue(rand(1, N), 0.1 + rand() * 0.4, 0.8)
  end
  for n = 1, N do
    if #flies < N * 3 and rand() < 0.04 then
      local x = rand(1, 64)
      if get(n, x) == 0 then
        flies[#flies + 1] = {n = n, x = x, z = 0, dir = 1}
      end
    end
  end
  if frame % 2 ~= 0 then return end -- fade at 15 steps per second
  for i = #flies, 1, -1 do
    local f = flies[i]
    f.z = f.z + f.dir * 2
    if f.z >= 15 then f.z, f.dir = 15, -1 end
    set(f.n, f.x, max(f.z, 0))
    if f.z <= 0 then table.remove(flies, i) end
  end
end

-- rain: drops start at the top of a ring (led 1) and run down both sides to the
-- bottom (led 33), where they splash. a drop moves two leds and its trail per step

local drops = {}

local function drop_leds(p) -- the two leds of a drop p steps down
  return wrap(1 + p), wrap(1 - p)
end

local rain = {name = "rain"}
function rain.init()
  drops = {}
  for n = 1, N do ring_hue(n, 0.55 + (n - 1) * 0.04, 0.9) end
end
function rain.step(frame)
  for n = 1, N do
    -- ~1 drop per ring at a time: each step of a drop rewrites 6 leds
    if rand() < 0.01 then drops[#drops + 1] = {n = n, p = 0, every = rand(3, 5), next = frame} end
  end
  for i = #drops, 1, -1 do
    local d = drops[i]
    if frame >= d.next then
      d.next = frame + d.every
      local a, b
      if d.p >= 1 then
        a, b = drop_leds(d.p - 1)    -- old trail off
        set(d.n, a, 0) set(d.n, b, 0)
      end
      if d.p <= 32 then
        a, b = drop_leds(d.p)        -- trail
        set(d.n, a, 3) set(d.n, b, 3)
        a, b = drop_leds(d.p + 1)    -- head
        if d.p + 1 <= 32 then set(d.n, a, 12) set(d.n, b, 12) end
        d.p = d.p + 1
      else
        -- splash at the bottom, cleared on the next step
        if not d.splash then
          d.splash = true
          set(d.n, 32, 6) set(d.n, 34, 6) set(d.n, 33, 15)
        else
          set(d.n, 32, 0) set(d.n, 34, 0) set(d.n, 33, 0)
          table.remove(drops, i)
        end
      end
    end
  end
end

-- scenes and switching: the old scene dissolves a few leds per frame

local scenes = {clock, fireflies, rain}
local scene = 1
local dissolving = false
local scene_start = get_time()

local function next_scene()
  if dissolving then return end
  dissolving = true
  for i = 1, N * 64 do want[i] = 0 end
  sparks = {}
end

function event_arc(n, d)
  turn[n] = turn[n] + d
  local x = wrap(turn[n] // 2 + 1)
  sparks[#sparks + 1] = {n = n, x = x, z = 15}
  set(n, x, 15)
end

function event_arc_key(z)
  if z == 1 then next_scene() end
end

-- stats

local stat_t, stat_frames, stat_leds, stat_rings, stat_colors = get_time(), 0, 0, 0, 0

local function stats(now, leds, rings)
  if not STATS then return end
  stat_frames = stat_frames + 1
  stat_leds, stat_rings = stat_leds + leds, stat_rings + rings
  if now - stat_t < 5 then return end
  print(string.format("%-10s %4.1f fps  %4.1f leds/frame  %4.2f rings/frame  %d colors",
    scenes[scene].name, stat_frames / (now - stat_t), stat_leds / stat_frames,
    stat_rings / stat_frames, colors_sent - stat_colors))
  stat_t, stat_frames, stat_leds, stat_rings, stat_colors = now, 0, 0, 0, colors_sent
end

local frame = 0

function metro_event(index, stage)
  if index ~= 1 then return end
  frame = frame + 1
  local now = get_time()
  local leds, rings

  if dissolving then
    leds, rings = commit(DISSOLVE)
    if leds == 0 then
      dissolving = false
      scene = scene % #scenes + 1
      scene_start = now
      scenes[scene].init()
      print("scene: " .. scenes[scene].name)
    end
  else
    if now - scene_start > SCENE_TIME then next_scene() end
    scenes[scene].step(frame)
    sparks_step(frame)
    leds, rings = commit()
  end
  push_color()
  stats(now, leds, rings)
end

arc_led_all(0)
arc_refresh()
scenes[scene].init()
print("rgb showcase 2: key = next scene, turn = sparks. scene: " .. scenes[scene].name)
metro_set(1, 1 / FPS)
