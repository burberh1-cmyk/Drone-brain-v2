# Speed

Measure on the owner's laptop, with real recordings, before changing anything. A fast machine hides the problem. A speedup must give the same answers as before, and that has to be checked, not assumed.

Measured Dec 31, 2026 on the owner's 4-core laptop:

| Part | Time | Notes |
|---|---|---|
| Learner at startup, 242 recordings | 15.9 s, now 0.74 s | Lessons are kept in `settings/agent_lessons.npz`. Changing `agent_learn.py` or `agent_state.py` redoes them once |
| Finding its spot in the room | about 400 ms a picture | Matching 1,500 details against 15,903 spots |
| Sight: distance and people | 214 ms | The distance model is 124 ms of it |
| Sight, also looking for odd things | 367 ms | |
| Recognizing saved places | 41 ms | |
| Following the slide | 3 ms | |

Tried for the room spot and no faster: sorting only strong matches, OpenCV's brute-force matcher, OpenCV's batch distance. Approximate matching has not been tried, and it could change the answers.
