-- rgb showcase for a 4 ring rgb arc
--
-- the pot boards show one color per ring at 16 levels, so a scene is a color for
-- each ring plus a level for each led.
-- scenes cycle every SCENE_TIME seconds: spectrum -> breathe -> fire -> comets
-- any key:    next scene
-- turn ring:  shift that ring's hue
--
-- a ring color takes ~10ms to send (arc_ring_color blocks), so at most one ring
-- gets a new color per frame; the levels go out with the non-blocking arc_refresh().
-- the ring colors go back to the theme when the script is reset.
-- drives the frame loop with metro_set/metro_event directly, so it does not
-- depend on lib.lua's metro (and replaces lib.lua's metro_event while running)

local N = arc_count()
local FPS = 30
local SCENE_TIME = 15

local floor, sin, exp, abs, rand = math.floor, math.sin, math.exp, math.abs, math.random
local min, max, pi = math.min, math.max, math.pi
math.randomseed(floor(get_time() * 1000) % 1000000) -- lua integers are 32 bit here

local hue_ofs = {}     -- per ring, turned with the encoder
local want, sent = {}, {} -- per ring color, 0xRRGGBB
local next_ring = 1
for n = 1, N do hue_ofs[n] = 0 end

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

-- the color ring n should show, sent by push_color()
local function set_color(n, h, s, v)
  want[n] = hex(hsv(h + hue_ofs[n], s, v))
end

-- sends one changed ring color per frame, round robin so every ring gets its turn
local function push_color()
  for _ = 1, N do
    local n = next_ring
    next_ring = next_ring % N + 1
    if want[n] and want[n] ~= sent[n] then
      arc_ring_color(n, want[n])
      sent[n] = want[n]
      return
    end
  end
end

-- 0..1 -> level 0..15
local function lv(k)
  if k <= 0 then return 0 elseif k >= 1 then return 15 end
  return floor(k * 15 + 0.5)
end

-- distance between two positions around a ring of 64 leds
local function dist(a, b)
  local d = abs(a - b) % 64
  return d > 32 and 64 - d or d
end

-- spectrum: each ring a quarter of the color wheel, drifting, a soft spot of light
-- running around at its own speed over a level 1 floor
local function spectrum(t)
  for n = 1, N do
    set_color(n, (n - 1) / N + t * 0.05, 1, 1)
    local head = (t * (8 + n * 5) + n * 16) % 64
    for x = 1, 64 do
      local d = dist(x, head) / 6
      arc_led(n, x, lv(max(exp(-d * d), 0.07)))
    end
  end
end

-- breathe: neighbouring hues breathing in a wave that travels from ring to ring
local function breathe(t)
  local h = t * 0.03
  for n = 1, N do
    set_color(n, h + (n - 1) * 0.08, 0.8, 1)
    local b = (sin(t * 2 - (n - 1) * 0.8) + 1) / 2
    for x = 1, 64 do
      local w = 0.6 + 0.4 * sin(x / 64 * 4 * pi + t)
      arc_led(n, x, lv(b * w))
    end
  end
end

-- fire: flames rising from the bottom of each ring (led 33) up both sides, the ring
-- color flickers between red and yellow now and then
local heat = {}
for n = 1, N do
  heat[n] = {}
  for x = 1, 64 do heat[n][x] = 0 end
end

local function fire()
  for n = 1, N do
    if not want[n] or rand() < 0.15 then
      set_color(n, 0.01 + rand() * 0.09, 1, 1)
    end
    for x = 1, 64 do
      local up = dist(x, 33) / 32 -- 0 at the bottom, 1 at the top
      local k = (1 - up) ^ 1.5 * (0.5 + 0.5 * rand())
      heat[n][x] = heat[n][x] * 0.6 + k * 0.4
      arc_led(n, x, lv(heat[n][x]))
    end
  end
end

-- comets: one comet per ring with a fading tail, every lap in a new color.
-- rings 1 and 3 run clockwise, 2 and 4 the other way
local pos, speed = {}, {}
for n = 1, N do
  pos[n] = (n - 1) * 16
  speed[n] = (20 + rand() * 30) * (n % 2 == 1 and 1 or -1)
end

local function comets(dt)
  for n = 1, N do
    pos[n] = pos[n] + speed[n] * dt
    -- wrapped every lap, so the position keeps its precision (32 bit floats here)
    if pos[n] >= 64 or pos[n] < 0 or not want[n] then
      pos[n] = pos[n] % 64
      set_color(n, rand(), 1, 1)
    end
    local dir = speed[n] > 0 and 1 or -1
    for x = 1, 64 do
      local d = ((pos[n] - (x - 1)) * dir) % 64 -- how far behind the head
      local k = d < 16 and (1 - d / 16) ^ 2 or 0
      arc_led(n, x, lv(k))
    end
  end
end

local scenes = {spectrum, breathe, fire, comets}
local names = {"spectrum", "breathe", "fire", "comets"}
local scene = 1
local t0 = get_time()
local scene_start = t0
local last = t0

local function next_scene()
  scene = scene % #scenes + 1
  scene_start = get_time()
  for n = 1, N do want[n] = nil end -- fire and comets pick their own first color
  print("scene: " .. names[scene])
end

function event_arc(n, d)
  hue_ofs[n] = (hue_ofs[n] + d / 128) % 1
end

function event_arc_key(z)
  if z == 1 then next_scene() end
end

function metro_event(index, stage)
  if index ~= 1 then return end
  local now = get_time()
  local dt, t = now - last, now - t0
  last = now
  if now - scene_start > SCENE_TIME then next_scene() end

  local f = scenes[scene]
  if f == comets then f(dt) else f(t) end
  push_color()
  arc_refresh_now()
end

arc_led_all(0)
print("rgb showcase: key = next scene, turn = shift hue. scene: " .. names[scene])
metro_set(1, 1 / FPS)
