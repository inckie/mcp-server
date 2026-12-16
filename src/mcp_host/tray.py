"""System tray icon for a Tkinter window.

Minimizing the window hides it to the tray; the tray icon's default action
(left click) or its Show item brings it back, and its Quit item quits.
Closing the window is left to the app (it still quits).

pystray runs on its own thread and Tk may only be touched from the Tk thread,
so tray callbacks never call Tk: they queue work with post(), and the Tk
thread runs the queue every 100 ms.

Tray support is optional: on macOS it is turned off (pystray's backend needs
the main thread's run loop, which Tk already owns, so running both crashes),
and anywhere pystray is missing or fails to start, the window simply behaves
as before.
"""
import queue
import sys
import tkinter as tk
from typing import Callable

pystray = None
if sys.platform != "darwin":
    try:
        import pystray
        from PIL import Image, ImageDraw
    except Exception:  # missing package or no usable tray backend
        pystray = None


def make_icon_image(letter: str, color: tuple[int, int, int]) -> "Image.Image | None":
    if pystray is None:
        return None
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((2, 2, 62, 62), radius=14, fill=color + (255,))
    draw.text((32, 33), letter, fill=(255, 255, 255, 255), anchor="mm", font_size=40)
    return img


class TrayIcon:
    def __init__(
        self,
        root: tk.Tk,
        name: str,
        title: str,
        image: "Image.Image",
        on_quit: Callable[[], None],
        extra_items: Callable[[], list] | None = None,
    ) -> None:
        """extra_items() returns pystray.MenuItem objects to list between
        Show and Quit. Their callbacks run on the tray thread: they must use
        post() for anything that touches Tk."""
        self.root = root
        self.on_quit = on_quit
        self.icon = None
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        if pystray is None:
            return
        try:
            items = [pystray.MenuItem("Show", lambda: self.post(self._show_window), default=True)]
            if extra_items is not None:
                items += [pystray.Menu.SEPARATOR, *extra_items()]
            items += [pystray.Menu.SEPARATOR, pystray.MenuItem("Quit", lambda: self.post(self.on_quit))]
            icon = pystray.Icon(name, image, title, menu=pystray.Menu(*items))
            icon.run_detached()
        except Exception as e:
            print(f"Tray icon unavailable: {e}", file=sys.stderr)
            return
        self.icon = icon
        self._poll()
        # Only hide on minimize once the icon exists, so the window can
        # always be brought back.
        root.bind("<Unmap>", self._on_unmap, add="+")

    @property
    def available(self) -> bool:
        return self.icon is not None

    def post(self, fn: Callable, *args) -> None:
        """Run fn(*args) on the Tk thread. Safe to call from any thread."""
        self._queue.put((fn, args))

    def set_title(self, title: str) -> None:
        if self.icon is not None and self.icon.title != title:
            self.icon.title = title

    def update_menu(self) -> None:
        # Some backends (Windows) build the menu once; rebuild it so
        # checked/enabled states reflect the current app state.
        if self.icon is not None:
            self.icon.update_menu()

    def stop(self) -> None:
        if self.icon is not None:
            self.icon.stop()
            self.icon = None

    def _poll(self) -> None:
        while True:
            try:
                fn, args = self._queue.get_nowait()
            except queue.Empty:
                break
            fn(*args)
        if self.icon is not None:
            self.root.after(100, self._poll)

    def _on_unmap(self, event: tk.Event) -> None:
        # <Unmap> on the root also fires for child widgets; only react to the
        # window itself being minimized.
        if self.icon is not None and event.widget is self.root and self.root.state() == "iconic":
            self.root.after_idle(self.root.withdraw)

    def _show_window(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
