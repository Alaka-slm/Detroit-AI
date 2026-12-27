"""Standalone XInput observation. This process does not create a device."""
import argparse
import ctypes as ct
import json
import time


class Gamepad(ct.Structure):
    _fields_ = [("buttons", ct.c_uint16), ("lt", ct.c_uint8), ("rt", ct.c_uint8),
                ("lx", ct.c_int16), ("ly", ct.c_int16), ("rx", ct.c_int16), ("ry", ct.c_int16)]


class Packet(ct.Structure):
    _fields_ = [("sequence", ct.c_uint32), ("pad", Gamepad)]


def main():
    import pythoncom

    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=float, default=0, help="0 = one scan")
    parser.add_argument("--slot", type=int, choices=range(4))
    args = parser.parse_args()
    if not 0 <= args.seconds <= 120:
        parser.error("duration must be 0–120 s")
    get = ct.WinDLL("xinput1_4").XInputGetState
    get.argtypes = (ct.c_uint32, ct.POINTER(Packet))
    get.restype = ct.c_uint32
    slots = range(4) if args.slot is None else (args.slot,)
    last = {}
    pythoncom.CoInitialize()
    try:
        deadline = time.perf_counter() + args.seconds
        while True:
            for slot in slots:
                packet = Packet()
                result = get(slot, ct.byref(packet))
                record = dict(slot=slot, code=result)
                if not result:
                    record["packet"] = packet.sequence
                    record.update((name, getattr(packet.pad, name)) for name, _ in Gamepad._fields_)
                if record != last.get(slot):
                    print(json.dumps(dict(read_ns=time.perf_counter_ns(), **record)), flush=True)
                    last[slot] = record
            if time.perf_counter() >= deadline:
                break
            time.sleep(.005)
    finally:
        pythoncom.CoUninitialize()


if __name__ == "__main__":
    main()
