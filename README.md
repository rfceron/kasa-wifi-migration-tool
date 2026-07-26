# kasa-wifi-migration-tool

Move a house full of TP-Link **Kasa** smart devices (plugs, dimmers, switches, bulbs,
light strips) to a new WiFi network **without factory-resetting a single one**, from
a small local web UI.

Built for the classic home-lab moment: you created a dedicated IoT SSID/VLAN and now
face re-onboarding dozens of devices through the Kasa app, one by one. This tool does
it in one afternoon: it discovers every device, tells each one to join the new
network, and confirms where it landed. Tested on these models, migrating across
VLANs: HS220 and KS230 dimmers, KL125 bulbs, KL400L10 light strips, and EP40
outdoor plugs. Every one switched cleanly.

Newer Kasa (KLAP firmware) and **Tapo** plugs, bulbs, and light strips are also
compatible through the same python-kasa stack; they additionally require your
TP-Link account credentials (see notes below). Tapo cameras are not supported.

![Device board](docs/screenshots/board.png)

## Features

- **Discovery**: finds every Kasa device on your network (UDP broadcast), and keeps
  tracking devices after they move to another VLAN (unicast probing).
- **Truthful status**: each device is asked which SSID it is *actually* connected
  to. Green means it matches your destination; purple means it doesn't.
- **One-time setup**: pick the destination WiFi from a scanned list of real networks
  (the scan is done by a Kasa device's own 2.4 GHz radio, so everything listed is
  joinable) and enter the password once. Settings live in your browser, not on disk.
- **Move / Move all**: per-device or everything at once, always behind a
  *Confirm change* dialog. If a device can't join, its firmware reverts it to the old
  network on its own, which is the safety net that makes this low-risk.
- **Automatic verification**: after a move the tool searches for the device on other
  known subnets and reports its new IP.
- **Fully local**: everything stays on your own network (classic Kasa devices;
  newest KLAP-firmware devices may need TP-Link credentials, see below).

## Install & run

Run it on a computer connected to the same network as the devices.

### Easiest: download the app

1. Go to the [latest release](https://github.com/rfceron/kasa-wifi-migration-tool/releases/latest).
2. Download the file for your system:

   | System | File |
   |---|---|
   | macOS (Apple Silicon) | `kasa-wifi-macos.zip` (unzip, then open `kasa-wifi`) |
   | Windows | `kasa-wifi-windows.exe` |
   | Linux | `kasa-wifi-linux.zip` (unzip, then run `./kasa-wifi`) |

3. Open it. Your browser opens the tool automatically.

The app is not code-signed, so your computer will ask for a one-time approval:

- **macOS** blocks the first open with *"Apple could not verify kasa-wifi is
  free of malware"*. Click **Done** (not *Move to Trash*), then go to
  **System Settings → Privacy & Security**, scroll down to the message about
  kasa-wifi, and click **Open Anyway**. Open the app again and confirm. From
  then on it opens normally.
- **Windows** shows a SmartScreen notice: click **More info**, then
  **Run anyway**.

Intel Macs are not covered by the prebuilt app; use the Python route below.

### For Python users

Requires Python 3.11+.

**Run without installing** (with [uv](https://docs.astral.sh/uv/) or
[pipx](https://pipx.pypa.io/)):

```sh
uvx --from git+https://github.com/rfceron/kasa-wifi-migration-tool kasa-wifi
# or
pipx run --spec git+https://github.com/rfceron/kasa-wifi-migration-tool kasa-wifi
```

**Or install from a clone:**

```sh
git clone https://github.com/rfceron/kasa-wifi-migration-tool
cd kasa-wifi-migration-tool
pip install .
kasa-wifi            # optional port: kasa-wifi 9000
```

Then open **http://localhost:8484**.

## How to use

**1. First run.** The tool discovers your devices and automatically asks one of them
to scan the air. Pick your destination network, type its WPA2 password, and press
**Save WiFi** (that only stores settings in your browser; nothing moves yet).

![First run](docs/screenshots/first-run.png)

**2. Move devices.** Press **Move** on one device (start with a plug you can
physically unplug!) or **Move all**. Review the confirmation and confirm.

![Confirm change](docs/screenshots/confirm-change.png)

**3. Watch it land.** The tool waits for the device to switch, then finds it and
reports its new IP. The status tiles turn green as devices arrive on the destination
network. If a device can't join (wrong password, weak signal), it reverts and
reappears on its old network, so nothing is lost.

### Moving to a different VLAN?

The tool keeps working after devices cross VLANs, with two requirements on your side:

- Your firewall must allow traffic **from this machine's network into the IoT
  network** (e.g. in UniFi: allow established/related plus new connections from
  trusted to IoT, block new connections from IoT to trusted).
- The very first cross-VLAN move can't be auto-verified, since the tool doesn't yet
  know any IP on that subnet. Check your router's client list once; every move after
  that is verified automatically.

## Notes & caveats

- Kasa devices speak **2.4 GHz WPA2** only, so the destination network must support that.
- Some older models reportedly ignore the WiFi-change command
  (HS200/HS210/HS103/HS105/HS107/KP400 in community reports). The failure mode is
  harmless: the device just stays where it is. Test one device first.
- Tapo devices and newest-firmware Kasa devices (KLAP protocol) only talk to the tool
  after a TP-Link login. Click **TP-Link account** in the settings bar and enter the
  same email and password you use in the Kasa/Tapo app; those devices then appear and
  move like any other. The login is kept only for the current browser session
  (closing the tab forgets it) and only in the server's memory, never on disk.
  (Headless alternative: `KASA_USERNAME` / `KASA_PASSWORD` env vars.) The WiFi-change
  commands are implemented for them in python-kasa, though this tool's author has
  primarily exercised the classic Kasa models listed above.
- `DISCOVERY_TARGET` env var overrides the discovery broadcast address
  (default `255.255.255.255`) for multihomed machines.
- The tool keeps one cache file, `~/.kasa-wifi/known_devices.json`, remembering
  device IPs seen on other subnets so they stay visible across restarts. Your
  WiFi password is kept in the browser's localStorage only.

## License & credits

This project is licensed under the **GNU General Public License v3.0** (see
[LICENSE](LICENSE)).

All device communication is powered by
[python-kasa](https://github.com/python-kasa/python-kasa) (GPL-3.0), the excellent
community-maintained library for TP-Link Kasa and Tapo devices; this tool exists
thanks to their work. TP-Link and Kasa are trademarks of TP-Link Corporation; this
project is not affiliated with or endorsed by TP-Link.

Made by [@rfceron](https://github.com/rfceron).
