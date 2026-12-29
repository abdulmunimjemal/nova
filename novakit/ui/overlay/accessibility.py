"""What the user asked of macOS (reduce motion, more contrast, less transparency) and what VoiceOver says."""
from __future__ import annotations

import Quartz
from AppKit import (
    NSAccessibilityAnnouncementKey, NSAccessibilityAnnouncementRequestedNotification,
    NSAccessibilityPostNotificationWithUserInfo, NSAccessibilityPriorityKey, NSApplication, NSWorkspace,
)

ANNOUNCE_GAP = 1.5     # one VoiceOver announcement per 1.5 s (high priority skips the wait)
_last_announced = 0.0


def _asked(setting):
    try:
        return bool(getattr(NSWorkspace.sharedWorkspace(), setting)())
    except Exception:
        return False


def reduce_motion():
    return _asked("accessibilityDisplayShouldReduceMotion")


def increase_contrast():
    return _asked("accessibilityDisplayShouldIncreaseContrast")


def reduce_transparency():
    return _asked("accessibilityDisplayShouldReduceTransparency")


def announce(text, high=False):
    """VoiceOver: one announcement per 1.5 s, high priority skips the wait."""
    global _last_announced
    t = Quartz.CACurrentMediaTime()
    if not high and t - _last_announced < ANNOUNCE_GAP:
        return
    _last_announced = t
    try:
        NSAccessibilityPostNotificationWithUserInfo(
            NSApplication.sharedApplication(), NSAccessibilityAnnouncementRequestedNotification,
            {NSAccessibilityAnnouncementKey: text, NSAccessibilityPriorityKey: 90 if high else 50})
    except Exception:
        pass
