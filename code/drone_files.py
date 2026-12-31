"""Where everything lives. Every program calls home() first.

DroneProject
  RUN ....bat          the things you double-click
  code                 the programs
  settings             what it has learned, trims, calibration
  flights / DATE       a video and a data file for each flight
  photos, places, maps
"""
import os
import time

SETTINGS, FLIGHTS, PHOTOS = "settings", "flights", "photos"


def home():
    here = os.path.dirname(os.path.abspath(__file__))
    os.chdir(os.path.dirname(here) if os.path.basename(here) == "code" else here)
    for folder in (SETTINGS, FLIGHTS, PHOTOS, "places", "maps"):
        os.makedirs(folder, exist_ok=True)


def setting(name):
    return SETTINGS + "/" + name


def today():
    folder = FLIGHTS + "/" + time.strftime("%Y-%m-%d")
    os.makedirs(folder, exist_ok=True)
    return folder + "/"
