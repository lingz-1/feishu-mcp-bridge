"""Reusable Tk scroll container for high-DPI and small Windows displays.

Keeps controls accessible by wheel, trackpad, scrollbar and Page Up/Down.
No global mouse-wheel bindings that could scroll a modal configuration window
while the user interacts with the manager.
"""
from __future__ import annotations


class ScrollablePane:
    def __init__(self, parent, *, background: str = "#ffffff", padding: int = 0):
        import tkinter as tk
        from tkinter import ttk

        self.host = tk.Frame(parent, bg=background)
        self.canvas = tk.Canvas(
            self.host, bg=background, highlightthickness=0,
            borderwidth=0, relief="flat", yscrollincrement=20,
        )
        self.scrollbar = ttk.Scrollbar(
            self.host, orient="vertical", command=self.canvas.yview
        )
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.content = tk.Frame(self.canvas, bg=background, padx=padding, pady=padding)
        self._window_id = self.canvas.create_window(
            (0, 0), anchor="nw", window=self.content
        )
        self.content.bind("<Configure>", self._update_scroll_region, add="+")
        self.canvas.bind("<Configure>", self._resize_content, add="+")
        # The toplevel is in each Tk widget's bindtags, including child buttons.
        # Bind to THIS toplevel only, not bind_all: other dialogs remain separate.
        top = parent.winfo_toplevel()
        top.bind("<MouseWheel>", self._wheel, add="+")
        top.bind("<Button-4>", self._wheel, add="+")
        top.bind("<Button-5>", self._wheel, add="+")
        top.bind("<Prior>", self._page, add="+")
        top.bind("<Next>", self._page, add="+")

    def _update_scroll_region(self, _event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _resize_content(self, event):
        self.canvas.itemconfigure(self._window_id, width=event.width)

    def _wheel(self, event):
        if not self.canvas.winfo_exists():
            return None
        # Only scroll when the pointer is over this pane (not another widget
        # such as a popup, or a different pane in the same window).
        x, y = self.canvas.winfo_pointerxy()
        left = self.canvas.winfo_rootx()
        top = self.canvas.winfo_rooty()
        if not (left <= x < left + self.canvas.winfo_width()
                and top <= y < top + self.canvas.winfo_height()):
            return None
        button = getattr(event, "num", None)
        if button == 4:
            direction = -1
        elif button == 5:
            direction = 1
        elif getattr(event, "delta", 0):
            direction = -1 if event.delta > 0 else 1
        else:
            return None
        self.canvas.yview_scroll(direction, "units")
        return "break"

    def _page(self, event):
        if self.canvas.winfo_exists():
            self.canvas.yview_scroll(-1 if event.keysym == "Prior" else 1, "pages")
            return "break"
        return None

    def pack(self, **kwargs):
        self.host.pack(**kwargs)


def window_height_for_content(desired: int, screen_height: int) -> int:
    """Leave room for Windows taskbar while showing all content if possible."""
    return min(desired, max(410, screen_height - 110))
