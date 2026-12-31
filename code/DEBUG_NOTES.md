# Drone debug notes (short, newest last)
- Link: 192.168.4.153, hello 42 76 -> UDP 8080, video OK (640x480, ~20/s).
- Motor test 1: unlock 0x40 and takeoff 0x01 both ignored. Video was live, so the link is fine.
- Suspect: checksum. Public notes say XOR of 4 stick bytes, but their captures only had command = 0,
  where adding the command byte changes nothing. Now trying XOR of all 5 first.
- Also trying: sending from the same port as the hello, and unlock before takeoff.
- Seen: lights flash = no controller. During the test they went solid, then flashed again after. So the drone DOES accept our control link from its own port; only the start command was refused. Fits the checksum theory.
- Motor test 2 PASSED on try 1: checksum = XOR of all 5 bytes, own port, takeoff 0x01 alone. STOP works. Motors stop by themselves when the laptop goes silent.
- 9 takeoffs on Dec 25. 1-3 too dark (on bed), 7 tipped at takeoff. Flights 4,5 slid LEFT; after the flight 5 crash, 6,8,9 slid RIGHT. Forward/back drift small and unclear.
- Added trim (start 8% left), level reset 0x80 (untested on real drone), battery timer, drone_says.jsonl.
- Added drone_eyes (camera slide sensing: matched all 5 measurable real flights), drone_run (wiggle test, hallway run), data_*.jsonl flight recorder.
- Simulator only: steered hallway runs succeed ~95%, unsteered 0 of 4. Not yet flown for real.
- 7 self-flying flights: #1 never took off (drone had no controller link), #2 wiggle OK, #3-7 hallway. #3/#4 held for 10/16 s. #5/#6 slid left early: old 8% left trim was WRONG, now 0.
- Real response: side 2.2, grow 1.3, delay 0.3-0.4 s. Drifts backward, trim forward 5%, now also holds distance.
- Lights flashed on the ground because idle signal was too slow (1.3/s). Now centered sticks 25/s. No replies ever came back on the control port, so no battery reading there.
- Map: 209 of 217 pictures aligned (pycolmap), no true scale yet.
- 9 more hallway runs: 6 finished. Crashes: 164721, 164804, 164927 (and 162543 earlier).
- Crash detection: picture change >28 with tracking lost, 4 of last 6 pictures. Real crashes scored 5-6, good flights max 2. Also: picture frozen 1.2 s = down.
- drone_tune.py learns trim and forward strength after each hallway run (learned.json). drone_learn.py is the old demo, unused.
- drone_places.py: recognizes labeled spots by picture (SIFT). On 7 unseen flights: 136 right, 86 unsure, 0 wrong. Map page at /map.
- 3D map is stretched (camera zoom unknown). Directions A/B not merged: nothing auto-matches, flipped flights have bad camera positions. Needs zoom photo and walk-through video.
- Folder reorganized (code, settings, flights/DATE, photos, places, maps, old). Added drone_skills (hover, photo, scan, goto, hallway), test/run modes, one automatic retry (never after a crash), drone_camera (checkerboard calibration).
- Simulator: scan 6/6, goto 4/6. Not flown for real yet.
## Evening run, Dec 25 21:34-21:51 (15 flights)
1 | crash timing | JUMP rule fired ~0.25s after violence on 4 flights (213545 214027 214137 214403). Missed 214527 214745 215103 213943: tumbles against white walls score low change, called "lost track"
2 | landing state | tumbling() not checked while landing, so motors ran up to 8s after a wall crash, then retry relaunched
3 | turning | 214942 and 215133: 3+ full yaw pushes moved the picture 0.00 -> pinned on wall/frame. 214403 same, then crash. Other flights turned 0.1-0.8 per push -> yaw command itself works
4 | after landing | send gaps max 0.10s, throttle always centre: the up/down bobbing is the drone's own height hold, not our commands. No cut was sent on lost-track flights, so "just shut off" there = drone itself (or our cut 8 s after LAND)
5 | disconnect | flight_log pictures 12878->12944 in 52 s before 214856: only 66 pictures = video link was down ~49 s on the ground, then came back by itself
6 | retry | 213943->214027, 214527->214551, 214856->214942, 215103->215133: relaunched ~10 s after a wall hit called "lost track" (4 times)
7 | new tracker (contrast boost, 21px window) | lost-picture time falls from 5-22% to 0-8% per flight
8 | crash rule tests | a softer rule (untracked + change >20% of contrast, 6 of last 8) catches the white-wall tumbles, but fast turns look the same, so only use it when not turning; keep the hard rule always, from 1.0 s after takeoff
9 | replay of 31 flights through new code | every tumble caught 0.1-0.5s after it starts except two slow ones (~1s); height estimate climbs 4-9ft on good flights = unreliable, drop it
10 | new map | 4 pieces; biggest 383 of 664 pictures, zoom 1047-1108px again (view ~33 deg), so default FOCAL -> 1080
11 | tests | 13 of 14 real tumbles caught (most 0.2-0.5s, two ~1s); 215103 missed, it would land and NOT relaunch. One cut on a knock it survived (165115). Sim: scan 3/3, stuck -> lands after 2 dead turns with no relaunch, fence lands at 4-5 real ft when set to 3. Dashboard test all OK
cause: crash rule blind to white walls + not watching while landing + retry after "lost track"
fix: contrast tracker, softer wall rule, watch during landing, no retry after wall/lost picture, stuck rule, compass + coordinates + fence, link log + takeoff hold, calmer learner

## Mapping by itself, Dec 25 late
1 | pycolmap on Windows | no build for Python 3.15, so RUN SETUP makes a separate Python 3.13 in the mapper folder
2 | drone_auto.py | short flights, coverage in 24 slices, reach grows when clean, shrinks and gets gentler when not; sim rooms 1,3,4 reached 100% in 4-5 flights
3 | bug: forward move repeated forever | fixed, once per direction
4 | bug: photo taken mid-flight replaced the recording's name | fixed, uses the open file's name
5 | drone_map.py on 5 real flights | 221 pictures, 188 fit, 93 s on 2 cores. Not yet run on Windows

## 7 short flights, Dec 25 23:23-23:35
1 | all 7 | scan room, landed at 1.9-3.3 s, "lost track"
2 | light | 25-51 of 255 before takeoff; good flights 62-111. Picture went black at 1.2 s, then a plain surface right in front
3 | old program | log still says "Two bad runs in a row" and picture count carried on from 16124: dashboard was opened before the updates and never restarted, so Map this spot was not there and the old retry relaunched at 23:34:18
cause: dark room + dashboard not restarted
fix: self-flying refuses under light 55, dashboard shows a notice when its files are newer than it is. Replay: blocks 7 of 7 dark, 0 of 15 lit

## Light check from the air, Dec 26 afternoon
1 | 4 hold still flights | all finished 8 s; ground light 55-70 in daylight, air 76-112 at 2.6 s
2 | dark flights last night | ground 25, air 48 or less
fix: when dark on the ground it still lifts off, holds, judges at 2.6-3.6 s, then carries on or lands. No learning and no second try from a dark landing
3 | found in testing: "not moving" cut the motors in midair in a dark room | ignored while dark, so it lands instead
4 | map maker no longer runs after hold still etc, only after Map this spot or a recording made by hand

## 34 hold still flights, Dec 26 15:59-16:21
1 | "random crash" | 161144 and 161543: calm hover read as "not moving", motors cut in midair | our bug
2 | "tipped over" | 6 of the 12 after 16:00 came 4-8 s after landing, most likely when he picked it up while it still waited for touchdown, caused by the earlier dark-room change | our bug. The other 6 were bumps at touchdown
3 | landing slides sideways | steering was switched off the moment landing began | our bug
4 | dark landings | every one of those flights had 45+ tracked points, so it could have flown. Judge by points, not brightness
5 | 160244, 160300 | never left the ground, picture change 2.4 max against 7+ for real takeoffs, just before an 86 s link drop
6 | 162034 | Wi-Fi changed in flight, picture lost at the same moment
fix: one pilot steers takeoff to touchdown, turns keep the learned push, scans learn drift 5 s first and ease back after each turn, touchdown bump is not a crash
check: 45 real flights replayed, no false crash; yesterday's crashes still caught; sim scan drift 4.5 -> 1.0 ft; dashboard test OK
7 | bottom camera | published switch for a sister E88: 06 01 / 06 02 on port 7099. RUN CAMERA TEST tries it on 8080 and 7099, props off, never 8090. Not yet run on the drone

## Drift, Dec 29
symptom: drifts. data: 35ish flights Dec 27 12:23-20:43 after the takeoff fix
step 1 | flight log | learned steer.grow climbed 3.0 -> 52.4 between 12:26 and 12:34 (Steering.stay divides by it, so forward/back hold became 17x weaker), reset by 12:36 wiggle test (3.76) | real bug, but afternoon flights had 3.0-4.4 and STILL ended "slid too far off line"
step 2 | per-flight numbers, 40 flights | side push NEVER hits its 0.22 limit even while sliding off: at the 0.40 land line it pushes only ~0.065. dt 50 ms median, points 100-180 (vision fine) | not a power or lost-picture problem. Two shapes: slow one-way slide (123235, 123252, 123311, 141810: speed rms 0.02-0.04) and slow swing (rms 0.09-0.13)
step 3 | drone_tune.learn | updates grow by up to x3 per run from its own closed-loop data, no upper limit; learns lean from landed/crashed runs too | runaway cause confirmed
step 4 | fit of 164 real flights (14,400 moments, no turning) | sideways: accel = 6.1-6.2 x push, felt 0.15-0.20 s later, almost no drag (r2 .60). forward: gain 3.2-3.4, delay 0.10-0.15 s (r2 .33) | delay + no drag = why pushing harder made it rock. steer.side 6.0 is right, grow 3.0 is right (52 was nonsense)
step 5 | replayed real disturbances through old vs predictor steering, tuned on half, scored on other half | side: median worst slide .39 -> .16 widths, over-the-line 38/78 -> 9/78; still better at delay +0.1 s and gain +-40%. forward .21 -> .11. replay is harsher than real for the OLD one (.38 vs real .26)
step 6 | code reading | a) Hover etc take over 1.8 s after takeoff but the climb limit (2.9 s) only lives in Flight.keep_steering, which stops as soon as a skill steers -> guess: Dec 27 takeoff fix never covered skills. b) scan starts next turn after a fixed 1.0 s even if still sliding, then has 1.5 s with no slide control, and there is no drag
step 7 | rows since takeoff fix | skills never took over before 2.9 s in these flights (light check runs first) | guess 6a ruled out for this data; still guarded for lit rooms
step 8 | sweep on half A with the real class, 25 Hz, clumpy picture timing | first settings too timid. chose side stiff 2.5, front 2.2, reach 0.6, trust (.6, 6, 3): next to the best but calmer on the sticks
step 9 | held-out flights, real class | side worst slide .45 -> .19 (p90 1.12 -> .43), over line 20/39 -> 6/39; forward .22 -> .09
step 10 | whole program, pretend drone (harsher than real) | hold 45 s: side 1.7 -> 0.6 ft, fwd 1.7 -> 0.5 ft. scan still bad (0/12 -> 3/12): 1.5 s per turn with no steering
step 11 | 31 real turns | turning is gone 0.3 s after the command ends, but side control stayed off for 1.0 s more; forward view barely affected by turning | steer forward all through the turn, brake sideways from 0.35 s after it
step 12 | whole program again, pretend drone | scan finished 1/14 -> 12/14 (calm air 11 -> 13). hold 45 s 8 -> 12 of 14
step 13 | open: new version sometimes lands "drifted too far out" right at the start while true slide is <1 ft
step 7 CORRECTED | the check matched zero flights (no 'takeoff' event in data files), so 6a was NOT ruled out
step 14 | redone on 54 flights | skill takes over at 2.94 s median, 9/49 earlier, biggest forward push during climb 0.047 (was 0.29) | takeoff fix works. climbing itself fakes only about +-0.09/s of motion, so a slide over 0.15/s is real
cause: steering reacted late (0.2 s) and very gently, so slides built up; no side control for 1.5 s per scan turn; learner could run grow away to 52
fix: Steering now uses a small motion model (Axis) that predicts through the delay and learns the steady push; steers through turns; waits until nearly still before turning; grow held to 2.2-5
check: held-out real drift replay .45 -> .19 widths. pretend drone: hold 20/20, 45 s hold 20/20, scan 1/20 -> 20/20, also OK with a stronger/slower and a weaker drone. NOT YET FLOWN

## Crew added, Dec 29 (agent_crew.py)
Checker (ground, warns), Spotter (air, softens then lands), Reviewer (after landing, settings/reviews.jsonl), Trainer (ground, settings/motion.json, held-out test, 6-flight trial, goes back if worse)
Spotter: 0 trips on a healthy pretend drone. On a badly mismatched one it lands it early, but softening does not rescue it. 48 of 221 old flights would trip, nearly all from before the rocking fix
Trainer: 63 real flights, current numbers still fit best. From wrong numbers it finds its way back. NOT YET FLOWN

## Reel filter (embodied.dev), Dec 29, from the other chat
new file agent_state.py: extended Kalman filter fed with the pushes (speed, steady shove, how hard it answers). Backup of what was there: old/before reel filter
agent_learn.py | the filter's sideways guess is one more input to Foresight (20 inputs, old saved model is relearned at start) | unseen flights: sideways error .1225 -> .1189, forward no change
agent_job.py | one argument: tells the filter when it is turning
drone_tune.py | grow AND side in steer.json now come from the filter (answers()), not from a fit on hovers | replay of Dec 27: old code 52.4, 0.1-step + cap version climbs to its cap 5.0 and sticks, this one 2.95-3.8. From wrong starts it comes back to side 5.3, grow 2.96
steer.json only matters for direction in drone_run.Steering now (motion.json has the numbers), but agent_job.ease / ease_on still use its size for doorway runs. Trainer and this do not write the same file
tested and NOT added: using the filter or Foresight to hold still in the old steering (no better)
agent orders on the new steering, simulator, 40 tries, drone strength 1.3 | crashes old -> new: hover 2 -> 0, turn 1 -> 0, door 8 -> 1, door and back 10 -> 5. At strength 2: hover 1 -> 3, turn 2 -> 6, door 2 -> 2, door and back 5 -> 10. (steering as of 14:37 UTC, before the crew was added) NOT YET FLOWN
