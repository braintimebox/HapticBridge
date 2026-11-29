"""Rumble + input bridge for every physical pad (the "driver for all games" part).

For each physical pad the feeder starts one ff_pad.exe, creates one virtual Xbox 360 pad (ViGEm)
and bridges both directions:

    physical pad --(DirectInput, ff_pad.exe)--> virtual pad --> game
    game --(rumble)--> virtual pad --(notification)--> feeder --(force feedback)--> physical motors

Games therefore see only virtual pads that rumble properly, whatever the real hardware is. Pads
without force feedback still work as input sources; only their vibration is lost.

Run:  python feeder_multi.py            (all pads, Ctrl+C to stop)
      python feeder_multi.py --pads 0   (only the first pad)

Automation hook: writing to pad_cmd.txt presses buttons on a virtual pad, e.g.
      pad 0 r2 45 90
      pad 1 x 1 150
"""
import argparse
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from vigem_ctypes import ViGEm, XUSB_BUTTONS, XUSB_REPORT  # noqa: E402

FF_PAD = HERE / "ff_pad.exe"
LOG = HERE / "feeder.log"
CMD = HERE / "pad_cmd.txt"
MAX_PADS = 4

TUNING = dict(
    deadzone=0.01,
    gamma=0.35,
    floor=0.12,           # minimum drive so a weak event is still felt
    ceiling=1.0,
    big_scale=1.0,
    small_scale=1.0,
    min_burst_ms=250,     # the value that was confirmed working in game
    extra_ms=0,
)

# This adapter reports the Sony order for the face buttons: 0 Triangle, 1 Circle, 2 Cross,
# 3 Square; 4 L1, 5 R1, 6 L2, 7 R2, 8 Select, 9 Start, 10 L3, 11 R3. A pad with a different
# layout can be given its own map here (keyed by its DirectInput index).
PAD_BUTTONS = {
    0: "y", 1: "b", 2: "a", 3: "x", 4: "l1", 5: "r1", 8: "back", 9: "start", 10: "l3", 11: "r3",
}
PAD_TRIGGERS = {6: "l2", 7: "r2"}
POV = {0: "dpad_up", 9000: "dpad_right", 18000: "dpad_down", 27000: "dpad_left"}
AXIS_CENTER = 32767
AXIS_DEAD = 6000
POV_INVERT = False   # swap D-pad up/down; some adapters report the hat vertically flipped

# Per-pad axis polarity: DirectInput pads of the same model can disagree, and enumeration order is
# not guaranteed, so the flag is kept per pad index and can be overridden in settings.json.
INVERT = {0: True, 1: True, 2: True, 3: True}
INVERT_GUID = {}     # {"<guid>": false} — polarity per physical pad, stable across re-plugs
INVERT_PATH = {}     # {"<device path>": false} — the only reliable per-pad key on this driver


def load_settings():
    """Optional settings.json next to the scripts: {"invert": {"0": true, "1": false},
    "min_burst_ms": 150, "extra_ms": 120}. Reloaded at runtime, so a change takes effect in the
    running bridge without restarting it (a restart drops the virtual pad mid-game)."""
    import json
    for index in range(4):
        INVERT[index] = True
    INVERT_PATH.clear()
    path = HERE / "settings.json"
    if not path.exists():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    for key, value in (data.get("invert") or {}).items():
        INVERT[int(key)] = bool(value)
    for key, value in (data.get("invert_guid") or {}).items():
        INVERT_GUID[str(key).lower()] = bool(value)
    for key, value in (data.get("invert_path") or {}).items():
        INVERT_PATH[str(key).lower()] = bool(value)
    global POV_INVERT
    POV_INVERT = bool(data.get("pov_invert", False))
    if "min_burst_ms" in data:
        TUNING["min_burst_ms"] = int(data["min_burst_ms"])
    if "extra_ms" in data:
        TUNING["extra_ms"] = int(data["extra_ms"])

# Our own virtual pad shows up as a DirectInput device too ("Controller (XBOX 360 For Windows)").
# Mirroring it back would create a loop, so it is never used as a source.
VIRTUAL_NAMES = ("xbox 360 for windows", "controller (xbox")

_lock = threading.Lock()
CHAIN_REGISTRY = []     # every bridged pad, so a rumble request can be applied to all of them


def log(message):
    line = f"{time.strftime('%H:%M:%S')} {message}"
    try:
        with _lock, open(LOG, "a", encoding="utf-8") as handle:
            handle.write(line + "\n")
    except OSError:
        pass


def shape(value_255, scale):
    value = max(0.0, min(1.0, value_255 / 255.0))
    if value < TUNING["deadzone"]:
        return 0
    value = (value - TUNING["deadzone"]) / (1.0 - TUNING["deadzone"])
    value = value ** TUNING["gamma"]
    # Lift the whole range: this pad's motors start to buzz only around half duty, so a weak
    # in-game event still gets a clearly felt pulse instead of nothing.
    value = TUNING["floor"] + (1.0 - TUNING["floor"]) * value
    value = min(value, TUNING["ceiling"]) * scale
    return int(round(value * 100))


def list_devices():
    """Ask ff_pad.exe which controllers exist; returns [(index, has_ff, name)] with duplicates
    removed. This adapter family reports several identical entries for the same physical pad
    (same GUID and same device path), and opening both just reads one pad twice."""
    try:
        out = subprocess.run([str(FF_PAD), "list"], capture_output=True, text=True,
                             timeout=15, creationflags=0x08000000).stdout
    except (OSError, subprocess.SubprocessError) as exc:
        log(f"ff_pad list failed: {exc}")
        return []
    devices = []
    for line in out.splitlines():
        if not line.startswith("DEV "):
            continue
        fields = line.split("\t")
        head = fields[0]
        guid = fields[2].strip().lower() if len(fields) > 2 else ""
        parts = head.split(None, 3)
        if len(parts) < 4:
            continue
        devices.append((int(parts[1]), parts[2] == "ff", parts[3].strip(), guid))
    return devices


class PadChain:
    """One physical pad <-> one virtual pad, with rumble and input bridged both ways."""

    def __init__(self, index, has_ff, name, guid=""):
        self.index = index
        self.has_ff = has_ff
        self.name = name
        self.guid_wanted = guid
        self.running = True
        self.dead = False
        self.large = 0
        self.small = 0
        self.stamp = 0.0
        self._last_mask = None
        self._last_axes = None

        target = f"guid:{guid}" if guid else str(index)
        self.proc = subprocess.Popen(
            [str(FF_PAD), target],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1, creationflags=0x08000000)
        hello = self.proc.stdout.readline().strip()
        log(f"pad {index} '{name}': {hello}")
        self.guid = ""
        for token in hello.split():
            if token.startswith("guid="):
                self.guid = token[5:].lower()
        self.path = ""
        if "path=" in hello:
            self.path = hello.split("path=", 1)[1].strip().lower()

        self.vigem = ViGEm().connect()
        self.vpad = self.vigem.add_x360(self.on_rumble)

        threading.Thread(target=self.read_pad, daemon=True).start()
        threading.Thread(target=self.shaper, daemon=True).start()

    # --- game -> pad -------------------------------------------------------
    def log(self, message):
        """Delegate to the module-level logger (kept as a method for older call sites)."""
        log(message)

    def on_rumble(self, large, small, led=0):
        now = time.monotonic()
        if now - getattr(self, "_last_rumble_log", 0) > 0.5:
            self._last_rumble_log = now
            self.log(f"pad {self.index} rumble game large={large} small={small}")
        # With two pads connected the game may address the one that is not in your hands, so the
        # same request is applied to every bridged pad.
        for chain in list(CHAIN_REGISTRY):
            chain.large = large
            chain.small = small
            chain.stamp = now

    def send(self, command):
        if not self.proc or not self.proc.stdin:
            return
        try:
            self.proc.stdin.write(command + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def shaper(self):
        last = None
        hold_until = 0.0
        held = (0, 0)
        while self.running:
            now = time.monotonic()
            if self.large or self.small:
                held = (self.small, self.large)
                # Length carries the intensity now: a light hit is a short tap, a crash lasts longer.
                strength = max(self.large, self.small) / 255.0
                duration = TUNING["min_burst_ms"] + TUNING["extra_ms"] * strength
                hold_until = now + duration / 1000.0
            elif now > hold_until:
                held = (0, 0)
            shaped = (shape(held[0], TUNING["small_scale"]), shape(held[1], TUNING["big_scale"]))
            if shaped != last:
                # Strength is not the point on these motors: anything the game asks for is played at
                # full drive, the only thing that varies is how long it lasts.
                command = "hold 100 100" if any(shaped) else "stop"
                self.send(command)
                if command != "stop":
                    self.log(f"pad {self.index} -> motors full ({shaped[0]}/{shaped[1]}%)")
                last = shaped
            time.sleep(0.02)

    # --- pad -> game -------------------------------------------------------
    def read_pad(self):
        for line in self.proc.stdout:
            text = line.strip()
            seen = getattr(self, "_seen", 0) + 1
            self._seen = seen
            if seen <= 6:
                self.log(f"pad {self.index} raw#{seen}: {text}")
            if text.startswith("in "):
                self.mirror(text)
            elif text.startswith("caps"):
                self.log(f"pad {self.index} layout: {text}")
            if not self.running:
                break
        # ff_pad.exe ended: the pad was unplugged or lost. The main loop re-scans and rebuilds.
        self.dead = True

    def mirror(self, line):
        parts = line.split()
        if len(parts) < 9:
            return
        mask = int(parts[1], 16)
        lx, ly, lz, lrx, lry, lrz = (int(value) for value in parts[2:8])
        pov = int(parts[8])

        if parts[1] != self._last_mask:
            self._last_mask = parts[1]
            self.log(f"pad {self.index} in mask=0x{parts[1]} pov={pov}")
            known = 0
            for bit in list(PAD_BUTTONS) + list(PAD_TRIGGERS):
                known |= 1 << bit
            unknown = mask & ~known
            if unknown:
                self.log(f"pad {self.index} unmapped buttons 0x{unknown:x}")
        if pov != getattr(self, "_last_pov", None):
            self._last_pov = pov
            self.log(f"pad {self.index} pov={pov}")
        axes = (lx, ly, lz, lrx, lry, lrz)
        if self._last_axes is None or max(abs(a - b) for a, b in zip(axes, self._last_axes)) > 6000:
            self._last_axes = axes
            log("pad %d axes lx=%d ly=%d lz=%d lrx=%d lry=%d lrz=%d" % ((self.index,) + axes))

        report = XUSB_REPORT()
        for bit, name in PAD_BUTTONS.items():
            if mask & (1 << bit):
                report.wButtons |= XUSB_BUTTONS[name]
        for bit, name in PAD_TRIGGERS.items():
            if mask & (1 << bit):
                if name == "l2":
                    report.bLeftTrigger = 255
                else:
                    report.bRightTrigger = 255
        if pov in POV:
            name = POV[pov]
            if POV_INVERT:
                name = {"dpad_up": "dpad_down", "dpad_down": "dpad_up"}.get(name, name)
            report.wButtons |= XUSB_BUTTONS[name]

        def axis(raw, invert=False):
            offset = raw - AXIS_CENTER
            if abs(offset) < AXIS_DEAD:
                return 0
            value = int(offset / (AXIS_CENTER - AXIS_DEAD) * 32767)
            if invert:
                value = -value
            # Clamp AFTER inversion: +32768 does not fit a signed 16-bit axis and wraps to -32768,
            # so "up" would arrive at the game as the lowest value (down).
            return max(-32768, min(32767, value))

        invert_y = INVERT_PATH.get(getattr(self, "path", ""),
                                  INVERT_GUID.get(getattr(self, "guid", ""),
                                                 INVERT.get(self.index, True)))
        report.sThumbLX = axis(lx)
        report.sThumbLY = axis(ly, invert=invert_y)   # polarity differs per pad, see INVERT
        report.sThumbRX = axis(lz)
        report.sThumbRY = axis(lrz, invert=invert_y)
        try:
            self.vpad.send_report(report)
        except Exception as exc:  # noqa: BLE001
            log(f"pad {self.index} mirror failed: {exc}")
            time.sleep(0.2)

    def press(self, name, hold_ms=120):
        self.vpad.press(name, hold_ms)

    def close(self):
        self.running = False
        try:
            self.vpad.close()
            self.vigem.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.send("quit")
            self.proc.wait(timeout=2)
        except Exception:  # noqa: BLE001
            self.proc.kill()


def settings_watcher():
    """Re-read settings.json when it changes, so toggles apply to the running bridge."""
    stamp = None
    while True:
        try:
            current = (HERE / "settings.json").stat().st_mtime
        except OSError:
            current = None
        if current and current != stamp:
            stamp = current
            load_settings()
            log(f"settings reloaded (Y invert = {INVERT.get(0, True)})")
        time.sleep(2)


def command_watcher(chains):
    """Run button presses written to pad_cmd.txt; the file is emptied once picked up."""
    while True:
        try:
            text = CMD.read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        if text:
            try:
                CMD.write_text("", encoding="utf-8")
            except OSError:
                pass
            log(f"pad commands: {text.splitlines()}")
            for line in text.splitlines():
                parts = line.split()
                target = 0
                if len(parts) >= 2 and parts[0] == "pad":
                    target, parts = int(parts[1]), parts[2:]
                if len(parts) < 2:
                    continue
                if parts[0] == "rumble":
                    level = int(parts[1])
                    duration = int(parts[2]) if len(parts) > 2 else 1500
                    for chain in chains.values():
                        chain.send(f"hold {level} {level}")
                    log(f"forced rumble {level}% for {duration} ms on {len(chains)} pad(s)")
                    time.sleep(duration / 1000.0)
                    for chain in chains.values():
                        chain.send("stop")
                    continue
                name, count = parts[0], int(parts[1])
                hold = int(parts[2]) if len(parts) > 2 else 120
                chain = chains.get(target)
                if not chain:
                    log(f"no pad {target}")
                    continue
                for _ in range(count):
                    try:
                        chain.press(name, hold)
                    except Exception as exc:  # noqa: BLE001
                        log(f"press {name} failed: {exc}")
                        break
                    time.sleep(0.05)
            log("pad commands done")
        time.sleep(0.2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pads", type=int, default=MAX_PADS, help="how many physical pads to use")
    parser.add_argument("--only", type=int, default=None, help="use only this DirectInput index")
    args = parser.parse_args()
    load_settings()

    chains = {}
    signature = None
    threading.Thread(target=command_watcher, args=(chains,), daemon=True).start()
    threading.Thread(target=settings_watcher, daemon=True).start()
    print("feeder running: watching for pads", flush=True)

    try:
        while True:
            # Enumerate only when there is nothing running or a pad died: ff_pad.exe cannot list
            # devices while our own helpers hold them exclusively, and a failed list would look
            # like "no pads" and tear a healthy bridge down.
            need_scan = (not chains) or any(chain.dead for chain in chains.values())
            if not need_scan:
                time.sleep(3)
                continue

            devices = [(index, has_ff, name, guid) for index, has_ff, name, guid in list_devices()
                       if not any(bad in name.lower() for bad in VIRTUAL_NAMES)]
            if args.only is not None:
                devices = [device for device in devices if device[0] == args.only]
            devices = devices[:min(args.pads, MAX_PADS)]

            current = tuple(devices)
            if current != signature or any(chain.dead for chain in chains.values()):
                for chain in chains.values():
                    chain.close()
                chains.clear()
                for index, has_ff, name, guid in devices:
                    try:
                        chains[index] = PadChain(index, has_ff, name, guid)
                    except Exception as exc:  # noqa: BLE001
                        log(f"pad {index} failed: {exc}")
                signature = current
                CHAIN_REGISTRY[:] = list(chains.values())
                if chains:
                    log("feeder ready: %d pad(s): %s" % (len(chains), ", ".join(
                        f"{i}='{n}'{'/ff' if ff else ''}" for i, ff, n, _g in devices if i in chains)))
                else:
                    log("no physical pads found; waiting")
            time.sleep(3)
    except KeyboardInterrupt:
        pass
    finally:
        for chain in chains.values():
            chain.close()


if __name__ == "__main__":
    sys.exit(main())
