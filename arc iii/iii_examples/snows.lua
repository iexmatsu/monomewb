-- snows
-- https://codeberg.org/tehn/iii-scripts
-- tehn@nnnnnnnn.co

print("\n^______^")
note = {}
note[1] = {45,43,50}
note[2] = {55,64}
note[3] = {69,74,76,79}
note[4] = {86,83,81,72,79}

seq = {1,1,1,1}

pos = {0,0,0,0}
sp = {0,0,0,0}

arc_refresh()

function tick()
	-- only one metro so we don't check n
	arc_led_all(0)
	for n=1,4 do
		pos[n] = pos[n] + sp[n]
		ch = n
		if pos[n] < 0 then
			midi_note_off(note[n][seq[n]],127,ch)
			seq[n] = ((seq[n] - 2) % #note[n]) + 1
			midi_note_on(note[n][seq[n]],127,ch)
			pos[n] = pos[n] % 1024
			--ps("%d %d",n,seq[n])
		elseif pos[n] > 1023 then
			midi_note_off(note[n][seq[n]],127,ch)
			seq[n] = (seq[n] % #note[n]) + 1
			midi_note_on(note[n][seq[n]],127,ch)
			pos[n] = pos[n] % 1024
			--ps("%d %d",n,seq[n])
		end

		for m=1,#note[n] do arc_led(n,32+m*2,1) end
		arc_led(n,32+seq[n]*2,9,true)

		point(n,pos[n])
		--midi_cc(n,val)
	end
	arc_refresh()
end

function event_arc(n,d)
	sp[n] = clamp(sp[n] + d,-32,32)
end

function event_arc_key(z)
	for n=1,4 do sp[n] = 0 end
end

-- draw point 1-1024
function point(n,x)
	local c = x >> 4
	arc_led(n,c%64+1,15,true)
	arc_led(n,(c+1)%64+1,x%16,true)
	arc_led(n,(c+63)%64+1,15-(x%16),true)
end

for i=1,4 do
	arc_res(i,4)
end

m = metro.init(tick,0.033)
m:start()

