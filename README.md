# PhotoFrame for Raspberry Pi 4B + touchscreen

Turns a Raspberry Pi with a touchscreen into a photo frame that:

- **Boots straight into a fullscreen slideshow.** Nothing to click, and it recovers by itself if the browser ever crashes.
- **Takes uploads over WiFi.** Open the address shown on the frame (or scan its QR code) from any phone or computer on the same WiFi, then pick photos. New photos appear on the frame right away. Duplicates are skipped and phone photos are rotated the right way up.
- **Has a full touch settings screen.** Tap the frame, then **Settings**:
  - **Slideshow:** time per photo, transition (fade, slide, zoom, Ken Burns, none), speed, shuffle, newest/oldest first or by date taken, fit or fill, blurred background, clock, captions, date taken
  - **Photos:** the upload QR code, plus choosing which photos appear in the slideshow (hide/show without deleting), adding captions, and deleting. Deleted photos stay in **Recently deleted** for 30 days.
  - **Screen:** brightness, screen rotation, sleep now, night schedule (screen off/on times; a tap wakes it)
  - **WiFi:** scan, connect (with an on-screen keyboard), hidden networks, forget saved networks, start the setup hotspot
  - **Status:** a live check on the frame: CPU temperature, processor use, memory, storage (and how much the photos take), power supply (whether it's getting enough, plus the exact voltage on a Pi 5), network, address, photo count and uptime. Refreshes every few seconds.
  - **Frame:** frame name, optional welcome message, optional upload PIN, hotspot name/password, check for and install updates, exit frame mode, restart display, reboot, shut down
- **Makes the most of the screen.** Two tall photos are shown side by side instead of one with empty space around it. With the frame turned upright, two wide photos are stacked instead.
- **Brings back old photos.** With shuffle on, photos taken on today's date in earlier years come up first, marked "On this day in 2021".
- **Backs up.** From a phone or computer, **Manage photos → Download all photos** saves every photo as it was uploaded in one zip file.
- **Sets up WiFi on first boot.** If the frame can't reach any WiFi, it starts an open network called **PhotoFrame-Setup** (no password). Join it on a phone and a "sign in to network" page pops up by itself, just like hotel WiFi. Pick your home WiFi, type its password, and the frame connects. It then shows a QR code for adding photos. You can also set up WiFi straight on the touchscreen.
- **Survives power cuts.** If the router comes back slower than the Pi, the frame keeps retrying your saved WiFi every 5 minutes while nobody is using the setup hotspot.

Settings work the same from a phone: open the upload page and tap **Manage photos**.

| | |
|---|---|
| ![Slideshow controls](docs/screenshots/08-tap-controls.png) | ![Upload from a phone](docs/screenshots/06-phone-upload.png) |
| ![First boot WiFi setup](docs/screenshots/01-first-boot-join-setup-wifi.png) | ![Choose which photos show](docs/screenshots/10-settings-photos.png) |
| ![Two tall photos side by side, with captions](docs/screenshots/19-side-by-side.png) | ![Adding a caption](docs/screenshots/20-photo-caption.png) |

More in [docs/screenshots](docs/screenshots).

**Giving it as a gift?** Print [docs/QUICK-GUIDE.md](docs/QUICK-GUIDE.md) and put it in the box. It's a one-page guide for whoever receives the frame.

---

## What you need

- Raspberry Pi 4B, power supply, microSD card (16 GB or more)
- A touchscreen: the official Raspberry Pi Touch Display (1 or 2), or any HDMI + USB touchscreen
- A computer to flash the SD card

## 1. Flash the SD card

1. Install **Raspberry Pi Imager** from <https://www.raspberrypi.com/software/>.
2. Choose **Raspberry Pi 4** → **Raspberry Pi OS Lite (64-bit)** → your SD card.
   *(The Desktop version also works; the installer switches it to boot into the frame instead of the desktop.)*
3. When Imager offers **OS customisation**, set:
   - hostname: `photoframe`
   - a username and password (remember them)
   - your WiFi name, password and country (optional: you can also set WiFi later on the frame)
   - **Services → Enable SSH**
4. Write the card, put it in the Pi, connect the screen and power it on. Give it 2–3 minutes on first boot.

## 2. Install

Connect to the Pi from your computer (`ssh <your-username>@photoframe.local`), or log in on the screen with a keyboard. Then run this one line:

```bash
curl -fsSL https://raw.githubusercontent.com/LunarcatOwO/pi-photoframe/main/install.sh | sudo bash
```

It installs everything it needs, downloads PhotoFrame into `/opt/photoframe/src`, sets it to start when the Pi turns on, and asks whether to restart. Say yes and the frame starts.

*This needs the GitHub repository to be public. If it's private, clone it with your GitHub login first and run the installer from there:*

```bash
git clone https://github.com/LunarcatOwO/pi-photoframe.git
cd pi-photoframe
sudo ./install.sh
```

*(Unzipping `photoframe.zip` and running `sudo ./install.sh` inside it works too.)*

The install takes about 5–10 minutes. Most of that is downloading Chromium. After the reboot the frame starts by itself every time the Pi powers on.

Optional settings for the installer:

```bash
curl -fsSL https://raw.githubusercontent.com/LunarcatOwO/pi-photoframe/main/install.sh | sudo WIFI_COUNTRY=US PF_HOSTNAME=livingroom bash
```

## 3. Use it

- **Name and welcome message:** under Settings → Frame you can rename the frame and add an optional welcome message. Both show on the welcome screen and the upload page.
- **Add photos:** the frame shows its address (for example `http://192.168.1.42` or `http://photoframe.local`) and a QR code. Point your phone camera at the code (your phone must be on the same WiFi as the frame) and tap **Choose photos**. Tap the frame and then **Add photos** any time to see the code again.
- **Controls:** tap the frame for ◀ ⏯ ▶, Add photos and ⚙ Settings. Swipe left or right to change photos.
- **Settings close themselves:** after 3 minutes with nobody touching the screen, the frame goes back to the slideshow.
- **Leaving frame mode:** Settings → Frame → **Exit frame mode** closes the slideshow and shows the Pi's login screen (or the desktop, if the Pi has one). Phones can still upload. To come back, restart the frame, tap **Start frame mode** in Settings from a phone, or type `photoframe start` on the Pi.
- **Moving the frame to a new place:** it starts the setup hotspot by itself when it can't find your old WiFi. You can also go to Settings → WiFi → Start setup hotspot.

## Notes on screens

- **Brightness and night sleep:** the official Raspberry Pi touch displays support real backlight control, so the screen actually turns off at night. Most HDMI touchscreens don't let software control the backlight. On those, brightness is greyed out and night mode shows a pure black screen instead.
- **Rotation:** Settings → Display → Screen rotation turns the picture and the touch input together.

## Where things live

| What | Where |
|---|---|
| App | `/opt/photoframe` (the downloaded copy the updater uses is `/opt/photoframe/src`) |
| Photos, thumbnails, settings | `/var/lib/photoframe` (originals are kept in `originals/`, recently deleted ones in `trash/`) |
| Services | `photoframe.service` (web server, port 80), `photoframe-kiosk.service` (cage + Chromium on the screen), `photoframe-update.service` (runs an update from Settings; log in `/var/lib/photoframe/update.log`) |

## Troubleshooting

```bash
photoframe status                                   # are they running?
photoframe logs                                     # recent logs
photoframe start | stop                             # turn frame mode on or off
sudo systemctl status photoframe photoframe-kiosk   # more detail
journalctl -u photoframe -n 100                     # server log
journalctl -u photoframe-kiosk -n 100               # display log
sudo systemctl restart photoframe-kiosk             # restart the display
```

- **Black screen, or nothing at all:** check the kiosk log above. Make sure `/boot/firmware/config.txt` still has `dtoverlay=vc4-kms-v3d` (it does by default).
- **WiFi list is empty while the setup hotspot is on:** the Pi's WiFi chip can't scan well while it is running a hotspot. Use **Other / hidden network** and type the name, or tap **Try saved WiFi**.
- **"The frame's storage is full":** the frame keeps some space free so the Pi keeps working. Delete photos you don't need, then upload again. Recently deleted photos are cleared by themselves when space runs out.
- **Need a terminal on the Pi:** SSH in, or press Ctrl+Alt+F2 on a keyboard plugged into the Pi.

## Updating

On the frame, open **Settings → Frame → Updates** and tap **Check for updates**, then **Update now**. It downloads the latest version from GitHub, reinstalls it and restarts the screen. Photos and settings are kept. You can also run the same install line again over SSH.

The in-app updater needs the repository to be public (or the Pi to have its own access to it).

## Uninstall

```bash
sudo /opt/photoframe/src/uninstall.sh          # keeps your photos
sudo /opt/photoframe/src/uninstall.sh --purge  # also deletes photos
```

## Security

The frame is meant for your home network. Anyone on the same WiFi can open the upload page. Set an **Upload PIN** under Settings → System to require it for uploads, deletes and settings changes from other devices. The frame's own screen never asks for the PIN.
