#!/usr/bin/env python3
"""LSC DJ Sync: make LSC Smart Connect (Tuya) wifi bulbs move with your DJ set, live.

  python lsc_dj.py                    -> open the app (a window with buttons for everything; = start.bat)
  python lsc_dj.py setup              -> make lamps.json from tinytuya's devices.json
  python lsc_dj.py test               -> test the lamps (colours, response time)
  python lsc_dj.py check              -> check whether everything is ready for a set
  python lsc_dj.py run                -> start the light show (with a dashboard for your phone)
  python lsc_dj.py run --calibrate    -> tune the timing (white flash on the beat)
  python lsc_dj.py analyze SET.wav    -> analyze a recording: HTML report with a light show preview
  python lsc_dj.py audio              -> list audio devices

All code lives in the lscdj folder; this file only starts it.
"""
import os
import sys

if sys.version_info < (3, 8):
    sys.exit("LSC DJ Sync needs Python 3.8 or newer.")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


if __name__ == "__main__":
    if sys.argv[1:2] in ([], ["app"], ["gui"]):        # the app installs the packages it misses by itself
        from lscdj import packages
        if not packages.ensure():
            sys.exit(1)
    from lscdj.cli import main
    main()
