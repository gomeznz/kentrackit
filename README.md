<p align="center"><img src="docs/logo.svg" alt="KenTrackIt" width="320"></p>

# KenTrackIt

A Raspberry Pi replacement for Kenwood KAS-20. It reads GPS reports from a Kenwood NX-series
radio's data port and shows the units on a live map in any browser on the network.

**It only listens for now.** It runs alongside KAS-20 and never transmits. Polling will be
added once the poll command has been captured (see *Roadmap*).

## What it does

- Shows live positions with names, colours, heading arrows and live/stale/lost status
- Keeps a history for each unit, with track replay (10× to 1200×) and CSV export
- Lets you name units and pick their colours (saved on the Pi)
- Shows channel busy and serial link status, and mirrors the monitor radio's display
- Caches map tiles on the Pi. Pan around the operating area once while it's online and the
  map then works offline
- Corrects its own clock from GPS time if the Pi's clock is wrong (no RTC or NTP on site)
- Logs sequence-counter gaps from the radio, which show if any serial data was lost
- **Zones and alerts:** draw circles or areas on the map; alerts when units enter or leave,
  stop reporting, or exceed a speed limit. Acknowledge them from the Alerts tab
- **Emergencies:** red banner, pulsing marker and a repeating alarm on every open screen until
  acknowledged. Triggered by words on the monitor radio's display (configurable); there's a
  test button under Settings → Alerts
- **Trip and stop reports** (`/reports`): fleet summary per day or range, then per unit a route
  map, numbered stops (named by zone) and trips with distance and top speed. Print or CSV
- **Dispatch screen:** trails (last N minutes), follow a unit, and a full-screen wall display
  (`/?wall=1` opens straight into it, handy for a kiosk screen)
- **Most Active leaderboard** (🏆 button on Reports, opens full screen): podium and ranking of the
  busiest units today / 7 / 30 days, by overall score, distance, time moving, talk time or calls.
  "Auto" rotates through the rankings for a wall screen; arrow keys switch, F toggles full screen
- **Channel activity** (`/channel`): every transmission logged (voice, data, polls) with
  duration and unit; airtime charts, busy-hours heatmap, per-unit airtime, CSV. Live **on air**
  indicator, and the talking unit pulses on the map. Stuck-carrier alert after 2 minutes
- **Coverage map** (Coverage button on the map): built from the fleet's own traffic. Every report
  is "heard here"; missed polls (and, before KenTrackIt polls, missed reports while moving) are
  "not heard", spread along the route between where a unit went quiet and where it came back
- **Smart polling** (Settings → Polling, off by default): moving units often, parked units
  rarely, emergencies constantly, waits for a clear channel, Poll now from the map. Test mode
  plans the schedule without transmitting. Needs the poll command captured from KAS-20
- **Voice recording** (Settings → Voice recording): every voice call recorded from the monitor
  radio's audio, filed in the transmission log, played back from the Channel page or a unit's
  panel (Recent calls). Opus (~2 kB/s) or WAV, own retention period, pauses if the disk gets low.
  Dispatchers and administrators can listen; every playback is audited
- **Raw serial capture** (Settings → Diagnostics): record what the radio sends without stopping
  the service, to decode voice-call IDs, status messages, emergencies or the KAS-20 poll
- **Users and access control:** sign-in page, Administrator / Dispatcher / Viewer roles, optional
  per-user unit restrictions, audit log (see *Users* below)
- Settings page for every option (`/settings`, or the ⚙ on the map)
- Plays nicely with other services on the same Pi: checks a web port is free before using it,
  lists the ports already taken, and picks the radio's serial adapter by its stable name
- Runs at low CPU and I/O priority so it stays out of AirBridge's way

## Install on the Pi

Installing on an Intel NUC or other small PC instead? See [docs/install-nuc.md](docs/install-nuc.md).

```bash
ssh pi@<pi-address>
git clone https://github.com/gomeznz/kentrackit.git && cd kentrackit
sudo ./install.sh
```

The installer picks a free web port (8090, or the next free one if another service has it),
starts the service and prints the address. Open `http://<pi-address>:<port>/settings` and:

1. **Radio connection:** pick the radio's serial adapter and baud rate (9600 worked for the
   capture). The status box shows frames arriving.
2. **Web access:** set a password. If you change the port, the page checks it's free first and
   then moves you to the new address.
3. **Map:** choose the map source and set the start view.

Settings are saved to `/etc/radio-avl/config.json` and take effect straight away. The only
exception is changing the listen address, which needs **Restart service** (bottom of the page).

Logs: `journalctl -u radio-avl -f`

To upgrade, run `git pull` then `sudo ./install.sh` again. Your config and
history are kept.

## Users

| Role | Can do |
|---|---|
| Administrator | Everything: settings, users, backups, plus all of the below |
| Dispatcher | Live map, acknowledge alerts, draw/edit zones, name units, reports, CSV exports |
| Viewer | Live map and reports, read-only. Can acknowledge an emergency (recorded against their name) but can't silence the alarm, and can't acknowledge other alerts |

Any user can be limited to certain units. They then only see those units on the map, in
history, alerts, reports and exports (alerts not tied to a unit are shown to everyone).

- Manage users under **Settings → Users**; everyone can change their own password at `/account`.
- A fresh install opens a setup page to create the first administrator. Upgrading from v0.2/0.3
  turns the old single login into the first administrator account (same username and password).
- Sessions last 12 hours of inactivity, or 30 days with "keep me signed in" (use that for wall
  displays: create a Viewer account for the screen).
- 5 wrong passwords for a username locks it for 5 minutes (20 per address).
- Disabling a user, deleting them or changing their password signs them out immediately.
- **Settings → Audit log** lists sign-ins, failed sign-ins, settings and user changes, and who
  acknowledged alerts.
- Scripts can use HTTP Basic auth with any account, e.g. `curl -u alex:… http://pi:8090/api/units`.

## Dispatch console (two-way)

The **Dispatch** page (`/console`) lets a dispatcher talk to the fleet from the browser and listen to the
channel live. Pick the group or a unit, then hold the big button (or **Space**) and speak.

- **One talker at a time.** Other dispatchers see who has the floor.
- **Busy channel.** Talking over traffic is refused unless allowed in Settings.
- **Time limit.** Overs are cut off after the limit (60 s by default).
- **Logged and recorded.** Every over goes in the Channel log as *Dispatch*, with who sent it.
- **Live listen** uses the voice recording sound card. Calls the NXR makes to KenTrackIt are played on the
  console as well.
- **Emergencies** show at the top, with a button to talk straight to that unit.
- **Permissions.** Administrators and dispatchers can talk. The `talk` permission controls it.

**Talk paths** (Settings → Dispatch console):

| Path | Hardware | Who hears it |
|---|---|---|
| **K5TRA** | The monitor radio transmits: K5TRA audio out → radio mic input, K5TRA PTT (GPIO 3) → radio PTT, on the accessory connector | The radio's selected group, or one unit if the *private call dial command* is set |
| **NXR-1800 SIP** | None: KenTrackIt calls the NXR's SIP interface directly (code shared with AirBridge) | The NXR's configured group |
| **Test** | None | Nobody; everything else works, for training and testing |

Private calls need the radio to dial the unit before keying. Once we know the NX-3000's serial command
for that, enter it as the dial command, with `{id}`, `{num}` or `{num5}` like the poll command.

**The microphone needs HTTPS.** Browsers only allow the mic on secure pages:

- **Through the Cloudflare tunnel:** it just works.
- **On the office network:** set *HTTPS port* under Settings → Web access (e.g. 8443), restart the service,
  and open `https://<box>:8443/console`. The box makes its own certificate, so accept the browser's warning
  once per PC. To use your own certificate, replace `/var/lib/radio-avl/tls/cert.pem` and `key.pem`.

Listening works on plain http too.

### Testing SIP without an NXR: `tools/fake_sip.py`

A stand-in SIP endpoint, using only the Python standard library. It answers calls, records everything it hears
to WAV, and talks back. Point Settings → Dispatch console → NXR address at the machine running it, using the port
you give it.

```bash
python3 tools/fake_sip.py --port 5070 --echo 0.5                 # parrot: plays each over back 0.5 s after it ends
python3 tools/fake_sip.py --port 5070 --play group.wav --every 20 # plays a WAV after answering, then every 20 s
python3 tools/fake_sip.py --port 5070 --tone --auth secret        # 1 kHz tone; demands a SIP password
python3 tools/fake_sip.py --port 5070 --reject 486                # refuses calls (busy), to test errors
python3 tools/fake_sip.py --call 192.168.1.20:5064 --play group.wav --hangup 15   # calls KenTrackIt, like the NXR
```

Recordings go to `fake_sip_calls/`, one WAV per call. Other options: `--codec PCMA`, `--ring`, `--max`,
`--silence` (continuous RTP) and `--vad-db`/`--gap` (what counts as an over). `--help` lists them all.

## Android phone app

`android/` is the KenTrackIt app for Android 8 and later. It shows the KenTrackIt pages themselves (so it
always matches the box) and adds what a browser can't do:

- **Emergency alarms**: a loud, looping alarm over the lock screen when a unit's emergency comes in, even
  with the app closed. It stops when anyone acknowledges the emergency (or with Silence on the phone).
  Other alerts arrive as ordinary notifications.
- **Phone on the map**: with "Share this phone's location" on, the phone appears as its own unit
  (`PH0001`, named "<user> (phone)", tagged *phone*). Choose **Allow all the time** for location to keep
  sending with the screen off. Administrators can turn phone tracking off and set how often phones
  report in **Settings → Phone app**.
- **Talk**: the Dispatch page works as on a PC. On PoC radios and rugged phones the PTT key talks
  (Phone settings → Use the radio's PTT button), or any button can be chosen as the Talk key. Talking
  works while the app is on screen. The box needs HTTPS for the microphone: the Cloudflare address, or
  `web.https_port` on the LAN.
- **Updates from the box**: CI builds the APK on every change under `android/` and publishes it as the
  [app-latest release](https://github.com/gomeznz/kentrackit/releases/tag/app-latest). Upload that
  `KenTrackIt.apk` in **Settings → Phone app**; phones are offered the update, and Android phones that
  open **My account** in a browser get a download button.

The first time, the app asks for the address you use in a browser (e.g. `kentrackit.example.co.nz` or
`192.168.1.50:8080`), then you sign in as usual and stay signed in for 30 days. On phones that stop
background apps, use **Don't let battery saving stop KenTrackIt** in Phone settings.

## What's New pop-up

After an update, each user sees a short "What's new" window the first time they open the map, then not
again until the next update (it's remembered per user, on the server, so it follows them between
devices). They can open the full history any time from **My account → What's new**.

To announce an update: add a release at the top of `radio_avl/whatsnew.json` and set `VERSION` in
`radio_avl/main.py` to match. Items with `"perm": "settings"` (or `listen`, `reports`...) only show to
users who can use that feature. A brand-new user only sees the latest release, not the whole history.

## Forgotten password

On the Pi, set a new one for any user (it re-enables the account and signs it out everywhere):

```sh
cd /opt/radio-avl
sudo -u radio-avl python3 -m radio_avl --config /etc/radio-avl/config.json --reset-password alex
```

If sign-in then says "Too many failed attempts", `sudo systemctl restart radio-avl` clears the lock.
The hosted service has the same command; see [docs/hosted.md](docs/hosted.md).

## Two-factor sign-in

Each user can add a second step to signing in under **My account**: a 6-digit code from an
authenticator app (Google Authenticator, Microsoft Authenticator, 1Password...). Setup shows a QR
code, asks for one code to confirm, and gives ten one-time backup codes. It needs no outside
service, so it works on a box with no internet.

- **Policy** (Settings → Users): optional, required for administrators, or required for everyone.
  When it's required, people set it up the next time they open KenTrackIt, before anything else.
- **Lost phone:** a backup code, or an administrator presses **Reset two-factor** on the user. If
  nobody can get in, the command-line password reset clears it too.
- Accounts with two-factor can't be used with a password alone from scripts (HTTP Basic).
- The station tablet's board link and the wall display link don't sign in, so they aren't affected.
- ASI administrators set up their own on `/hub`, and can reset each other's.

The QR code is drawn by `static/qrcode.js` (qrcode-generator by Kazuhiko Arase, MIT licence).

## Status messages

**Settings → Status messages** names the status numbers the radios send, so the unit list and the
activity log show "On scene" rather than "status 203". A status can also mean the radio was
**switched on** or **switched off**: program the radios to send a status at power-on and power-off and
list those two numbers. The unit list and the sign-out board then show the radio as switched on or
off, with no GPS fix needed. Anything heard from a radio that said it was off (a call, a position)
clears "off". The emergency and reset statuses stay under Alerts.

## Radio sign-out

For a bank of shared radios (e.g. 10 portables at a fire station). On the **Radios** page people tap
their name and the radio they're taking; until it's returned the radio is called by their name and
number, e.g. "Alex (0001)", on the map, in alerts, emergency pushes, reports and the LCD. The unit ID
(U00001) never changes. One radio each: taking another returns the first, and taking a radio someone
else has hands it over. Every sign-out is kept (Radios page, last 7 days, with a CSV).

- **Turning it on:** on a box, Settings → Radio sign-out; on the hosted service ASI ticks *Radio
  sign-out* under the company's **Manage** on `/hub`.
- **The crew list** is on the Radios page (administrators and dispatchers). The people don't need
  KenTrackIt logins.
- **Photos:** the camera button beside a name under People adds a photo of that person. The browser
  crops it square and scales it to 240 px before it is sent, so phone photos are fine. Anyone
  without a photo gets a badge with their initials (Corey D → CD). The station tablet shows the
  photos but can't change them.
- **Status tags:** administrators and dispatchers can set a radio to *Out of service* (or any tag you
  define, with a note such as "battery fault") from the board; a tagged radio can't be signed out
  until it's set back to *Available*. The tags and the *Free* / *Assigned* wording are customisable.
- **Settings → Radio sign-out:** which radios are on the board (empty = every radio heard; `1 2 3`
  means U00001–U00003), automatic return after a shift, and a **board link** for a station tablet
  that opens only the sign-out board without signing in.

## iPhone app (testing)

`ios/` is the KenTrackIt app for iPhone (iOS 16 or later): the KenTrackIt pages, phone location
sharing, emergency alerts with a full-screen alarm, and talking on the Dispatch page (over `https://`).
It runs in the simulator or on your own iPhone with a free Apple ID; no developer account needed yet.

1. On the Mac: `git clone https://github.com/gomeznz/kentrackit.git`, then open
   `ios/KenTrackIt.xcodeproj` in Xcode.
2. **Simulator:** pick an iPhone at the top of the window and press **Run** (▶).
3. **Your iPhone:** Xcode → Settings → Accounts → add your Apple ID. Then select the **KenTrackIt**
   target → **Signing & Capabilities** → Team: *your name (Personal Team)*. If it says the bundle
   identifier is taken, change it to something of your own (e.g. `nz.co.asiltd.kentrackit.alex`).
   Plug the phone in, turn on **Developer Mode** on it (Settings → Privacy & Security), choose it at
   the top of Xcode and press **Run**. The first time, trust the developer on the phone: Settings →
   General → VPN & Device Management. Builds signed this way last 7 days; press Run again to renew.

**Alerts with the app closed (Apple push).** With ASI's Apple Developer account:

1. In Xcode, **Signing & Capabilities** → Team: *Advanced Systems Integration 2022 Limited*. The
   project already asks for Push Notifications; Xcode registers the app ID for you.
2. On developer.apple.com → **Certificates, Identifiers & Profiles → Keys → +**: name it
   "KenTrackIt push", tick **Apple Push Notifications service (APNs)**, continue, register, and
   **download** the `AuthKey_XXXXXXXXXX.p8` file (Apple only allows this once; keep it safe).
3. Upload it with its Key ID and ASI's Team ID (Membership page): on a box in **Settings → iPhone
   alerts**, on the hosted service in **/hub → iPhone alerts** (one key for every company).
4. On the iPhone, sign in to KenTrackIt and allow notifications, then press **Send a test to my
   iPhone** in Settings. Close the app and try again: the test still arrives.

Builds run from Xcode use Apple's test (sandbox) push service; TestFlight and App Store builds use
the real one. The server handles both. **Critical Alerts** (sound on silent and through Do Not
Disturb) need Apple's approval: request it at developer.apple.com/contact/request/notifications-critical-alerts-entitlement,
then tick *Critical Alerts* in the push settings once it's granted.

Without push set up, alerts arrive while the app is open, or with the screen off while it's sharing
the phone's location (choose **Always** for location).

## Hosted service (many companies on one server)

`radio_avl/hub.py` runs KenTrackIt for many companies on one server, each with its own database,
users and settings. Each site's Pi becomes that company's **gateway**: under **Settings → Hosted
service** it sends the radio's data up with the company's gateway key, keeping it on disk while the
internet is down. ASI adds companies, issues gateway keys, sets each company's rate (monthly fee,
per radio, per user and per phone, with optional tiers and dated price changes), runs monthly
statements with CSV export and opens support sessions at `/hub`; `/hub/dashboard` is a status
screen for the office wall (which companies are live, packets, positions, alerts, server health).

Install it on a server or VM with `sudo ./install-hub.sh`, then follow [docs/hosted.md](docs/hosted.md)
(Cloudflare address, first company, connecting a Pi, backups). Voice recording and talk-back still run
on the site's Pi for now.

To try it on a PC: `python3 -m radio_avl.hub --data /tmp/hub --port 8100`, open
`http://localhost:8100/hub`, add a company, then point a test box (`--replay` works) at it.

## Files

| Path | What |
|---|---|
| `/opt/radio-avl/` | Program |
| `/etc/radio-avl/config.json` | Settings |
| `/var/lib/radio-avl/avl.db` | History (SQLite). Back this up |
| `/var/lib/radio-avl/tiles/` | Cached map tiles |
| `/var/lib/radio-avl/uplink-spool.jsonl` | Radio data waiting for the hosted service (only while it's unreachable) |

## Testing without the radio

Replay a capture made with `nxdn_listen.py`:

```bash
python3 -m radio_avl --config test.json --replay raw_20261030_152012.log
```

Here `test.json` contains `{"data_dir": "test-data", "web": {"port": 8091}}`. Open port 8091
afterwards. Add `--speed 10` to replay in (sped-up) real time. Parser tests:
`python3 tests/test_kenwood.py`

Simulated fleet (5 units driving around Invercargill, with stops, a speeding run, an overdue
unit, a status change and an emergency):

```bash
PYTHONPATH=. python3 tools/simulate.py --hours 3 > demo.log
python3 -m radio_avl --config test.json --replay demo.log
```

## Voice recording hardware

The NX radio decodes the NXDN voice itself, so KenTrackIt records its audio output; nothing
needs to decode AMBE+2. Connect the monitor radio's receive audio (accessory connector or speaker
line) to a USB sound card or a K5TRA board on the Pi. It must be a **different** sound card from
AirBridge's, as ALSA devices can only be opened by one program. Pick it under Settings → Voice
recording and use the level meter (aim for peaks around −12 dB; set gain with `alsamixer`).

Make sure the customer has agreed to voice logging and their staff know calls are recorded.

## Front-panel LCD (optional)

A 20×4 character LCD with a PCF8574 I2C backpack (the common blue one, about $15) shows the station's status
without a screen or browser:

```
KenTrackIt     13:42      title and clock
ΨON AIR MORRIS   12s      who's talking right now (or "Channel clear" / "NO RADIO LINK")
Last MORRIS       3m      the last voice caller
Units 8/10  Alerts 0      rotates: units heard, calls today, the web address
```

An emergency takes over the screen and flashes the backlight until it's acknowledged on the map.

1. Wire it to the Pi header: GND → pin 6, VCC → pin 2 (5 V), SDA → pin 3, SCL → pin 5. The I2C bus is shared,
   so it's fine alongside other I2C devices.
2. `sudo raspi-config` → Interface Options → I2C → Yes, then `sudo ./install.sh` again (adds the service to
   the `i2c` group) and `sudo systemctl restart radio-avl`.
3. Settings → Front-panel display → **Find it**, tick **Use a front-panel display**, Save.

If the text is blank or solid blocks, turn the small contrast pot on the back of the backpack.
No extra Python packages are needed.

## Testing polling without radios

`tools/fake_radio.py` creates a virtual serial port with a pretend radio: three units driving
around that answer polls, one that never answers, a coverage hole to the north, and the odd voice
call. Point Settings → Radio connection at the port it prints, and set the poll command to
`\x02POLL{num5}\x03`.

## Status and emergency messages: still to confirm

We haven't captured a real status message or emergency yet. Until then KenTrackIt:

- raises an emergency if the monitor radio's display shows any of the configured words, and
  tries to match a unit ID in the text
- raises a "status" alert whenever the unknown `$PKNDS` fields change for a unit (the last two
  fields are likely status codes)

Send a capture of each (`nxdn_listen.py` while someone presses the emergency button and sends a
status) and the parsing can be made exact.

## Radio data format (from the 30/10/2026 capture)

Each frame is `STX` + payload + a 2-digit counter (00–99) + `ETX`.

| Payload | Meaning |
|---|---|
| `S1` / `S0` | Channel busy / clear |
| `JA` + 4 bytes | Status flags (not yet mapped) |
| `JE0` + NUL-separated text | Display text: channel, ?, zone, pop-up message |
| `T1` / `T0` | Voice call start / end (the monitor radio unmutes) |
| `gI1<id><id>` / `gI0…` | Caller ID at the start / end of a call, e.g. `gI1U00110U00110` |
| `gE<from><to><status>` | Status message, e.g. `gEU00113U00100224`: U00113 sent status **224 = emergency** to U00100 (the dispatch/KAS ID). **207** is the normal status, sent when the radio is reset. The same code is field 13 of every `$PKNDS` |
| `JE1<title>\0…` | A pop-up on the radio's screen: `Emergency / Scott`, `Status / 207 / Unit ID 25` |
| `gV<id><name>` | The caller's name as programmed in their radio, e.g. `gVU00110MORRIS` (space padded). Used as the unit's name if you haven't named it |
| `$PKNDS,...` | GPS report: time, fix, lat/lon, speed (kn), course, date, ?, ?, unit ID, ?, ? |

The unknown `$PKNDS` fields (`22.70`, `W00`, `207`, `00`) are stored with every position so
they can be identified later.

## Map tiles

Every map has a **Map / Satellite** switch (bottom right); the choice is remembered per browser.
Satellite imagery comes from Esri World Imagery out of the box (no key; commercial use is under
Esri's terms) or LINZ aerial imagery, which is sharper across NZ and licensed CC BY 4.0. Set it
under **Settings → Map → Satellite imagery**.

Choose the street map source under **Settings → Map**: OpenStreetMap (default), LINZ aerial imagery (free
API key from basemaps.linz.govt.nz), a custom tile server, or none. Tiles are cached on the Pi
per source, so switching back and forth doesn't mix them. If the Pi has no internet on site, pan
around the operating area once at the workshop and the map then works offline.

## Roadmap

1. **Polling.** Capture KAS-20's poll command from a bench setup (KAS-20 PC, `kas_sniff.py`,
   spare radio), or set the units to auto-report. Then retire KAS-20.
2. Geofences and alerts (entering or leaving a site, no report for X minutes)
3. Emergency and status messages, once captured
