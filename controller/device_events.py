"""Windows Plug and Play evidence for the resident Xbox device."""
import ctypes as ct
from queue import SimpleQueue

CFG = ct.WinDLL('cfgmgr32')
VID_PID = 'VID_045E&PID_028E'
PRESENT = 0x100
EVENTS = {7: 'enumerated', 8: 'started', 9: 'removed'}


def present_xbox():
    for _ in range(3):
        length = ct.c_ulong()
        if CFG.CM_Get_Device_ID_List_SizeW(ct.byref(length), None, PRESENT):
            break
        buf = ct.create_unicode_buffer(length.value)
        if not CFG.CM_Get_Device_ID_ListW(None, buf, length.value, PRESENT):
            return {value for value in buf[:].split('\0') if VID_PID in value.upper()}
    raise RuntimeError('Windows device enumeration failed')


class Filter(ct.Structure):
    _fields_ = [('size', ct.c_uint32), ('flags', ct.c_uint32),
                ('type', ct.c_uint32), ('reserved', ct.c_uint32),
                ('instance', ct.c_wchar * 200)]


CALLBACK = ct.WINFUNCTYPE(ct.c_uint32, ct.c_void_p, ct.c_void_p,
                        ct.c_uint32, ct.c_void_p, ct.c_uint32)


class DeviceEvents:
    def __init__(self):
        self.queue = SimpleQueue()
        self.handle = ct.c_void_p()
        self.callback = CALLBACK(self.receive)

    def receive(self, handle, context, action, data, size):
        if action in EVENTS and data and size >= 10:
            # CM_NOTIFY_EVENT_DATA starts with FilterType and Reserved.
            instance = ct.wstring_at(data + 8, (size - 8) // 2).split('\0', 1)[0]
            if VID_PID in instance.upper():
                self.queue.put((EVENTS[action], instance))
        return 0

    def __enter__(self):
        criteria = Filter(ct.sizeof(Filter), 2, 2, 0)
        code = CFG.CM_Register_Notification(ct.byref(criteria), None, self.callback, ct.byref(self.handle))
        if code:
            raise RuntimeError(f'CM_Register_Notification returned {code}')
        return self

    def __exit__(self, *_):
        CFG.CM_Unregister_Notification(self.handle)

