"""What the user asked of macOS (reduce motion, more contrast, less transparency) and what VoiceOver says."""
from __future__ import annotations

import Quartz
from AppKit import NSApplication, NSWorkspace

try:
    from AppKit import (NSAccessibilityAnnouncementKey, NSAccessibilityAnnouncementRequestedNotification,
                        NSAccessibilityPostNotificationWithUserInfo, NSAccessibilityPriorityKey)
except ImportError:  # pragma: no cover
    NSAccessibilityPostNotificationWithUserInfo = None

ANNOUNCE_GAP = 1.5     # Announcer: one VoiceOver announcement per 1.5 s (high priority skips it)
_last_announced = 0.0


def reduce_motion():
    try:
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceMotion())
    except Exception:
        return False


def increase_contrast():
    try:
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldIncreaseContrast())
    except Exception:
        return False


def reduce_transparency():
    try:
        return bool(NSWorkspace.sharedWorkspace().accessibilityDisplayShouldReduceTransparency())
    except Exception:
        return False


def announce(text, high=False):
    """VoiceOver: one announcement per 1.5 s, high priority skips the wait."""
    global _last_announced
    if NSAccessibilityPostNotificationWithUserInfo is None:
        return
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
