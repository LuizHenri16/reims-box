#!/usr/bin/env python3
"""ReimsBox Kiosk — abre o painel web local em tela cheia via WebKitGTK."""

from __future__ import annotations

import os
import sys

DEFAULT_URL = os.environ.get("REIMS_PANEL_URL", "http://127.0.0.1:8088")

try:
    import gi

    gi.require_version("Gtk", "3.0")
    try:
        gi.require_version("WebKit2", "4.1")
    except ValueError:
        gi.require_version("WebKit2", "4.0")
    from gi.repository import Gdk, Gtk, WebKit2
except (ImportError, ValueError) as exc:
    sys.stderr.write(
        "Erro: WebKitGTK/PyGObject nao instalado.\n"
        f"Detalhes: {exc}\n"
        "Instale com: sudo apt-get install -y python3-gi gir1.2-webkit2-4.1\n"
    )
    sys.exit(1)


class ReimsBoxKiosk(Gtk.Window):
    def __init__(self, url: str) -> None:
        super().__init__(title="ReimsBox")
        self.set_decorated(False)
        self.set_default_size(1280, 720)
        self.is_fullscreen = True

        self.webview = WebKit2.WebView()
        settings = self.webview.get_settings()
        settings.set_enable_javascript(True)
        settings.set_enable_smooth_scrolling(True)
        settings.set_enable_developer_extras(False)
        settings.set_javascript_can_access_clipboard(True)

        rgba = Gdk.RGBA()
        rgba.parse("#141517")
        self.webview.set_background_color(rgba)
        self.webview.connect("context-menu", lambda *_args: True)

        self.add(self.webview)
        self.connect("destroy", Gtk.main_quit)
        self.connect("key-press-event", self.on_key_press)

        self.webview.load_uri(url)
        self.show_all()
        self.fullscreen()

    def on_key_press(self, _widget: Gtk.Widget, event: Gdk.EventKey) -> bool:
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        key = event.keyval

        if ctrl and key in (Gdk.KEY_q, Gdk.KEY_Q):
            Gtk.main_quit()
            return True
        if key == Gdk.KEY_F5 or (ctrl and key in (Gdk.KEY_r, Gdk.KEY_R)):
            self.webview.reload()
            return True
        if key == Gdk.KEY_F11:
            if self.is_fullscreen:
                self.unfullscreen()
                self.is_fullscreen = False
            else:
                self.fullscreen()
                self.is_fullscreen = True
            return True
        return False


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL
    ReimsBoxKiosk(url)
    Gtk.main()


if __name__ == "__main__":
    main()
