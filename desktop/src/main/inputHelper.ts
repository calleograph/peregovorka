// Помощники ввода для управления показываемым экраном — отдельные процессы без собственных двоичных модулей: читают по строке команды
// (`M x y`, `B кнопка 1|0`, `W dy dx`, `K код расширенная 1|0`, `T base64`, `Q` — где указатель) и вводят их от имени человека.
// Модуль без Electron: тесты запускают помощника по-настоящему (Windows — в CI, X11 — под Xvfb).
import { join } from "node:path";
import type { InputOs } from "../common/remoteInput";

export const WIN_SCRIPT = String.raw`
$ErrorActionPreference = 'Stop'
Add-Type -TypeDefinition @'
using System; using System.Runtime.InteropServices;
public static class PgInput {
  [StructLayout(LayoutKind.Sequential)] struct MI { public int dx, dy; public uint data, flags, time; public IntPtr extra; }
  [StructLayout(LayoutKind.Sequential)] struct KI { public ushort vk, scan; public uint flags, time; public IntPtr extra; }
  [StructLayout(LayoutKind.Explicit)] struct U { [FieldOffset(0)] public MI mi; [FieldOffset(0)] public KI ki; }
  [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public U u; }
  [DllImport("user32.dll")] static extern uint SendInput(uint n, INPUT[] i, int size);
  [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
  [DllImport("user32.dll")] static extern uint MapVirtualKey(uint code, uint type);
  [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr v);
  [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p);
  public struct POINT { public int X, Y; }
  public static void Init() { try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch { } }
  static void Send(INPUT x) { SendInput(1, new INPUT[] { x }, Marshal.SizeOf(typeof(INPUT))); }
  static void Mouse(uint f, uint data) { INPUT i = new INPUT(); i.type = 0; i.u.mi.flags = f; i.u.mi.data = data; Send(i); }
  public static void Move(int x, int y) { SetCursorPos(x, y); }
  public static void Button(int b, bool down) { Mouse(b == 0 ? (down ? 0x2u : 0x4u) : b == 1 ? (down ? 0x20u : 0x40u) : (down ? 0x8u : 0x10u), 0); }
  public static void Wheel(int dy, int dx) { if (dy != 0) Mouse(0x800, unchecked((uint)dy)); if (dx != 0) Mouse(0x1000, unchecked((uint)dx)); }
  public static void Key(int vk, bool ext, bool down) {
    INPUT i = new INPUT(); i.type = 1; i.u.ki.vk = (ushort)vk; i.u.ki.scan = (ushort)MapVirtualKey((uint)vk, 0);
    i.u.ki.flags = (ext ? 1u : 0u) | (down ? 0u : 2u); Send(i);
  }
  public static void Text(string s) {
    foreach (char c in s) foreach (bool down in new bool[] { true, false }) {
      INPUT i = new INPUT(); i.type = 1; i.u.ki.scan = (ushort)c; i.u.ki.flags = 4u | (down ? 0u : 2u); Send(i);   // KEYEVENTF_UNICODE: без раскладки
    }
  }
}
'@
[PgInput]::Init()
while ($null -ne ($l = [Console]::In.ReadLine())) {
  $p = $l.Split(' ')
  switch ($p[0]) {
    'M' { [PgInput]::Move([int]$p[1], [int]$p[2]) }
    'B' { [PgInput]::Button([int]$p[1], $p[2] -eq '1') }
    'W' { [PgInput]::Wheel([int]$p[1], [int]$p[2]) }
    'K' { [PgInput]::Key([int]$p[1], $p[2] -eq '1', $p[3] -eq '1') }
    'T' { [PgInput]::Text([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($p[1]))) }
    'Q' { $c = New-Object PgInput+POINT; [void][PgInput]::GetCursorPos([ref]$c); [Console]::Out.WriteLine("P $($c.X) $($c.Y)"); [Console]::Out.Flush() }
  }
}`;

/**
 * Помощник X11: XTest из libXtst (она есть везде, где запускается Electron) через ctypes; python3 есть в Ubuntu, Debian, Fedora, Astra, РЕД ОС «из коробки».
 * Текст вводится через свободный код клавиши, временно назначенный нужному символу (так делает и xdotool): раскладка показывающего не мешает.
 * `Q` — где сейчас указатель (для проверок).
 */
export const X11_SCRIPT = String.raw`
import sys, ctypes, ctypes.util, base64, time
from ctypes import c_void_p, c_int, c_uint, c_ulong, c_char_p, byref, POINTER
X = ctypes.CDLL(ctypes.util.find_library('X11') or 'libX11.so.6')
T = ctypes.CDLL(ctypes.util.find_library('Xtst') or 'libXtst.so.6')
X.XOpenDisplay.restype = c_void_p; X.XOpenDisplay.argtypes = [c_char_p]
for f, a in ((T.XTestFakeMotionEvent, [c_void_p, c_int, c_int, c_int, c_ulong]), (T.XTestFakeButtonEvent, [c_void_p, c_uint, c_int, c_ulong]),
             (T.XTestFakeKeyEvent, [c_void_p, c_uint, c_int, c_ulong]), (X.XSync, [c_void_p, c_int]), (X.XFlush, [c_void_p]),
             (X.XDisplayKeycodes, [c_void_p, POINTER(c_int), POINTER(c_int)]), (X.XGetKeyboardMapping, [c_void_p, ctypes.c_ubyte, c_int, POINTER(c_int)]),
             (X.XChangeKeyboardMapping, [c_void_p, c_int, c_int, POINTER(c_ulong), c_int]), (X.XFree, [c_void_p]), (X.XDefaultRootWindow, [c_void_p]),
             (X.XQueryPointer, [c_void_p, c_ulong, POINTER(c_ulong), POINTER(c_ulong), POINTER(c_int), POINTER(c_int), POINTER(c_int), POINTER(c_int), POINTER(c_uint)])):
    f.argtypes = a
X.XGetKeyboardMapping.restype = POINTER(c_ulong); X.XDefaultRootWindow.restype = c_ulong
d = X.XOpenDisplay(None)
if not d: sys.stderr.write('no X display\n'); sys.exit(3)
lo, hi = c_int(), c_int(); X.XDisplayKeycodes(d, byref(lo), byref(hi))
def free_codes():
    n = c_int(); out = []
    for k in range(hi.value, lo.value, -1):
        m = X.XGetKeyboardMapping(d, k, 1, byref(n)); free = all(m[i] == 0 for i in range(n.value)); X.XFree(m)
        if free: out.append(k)
    return out
FREE = free_codes()[:64]; acc = [0, 0]
def click(b): T.XTestFakeButtonEvent(d, b, 1, 0); T.XTestFakeButtonEvent(d, b, 0, 0)
def remap(pairs):
    for k, cp in pairs:
        sym = 0 if cp is None else cp if 0x20 <= cp < 0x100 else 0x1000000 | cp
        X.XChangeKeyboardMapping(d, k, 2, (c_ulong * 2)(sym, sym), 1)
    X.XSync(d, 0)
def text(s):
    # у каждого символа свой свободный код: программа читает раскладку, когда обрабатывает нажатие, — пока текст не набран, назначения не меняются
    while s and FREE:
        chars = []
        for ch in s:
            if ch not in chars:
                if len(chars) == len(FREE): break
                chars.append(ch)
        n = 0
        while n < len(s) and s[n] in chars: n += 1
        part, s = s[:n], s[n:]
        code = dict(zip(chars, FREE))
        remap([(code[ch], ord(ch)) for ch in chars]); time.sleep(0.05)
        for ch in part: T.XTestFakeKeyEvent(d, code[ch], 1, 0); T.XTestFakeKeyEvent(d, code[ch], 0, 0); X.XFlush(d); time.sleep(0.004)
        X.XSync(d, 0); time.sleep(0.15)
        remap([(code[ch], None) for ch in chars])
for line in sys.stdin:
    p = line.split()
    if not p: continue
    c = p[0]
    if c == 'M': T.XTestFakeMotionEvent(d, -1, int(p[1]), int(p[2]), 0)
    elif c == 'B': T.XTestFakeButtonEvent(d, (1, 2, 3)[int(p[1])], int(p[2] == '1'), 0)
    elif c == 'W':
        for i, (v, neg, pos) in enumerate(((int(p[1]), 5, 4), (int(p[2]), 6, 7))):
            acc[i] += v
            while acc[i] >= 120: click(pos); acc[i] -= 120
            while acc[i] <= -120: click(neg); acc[i] += 120
    elif c == 'K': T.XTestFakeKeyEvent(d, int(p[1]), int(p[3] == '1'), 0)
    elif c == 'T': text(base64.b64decode(p[1]).decode('utf-8'))
    elif c == 'Q':
        r = c_ulong(); w = c_ulong(); rx = c_int(); ry = c_int(); wx = c_int(); wy = c_int(); mk = c_uint()
        X.XQueryPointer(d, X.XDefaultRootWindow(d), byref(r), byref(w), byref(rx), byref(ry), byref(wx), byref(wy), byref(mk))
        sys.stdout.write('P %d %d\n' % (rx.value, ry.value)); sys.stdout.flush()
    X.XFlush(d)
`;

/** Какой помощник ввода нужен этой системе; null — управление здесь невозможно (Wayland, macOS). */
export function inputOs(platform: string, env: Record<string, string | undefined>): InputOs | null {
  if (platform === "win32") return "win";
  if (platform === "linux" && env.XDG_SESSION_TYPE !== "wayland" && !env.WAYLAND_DISPLAY && !!env.DISPLAY) return "x11";
  return null;
}

/** Команда запуска помощника: исполняемый файл и аргументы. */
export function helperCommand(os: InputOs): { exe: string; args: string[] } {
  if (os === "x11") return { exe: "/usr/bin/python3", args: ["-I", "-c", X11_SCRIPT] };
  return { exe: join(process.env.SystemRoot || "C:\\Windows", "System32", "WindowsPowerShell", "v1.0", "powershell.exe"),
    args: ["-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", Buffer.from(WIN_SCRIPT, "utf16le").toString("base64")] };
}
