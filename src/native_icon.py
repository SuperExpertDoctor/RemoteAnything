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
    from pathlib import Path

    if (
        getattr(sys, "frozen", False)
        and Path(sys.executable).with_name("installed.flag").is_file()
    ):
        # A process-lifetime mutex also catches clients hidden in the tray.
        mutex = ctypes.windll.kernel32.CreateMutexW
        mutex.restype = ctypes.c_void_p
        mutex(None, False, r"Local\SuperExpertDoctor.RemoteAnything.Installed")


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


_created = None


def taskbar_created(message):
    """Explorer recreates buttons after a restart, dropping previous overlays."""
    global _created
    if sys.platform != "win32":
        return False
    from ctypes.wintypes import MSG

    if _created is None:
        _created = ctypes.windll.user32.RegisterWindowMessageW("TaskbarButtonCreated")
    return bool(_created and MSG.from_address(int(message)).message == _created)


def overlay(window, online):
    """Use ITaskbarList3 on the GUI thread. Keep the Qt icon as a fallback."""
    if sys.platform != "win32":
        return False
    from uuid import UUID
    from PySide6.QtGui import QImage, QPainter, QPen, QColor
    from PySide6.QtCore import Qt

    ole = ctypes.OleDLL("ole32")
    ptr = ctypes.c_void_p
    obj = ptr()
    handle = None
    # CLSID_TaskbarList and IID_ITaskbarList3.
    cls = UUID("56FDF344-FD6D-11d0-958A-006097C9A090").bytes_le
    iid = UUID("EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF").bytes_le
    try:
        ole.CoCreateInstance(cls, None, 1, iid, ctypes.byref(obj))
    except OSError:
        return False
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ptr))).contents

    def call(index, *args):
        return ctypes.WINFUNCTYPE(ctypes.c_long, ptr, *args)(table[index])

    try:
        if call(3)(obj) < 0:  # HrInit
            return False
        if online:
            image = QImage(32, 32, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            with QPainter(image) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                painter.setBrush(QColor("#EF334E"))
                painter.setPen(QPen(Qt.white, 2))
                painter.drawEllipse(9, 9, 21, 21)
            handle = image.toHICON()
            if not handle:
                return False
        status = call(18, ptr, ptr, ctypes.c_wchar_p)
        return (
            status(obj, int(window.winId()), handle, "SSH online" if online else "")
            >= 0
        )
    except (OSError, TypeError, ValueError):
        return False
    finally:
        if handle:
            ctypes.windll.user32.DestroyIcon(ptr(handle))
        call(2)(obj)  # Release


def free_icons(window):
    for handle in getattr(window, "_icons", ()):
        ctypes.windll.user32.DestroyIcon(ctypes.c_void_p(handle))
    window._icons = []


def window_icons(window, icon):
    """For nonstandard corners supply the full icon, never a second overlay."""
    if sys.platform != "win32":
        return
    user = ctypes.WinDLL("user32")
    ptr = ctypes.c_void_p
    user.SendMessageW.argtypes = [ptr, ctypes.c_uint, ctypes.c_size_t, ptr]
    user.SendMessageW.restype = ptr
    handles = []
    for kind, metric in ((0, 49), (1, 11)):
        size = user.GetSystemMetrics(metric)
        handle = icon.pixmap(size, size).toImage().toHICON()
        if handle:
            user.SendMessageW(int(window.winId()), 0x80, kind, handle)
            handles.append(handle)
    free_icons(window)
    window._icons = handles
