# HapticBridge

Physical DirectInput pads -> virtual Xbox 360 pads (ViGEmBus), with working vibration
in any XInput game, plus a kernel HID filter so games see only the virtual pads.

## Layout

    feeder_multi.py      bridge: DirectInput input -> virtual pad, virtual rumble -> FF
    vigem_ctypes.py      ViGEmBus bindings
    ff_pad.exe           native DirectInput force-feedback writer
    hidfilter/           HidFilter.sys source (WDK), hides physical pads from games
    install_all.ps1      installer: ViGEmBus, driver, autostart task, bridge start
    backup_restore.ps1   settings/task backup and restore
    runtime/             embedded Python 3.12 (not in git)

## Install

1. `install_all.ps1` from an elevated PowerShell
2. If the driver is signed with a test certificate: `bcdedit /set testsigning on`, reboot
3. Bridge starts 30 s after logon (Task Scheduler task `HapticBridge`)

## Vibration tuning

`TUNING` in `feeder_multi.py`:

    gamma=0.35    curve shape (lower = more aggressive at the low end)
    floor=0.12    minimum drive so weak events are still felt
    min_burst_ms  minimum pulse, motors need spin-up time

Game -> motors mapping at the current settings: 51 -> 61 %, 76 -> 69 %, 100 -> 75 %,
150 -> 85 %, 200 -> 93 %, 255 -> 100 %.

## Controls

`settings.json` (hot-reloaded, no restart needed): per-pad `invert` flags and `pov_invert`.

## Logs

`feeder.log` next to the scripts. `pad_cmd.txt` accepts `rumble <percent> <ms>` and
`<pad> <button> <count> <hold_ms>` for scripted tests.

## Driver build

`hidfilter/build.cmd` in a Developer Command Prompt with WDK, or push to GitHub and take the
artifact from the `Build HidFilter driver` workflow.
