"""Targeted Win32 probe for an isolated native-hang-acceptance stage only."""
import argparse
import ctypes as c
from ctypes import wintypes as w
import json
import msvcrt
from pathlib import Path
import time

parser = argparse.ArgumentParser()
parser.add_argument('pid', type=int)
parser.add_argument('window', type=int)
parser.add_argument('root', type=Path)
parser.add_argument('action', choices=['sample', 'observe', 'menu', 'menu-zero', 'mouse-menu', 'cancel', 'close', 'dump', 'deactivate', 'activate', 'alt', 'f10', 'alt-space', 'caption-right-click'])
parser.add_argument('--out', type=Path)
args = parser.parse_args()
root = args.root.resolve()
assert 'native-hang-acceptance' in str(root).lower(), 'Only the dedicated fixture is permitted'
kernel = c.WinDLL('kernel32', use_last_error=True)
user = c.WinDLL('user32', use_last_error=True)
kernel.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
kernel.OpenProcess.restype = w.HANDLE
kernel.CloseHandle.argtypes = [w.HANDLE]
kernel.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
kernel.GetProcessTimes.argtypes = [w.HANDLE, c.POINTER(w.FILETIME), c.POINTER(w.FILETIME), c.POINTER(w.FILETIME), c.POINTER(w.FILETIME)]
user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
user.GetWindowThreadProcessId.restype = w.DWORD
user.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user.PostThreadMessageW.argtypes = [w.DWORD, w.UINT, w.WPARAM, w.LPARAM]
user.IsHungAppWindow.argtypes = [w.HWND]
user.GetForegroundWindow.restype = w.HWND
user.SetForegroundWindow.argtypes = [w.HWND]
user.GetWindowRect.argtypes = [w.HWND, c.POINTER(w.RECT)]
user.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, c.POINTER(c.c_size_t)]
user.SendMessageTimeoutW.restype = w.LPARAM

class GuiInfo(c.Structure):
    _fields_ = [('size', w.DWORD), ('flags', w.DWORD), ('active', w.HWND), ('focus', w.HWND), ('capture', w.HWND), ('menuOwner', w.HWND), ('moveSize', w.HWND), ('caret', w.HWND), ('rect', w.RECT)]
user.GetGUIThreadInfo.argtypes = [w.DWORD, c.POINTER(GuiInfo)]
class LastInputInfo(c.Structure):
    _fields_ = [('size', w.UINT), ('tick', w.DWORD)]
user.GetLastInputInfo.argtypes = [c.POINTER(LastInputInfo)]
kernel.GetTickCount.restype = w.DWORD
handle = kernel.OpenProcess(0x410, False, args.pid)
if not handle:
    raise c.WinError(c.get_last_error())
try:
    name, size = c.create_unicode_buffer(32768), w.DWORD(32768)
    if not kernel.QueryFullProcessImageNameW(handle, 0, name, c.byref(size)):
        raise c.WinError(c.get_last_error())
    assert Path(name.value).resolve() == root / 'Code-agent.exe', 'PID is not the isolated fixture'
    owner = w.DWORD()
    thread = user.GetWindowThreadProcessId(args.window, c.byref(owner))
    assert owner.value == args.pid and thread, 'Window is not owned by the fixture PID'
    result = {'pid': args.pid, 'thread': thread, 'action': args.action}
    if args.action in ('menu', 'menu-zero'):
        result['foreground'] = bool(user.SetForegroundWindow(args.window))
        time.sleep(.2)
        result['systemCommand'] = 'SC_KEYMENU'
        result['lParam'] = 0 if args.action == 'menu-zero' else 0x20
        result['posted'] = bool(user.PostMessageW(args.window, 0x0112, 0xF100, result['lParam']))
    elif args.action == 'activate':
        result['foreground'] = bool(user.SetForegroundWindow(args.window))
    elif args.action in ('alt', 'alt-space'):
        # Targeted queue messages only, never global SendInput/SendKeys.
        user.PostMessageW(args.window, 0x0104, 0x12, 0x20380001)
        if args.action == 'alt-space':
            user.PostMessageW(args.window, 0x0104, 0x20, 0x20390001)
            user.PostMessageW(args.window, 0x0105, 0x20, 0xE0390001)
        result['posted'] = bool(user.PostMessageW(args.window, 0x0105, 0x12, 0xC0380001))
    elif args.action == 'f10':
        user.PostMessageW(args.window, 0x0100, 0x79, 0x00440001)
        result['posted'] = bool(user.PostMessageW(args.window, 0x0101, 0x79, 0xC0440001))
    elif args.action in ('caption-right-click', 'mouse-menu'):
        rect = w.RECT()
        if not user.GetWindowRect(args.window, c.byref(rect)):
            raise c.WinError(c.get_last_error())
        x, y = rect.left + 200, rect.top + 12
        position = ((y & 0xFFFF) << 16) | (x & 0xFFFF)
        result['position'] = [x, y]
        if args.action == 'mouse-menu':
            result['systemCommand'] = 'SC_MOUSEMENU'
            result['posted'] = bool(user.PostMessageW(args.window, 0x0112, 0xF090, position))
        else:
            user.PostMessageW(args.window, 0x00A4, 2, position)
            result['posted'] = bool(user.PostMessageW(args.window, 0x00A5, 2, position))
    elif args.action == 'cancel':
        user.PostMessageW(args.window, 0x001F, 0, 0)
        user.PostMessageW(args.window, 0x0100, 0x1B, 0)
        result['posted'] = bool(user.PostThreadMessageW(thread, 0x0100, 0x1B, 0))
    elif args.action == 'close':
        result['posted'] = bool(user.PostMessageW(args.window, 0x0010, 0, 0))
    elif args.action == 'deactivate':
        # A transient fixture-owned window, never foreground an unrelated app.
        user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p]
        user.CreateWindowExW.restype = w.HWND
        user.DestroyWindow.argtypes = [w.HWND]
        window = user.CreateWindowExW(0, 'STATIC', 'Native menu acceptance focus', 0x10CF0000, 0, 0, 240, 100, None, None, None, None)
        result['created'] = bool(window)
        if window:
            result['foreground'] = bool(user.SetForegroundWindow(window))
            time.sleep(.25)
            user.DestroyWindow(window)
    elif args.action == 'dump':
        assert args.out and not args.out.exists()
        debug = c.WinDLL('dbghelp', use_last_error=True)
        debug.MiniDumpWriteDump.argtypes = [w.HANDLE, w.DWORD, w.HANDLE, w.DWORD, c.c_void_p, c.c_void_p, c.c_void_p]
        debug.MiniDumpWriteDump.restype = w.BOOL
        with args.out.open('xb') as stream:
            if not debug.MiniDumpWriteDump(handle, args.pid, msvcrt.get_osfhandle(stream.fileno()), 0x2 | 0x800 | 0x1000 | 0x20000, None, None, None):
                raise c.WinError(c.get_last_error())
        result.update(dump=str(args.out), bytes=args.out.stat().st_size)
    else:
        def cpu():
            creation, exit, system, users = [w.FILETIME() for _ in range(4)]
            if not kernel.GetProcessTimes(handle, c.byref(creation), c.byref(exit), c.byref(system), c.byref(users)):
                raise c.WinError(c.get_last_error())
            return ((system.dwHighDateTime << 32) + system.dwLowDateTime + (users.dwHighDateTime << 32) + users.dwLowDateTime) / 10_000_000
        before, started = cpu(), time.monotonic()
        time.sleep(3)
        result.update(cpuSeconds=round(cpu() - before, 3), elapsedSeconds=round(time.monotonic() - started, 3))
        info = GuiInfo(); info.size = c.sizeof(info)
        if not user.GetGUIThreadInfo(thread, c.byref(info)):
            raise c.WinError(c.get_last_error())
        value = c.c_size_t()
        foreground = user.GetForegroundWindow()
        foreground_pid = w.DWORD()
        user.GetWindowThreadProcessId(foreground, c.byref(foreground_pid))
        last_input = LastInputInfo(); last_input.size = c.sizeof(last_input)
        input_known = bool(user.GetLastInputInfo(c.byref(last_input)))
        result.update(flags=info.flags, menuOwner=info.menuOwner, active=info.active, focus=info.focus,
                      foregroundWindow=foreground, foregroundPid=foreground_pid.value,
                      lastInputTick=last_input.tick if input_known else None,
                      sinceLastInputMilliseconds=((kernel.GetTickCount() - last_input.tick) & 0xFFFFFFFF) if input_known else None,
                      hung=bool(user.IsHungAppWindow(args.window)),
                      nullResponsive=None if args.action == 'observe' else bool(user.SendMessageTimeoutW(args.window, 0, 0, 0, 0x3, 1000, c.byref(value))))
    print(json.dumps(result))
finally:
    kernel.CloseHandle(handle)
