# What we know about the drone

Measured on one "Drone Pro" (E88 style). Another one may differ.

| Thing | Value |
|---|---|
| Address | 192.168.4.153, or whatever `DRONE_IP` is set to |
| Video | Send `42 76` to UDP 8080. 640x480 JPEG in pieces with 8-byte headers, about 20 a second |
| Flying | UDP 8090, 8 bytes: `66 roll pitch throttle yaw command check 99`. Sticks rest at 128 |
| Check byte | XOR of the four sticks and the command |
| Commands | takeoff `01`, land `02`, cut `04`, level reset `80` (never tried on the real drone) |
| Answers | None on the flight port, so there is no battery level, height or position |
| Sideways push | About 6.0 picture-widths/s² for a full push, felt 0.20 s later |
| Forward push | About 3.0, felt 0.15 s later |
| Drag | Almost none. It keeps sliding until something stops it |
| Camera zoom | About 1080 px, a view about 33 degrees wide |
| Light | Under about 55 of 255 is too dark to trust |

- Joining the drone's Wi-Fi takes the laptop off the internet, so nobody can help from outside during a flight.
- Turning looks like sliding to the camera. So does climbing, a little.
- White walls give it almost nothing to track.
