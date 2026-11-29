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
    gamma = 0.35,         # smoother curve, subtle at low end
    floor=0.12,           # minimum output 12% - just barely felt
    ceiling = 1.0,
    big_scale=1.0,
    small_scale=1.0,
    min_burst_ms=250,     # motors need a moment to spin up
)

# This adapter reports the Sony order for the face buttons: 0 Triangle, 1 Circle, 2 Cross,
# 3 Square; 4 L1, 5 R1, 6 L2, 7 R2, 8 Select, 9 Start, 10 L3, 11 R3. A pad with a different
# layout can be given its own map here (keyed by its DirectInput index).
PAD_BUTTONS = {
    0: "y", 1: "b", 2: "a", 3: "x", 4: "l1", 5: "r1", 8: "back", 9: "start", 10: "l3", 11: "r3",
}
PAD_TRIGGERS = {6: "l2", 7: "r2"}
POV = {0: "dpad_up", 9000: "dpad_right", 18000: "dpad_down", 27000: "dpad_left"}
STICK_INVERT = True
DPAD_INVERT = False
MERGE_PADS = False   # both physical pads drive the first virtual pad (single player)
PRIMARY = [None]
AXIS_CENTER = 32767
AXIS_DEAD = 6000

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
    # Smooth curve: floor at low end, full range at top
    value = TUNING["floor"] + (1.0 - TUNING["floor"]) * value
    value = min(value, TUNING["ceiling"]) * scale
    return int(round(value * 100))


def list_devices():
    """Enumerate physical pads directly via DirectInput (no ff_pad.exe list needed)."""
    try:
        devices = []
        for idx in range(4):
            try:
                result = subprocess.run(
                    [str(FF_PAD), str(idx)],
                    capture_output=True, text=True, timeout=3,
                    creationflags=0x08000000,
                    stdin=subprocess.DEVNULL
                )
                out = result.stdout + result.stderr
                if "ready ff" in out.lower() or "caps buttons" in out.lower():
                    name = f"Twin USB Gamepad (index {idx})"
                    devices.append((idx, True, name))
            except (subprocess.TimeoutExpired, OSError, subprocess.SubprocessError):
                pass
        return devices
    except Exception as exc:
        log(f"list_devices failed: {exc}")
        return []


class PadChain:
    """One physical pad <-> one virtual pad, with rumble and input bridged both ways."""

    def __init__(self, index, has_ff, name):
        self.index = index
        self.has_ff = has_ff
        self.name = name
        self.running = True
        self.dead = False
        self.large = 0
        self.small = 0
        self.stamp = 0.0
        self._last_mask = None
        self._last_axes = None

        self.proc = subprocess.Popen(
            [str(FF_PAD), str(index)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, bufsize=1, creationflags=0x08000000)
        hello = self.proc.stdout.readline().strip()
        log(f"pad {index} '{name}': {hello}")

        self.vigem = ViGEm().connect()
        self.vpad = self.vigem.add_x360(self.on_rumble)
        if PRIMARY[0] is None:
            PRIMARY[0] = self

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
                # Games often send 255 then 0 on the next frame; without a minimum burst the motor
                # gets one invisible 20 ms tick.
                hold_until = now + TUNING["min_burst_ms"] / 1000.0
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
            dpad_name = POV[pov]
            if DPAD_INVERT:
                dpad_name = {"dpad_up": "dpad_down", "dpad_down": "dpad_up"}.get(dpad_name, dpad_name)
            report.wButtons |= XUSB_BUTTONS[dpad_name]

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

        report.sThumbLX = axis(lx)
        report.sThumbLY = axis(ly, invert=STICK_INVERT)
        report.sThumbRX = axis(lz)
        report.sThumbRY = axis(lrz, invert=STICK_INVERT)
        target_pad = PRIMARY[0].vpad if (MERGE_PADS and PRIMARY[0] is not None) else self.vpad
        if MERGE_PADS and PRIMARY[0] is not None:
            report = merged_report(self.index, report)
        try:
            target_pad.send_report(report)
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



MERGE_LOCK = threading.Lock()
MERGE_STATE = {}


def merged_report(index, report):
    """Combine the states of all pads: buttons are OR-ed, each axis takes the value that is
    furthest from neutral. Without this the idle-but-noisy pad keeps overwriting the active one."""
    with MERGE_LOCK:
        MERGE_STATE[index] = report
        out = XUSB_REPORT()
        for state in MERGE_STATE.values():
            out.wButtons |= state.wButtons
            out.bLeftTrigger = max(out.bLeftTrigger, state.bLeftTrigger)
            out.bRightTrigger = max(out.bRightTrigger, state.bRightTrigger)
            if abs(state.sThumbLX) > abs(out.sThumbLX): out.sThumbLX = state.sThumbLX
            if abs(state.sThumbLY) > abs(out.sThumbLY): out.sThumbLY = state.sThumbLY
            if abs(state.sThumbRX) > abs(out.sThumbRX): out.sThumbRX = state.sThumbRX
            if abs(state.sThumbRY) > abs(out.sThumbRY): out.sThumbRY = state.sThumbRY
        return out



def load_toggles():
    """Read settings.json: {"stick_invert": bool, "dpad_invert": bool}. Applied live."""
    import json
    global STICK_INVERT, DPAD_INVERT
    try:
        data = json.loads((HERE / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    STICK_INVERT = bool(data.get("stick_invert", STICK_INVERT))
    DPAD_INVERT = bool(data.get("dpad_invert", DPAD_INVERT))


def toggle_watcher():
    stamp = None
    while True:
        try:
            current = (HERE / "settings.json").stat().st_mtime
        except OSError:
            current = None
        if current and current != stamp:
            stamp = current
            load_toggles()
            log(f"toggles reloaded: stick_invert={STICK_INVERT} dpad_invert={DPAD_INVERT}")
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

    chains = {}
    signature = None
    threading.Thread(target=command_watcher, args=(chains,), daemon=True).start()
    threading.Thread(target=toggle_watcher, daemon=True).start()
    load_toggles()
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

            devices = [(index, has_ff, name) for index, has_ff, name in list_devices()
                       if not any(bad in name.lower() for bad in VIRTUAL_NAMES)]
            if args.only is not None:
                devices = [device for device in devices if device[0] == args.only]
            devices = devices[:min(args.pads, MAX_PADS)]

            current = tuple(devices)
            if current != signature or any(chain.dead for chain in chains.values()):
                for chain in chains.values():
                    chain.close()
                chains.clear()
                for index, has_ff, name in devices:
                    try:
                        chains[index] = PadChain(index, has_ff, name)
                    except Exception as exc:  # noqa: BLE001
                        log(f"pad {index} failed: {exc}")
                signature = current
                CHAIN_REGISTRY[:] = list(chains.values())
                if chains:
                    log("feeder ready: %d pad(s): %s" % (len(chains), ", ".join(
                        f"{i}='{n}'{'/ff' if ff else ''}" for i, ff, n in devices if i in chains)))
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
