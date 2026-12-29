"""Full-screen ANSI terminal dashboard for USB-Display."""

from collections import deque
from dataclasses import dataclass, field
import ctypes
import re
import shutil
import sys
import threading
import time
from typing import Callable

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")

RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"
CYAN = "\x1b[38;5;45m"
BLUE = "\x1b[38;5;39m"
GREEN = "\x1b[38;5;46m"
YELLOW = "\x1b[38;5;220m"
RED = "\x1b[38;5;196m"
SLATE = "\x1b[38;5;244m"
WHITE = "\x1b[38;5;255m"
BG_BAR = "\x1b[48;5;236m"


def _visible_len(text: str) -> int:
    return len(ANSI_RE.sub("", text))


def _pad_ansi(text: str, width: int) -> str:
    vis = _visible_len(text)
    if vis > width:
        plain = ANSI_RE.sub("", text)
        return plain[: max(0, width - 1)] + ("…" if width > 0 else "")
    return text + (" " * (width - vis))


@dataclass
class DisplayState:
    """Thread-safe snapshot of USB-Display status for TUI rendering."""

    device_name: str = "Detecting..."
    resolution: str = "1280x800"
    fps_target: int = 30
    bitrate_kbps: int = 4000
    encoder_label: str = "Auto"
    monitor_name: str = "Initializing..."
    monitor_active: bool = False
    audio_enabled: bool = False
    touch_enabled: bool = False
    adb_tunnel: bool = False
    transport_mode: str = "USB"
    relay_connected: bool = False
    remote_pending: bool = False
    port: int = 8443
    pairing_url: str = field(default="",repr=False)
    stay_awake: bool = False
    client_connected: bool = False
    client_ip: str = "-"
    live_fps: float = 0.0
    capture_fps: float = 0.0
    encode_fps: float = 0.0
    encode_ms: float = 0.0
    input_format: str = "-"
    browser_stats: tuple | None = None
    transport_stats: tuple = (0, 0., 0., 0, 0)
    throughput_mbps: float = 0.0
    frames_sent: int = 0
    started_at: float = field(default_factory=time.monotonic)
    events: deque[str] = field(default_factory=lambda: deque(maxlen=8))


class TerminalUI:
    """Full-screen alternate-buffer TUI with non-blocking single-key shortcuts."""

    def __init__(
        self,
        state: DisplayState,
        on_open_browser: Callable[[], None],
        on_force_keyframe: Callable[[], None],
        on_toggle_audio: Callable[[], None],
        on_quit: Callable[[], None],
    ) -> None:
        self.state = state
        self._on_open_browser = on_open_browser
        self._on_force_keyframe = on_force_keyframe
        self._on_toggle_audio = on_toggle_audio
        self._on_quit = on_quit

        self._lock = threading.Lock()
        self._running = False
        self._stop_event = threading.Event()
        self._render_thread: threading.Thread | None = None
        self._input_thread: threading.Thread | None = None
        self._console_mode = None

    def start(self) -> None:
        """Enter alternate screen, hide cursor, and start render/input loops."""
        if self._running:
            return
        self._running = True
        self._stop_event.clear()

        kernel = ctypes.windll.kernel32
        kernel.GetStdHandle.restype = ctypes.c_void_p
        kernel.GetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        kernel.SetConsoleMode.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        handle = kernel.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if not kernel.GetConsoleMode(handle, ctypes.byref(mode)) or not kernel.SetConsoleMode(handle, mode.value | 4):
            self._running = False
            raise RuntimeError("Terminal does not support ANSI virtual terminal mode; use --no-tui")
        self._console_mode = (handle, mode.value)
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[2J\x1b[H")
        sys.stdout.flush()

        self._render()
        self._render_thread = threading.Thread(target=self._render_loop, daemon=True)
        self._render_thread.start()

        if sys.stdin.isatty():
            self._input_thread = threading.Thread(target=self._input_loop, daemon=True)
            self._input_thread.start()

    def stop(self) -> None:
        """Restore terminal cursor, screen buffer, and tty mode."""
        if not self._running:
            return
        self._running = False
        self._stop_event.set()

        for thread in (self._render_thread, self._input_thread):
            if thread and thread is not threading.current_thread():
                thread.join(timeout=1)
        sys.stdout.write("\x1b[?25h\x1b[?1049l")
        sys.stdout.flush()
        if self._console_mode:
            ctypes.windll.kernel32.SetConsoleMode(*self._console_mode)
            self._console_mode = None

    def log_event(self, message: str) -> None:
        """Append a timestamped event line to the TUI event log."""
        ts = time.strftime("%H:%M:%S")
        with self._lock:
            self.state.events.append(f"{SLATE}[{ts}]{RESET} {message}")

    def _render_loop(self) -> None:
        while not self._stop_event.wait(0.25):
            if self._running:
                self._render()

    def _input_loop(self) -> None:
        import msvcrt
        while not self._stop_event.wait(.05):
            if not msvcrt.kbhit():
                continue
            ch = msvcrt.getwch().lower()
            if ch in ("\x00", "\xe0"):
                msvcrt.getwch()
                continue
            if ch == "q":
                self._on_quit()
                break
            elif ch == "o":
                self._on_open_browser()
            elif ch == "k":
                self._on_force_keyframe()
            elif ch == "a":
                self._on_toggle_audio()

    def _box(self, title: str, rows: list[str], box_w: int, accent: str = CYAN) -> list[str]:
        inner_w = max(10, box_w - 4)
        title_str = f" {title} " if title else ""
        top_fill = max(0, box_w - 3 - len(title_str))
        lines = [
            f"{accent}╭─{BOLD}{WHITE}{title_str}{RESET}{accent}{'─' * top_fill}╮{RESET}"
        ]
        for r in rows:
            lines.append(f"{accent}│{RESET} {_pad_ansi(r, inner_w)} {accent}│{RESET}")
        lines.append(f"{accent}╰{'─' * (box_w - 2)}╯{RESET}")
        return lines

    def _render(self) -> None:
        term = shutil.get_terminal_size((100, 30))
        cols, rows = term.columns, term.lines
        content_w = min(max(cols - 4, 20), 116)
        left_pad = " " * max(0, (cols - content_w) // 2)

        with self._lock:
            st = DisplayState(
                device_name=self.state.device_name,
                resolution=self.state.resolution,
                fps_target=self.state.fps_target,
                bitrate_kbps=self.state.bitrate_kbps,
                encoder_label=self.state.encoder_label,
                monitor_name=self.state.monitor_name,
                monitor_active=self.state.monitor_active,
                audio_enabled=self.state.audio_enabled,
                touch_enabled=self.state.touch_enabled,
                adb_tunnel=self.state.adb_tunnel,
                port=self.state.port,
                stay_awake=self.state.stay_awake,
                client_connected=self.state.client_connected,
                client_ip=self.state.client_ip,
                live_fps=self.state.live_fps,
                capture_fps=self.state.capture_fps,
                encode_fps=self.state.encode_fps,
                encode_ms=self.state.encode_ms,
                input_format=self.state.input_format,
                browser_stats=self.state.browser_stats,
                transport_stats=self.state.transport_stats,
                throughput_mbps=self.state.throughput_mbps,
                frames_sent=self.state.frames_sent,
                started_at=self.state.started_at,
                events=deque(self.state.events),
            )

        elapsed = int(max(0, time.monotonic() - st.started_at))
        uptime = f"{elapsed // 3600:02d}:{(elapsed % 3600) // 60:02d}:{elapsed % 60:02d}"

        banner = [
            f"{CYAN}{BOLD}  ██╗   ██╗███████╗██████╗       ██████╗ ██╗███████╗██████╗ ██╗      █████╗ ██╗   ██╗{RESET}",
            f"{CYAN}{BOLD}  ██║   ██║██╔════╝██╔══██╗      ██╔══██╗██║██╔════╝██╔══██╗██║     ██╔══██╗╚██╗ ██╔╝{RESET}",
            f"{BLUE}{BOLD}  ██║   ██║███████╗██████╔╝█████╗██║  ██║██║███████╗██████╔╝██║     ███████║ ╚████╔╝ {RESET}",
            f"{BLUE}{BOLD}  ██║   ██║╚════██║██╔══██╗╚════╝██║  ██║██║╚════██║██╔═══╝ ██║     ██╔══██║  ╚██╔╝  {RESET}",
            f"{BLUE}{BOLD}  ╚██████╔╝███████║██████╔╝      ██████╔╝██║███████║██║     ███████╗██║  ██║   ██║   {RESET}",
            f"{SLATE}   ╚═════╝ ╚══════╝╚═════╝       ╚═════╝ ╚═╝╚══════╝╚═╝     ╚══════╝╚═╝  ╚═╝   ╚═╝   {RESET}",
        ]
        if cols < 92:
            banner = [
                f"{CYAN}{BOLD}  ◆ USB-Display{RESET}  {SLATE}Windows 11 → {st.device_name}{RESET}"
            ]

        sub_left = f"{WHITE}{BOLD}USB-Display{RESET} {SLATE}• Windows IDD Extended Monitor (USB Debugging){RESET}"
        sub_right = f"{SLATE}Uptime {WHITE}{uptime}{RESET}"
        gap = max(2, content_w - _visible_len(sub_left) - _visible_len(sub_right))
        subtitle_line = sub_left + (" " * gap) + sub_right

        adb_badge = f"{GREEN}● Ready{RESET}" if st.adb_tunnel else f"{YELLOW}○ Waiting{RESET}"
        awake_badge = f"{GREEN}● Active{RESET}" if st.stay_awake else f"{SLATE}○ Off{RESET}"
        mon_badge = f"{GREEN}● Active ({st.monitor_name}){RESET}" if st.monitor_active else f"{YELLOW}○ Starting...{RESET}"
        client_badge = (
            f"{GREEN}● Live ({st.client_ip}){RESET}"
            if st.client_connected
            else f"{YELLOW}○ Waiting for Chrome...{RESET}"
        )

        device_rows = [
            f"{SLATE}Device     {RESET}{WHITE}{BOLD}{st.device_name}{RESET}",
            f"{SLATE}Resolution {RESET}{WHITE}{st.resolution}{RESET} {SLATE}{RESET}",
            f"{SLATE}USB Tunnel {RESET}{adb_badge} {SLATE}(tcp:{st.port}){RESET}",
            f"{SLATE}Keep Awake {RESET}{awake_badge}",
            f"{SLATE}URL        {RESET}{CYAN}Paired browser (O to reopen){RESET}",
            f"{SLATE}Input      {RESET}{GREEN if st.touch_enabled else SLATE}{'Touch (virtual monitor)' if st.touch_enabled else 'View-only (no touch)'}{RESET}",
        ]
        audio_badge = (
            f"{GREEN}● On{RESET} {SLATE}(Opus 48kHz → {st.device_name}){RESET}"
            if st.audio_enabled
            else f"{SLATE}○ Off{RESET}"
        )
        stream_rows = [
            f"{SLATE}Display    {RESET}{mon_badge}",
            f"{SLATE}Cursor     {RESET}{GREEN}● Embedded{RESET} {SLATE}(WGC){RESET}",
            f"{SLATE}Encoder    {RESET}{WHITE}{st.encoder_label}{RESET}",
            f"{SLATE}Audio Out  {RESET}{audio_badge}",
            f"{SLATE}Target     {RESET}{WHITE}{st.fps_target} fps · {st.bitrate_kbps} kbps{RESET}",
            f"{SLATE}Viewer     {RESET}{client_badge}",
        ]

        cards: list[str] = []
        if content_w >= 88:
            col_w = (content_w - 2) // 2
            right_w = content_w - 2 - col_w
            left_box = self._box("DEVICE & USB", device_rows, col_w, CYAN)
            right_box = self._box("DISPLAY & STREAM", stream_rows, right_w, BLUE)
            for l_line, r_line in zip(left_box, right_box):
                cards.append(f"{l_line}  {r_line}")
        else:
            cards.extend(self._box("DEVICE & USB", device_rows, content_w, CYAN))
            cards.extend(self._box("DISPLAY & STREAM", stream_rows, content_w, BLUE))

        fps_color = GREEN if st.live_fps >= st.fps_target * .90 else (YELLOW if st.live_fps > 0 else SLATE)
        metrics_line = (
            f"{SLATE}Sent FPS:{RESET} {fps_color}{BOLD}{st.live_fps:5.1f} fps{RESET}   "
            f"{SLATE}Bitrate:{RESET} {WHITE}{st.throughput_mbps:5.2f} Mbps{RESET}   "
            f"{SLATE}Frames Sent:{RESET} {WHITE}{st.frames_sent:,}{RESET}   "
            f"{SLATE}Mode:{RESET} {CYAN}USB-Only (127.0.0.1){RESET}"
        )
        perf_line = (
            f"{SLATE}WGC source:{RESET} {WHITE}{st.capture_fps:.1f} fps{RESET}  "
            f"{SLATE}Encoded:{RESET} {WHITE}{st.encode_fps:.1f} fps{RESET}  "
            f"{SLATE}Encode:{RESET} {WHITE}{st.encode_ms:.1f} ms{RESET}  "
            f"{SLATE}Input:{RESET} {CYAN}{st.input_format}{RESET}"
        )
        queue, send_ms, peak_ms, drops, requests = st.transport_stats
        transport_line = (f"{SLATE}WS queue peak:{RESET} {queue}  "
                          f"{SLATE}Send:{RESET} {send_ms:.2f}/{peak_ms:.1f} ms  "
                          f"{SLATE}Dropped:{RESET} {drops}  {SLATE}Key requests:{RESET} {requests}")
        browser_line = f"{SLATE}Android:{RESET} Waiting for client metrics"
        if st.browser_stats:
            rx, decoded, drawn, pending, skipped, mode, *renderer = st.browser_stats
            browser_line = (f"{SLATE}Android FPS — RX:{RESET} {rx:.1f}  "
                            f"{SLATE}Decoded:{RESET} {decoded:.1f}  {SLATE}Drawn:{RESET} {drawn:.1f}  "
                            f"{SLATE}Q:{RESET} {pending:.0f}  {SLATE}Pref:{RESET} {mode}/{renderer[0] if renderer else 'v2'}")
        metrics_box = self._box("TELEMETRY", [metrics_line, perf_line, transport_line, browser_line], content_w, SLATE)

        used_rows = len(banner) + 2 + len(cards) + len(metrics_box) + 5
        avail_events = max(2, min(7, rows - used_rows))
        ev_list = list(st.events)[-avail_events:]
        while len(ev_list) < avail_events:
            ev_list.append("")
        events_box = self._box("ACTIVITY LOG", ev_list, content_w, SLATE)

        footer = (
            f"{BG_BAR} {WHITE}{BOLD}[A]{RESET}{BG_BAR} Toggle Audio  "
            f"{WHITE}{BOLD}[O]{RESET}{BG_BAR} Open Browser  "
            f"{WHITE}{BOLD}[K]{RESET}{BG_BAR} Keyframe  "
            f"{WHITE}{BOLD}[Q / Ctrl+C]{RESET}{BG_BAR} Stop & Remove Monitor {RESET}"
        )
        footer_line = _pad_ansi(footer, content_w)

        screen_lines = [
            *banner,
            "",
            subtitle_line,
            *cards,
            *metrics_box,
            *events_box,
            footer_line,
        ]

        top_pad = max(0, (rows - len(screen_lines)) // 2)
        out_buf = ["\x1b[H\x1b[2J"]
        out_buf.extend("\n" for _ in range(top_pad))
        for line in screen_lines[:rows]:
            out_buf.append(f"{left_pad}{line}\n")

        sys.stdout.write("".join(out_buf))
        sys.stdout.flush()
