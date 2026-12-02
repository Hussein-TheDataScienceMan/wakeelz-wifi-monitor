# Wakeelz Wi-Fi Monitor

A Windows app that watches your home internet and Wi-Fi and tells you, in plain words, what's wrong and where:
your Wi-Fi, your phone line, or your internet provider.

Made for homes in Egypt on **WE (Telecom Egypt) VDSL** with the **ZTE ZXHN H188A** router, the one WE gives most
customers. It also runs with any other router in a basic mode.

## What it shows
- **Is the internet OK right now**, and if not, which part is at fault: Wi-Fi, the phone line to WE, or WE's
  network (for example "YouTube and Google fail while Facebook works" = a routing problem inside WE).
- **Connection history**: a timeline of how long the connection was excellent, good, unstable or down.
- **The phone line**: speed the line is connected at vs what it could carry, noise margin, signal loss, line errors,
  with what each number means. Useful when you talk to WE support or a technician.
- **Who's connected**: every device on your network, when it joined and left, and which are active now.
- **Usage**: data used per day and per Wi-Fi band, and this laptop's own usage.
- **Speed tests** (on demand or scheduled) and a **report** you can save and show WE.
- **Block a device's internet** and **restart the router** from the app (ZTE H188A only).

Everything stays on your computer. The app talks only to your router and to the websites it uses to test your
connection, plus GitHub to check for updates.

## Install
1. Download `WakeelzWiFiMonitor-<version>-win64.zip` from the
   [latest release](https://github.com/Hussein-TheDataScienceMan/wakeelz-wifi-monitor/releases/latest).
2. Unzip it to a folder you own, for example `Documents\WakeelzWiFiMonitor`.
3. Run `WakeelzWiFiMonitor.exe`. Windows may say "Windows protected your PC" because the app isn't signed:
   click **More info → Run anyway**.
4. The app opens on **Settings → Router**: enter the router address (usually `192.168.1.1`), username (usually
   `admin`) and the password from the sticker under the router, press **Test connection**, then **Save and connect**.

It starts with Windows and sits in the tray (switch this off in Settings). Your history and settings are kept in
`%LOCALAPPDATA%\Wakeelz Wi-Fi Monitor`.

## Updates
The app checks for a new version twice a day. When one is out, **Settings → Updates → Install update** downloads it,
checks it isn't damaged, closes the app, replaces the program files and opens it again. Your history and settings
are kept.

## Routers
| Router | Support |
| --- | --- |
| ZTE ZXHN H188A (WE) | Full: devices, Wi-Fi traffic, phone line, blocking, restart |
| Anything else (e.g. Huawei DN8245V, HG630, DG8045) | Basic: devices, internet quality, websites, speed tests, this laptop's usage. No phone-line readings, blocking or restart |

## Run from source
```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\pythonw -m wifimon
```
Build the exe: `pip install pyinstaller`, then `powershell -ExecutionPolicy Bypass -File build.ps1`.

## License
MIT. See [LICENSE](LICENSE). Fonts: Barlow, SIL Open Font License (`web/fonts/OFL.txt`).
