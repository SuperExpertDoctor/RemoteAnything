"""Bind the packaged icon to Windows before Explorer sees the first window."""

import ctypes
import sys


def identify_app():
    if sys.platform != "win32":
        return
    set_id = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    set_id.argtypes = [ctypes.c_wchar_p]
    set_id.restype = ctypes.c_long
    set_id("SuperExpertDoctor.RemoteAnything.Desktop")


def set_native_icon(window):
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return
    # PyInstaller embeds the first icon group as resource 1 in the EXE.
    # The Qt window class initially uses the Windows generic application icon.
    # Use shared resources with process lifetime so replacing a Qt HWND is safe.
    user = ctypes.WinDLL("user32")
    kernel = ctypes.WinDLL("kernel32")
    ptr = ctypes.c_void_p
    kernel.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    kernel.GetModuleHandleW.restype = ptr
    module = kernel.GetModuleHandleW(None)
    user.LoadImageW.argtypes = [
        ptr,
        ptr,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
    ]
    user.LoadImageW.restype = ptr
    user.SetClassLongPtrW.argtypes = [ptr, ctypes.c_int, ptr]
    user.SetClassLongPtrW.restype = ptr
    user.SendMessageW.argtypes = [ptr, ctypes.c_uint, ctypes.c_size_t, ptr]
    user.SendMessageW.restype = ctypes.c_ssize_t
    hwnd = int(window.winId())
    WM_SETICON, IMAGE_ICON, LR_SHARED = 0x80, 1, 0x8000
    # Window class slot, WM_SETICON variant, SM_CXICON or SM_CXSMICON.
    for slot, kind, metric in ((-14, 1, 11), (-34, 0, 49)):
        size = user.GetSystemMetrics(metric)
        icon = user.LoadImageW(module, 1, IMAGE_ICON, size, size, LR_SHARED)
        if icon:
            user.SetClassLongPtrW(hwnd, slot, icon)
            user.SendMessageW(hwnd, WM_SETICON, kind, icon)
