"""The small part of the Windows API that JARVIS uses, declared once with exact types.

Using the system libraries directly (through ctypes) is what keeps the resident process small:
there is no GUI toolkit, no keyboard-hook package and no audio package loaded.
"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W

LRESULT = C.c_ssize_t
WNDPROC = C.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
ENUMWNDPROC = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
MONITORENUMPROC = C.WINFUNCTYPE(W.BOOL, W.HMONITOR, W.HDC, C.POINTER(W.RECT), W.LPARAM)

user32 = C.WinDLL("user32", use_last_error=True)
gdi32 = C.WinDLL("gdi32", use_last_error=True)
kernel32 = C.WinDLL("kernel32", use_last_error=True)
shell32 = C.WinDLL("shell32", use_last_error=True)
ole32 = C.WinDLL("ole32", use_last_error=True)
advapi32 = C.WinDLL("advapi32", use_last_error=True)

# ---- messages, styles, flags -------------------------------------------------
WM_DESTROY, WM_SIZE, WM_SETFOCUS, WM_KILLFOCUS, WM_PAINT, WM_CLOSE = 0x02, 0x05, 0x07, 0x08, 0x0F, 0x10
WM_ERASEBKGND, WM_SETCURSOR, WM_GETMINMAXINFO, WM_SETFONT, WM_NCHITTEST = 0x14, 0x20, 0x24, 0x30, 0x84
WM_KEYDOWN, WM_KEYUP, WM_CHAR, WM_SYSKEYDOWN, WM_COMMAND, WM_TIMER = 0x100, 0x101, 0x102, 0x104, 0x111, 0x113
WM_CTLCOLOREDIT, WM_CTLCOLORLISTBOX, WM_CTLCOLORBTN, WM_CTLCOLORSTATIC = 0x133, 0x134, 0x135, 0x138
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP, WM_MOUSEWHEEL = 0x200, 0x201, 0x202, 0x203, 0x205, 0x20A
WM_CAPTURECHANGED, WM_DPICHANGED, WM_MOUSELEAVE, WM_HOTKEY = 0x215, 0x2E0, 0x2A3, 0x312
WM_QUERYENDSESSION, WM_ENDSESSION, WM_POWERBROADCAST, WM_DISPLAYCHANGE = 0x11, 0x16, 0x218, 0x7E
WM_APP = 0x8000

WS_POPUP, WS_CHILD, WS_VISIBLE, WS_CAPTION, WS_SYSMENU, WS_MINIMIZEBOX = 0x80000000, 0x40000000, 0x10000000, 0xC00000, 0x80000, 0x20000
WS_THICKFRAME, WS_VSCROLL, WS_TABSTOP, WS_CLIPCHILDREN, WS_BORDER = 0x40000, 0x200000, 0x10000, 0x2000000, 0x800000
WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_APPWINDOW = 0x08, 0x20, 0x80, 0x80000, 0x8000000, 0x40000
GWL_EXSTYLE, GWL_STYLE, GWL_WNDPROC = -20, -16, -4
SW_HIDE, SW_SHOWNORMAL, SW_MAXIMIZE, SW_SHOWNOACTIVATE, SW_SHOW, SW_MINIMIZE, SW_SHOWNA, SW_RESTORE = 0, 1, 3, 4, 5, 6, 8, 9
SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x1, 0x2, 0x4, 0x10, 0x40
HWND_TOPMOST = -1
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 1, 2, 4, 8, 0x4000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
MONITOR_DEFAULTTONEAREST = 2
SRCCOPY, CAPTUREBLT = 0x00CC0020, 0x40000000
WDA_NONE, WDA_EXCLUDEFROMCAPTURE = 0, 0x11
ULW_ALPHA, AC_SRC_ALPHA = 2, 1
IDC_ARROW, IDC_HAND, IDC_IBEAM = 32512, 32649, 32513
INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP, KEYEVENTF_UNICODE = 1, 2, 4


# ---- structures --------------------------------------------------------------
class WNDCLASSEXW(C.Structure):
    _fields_ = [("cbSize", W.UINT), ("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", C.c_int),
                ("cbWndExtra", C.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON), ("hCursor", W.HANDLE),
                ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR), ("lpszClassName", W.LPCWSTR), ("hIconSm", W.HICON)]


class PAINTSTRUCT(C.Structure):
    _fields_ = [("hdc", W.HDC), ("fErase", W.BOOL), ("rcPaint", W.RECT), ("fRestore", W.BOOL),
                ("fIncUpdate", W.BOOL), ("rgbReserved", C.c_byte * 32)]


class BITMAPINFOHEADER(C.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD), ("biClrImportant", W.DWORD)]


class BLENDFUNCTION(C.Structure):
    _fields_ = [("BlendOp", C.c_byte), ("BlendFlags", C.c_byte), ("SourceConstantAlpha", C.c_ubyte), ("AlphaFormat", C.c_byte)]


class MONITORINFOEXW(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD), ("szDevice", W.WCHAR * 32)]


class GUID(C.Structure):
    _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", C.c_ubyte * 8)]

    def __init__(self, text: str = ""):
        super().__init__()
        if text:
            p = text.strip("{}").split("-")
            self.a, self.b, self.c = int(p[0], 16), int(p[1], 16), int(p[2], 16)
            tail = bytes.fromhex(p[3] + p[4])
            for i in range(8):
                self.d[i] = tail[i]


class NOTIFYICONDATAW(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT), ("uCallbackMessage", W.UINT),
                ("hIcon", W.HICON), ("szTip", W.WCHAR * 128), ("dwState", W.DWORD), ("dwStateMask", W.DWORD),
                ("szInfo", W.WCHAR * 256), ("uVersion", W.UINT), ("szInfoTitle", W.WCHAR * 64), ("dwInfoFlags", W.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", W.HICON)]


class KEYBDINPUT(C.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD), ("dwExtraInfo", C.c_size_t)]


class MOUSEINPUT(C.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD), ("time", W.DWORD), ("dwExtraInfo", C.c_size_t)]


class _INPUTUNION(C.Union):
    _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]


class INPUT(C.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]


class TRACKMOUSEEVENT(C.Structure):
    _fields_ = [("cbSize", W.DWORD), ("dwFlags", W.DWORD), ("hwndTrack", W.HWND), ("dwHoverTime", W.DWORD)]


class MINMAXINFO(C.Structure):
    _fields_ = [("ptReserved", W.POINT), ("ptMaxSize", W.POINT), ("ptMaxPosition", W.POINT), ("ptMinTrackSize", W.POINT), ("ptMaxTrackSize", W.POINT)]


def _sig(dll, name, res, *args):
    f = getattr(dll, name)
    f.restype, f.argtypes = res, list(args)
    return f


P = C.POINTER
# user32
RegisterClassExW = _sig(user32, "RegisterClassExW", W.ATOM, P(WNDCLASSEXW))
CreateWindowExW = _sig(user32, "CreateWindowExW", W.HWND, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID)
DestroyWindow = _sig(user32, "DestroyWindow", W.BOOL, W.HWND)
DefWindowProcW = _sig(user32, "DefWindowProcW", LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
CallWindowProcW = _sig(user32, "CallWindowProcW", LRESULT, C.c_void_p, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
GetMessageW = _sig(user32, "GetMessageW", C.c_int, P(W.MSG), W.HWND, W.UINT, W.UINT)
TranslateMessage = _sig(user32, "TranslateMessage", W.BOOL, P(W.MSG))
DispatchMessageW = _sig(user32, "DispatchMessageW", LRESULT, P(W.MSG))
IsDialogMessageW = _sig(user32, "IsDialogMessageW", W.BOOL, W.HWND, P(W.MSG))
PostMessageW = _sig(user32, "PostMessageW", W.BOOL, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
SendMessageW = _sig(user32, "SendMessageW", LRESULT, W.HWND, W.UINT, W.WPARAM, C.c_void_p)
PostQuitMessage = _sig(user32, "PostQuitMessage", None, C.c_int)
SetTimer = _sig(user32, "SetTimer", C.c_size_t, W.HWND, C.c_size_t, W.UINT, C.c_void_p)
KillTimer = _sig(user32, "KillTimer", W.BOOL, W.HWND, C.c_size_t)
RegisterHotKey = _sig(user32, "RegisterHotKey", W.BOOL, W.HWND, C.c_int, W.UINT, W.UINT)
UnregisterHotKey = _sig(user32, "UnregisterHotKey", W.BOOL, W.HWND, C.c_int)
GetAsyncKeyState = _sig(user32, "GetAsyncKeyState", C.c_short, C.c_int)
SendInput = _sig(user32, "SendInput", W.UINT, W.UINT, P(INPUT), C.c_int)
MapVirtualKeyW = _sig(user32, "MapVirtualKeyW", W.UINT, W.UINT, W.UINT)
GetKeyNameTextW = _sig(user32, "GetKeyNameTextW", C.c_int, W.LONG, W.LPWSTR, C.c_int)
ShowWindow = _sig(user32, "ShowWindow", W.BOOL, W.HWND, C.c_int)
SetWindowPos = _sig(user32, "SetWindowPos", W.BOOL, W.HWND, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.UINT)
MoveWindow = _sig(user32, "MoveWindow", W.BOOL, W.HWND, C.c_int, C.c_int, C.c_int, C.c_int, W.BOOL)
GetWindowRect = _sig(user32, "GetWindowRect", W.BOOL, W.HWND, P(W.RECT))
GetClientRect = _sig(user32, "GetClientRect", W.BOOL, W.HWND, P(W.RECT))
ScreenToClient = _sig(user32, "ScreenToClient", W.BOOL, W.HWND, P(W.POINT))
ClientToScreen = _sig(user32, "ClientToScreen", W.BOOL, W.HWND, P(W.POINT))
AdjustWindowRectEx = _sig(user32, "AdjustWindowRectEx", W.BOOL, P(W.RECT), W.DWORD, W.BOOL, W.DWORD)
GetCursorPos = _sig(user32, "GetCursorPos", W.BOOL, P(W.POINT))
SetCursorPos = _sig(user32, "SetCursorPos", W.BOOL, C.c_int, C.c_int)
LoadCursorW = _sig(user32, "LoadCursorW", W.HANDLE, W.HINSTANCE, C.c_void_p)
SetCursor = _sig(user32, "SetCursor", W.HANDLE, W.HANDLE)
GetForegroundWindow = _sig(user32, "GetForegroundWindow", W.HWND)
SetForegroundWindow = _sig(user32, "SetForegroundWindow", W.BOOL, W.HWND)
BringWindowToTop = _sig(user32, "BringWindowToTop", W.BOOL, W.HWND)
AttachThreadInput = _sig(user32, "AttachThreadInput", W.BOOL, W.DWORD, W.DWORD, W.BOOL)
SetFocus = _sig(user32, "SetFocus", W.HWND, W.HWND)
GetFocus = _sig(user32, "GetFocus", W.HWND)
EnableWindow = _sig(user32, "EnableWindow", W.BOOL, W.HWND, W.BOOL)
IsWindow = _sig(user32, "IsWindow", W.BOOL, W.HWND)
IsWindowVisible = _sig(user32, "IsWindowVisible", W.BOOL, W.HWND)
IsIconic = _sig(user32, "IsIconic", W.BOOL, W.HWND)
EnumWindows = _sig(user32, "EnumWindows", W.BOOL, ENUMWNDPROC, W.LPARAM)
GetWindowTextW = _sig(user32, "GetWindowTextW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
GetWindowTextLengthW = _sig(user32, "GetWindowTextLengthW", C.c_int, W.HWND)
SetWindowTextW = _sig(user32, "SetWindowTextW", W.BOOL, W.HWND, W.LPCWSTR)
GetClassNameW = _sig(user32, "GetClassNameW", C.c_int, W.HWND, W.LPWSTR, C.c_int)
GetWindowThreadProcessId = _sig(user32, "GetWindowThreadProcessId", W.DWORD, W.HWND, P(W.DWORD))
GetWindowLongPtrW = _sig(user32, "GetWindowLongPtrW", C.c_ssize_t, W.HWND, C.c_int)
SetWindowLongPtrW = _sig(user32, "SetWindowLongPtrW", C.c_ssize_t, W.HWND, C.c_int, C.c_ssize_t)
GetWindow = _sig(user32, "GetWindow", W.HWND, W.HWND, W.UINT)
FindWindowW = _sig(user32, "FindWindowW", W.HWND, W.LPCWSTR, W.LPCWSTR)
EnumDisplayMonitors = _sig(user32, "EnumDisplayMonitors", W.BOOL, W.HDC, P(W.RECT), MONITORENUMPROC, W.LPARAM)
GetMonitorInfoW = _sig(user32, "GetMonitorInfoW", W.BOOL, W.HMONITOR, C.c_void_p)
MonitorFromPoint = _sig(user32, "MonitorFromPoint", W.HMONITOR, W.POINT, W.DWORD)
MonitorFromWindow = _sig(user32, "MonitorFromWindow", W.HMONITOR, W.HWND, W.DWORD)
GetDC = _sig(user32, "GetDC", W.HDC, W.HWND)
ReleaseDC = _sig(user32, "ReleaseDC", C.c_int, W.HWND, W.HDC)
BeginPaint = _sig(user32, "BeginPaint", W.HDC, W.HWND, P(PAINTSTRUCT))
EndPaint = _sig(user32, "EndPaint", W.BOOL, W.HWND, P(PAINTSTRUCT))
InvalidateRect = _sig(user32, "InvalidateRect", W.BOOL, W.HWND, P(W.RECT), W.BOOL)
UpdateLayeredWindow = _sig(user32, "UpdateLayeredWindow", W.BOOL, W.HWND, W.HDC, P(W.POINT), P(W.SIZE), W.HDC, P(W.POINT), W.DWORD, P(BLENDFUNCTION), W.DWORD)
SetCapture = _sig(user32, "SetCapture", W.HWND, W.HWND)
ReleaseCapture = _sig(user32, "ReleaseCapture", W.BOOL)
TrackMouseEvent = _sig(user32, "TrackMouseEvent", W.BOOL, P(TRACKMOUSEEVENT))
CreatePopupMenu = _sig(user32, "CreatePopupMenu", W.HMENU)
AppendMenuW = _sig(user32, "AppendMenuW", W.BOOL, W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR)
DestroyMenu = _sig(user32, "DestroyMenu", W.BOOL, W.HMENU)
TrackPopupMenu = _sig(user32, "TrackPopupMenu", C.c_int, W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, C.c_void_p)
DestroyIcon = _sig(user32, "DestroyIcon", W.BOOL, W.HICON)
LoadImageW = _sig(user32, "LoadImageW", W.HANDLE, W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT)
RegisterWindowMessageW = _sig(user32, "RegisterWindowMessageW", W.UINT, W.LPCWSTR)
OpenClipboard = _sig(user32, "OpenClipboard", W.BOOL, W.HWND)
CloseClipboard = _sig(user32, "CloseClipboard", W.BOOL)
EmptyClipboard = _sig(user32, "EmptyClipboard", W.BOOL)
GetClipboardData = _sig(user32, "GetClipboardData", W.HANDLE, W.UINT)
EnumClipboardFormats = _sig(user32, "EnumClipboardFormats", W.UINT, W.UINT)
RegisterClipboardFormatW = _sig(user32, "RegisterClipboardFormatW", W.UINT, W.LPCWSTR)
GetClipboardSequenceNumber = _sig(user32, "GetClipboardSequenceNumber", W.DWORD)
SetClipboardData = _sig(user32, "SetClipboardData", W.HANDLE, W.UINT, W.HANDLE)
LockWorkStation = _sig(user32, "LockWorkStation", W.BOOL)
MessageBoxW = _sig(user32, "MessageBoxW", C.c_int, W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT)
FillRect = _sig(user32, "FillRect", C.c_int, W.HDC, P(W.RECT), W.HBRUSH)
AllowSetForegroundWindow = _sig(user32, "AllowSetForegroundWindow", W.BOOL, W.DWORD)
GetLastInputInfo = getattr(user32, "GetLastInputInfo")
# gdi32
CreateCompatibleDC = _sig(gdi32, "CreateCompatibleDC", W.HDC, W.HDC)
DeleteDC = _sig(gdi32, "DeleteDC", W.BOOL, W.HDC)
CreateDIBSection = _sig(gdi32, "CreateDIBSection", W.HBITMAP, W.HDC, C.c_void_p, W.UINT, P(C.c_void_p), W.HANDLE, W.DWORD)
SelectObject = _sig(gdi32, "SelectObject", W.HANDLE, W.HDC, W.HANDLE)
DeleteObject = _sig(gdi32, "DeleteObject", W.BOOL, W.HANDLE)
BitBlt = _sig(gdi32, "BitBlt", W.BOOL, W.HDC, C.c_int, C.c_int, C.c_int, C.c_int, W.HDC, C.c_int, C.c_int, W.DWORD)
GdiFlush = _sig(gdi32, "GdiFlush", W.BOOL)
CreateSolidBrush = _sig(gdi32, "CreateSolidBrush", W.HBRUSH, W.COLORREF)
CreateFontW = _sig(gdi32, "CreateFontW", W.HANDLE, *([C.c_int] * 5), *([W.DWORD] * 8), W.LPCWSTR)
SetTextColor = _sig(gdi32, "SetTextColor", W.COLORREF, W.HDC, W.COLORREF)
SetBkColor = _sig(gdi32, "SetBkColor", W.COLORREF, W.HDC, W.COLORREF)
SetBkMode = _sig(gdi32, "SetBkMode", C.c_int, W.HDC, C.c_int)
# kernel32
GetModuleHandleW = _sig(kernel32, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
GlobalAlloc = _sig(kernel32, "GlobalAlloc", W.HGLOBAL, W.UINT, C.c_size_t)
GlobalLock = _sig(kernel32, "GlobalLock", C.c_void_p, W.HGLOBAL)
GlobalUnlock = _sig(kernel32, "GlobalUnlock", W.BOOL, W.HGLOBAL)
GlobalFree = _sig(kernel32, "GlobalFree", W.HGLOBAL, W.HGLOBAL)
GlobalSize = _sig(kernel32, "GlobalSize", C.c_size_t, W.HGLOBAL)
CloseHandle = _sig(kernel32, "CloseHandle", W.BOOL, W.HANDLE)
CreateMutexW = _sig(kernel32, "CreateMutexW", W.HANDLE, C.c_void_p, W.BOOL, W.LPCWSTR)
GetCurrentThreadId = _sig(kernel32, "GetCurrentThreadId", W.DWORD)
GetCurrentProcess = _sig(kernel32, "GetCurrentProcess", W.HANDLE)
OpenProcess = _sig(kernel32, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
QueryFullProcessImageNameW = _sig(kernel32, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD, W.LPWSTR, P(W.DWORD))
SetProcessWorkingSetSize = _sig(kernel32, "SetProcessWorkingSetSize", W.BOOL, W.HANDLE, C.c_size_t, C.c_size_t)
# shell32
Shell_NotifyIconW = _sig(shell32, "Shell_NotifyIconW", W.BOOL, W.DWORD, P(NOTIFYICONDATAW))
ShellExecuteW = _sig(shell32, "ShellExecuteW", C.c_ssize_t, W.HWND, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, W.LPCWSTR, C.c_int)
SetCurrentProcessExplicitAppUserModelID = _sig(shell32, "SetCurrentProcessExplicitAppUserModelID", C.HRESULT, W.LPCWSTR)

HINST = GetModuleHandleW(None)


def make_dpi_aware() -> None:
    """Real pixels on every monitor: sharp overlay, full-resolution screenshots."""
    try:
        f = user32.SetProcessDpiAwarenessContext
        f.restype, f.argtypes = W.BOOL, [C.c_void_p]
        if f(C.c_void_p(-4)):                          # per-monitor v2 (Windows 10 1703+)
            return
    except AttributeError:
        pass
    try:
        C.WinDLL("shcore").SetProcessDpiAwareness(2)
    except OSError:
        user32.SetProcessDPIAware()


def dpi_scale(hmonitor) -> float:
    try:
        x, y = W.UINT(), W.UINT()
        if C.WinDLL("shcore").GetDpiForMonitor(W.HMONITOR(hmonitor), 0, C.byref(x), C.byref(y)) == 0 and x.value:
            return x.value / 96.0
    except OSError:
        pass
    return 1.0


def register_class(name: str, proc, *, cursor: int = IDC_ARROW, background=None, style: int = 0, icon=None) -> None:
    wc = WNDCLASSEXW()
    wc.cbSize = C.sizeof(wc)
    wc.style, wc.lpfnWndProc, wc.hInstance = style, proc, HINST
    wc.hCursor = LoadCursorW(None, C.c_void_p(cursor))
    wc.hbrBackground = background
    wc.lpszClassName = name
    if icon:
        wc.hIcon = wc.hIconSm = icon
    if not RegisterClassExW(C.byref(wc)) and C.get_last_error() != 1410:          # 1410: already registered
        raise C.WinError(C.get_last_error())


def window_text(hwnd) -> str:
    n = GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = C.create_unicode_buffer(n + 1)
    GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def process_name(pid: int) -> str:
    h = OpenProcess(0x1000, False, pid)                # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf, n = C.create_unicode_buffer(520), W.DWORD(520)
        return buf.value.rsplit("\\", 1)[-1] if QueryFullProcessImageNameW(h, 0, buf, C.byref(n)) else ""
    finally:
        CloseHandle(h)


def lparam_xy(lparam: int) -> tuple[int, int]:
    x, y = lparam & 0xFFFF, (lparam >> 16) & 0xFFFF
    return x - 0x10000 if x & 0x8000 else x, y - 0x10000 if y & 0x8000 else y
