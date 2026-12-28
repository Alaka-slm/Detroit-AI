"""Output implementations. No backend installs software or loads on import."""
import math
import time

from .actions import NEUTRAL, State


XBOX_MASKS = dict(UP=1, DOWN=2, LEFT=4, RIGHT=8, START=16, BACK=32, LS=64,
                  RS=128, LB=256, RB=512, A=4096, B=8192, X=16384, Y=32768)


def xbox_values(value):
    def axis(n):
        return round(n * (32768 if n < 0 else 32767))

    return (sum(XBOX_MASKS[b] for b in value.buttons), round(value.lt*255), round(value.rt*255),
            *(axis(n) for n in (*value.left, *value.right)))


class Simulated:
    name = "simulation"

    def __init__(self):
        self.connected = False
        self.state = NEUTRAL

    def open(self):
        self.connected = True

    def write(self, value):
        if not self.connected:
            raise RuntimeError("simulation is closed")
        self.state = value

    def close(self):
        self.state = NEUTRAL
        self.connected = False


class Xbox:
    name = "Xbox 360 / ViGEmBus"

    def __init__(self, output_allowed=lambda: False, *, _service_owner=False):
        self.pad = None
        self.module = None
        self.output_allowed = output_allowed
        self._service_owner = _service_owner

    @property
    def connected(self):
        return self.pad is not None

    def open(self):
        if not self._service_owner:
            raise RuntimeError("Only the resident controller service may create an Xbox device")
        import pywintypes
        import win32service

        manager = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_CONNECT)
        try:
            service = win32service.OpenService(manager, "ViGEmBus", win32service.SERVICE_QUERY_STATUS)
            win32service.CloseServiceHandle(service)
        except (OSError, pywintypes.error) as exc:
            raise ValueError("ViGEmBus service is absent or inaccessible") from exc
        finally:
            win32service.CloseServiceHandle(manager)
        try:
            import vgamepad as vg
        except ImportError as exc:
            raise ValueError("optional vgamepad package is unavailable") from exc
        self.module = vg
        try:
            self.pad = vg.VX360Gamepad()
            # ViGEm preserves its boot report until the first changed report.
            # One of 32767 axis units is below XInput's movement dead zone.
            self.write(State(left=(1 / 32767, 0)))
            self.write(NEUTRAL)
        except Exception:
            self.close()
            raise

    def write(self, value):
        if self.pad is None:
            raise RuntimeError("Xbox backend is closed")
        mask, lt, rt, lx, ly, rx, ry = xbox_values(value)
        self.pad.reset()
        for name, flag in XBOX_MASKS.items():
            if mask & flag:
                prefix = "DPAD_" if name in ("UP", "DOWN", "LEFT", "RIGHT") else ""
                aliases = {"LB": "LEFT_SHOULDER", "RB": "RIGHT_SHOULDER",
                           "LS": "LEFT_THUMB", "RS": "RIGHT_THUMB"}
                enum_name = "XUSB_GAMEPAD_" + prefix + aliases.get(name, name)
                self.pad.press_button(button=getattr(self.module.XUSB_BUTTON, enum_name))
        self.pad.left_trigger(lt)
        self.pad.right_trigger(rt)
        self.pad.left_joystick(lx, ly)
        self.pad.right_joystick(rx, ry)
        self.pad.update()

    def close(self):
        if self.pad is None:
            return
        try:
            self.write(NEUTRAL)
            # Leave a short observation window after the neutral report.
            # The release itself is sent before waiting.
            time.sleep(.018)
        finally:
            # Upstream releases the target when its VX360Gamepad instance is destroyed.
            self.pad = None


KEYS = dict(A=0x20, B=0x1B, X=ord("E"), Y=ord("F"), LB=ord("Q"), RB=ord("R"),
            UP=0x26, DOWN=0x28, LEFT=0x25, RIGHT=0x27, START=0x0D, BACK=0x09,
            LS=0x10, RS=0x11)


def keyboard_values(value):
    keys = {KEYS[b] for b in value.buttons}
    x, y = value.left
    for axis, negative, positive in ((x, "A", "D"), (y, "S", "W")):
        if abs(axis) >= .4:
            keys.add(ord(positive if axis > 0 else negative))
    return keys, (value.lt >= .5, value.rt >= .5)


class KeyboardMouse:
    """Map controller state to messages for the verified local test window."""
    name = "keyboard/mouse / addressed window"

    def __init__(self, target):
        self.target = target
        self.keys = set()
        self.mouse = [False, False]
        self.right = NEUTRAL.right
        self.connected = False

    def open(self):
        self.connected = True

    def write(self, value, cleanup=False):
        import win32api
        import win32con as c
        import win32gui

        def post(msg, w, l):
            if not self.target.valid() or (not cleanup and not self.target.foreground()):
                raise RuntimeError("keyboard/mouse target changed")
            win32gui.PostMessage(self.target.receiver, msg, w, l)

        keys, mouse = keyboard_values(value)
        for vk in sorted(self.keys ^ keys):
            pressed = vk in keys
            scan = win32api.MapVirtualKey(vk, 0) << 16
            extended = 1 << 24 if vk in (0x25, 0x26, 0x27, 0x28) else 0
            post(c.WM_KEYDOWN if pressed else c.WM_KEYUP, vk,
                 1 | scan | extended | (0 if pressed else 0xC0000000))
            if pressed:
                self.keys.add(vk)
            else:
                self.keys.remove(vk)

        _, _, width, height = win32gui.GetClientRect(self.target.receiver)
        x = round((max(1, width)-1) * (.5 + .45*value.right[0]))
        y = round((max(1, height)-1) * (.5 - .45*value.right[1]))
        xy = x | (y << 16)
        for i, (down, up, flag) in enumerate(((c.WM_LBUTTONDOWN, c.WM_LBUTTONUP, c.MK_LBUTTON),
                                               (c.WM_RBUTTONDOWN, c.WM_RBUTTONUP, c.MK_RBUTTON))):
            if self.mouse[i] != mouse[i]:
                flags = (c.MK_LBUTTON if (mouse[i] if i == 0 else self.mouse[0]) else 0)
                flags |= c.MK_RBUTTON if (mouse[i] if i == 1 else self.mouse[1]) else 0
                post(down if mouse[i] else up, flags, xy)
                self.mouse[i] = mouse[i]
        if not cleanup and not all(math.isclose(a, b) for a, b in zip(value.right, self.right)):
            post(c.WM_MOUSEMOVE, (1 if self.mouse[0] else 0) | (2 if self.mouse[1] else 0), xy)
        self.right = value.right

    def close(self):
        if not self.connected:
            return
        try:
            # Release only to the same HWND even when that window loses focus.
            if self.target.valid():
                self.write(NEUTRAL, cleanup=True)
        finally:
            self.connected = False
            self.keys.clear()
            self.mouse = [False, False]
            self.right = NEUTRAL.right
