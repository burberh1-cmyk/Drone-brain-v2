# Safety rules

These hold for every change. If a change needs to break one, stop and ask the owner.

1. **Never go quiet.** The drone must hear from the laptop about 25 times a second. If it hears nothing, its motors stop in midair. An error in the loop goes to `Flight.fallback()`, which keeps sending and lands.
2. **LAND and CUT always work.** They never wait for sight, steering, the AI or a finished step.
3. **All pushes go through the limits in `drone_fly.py`.** No other file talks to the flight port in the air.
4. **Takeoff is locked** until the motor test passes: the motors stop on command, and also stop when the laptop goes silent.
5. **After a crash**, motors off, no automatic second try, and no takeoff until a person presses "I checked it".
6. **Don't cut motors on a guess.** Not sure means land.
7. **Learning has limits and a way back.** Anything learned stays inside fixed bounds. A learner without bounds once ran from 3 to 52.
8. **Some drones answer the other way round**, so gains can be negative. Use `abs()` in limits and test both signs.
9. **Only this laptop's own page may give orders.** Keep the `Host` and `X-Drone` checks on every web order.
10. **Slow work stays out of the control loop.** Put it in a thread, on the ground.
