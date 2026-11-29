"""Minimal ctypes binding for ViGEmClient.dll: one virtual Xbox 360 pad + rumble notifications.

Used by feeder.py. Only the few entry points needed are bound; the DLL is the one that ships with
x360ce (ViGEmClient, MIT), and ViGEmBus is the installed driver.
"""
import ctypes
import os
from ctypes import POINTER, Structure, byref, c_bool, c_char_p, c_int, c_uint16, c_uint32, c_void_p, c_ulonglong

# Portable: the ViGEm client DLL always sits next to this file.
DLL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ViGEmClient.dll")

VIGEM_ERROR_NONE = 0x20000000          # VIGEM_ERRORS are 0xE0000000-series codes; NONE is 0x20000000
XUSB_NOTIFICATION_VIBRATION = 3        # XUSB_NOTIFICATION_TYPE::Vibration


class XUSB_NOTIFICATION(Structure):
    """Kept for reference only: this client build does not hand a struct to the callback."""
    _fields_ = [
        ("size", c_uint32),
        ("serialNo", c_uint16),
        ("type", c_uint16),
        ("largeMotor", c_uint16),
        ("smallMotor", c_uint16),
        ("timestamp", c_ulonglong),
    ]

    _pack_ = 4


class XUSB_REPORT(Structure):
    """XInput's XUSB_REPORT: the payload vigem_target_x360_update sends to the virtual pad."""
    _fields_ = [
        ("wButtons", c_uint16),
        ("bLeftTrigger", ctypes.c_ubyte),
        ("bRightTrigger", ctypes.c_ubyte),
        ("sThumbLX", ctypes.c_short),
        ("sThumbLY", ctypes.c_short),
        ("sThumbRX", ctypes.c_short),
        ("sThumbRY", ctypes.c_short),
    ]


XUSB_BUTTONS = {
    "dpad_up": 0x0001, "dpad_down": 0x0002, "dpad_left": 0x0004, "dpad_right": 0x0008,
    "start": 0x0010, "back": 0x0020, "l3": 0x0040, "r3": 0x0080,
    "l1": 0x0100, "r1": 0x0200, "guide": 0x0400,
    "a": 0x1000, "b": 0x2000, "x": 0x4000, "y": 0x8000,
}


# Official signature (ViGEmClient/include/ViGEm/Client.h):
#   VOID CALLBACK EVT_VIGEM_X360_NOTIFICATION(PVIGEM_CLIENT, PVIGEM_TARGET,
#                                             UCHAR LargeMotor, UCHAR SmallMotor,
#                                             UCHAR LedNumber, LPVOID UserData)
NOTIFICATION_CB = ctypes.WINFUNCTYPE(None, c_void_p, c_void_p,
                                     ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte, c_void_p)
NOTIFICATION_CB_PTR = c_void_p


class ViGEm:
    def __init__(self, dll_path=DLL_PATH):
        self.lib = ctypes.WinDLL(dll_path)
        lib = self.lib
        lib.vigem_alloc.restype = c_void_p
        lib.vigem_connect.argtypes = [c_void_p]
        lib.vigem_connect.restype = c_uint32
        lib.vigem_disconnect.argtypes = [c_void_p]
        lib.vigem_free.argtypes = [c_void_p]
        lib.vigem_target_x360_alloc.restype = c_void_p
        lib.vigem_target_free.argtypes = [c_void_p]
        lib.vigem_target_add.argtypes = [c_void_p, c_void_p]
        lib.vigem_target_add.restype = c_uint32
        lib.vigem_target_remove.argtypes = [c_void_p, c_void_p]
        lib.vigem_target_remove.restype = c_uint32
        lib.vigem_target_set_vid.argtypes = [c_void_p, c_uint16]
        lib.vigem_target_set_pid.argtypes = [c_void_p, c_uint16]
        lib.vigem_target_x360_register_notification.argtypes = [c_void_p, c_void_p, NOTIFICATION_CB_PTR, c_void_p]
        lib.vigem_target_x360_register_notification.restype = c_uint32
        lib.vigem_target_x360_unregister_notification.argtypes = [c_void_p]
        lib.vigem_target_x360_update.argtypes = [c_void_p, c_void_p, POINTER(XUSB_REPORT)]
        lib.vigem_target_x360_update.restype = c_uint32
        # vigem_error_to_string is missing in this build of the DLL: use the numeric code instead.
        self._error_to_string = getattr(lib, "vigem_error_to_string", None)
        if self._error_to_string is not None:
            self._error_to_string.argtypes = [c_uint32]
            self._error_to_string.restype = c_char_p

        self.client = None
        self.target = None
        self._callback = None

    def error_text(self, code):
        if self._error_to_string is None:
            return hex(code)
        try:
            return (self._error_to_string(c_uint32(code)) or b"").decode(errors="replace")
        except Exception:
            return hex(code)

    def connect(self):
        self.client = self.lib.vigem_alloc()
        if not self.client:
            raise RuntimeError("vigem_alloc failed")
        code = self.lib.vigem_connect(self.client)
        if code != VIGEM_ERROR_NONE:
            raise RuntimeError(f"vigem_connect: {self.error_text(code)}")
        return self

    def add_x360(self, callback):
        """callback(large_motor_0_255, small_motor_0_255) is called on every vibration request."""
        self.target = self.lib.vigem_target_x360_alloc()

        def _cb(client, target, large, small, led, user_data):
            try:
                callback(int(large), int(small), int(led))
            except Exception:
                pass

        self._callback = NOTIFICATION_CB(_cb)
        code = self.lib.vigem_target_add(self.client, self.target)
        if code != VIGEM_ERROR_NONE:
            raise RuntimeError(f"vigem_target_add: {self.error_text(code)}")
        code = self.lib.vigem_target_x360_register_notification(
            self.client, self.target, ctypes.cast(self._callback, NOTIFICATION_CB_PTR), None)
        if code != VIGEM_ERROR_NONE:
            self.log_registration_error = self.error_text(code)
        return self

    def send_report(self, report):
        """Push a full pad state to the virtual pad (used by the input mirror)."""
        code = self.lib.vigem_target_x360_update(self.client, self.target, byref(report))
        if code != VIGEM_ERROR_NONE:
            raise RuntimeError(f"vigem_target_x360_update: {self.error_text(code)}")

    def press(self, name, hold_ms=120):
        """Press one control on the virtual pad: a button name from XUSB_BUTTONS or 'r2'/'l2'."""
        report = XUSB_REPORT()
        if name in ("r2", "l2"):
            if name == "r2":
                report.bRightTrigger = 255
            else:
                report.bLeftTrigger = 255
        else:
            report.wButtons = XUSB_BUTTONS[name]
        code = self.lib.vigem_target_x360_update(self.client, self.target, byref(report))
        if code != VIGEM_ERROR_NONE:
            raise RuntimeError(f"vigem_target_x360_update: {self.error_text(code)}")
        import time as _time
        _time.sleep(hold_ms / 1000.0)
        self.lib.vigem_target_x360_update(self.client, self.target, byref(XUSB_REPORT()))

    def close(self):
        try:
            if self.target:
                self.lib.vigem_target_x360_unregister_notification(self.target)
                self.lib.vigem_target_remove(self.client, self.target)
                self.lib.vigem_target_free(self.target)
                self.target = None
            if self.client:
                self.lib.vigem_disconnect(self.client)
                self.lib.vigem_free(self.client)
                self.client = None
        except Exception:
            pass
