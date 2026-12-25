"""Small see-through windows that never take the keyboard, with the means of each system and no toolkit.

All positions are in points from the top left of the main screen; a picture has `scale` pixels per point.
"""
from __future__ import annotations

import ctypes
import os
import sys
from typing import Any, Iterator

import numpy as np

Event = tuple[str, float, float]  # "down", "move" (with the button held) or "up", and where


def open_screen() -> Any:
    if sys.platform == "darwin":
        return MacScreen()
    if sys.platform == "win32":
        return WindowsScreen()
    return X11Screen()


class MacScreen:
    def __init__(self) -> None:
        import AppKit
        import Quartz

        self.kit, self.quartz = AppKit, Quartz
        self.app = AppKit.NSApplication.sharedApplication()
        self.app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)  # no Dock icon
        self.app.finishLaunching()
        main = AppKit.NSScreen.screens()[0]
        full, free = main.frame(), main.visibleFrame()
        self.scale = float(main.backingScaleFactor())
        self.full_height = full.size.height
        self.area = (free.origin.x, full.size.height - free.origin.y - free.size.height, free.size.width, free.size.height)

    def window(self, width: int, height: int, clickable: bool) -> "MacWindow":
        return MacWindow(self, width, height, clickable)

    def pointer(self) -> tuple[float, float]:
        at = self.kit.NSEvent.mouseLocation()
        return at.x, self.full_height - at.y

    def events(self, window: "MacWindow") -> Iterator[Event]:
        kit = self.kit
        names = {
            kit.NSEventTypeLeftMouseDown: "down", kit.NSEventTypeLeftMouseDragged: "move", kit.NSEventTypeLeftMouseUp: "up",
        }
        while True:
            event = self.app.nextEventMatchingMask_untilDate_inMode_dequeue_(
                kit.NSEventMaskAny, None, kit.NSDefaultRunLoopMode, True)
            if event is None:
                return
            if event.type() in names and event.window() == window.panel:
                yield (names[event.type()], *self.pointer())
            else:
                self.app.sendEvent_(event)

    def close(self) -> None:
        for window in self.app.windows():
            window.orderOut_(None)


class MacWindow:
    def __init__(self, screen: MacScreen, width: int, height: int, clickable: bool) -> None:
        kit = screen.kit
        self.screen, self.width, self.height = screen, width, height
        self.panel = kit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            kit.NSMakeRect(0, 0, width, height),
            kit.NSWindowStyleMaskBorderless | kit.NSWindowStyleMaskNonactivatingPanel, kit.NSBackingStoreBuffered, False)
        self.panel.setOpaque_(False)
        self.panel.setBackgroundColor_(kit.NSColor.clearColor())
        self.panel.setHasShadow_(False)
        self.panel.setLevel_(kit.NSStatusWindowLevel)
        self.panel.setIgnoresMouseEvents_(not clickable)
        self.panel.setHidesOnDeactivate_(False)
        self.panel.setReleasedWhenClosed_(False)
        self.panel.setCollectionBehavior_(
            kit.NSWindowCollectionBehaviorCanJoinAllSpaces | kit.NSWindowCollectionBehaviorStationary
            | kit.NSWindowCollectionBehaviorFullScreenAuxiliary | kit.NSWindowCollectionBehaviorIgnoresCycle)
        view = self.panel.contentView()
        view.setWantsLayer_(True)
        self.layer = view.layer()
        self.layer.setContentsScale_(screen.scale)
        self.clickable = clickable
        self.shown = False

    def draw(self, picture: np.ndarray, x: float, y: float, solid: list[tuple[float, float, float, float]]) -> None:
        import objc

        quartz, kit = self.screen.quartz, self.screen.kit
        with objc.autorelease_pool():
            rows, columns = picture.shape[:2]
            source = quartz.CGDataProviderCreateWithCFData(kit.NSData.dataWithBytes_length_(picture.tobytes(), picture.nbytes))
            image = quartz.CGImageCreate(
                columns, rows, 8, 32, columns * 4, quartz.CGColorSpaceCreateWithName(quartz.kCGColorSpaceSRGB),
                quartz.kCGImageAlphaPremultipliedLast, source, None, False, quartz.kCGRenderingIntentDefault)
            quartz.CATransaction.begin()
            quartz.CATransaction.setDisableActions_(True)
            self.layer.setContents_(image)
            quartz.CATransaction.commit()
            self.panel.setFrameOrigin_((x, self.screen.full_height - y - self.height))
            if self.clickable:
                px, py = self.screen.pointer()
                inside = any(left <= px - x <= left + w and top <= py - y <= top + h for left, top, w, h in solid)
                self.panel.setIgnoresMouseEvents_(not inside and not (solid and kit.NSEvent.pressedMouseButtons()))
            if not self.shown:
                self.shown = True
                self.panel.orderFrontRegardless()

    def hide(self) -> None:
        if self.shown:
            self.shown = False
            self.panel.orderOut_(None)


class X11Screen:
    """Without a compositor nothing can be see-through; the soft light is left out then."""

    def __init__(self) -> None:
        x = self.x = ctypes.CDLL("libX11.so.6")
        self.ext = ctypes.CDLL("libXext.so.6")
        for name in ("XOpenDisplay", "XCreateGC", "XCreateImage"):
            getattr(x, name).restype = ctypes.c_void_p
        for name in ("XDefaultRootWindow", "XCreateWindow", "XCreateColormap", "XCreatePixmap", "XInternAtom",
                     "XGetSelectionOwner", "XCreateBitmapFromData"):
            getattr(x, name).restype = ctypes.c_ulong
        opened = x.XOpenDisplay(None)
        if not opened:
            raise RuntimeError("no X11 display")
        self.display = ctypes.c_void_p(opened)
        self.root = ctypes.c_ulong(x.XDefaultRootWindow(self.display))
        number = x.XDefaultScreen(self.display)
        self.scale = float(os.environ.get("GDK_SCALE") or 1)
        self.area = (0, 0, x.XDisplayWidth(self.display, number) / self.scale, x.XDisplayHeight(self.display, number) / self.scale)

        class VisualInfo(ctypes.Structure):
            _fields_ = [("visual", ctypes.c_void_p), ("visualid", ctypes.c_ulong), ("screen", ctypes.c_int),
                        ("depth", ctypes.c_int), ("kind", ctypes.c_int), ("masks", ctypes.c_ulong * 3),
                        ("colormap_size", ctypes.c_int), ("bits_per_rgb", ctypes.c_int)]

        found = VisualInfo()
        if not x.XMatchVisualInfo(self.display, number, 32, 4, ctypes.byref(found)):  # 4: TrueColor
            raise RuntimeError("this X11 display has no see-through windows")
        self.visual = ctypes.c_void_p(found.visual)
        manager = x.XInternAtom(self.display, f"_NET_WM_CM_S{number}".encode(), 0)
        self.composited = bool(x.XGetSelectionOwner(self.display, ctypes.c_ulong(manager)))

    def window(self, width: int, height: int, clickable: bool) -> "X11Window":
        return X11Window(self, width, height)

    def pointer(self) -> tuple[float, float]:
        root, child = ctypes.c_ulong(), ctypes.c_ulong()
        x, y, wx, wy, mask = (ctypes.c_int() for _ in range(5))
        self.x.XQueryPointer(self.display, self.root, *map(ctypes.byref, (root, child, x, y, wx, wy)), ctypes.byref(mask))
        return x.value / self.scale, y.value / self.scale

    def events(self, window: "X11Window") -> Iterator[Event]:
        event = (ctypes.c_long * 24)()
        names = {4: "down", 5: "up", 6: "move"}
        while self.x.XPending(self.display):
            self.x.XNextEvent(self.display, ctypes.byref(event))
            kind = ctypes.cast(event, ctypes.POINTER(ctypes.c_int))[0]
            if kind in names and event[4] == window.id.value:
                yield (names[kind], *self.pointer())

    def close(self) -> None:
        self.x.XCloseDisplay(self.display)


class X11Window:
    def __init__(self, screen: X11Screen, width: int, height: int) -> None:
        self.screen = screen
        self.width, self.height = width, height = int(width * screen.scale), int(height * screen.scale)
        x, display = screen.x, screen.display

        class Attributes(ctypes.Structure):
            _fields_ = [("background_pixmap", ctypes.c_ulong), ("background_pixel", ctypes.c_ulong),
                        ("border_pixmap", ctypes.c_ulong), ("border_pixel", ctypes.c_ulong), ("bit_gravity", ctypes.c_int),
                        ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                        ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("event_mask", ctypes.c_long),
                        ("do_not_propagate_mask", ctypes.c_long), ("override_redirect", ctypes.c_int),
                        ("colormap", ctypes.c_ulong), ("cursor", ctypes.c_ulong)]

        colours = x.XCreateColormap(display, screen.root, screen.visual, 0)
        wanted = Attributes(override_redirect=1, colormap=colours, event_mask=0x4 | 0x8 | 0x100)  # press, release, drag
        mask = 0x2 | 0x8 | 0x200 | 0x800 | 0x2000  # back pixel, border pixel, override redirect, event mask, colormap
        self.id = ctypes.c_ulong(x.XCreateWindow(
            display, screen.root, 0, 0, width, height, 0, 32, 1, screen.visual, ctypes.c_ulong(mask), ctypes.byref(wanted)))
        x.XStoreName(display, self.id, b"MicDive")
        self.gc = ctypes.c_void_p(x.XCreateGC(display, self.id, ctypes.c_ulong(0), None))
        self.shown = False
        self._take_mouse([])

    def _take_mouse(self, solid: list[tuple[float, float, float, float]]) -> None:
        boxes = (ctypes.c_short * (4 * max(1, len(solid))))(*(round(v * self.screen.scale) for box in solid for v in box))
        # 2: ShapeInput, 0: ShapeSet
        self.screen.ext.XShapeCombineRectangles(self.screen.display, self.id, 2, 0, 0, ctypes.byref(boxes), len(solid), 0, 0)

    def draw(self, picture: np.ndarray, x: float, y: float, solid: list[tuple[float, float, float, float]]) -> None:
        lib, display = self.screen.x, self.screen.display
        if not self.screen.composited:
            alpha = picture[..., 3:].astype(np.float32)
            seen = alpha[..., 0] > 150
            picture = np.minimum(picture * 255 / np.maximum(alpha, 1), 255).astype(np.uint8)
            bits = np.packbits(seen, axis=1, bitorder="little").tobytes()
            shape = ctypes.c_ulong(lib.XCreateBitmapFromData(display, self.id, bits, self.width, self.height))
            self.screen.ext.XShapeCombineMask(display, self.id, 0, 0, 0, shape, 0)
            lib.XFreePixmap(display, shape)
        data = picture[..., [2, 1, 0, 3]].tobytes()
        self._take_mouse(solid)
        lib.XMoveWindow(display, self.id, round(x * self.screen.scale), round(y * self.screen.scale))
        if not self.shown:
            self.shown = True
            lib.XMapWindow(display, self.id)
        lib.XRaiseWindow(display, self.id)
        image = ctypes.c_void_p(lib.XCreateImage(
            display, self.screen.visual, 32, 2, 0, data, self.width, self.height, 32, 0))  # 2: ZPixmap
        lib.XPutImage(display, self.id, self.gc, image, 0, 0, 0, 0, self.width, self.height)
        lib.XFree(image)  # only the frame around the data, which belongs to Python
        lib.XSync(display, 0)

    def hide(self) -> None:
        if self.shown:
            self.shown = False
            self.screen.x.XUnmapWindow(self.screen.display, self.id)
            self.screen.x.XFlush(self.screen.display)


class WindowsScreen:
    def __init__(self) -> None:
        from ctypes import wintypes as w

        from ..actions.windows_executor import enable_windows_dpi_awareness

        enable_windows_dpi_awareness()
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        user, gdi = self.user, self.gdi
        result = ctypes.c_ssize_t
        procedure = ctypes.WINFUNCTYPE(result, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        user.DefWindowProcW.argtypes, user.DefWindowProcW.restype = [w.HWND, w.UINT, w.WPARAM, w.LPARAM], result
        user.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU,
                                         w.HINSTANCE, w.LPVOID]
        user.CreateWindowExW.restype = w.HWND
        user.UpdateLayeredWindow.argtypes = [w.HWND, w.HDC, w.LPVOID, w.LPVOID, w.HDC, w.LPVOID, w.COLORREF, w.LPVOID, w.DWORD]
        user.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
        user.SetCapture.argtypes = [w.HWND]
        user.DestroyWindow.argtypes = [w.HWND]
        user.SetWindowLongW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_long]
        user.GetDC.argtypes, user.GetDC.restype = [w.HWND], w.HDC
        gdi.CreateCompatibleDC.argtypes, gdi.CreateCompatibleDC.restype = [w.HDC], w.HDC
        gdi.CreateDIBSection.argtypes = [w.HDC, w.LPVOID, w.UINT, ctypes.POINTER(ctypes.c_void_p), w.HANDLE, w.DWORD]
        gdi.CreateDIBSection.restype = w.HBITMAP
        gdi.SelectObject.argtypes, gdi.SelectObject.restype = [w.HDC, w.HGDIOBJ], w.HGDIOBJ
        self.happened: list[tuple[Any, Event]] = []
        self.windows: list[WindowsWindow] = []
        names = {0x201: "down", 0x200: "move", 0x202: "up"}  # WM_LBUTTONDOWN, WM_MOUSEMOVE, WM_LBUTTONUP

        def on_message(window: Any, message: int, wide: int, long: int) -> int:
            if message in names:
                if message == 0x201:
                    user.SetCapture(window)
                elif message == 0x202:
                    user.ReleaseCapture()
                if message != 0x200 or wide & 1:
                    self.happened.append((window, (names[message], *self.pointer())))
                return 0
            if message == 0x21:  # WM_MOUSEACTIVATE
                return 3  # MA_NOACTIVATE
            return user.DefWindowProcW(window, message, wide, long)

        class WindowClass(ctypes.Structure):
            _fields_ = [("style", w.UINT), ("procedure", procedure), ("class_extra", ctypes.c_int),
                        ("window_extra", ctypes.c_int), ("instance", w.HINSTANCE), ("icon", w.HANDLE), ("cursor", w.HANDLE),
                        ("background", w.HANDLE), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]

        self._procedure = procedure(on_message)  # kept, Windows holds only a pointer
        user.LoadCursorW.argtypes, user.LoadCursorW.restype = [w.HINSTANCE, ctypes.c_void_p], w.HANDLE
        self._class = WindowClass(procedure=self._procedure, name="MicDive", cursor=user.LoadCursorW(None, 32512))
        if not user.RegisterClassW(ctypes.byref(self._class)):
            raise ctypes.WinError(ctypes.get_last_error())
        self.scale = user.GetDpiForSystem() / 96
        free = w.RECT()
        user.SystemParametersInfoW(0x30, 0, ctypes.byref(free), 0)  # SPI_GETWORKAREA
        self.area = tuple(v / self.scale for v in (free.left, free.top, free.right - free.left, free.bottom - free.top))

    def window(self, width: int, height: int, clickable: bool) -> "WindowsWindow":
        self.windows.append(WindowsWindow(self, width, height, clickable))
        return self.windows[-1]

    def pointer(self) -> tuple[float, float]:
        from ctypes import wintypes as w

        at = w.POINT()
        self.user.GetCursorPos(ctypes.byref(at))
        return at.x / self.scale, at.y / self.scale

    def events(self, window: "WindowsWindow") -> Iterator[Event]:
        from ctypes import wintypes as w

        message = w.MSG()
        while self.user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
            self.user.DispatchMessageW(ctypes.byref(message))
        happened, self.happened = self.happened, []
        yield from (event for source, event in happened if source == window.id)

    def close(self) -> None:
        for window in self.windows:
            self.user.DestroyWindow(window.id)


class WindowsWindow:
    """See-through pixels let the mouse through by themselves; without any `solid` part the whole window does."""

    def __init__(self, screen: WindowsScreen, width: int, height: int, clickable: bool) -> None:
        from ctypes import wintypes as w

        self.screen = screen
        self.pixels = (int(width * screen.scale), int(height * screen.scale))
        # layered, always on top, not in the task bar, never active; the light also lets every click through
        style = 0x80000 | 0x8 | 0x80 | 0x8000000 | (0 if clickable else 0x20)
        self.id = screen.user.CreateWindowExW(style, "MicDive", "MicDive", 0x80000000, 0, 0, *self.pixels,
                                              None, None, None, None)
        if not self.id:
            raise ctypes.WinError(ctypes.get_last_error())

        class Header(ctypes.Structure):
            _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG), ("planes", w.WORD), ("bits", w.WORD),
                        ("rest", w.DWORD * 6)]

        header = Header(ctypes.sizeof(Header), self.pixels[0], -self.pixels[1], 1, 32)
        self.memory = ctypes.c_void_p()
        self.dc = screen.gdi.CreateCompatibleDC(None)
        self.bitmap = screen.gdi.CreateDIBSection(self.dc, ctypes.byref(header), 0, ctypes.byref(self.memory), None, 0)
        screen.gdi.SelectObject(self.dc, self.bitmap)
        self.shown = False
        self.clickable = clickable

    def draw(self, picture: np.ndarray, x: float, y: float, solid: list[tuple[float, float, float, float]]) -> None:
        from ctypes import wintypes as w

        # Windows can still hit-test the previous layered surface during a style change.
        # Hide the interactive window synchronously before acknowledging step_aside.
        if self.clickable and not solid:
            self.hide()
            return
        data = picture[..., [2, 1, 0, 3]].tobytes()
        ctypes.memmove(self.memory, data, len(data))
        at = w.POINT(round(x * self.screen.scale), round(y * self.screen.scale))
        size, origin = w.SIZE(*self.pixels), w.POINT(0, 0)
        blend = (ctypes.c_ubyte * 4)(0, 0, 255, 1)  # AC_SRC_OVER with the alpha of each pixel
        self.screen.user.UpdateLayeredWindow(self.id, None, ctypes.byref(at), ctypes.byref(size), self.dc,
                                             ctypes.byref(origin), 0, ctypes.byref(blend), 2)
        if not self.shown:
            self.shown = True
            self.screen.user.ShowWindow(self.id, 4)  # SW_SHOWNOACTIVATE

    def hide(self) -> None:
        if self.shown:
            self.shown = False
            self.screen.user.ShowWindow(self.id, 0)
