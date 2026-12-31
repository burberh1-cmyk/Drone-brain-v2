# Drone bot build plan (Dec 26, 2026)

Goal: a drone that goes into any house, explores by itself, maps it and names the rooms.
Order taken from the "AI engineer roadmap" reel: basics first, AI agent later, one small thing per floor.
Budget: open if it is worth it. Do not start a floor until the one below passes.

| Floor | Build | Passes when |
|---|---|---|
| 1 Basics | Take off, hold still, land cleanly | 10 in a row, daylight, no bumps or cuts |
| 2 Senses | Camera calibrated, then height and wall distance (sensor pod or a better drone) | Height and wall distance right within a few inches |
| 3 Learning | Adjusts itself from its own flights | Drift gets smaller over 10 flights and stays there |
| 4 Seeing | Names what is in the picture, then the room | Right on 9 of 10 of the test videos |
| 5 Checking | Every new version is replayed on old flights, and can be rolled back | No false crashes, no missed crashes |
| 6 Speed | All of it runs live on the laptop | Keeps up with the video without slowing the steering |
| 7 Agent | Plain orders: go through the door and land, map this room | 8 of 10 orders done right |
| 8 Safety | Esc always cuts motors, stays in its area, never retries after a crash | Tested before every new skill |
| 9 Whole house | Room to room, joined maps | One full floor of a house with no help |
| Roof | A house it has never seen | Explores it, maps it, names the rooms |

Agent and steering code already exist. They wait on floors 1 and 2, they are not thrown away.
Next: floor 1 test, then decide sensor pod or better drone (check current prices first).
