"""The menus of the menu bar: building and refreshing them, the update items and the alerts they raise."""
from __future__ import annotations

import objc  # noqa: E402
from AppKit import (  # noqa: E402
    NSApplication,
    NSMenu,
    NSMenuItem,
)
from novakit import setting_specs  # noqa: F401  (every area's setting rules: this process may change settings)
from novakit.ui import native  # noqa: E402
from novakit.setup import update as update_mod  # noqa: E402
from novakit.ui.menubar_parts import log, make_icon, menu_tooltip


class MenuBarMenus:
    """The menus of the menu bar: building and refreshing them, the update items and the alerts they raise."""

    # -- menus ---------------------------------------------------------------
    @objc.python_method
    def build_menu(self):
        menu = NSMenu.alloc().init()
        menu.setAutoenablesItems_(False)
        menu.setDelegate_(self)
        self.info_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Nova is not running", None, "")
        self.info_item.setEnabled_(False)
        self.info_item.setHidden_(True)
        menu.addItem_(self.info_item)
        open_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Open Nova", "openNova:", "")
        open_item.setTarget_(self)
        menu.addItem_(open_item)
        menu.addItem_(NSMenuItem.separatorItem())
        self.brief_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Morning brief now", "briefNow:", "")
        self.brief_item.setTarget_(self)
        menu.addItem_(self.brief_item)
        self.listen_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Pause listening", "toggleListening:", "")
        self.listen_item.setTarget_(self)
        menu.addItem_(self.listen_item)
        # passive or active listening (listening.mode): checked while Nova listens to everything
        self.mode_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Listen to everything",
                                                                               "toggleListenMode:", "")
        self.mode_item.setTarget_(self)
        menu.addItem_(self.mode_item)
        menu.addItem_(NSMenuItem.separatorItem())
        menu.addItem_(NSMenuItem.separatorItem())
        for title, action in (("Settings\u2026", "openSettings:"), ("History", "openHistory:"),
                              ("Set Up Nova\u2026", "openSetup:")):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, "")
            it.setTarget_(self)
            menu.addItem_(it)
        self.update_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Check for Updates\u2026",
                                                                                   "checkUpdates:", "")
        self.update_item.setTarget_(self)
        menu.addItem_(self.update_item)
        self.rollback_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Go back", "rollbackUpdate:", "")
        self.rollback_item.setTarget_(self)
        self.rollback_item.setHidden_(True)
        menu.addItem_(self.rollback_item)
        menu.addItem_(NSMenuItem.separatorItem())
        quit_item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_("Quit Nova", "quitNova:", "")
        quit_item.setTarget_(self)
        menu.addItem_(quit_item)
        self.menu = menu
        self.popover = None
        self.box_panel = None
        self.box_web = None
        self.refresh_menu()

    @objc.python_method
    def build_main_menu(self):
        """App and Edit menus, so Cmd+C, Cmd+V, Cmd+A and Cmd+W work inside the window."""
        main = NSMenu.alloc().init()

        def add(menu, title, action, key, target=None, mods=None):
            it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, action, key)
            if target is not None:
                it.setTarget_(target)
            if mods is not None:
                it.setKeyEquivalentModifierMask_(mods)
            menu.addItem_(it)
            return it

        app_item = NSMenuItem.alloc().init()
        app_menu = NSMenu.alloc().initWithTitle_("Nova")
        add(app_menu, "Close Window", "performClose:", "w")
        app_menu.addItem_(NSMenuItem.separatorItem())
        add(app_menu, "Quit Nova", "quitNova:", "q", self)
        app_item.setSubmenu_(app_menu)
        main.addItem_(app_item)

        edit_item = NSMenuItem.alloc().init()
        edit = NSMenu.alloc().initWithTitle_("Edit")
        add(edit, "Undo", "undo:", "z")
        add(edit, "Redo", "redo:", "Z")
        edit.addItem_(NSMenuItem.separatorItem())
        add(edit, "Cut", "cut:", "x")
        add(edit, "Copy", "copy:", "c")
        add(edit, "Paste", "paste:", "v")
        add(edit, "Select All", "selectAll:", "a")
        edit_item.setSubmenu_(edit)
        main.addItem_(edit_item)

        win_item = NSMenuItem.alloc().init()
        win = NSMenu.alloc().initWithTitle_("Window")
        add(win, "Minimize", "performMiniaturize:", "m")
        win_item.setSubmenu_(win)
        main.addItem_(win_item)
        NSApplication.sharedApplication().setMainMenu_(main)

    # -- updates ---------------------------------------------------------------------------------
    @objc.python_method
    def refresh_update_items(self):
        try:
            st = update_mod.status()
        except Exception:
            self.update_item.setHidden_(True)
            self.rollback_item.setHidden_(True)
            return
        self.update_item.setHidden_(False)
        can = bool(st.get("can_rollback") and st.get("previous"))
        self.rollback_item.setHidden_(not can)
        if can:
            self.rollback_item.setTitle_(f"Go back to Nova {st['previous']}\u2026")

    @objc.python_method
    def update_loop(self):
        """The opt-in daily check (updates.check_daily): it only tells, in the command box; installing is
        always the user's click. After Nova answers once, the update is confirmed as a good start."""
        confirmed = False
        while not self._stop.wait(60):
            try:
                if not confirmed and self.status.get("ok"):
                    update_mod.record_start(True)
                    confirmed = True
                native.check_updates_once()
            except Exception as exc:
                log("update check failed:", type(exc).__name__)
            self._stop.wait(3600)

    @objc.python_method
    def alert(self, text: str):
        from AppKit import NSAlert
        a = NSAlert.alloc().init()
        a.setMessageText_("Nova")
        a.setInformativeText_(text)
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        a.runModal()

    @objc.python_method
    def confirm(self, title: str, text: str) -> bool:
        from AppKit import NSAlert
        a = NSAlert.alloc().init()
        a.setMessageText_(title)
        a.setInformativeText_(text)
        a.addButtonWithTitle_("Go back")
        a.addButtonWithTitle_("Cancel")
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        return a.runModal() == 1000

    @objc.python_method
    def refresh_menu(self):
        st = self.status or {}
        running = bool(st.get("ok"))
        listening = running and st.get("listening", True) is not False
        self.info_item.setHidden_(running)
        self.brief_item.setEnabled_(running)
        self.listen_item.setEnabled_(running)
        self.listen_item.setTitle_("Pause listening" if listening or not running else "Resume listening")
        kind = "on" if listening else ("paused" if running else "off")
        active = running and st.get("mode") == "active"
        self.mode_item.setEnabled_(listening)
        self.mode_item.setState_(1 if active and listening else 0)
        if kind != self.icon_kind or active != getattr(self, "mode_active", False):
            self.item.button().setImage_(make_icon(kind))
            self.icon_kind = kind
            self.mode_active = active
            self.item.button().setToolTip_(menu_tooltip(kind, active))
