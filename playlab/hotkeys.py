"""Global hotkeys: mark, new screen, kill."""
from __future__ import annotations

from typing import Callable


class Hotkeys:
    def __init__(self, cfg: dict, on_mark: Callable[[], None], on_new_screen: Callable[[], None],
                 on_kill: Callable[[], None]):
        h = cfg.get("hotkeys", {})
        self.names = {h.get("mark", "f8"): on_mark, h.get("new_screen", "f9"): on_new_screen,
                      h.get("kill", "f12"): on_kill}
        self._listener = None

    def start(self) -> bool:
        try:
            from pynput import keyboard
        except Exception:
            return False
        table = {}
        for name, fn in self.names.items():
            key = getattr(keyboard.Key, name.lower(), None)
            if key is not None:
                table[key] = fn

        def on_press(key):
            fn = table.get(key)
            if fn is not None:
                try:
                    fn()
                except Exception:
                    pass

        self._listener = keyboard.Listener(on_press=on_press)
        self._listener.daemon = True
        self._listener.start()
        return True

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
