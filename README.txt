Last Updated by: Maggie Nguyen, November 27 2026.

RF SPECTRUM MONITOR - standalone demo for the Evertz 7881SA
============================================================

A web app that turns a 7881SA spectrum analyzer into an RF monitoring
station: live spectrum with anomaly detection, a waterfall, a DVB-S/S2
signal analyzer (constellation), and an automated equipment tester.
Everything runs on this PC; nothing to install.


WHAT YOU NEED
-------------
- A Windows 10 or 11 PC (64-bit).
- A 7881SA on the same network, reachable from this PC.
- A web browser (Chrome or Edge).


START IT
--------
1. Copy or unzip the whole "RF-Spectrum-Monitor" folder anywhere
   (Desktop is fine). Keep the folder together.
2. Double-click START.bat.
   A black window opens and your browser opens http://localhost:8090.
   Leave the black window open: closing it stops the app.

The first time, Windows may ask whether to allow Python through the
firewall. Allow it only if other computers need to open the pages
(they use the "Network:" address printed in the black window).
Clicking Cancel is fine for using it on this PC.


FIRST-TIME SETUP (once per analyzer)
------------------------------------
1. On the RF Spectrum page, click Settings.
2. Under "Connect to analyzer at", type the analyzer's IP address.
   Username/password are the analyzer's login (factory default: Admin / Admin).
3. Click Connect. "Currently <IP> / <netmask>" appears when it can reach it.
4. Close Settings. Within a few seconds the Analyzer tile shows the sweep
   range and "Last sweep" counts up.
5. The app now learns what's normal at this site: about 5 minutes
   (the Baseline tile shows a percentage). Keep your demo transmitters
   OFF while it learns, or it will treat them as normal.
   To relearn later (new room, new site): click "Relearn baseline".


THE PAGES
---------
RF Spectrum         Live sweep of the whole band (1.5 MHz - 6.7 GHz).
                    New signals appear under Anomalies; one that stays
                    for about a minute is "Registered" and raises an
                    incident. Settings adjust sensitivity and ignored bands.
                    "Signals - CFAR" lists every signal standing out from
                    the noise around it on the latest sweep (no baseline
                    needed); the purple dashed line is that threshold.
                    Drag across the chart, or use the magnifier buttons,
                    to zoom in on a frequency range; Reset Zoom shows the
                    full band again. The wave button opens the zoomed
                    range in the Waterfall at full resolution.

Waterfall &         Signal history as a waterfall (colour = strength).
Analyzer            Drag to select, scroll to zoom, double-click for a marker.
                    "Focus analyzer" sweeps a <= 200 MHz span in detail.
                    View > "Signal analyzer" shows a DVB-S/S2 constellation
                    and SNR (needs a satellite-type carrier on the input).
                    Its "Constellation Analysis" measures MER, EVM, link
                    margin, phase noise, I/Q errors and amplifier
                    compression from the constellation.

Equipment Test      Checks a transmitter against its assigned frequency,
                    power and limits; prints a pass/fail report. Pick a
                    preset (e.g. "RFID Test 1") or enter values, press
                    Start, and key the transmitter when prompted.
                    "Locate" finds an unknown transmitter's frequency.
                    NEVER connect a transmitter straight to the analyzer:
                    it is damaged above +10 dBm. Use a power-rated
                    attenuator, or test over the air.

Analysis >          Finds every carrier in a band (e.g. L-band 950-2150 MHz)
Blind Scan          and demodulates each one: standard, symbol rate,
                    modulation, SNR/MER. About 5 s per carrier try; locked
                    carriers can go straight to the Signal analyzer or
                    Carrier watch.

Incidents           Every registered anomaly, with Acknowledge / Close.
                    "Clear all" gives a clean list before a demo.


STOP IT
-------
Close the black window (or press Ctrl+C in it).


GOOD TO KNOW
------------
- Changing the analyzer's own IP: Settings > "Analyzer's own IP address".
  The analyzer may restart; the app follows it to the new address.
  Only do this when the new address is reachable from this PC.
- Everything the app remembers (settings, baseline, incidents, test
  results, presets) is in the "data" folder. Delete that folder (with the
  app stopped) to reset to a fresh install.
- Copying the folder to another computer: the copy starts fresh there
  (no old incidents, events, baseline, recordings or test results). What
  it brought along is moved to "data_archive", not deleted.
- The learned baseline is tied to the analyzer it was learned on. It is
  only shown once that analyzer answers; a different analyzer gets a new
  baseline (about 5 minutes).
- Different port (e.g. 8090 is taken): open a Command Prompt in this
  folder and run:   START.bat --port 8095
- Only one copy should drive an analyzer at a time. If the black window
  says "already running elsewhere", another copy is already running.


TROUBLESHOOTING
---------------
"The spectrum monitor service isn't running"
    Close the black window and double-click START.bat again.

Status shows an error like "cannot reach ..."
    The PC can't reach the analyzer. Check the IP in Settings, the cable,
    and that the PC is on the analyzer's subnet (try opening
    https://<analyzer IP> in the browser).

"login rejected by the analyzer"
    Wrong username/password in Settings.

The black window closes immediately or says the port is in use
    Another copy is running, or another program uses port 8090.
    Use START.bat --port 8095.
