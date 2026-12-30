"""Which outputs count as private (no echo cancellation): the helper's own function, compiled with faked device
properties. No audio device is read and nothing is opened."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

HELPER = Path(__file__).resolve().parent.parent / "audio" / "nova_audio.swift"

FAKES = '''import CoreAudio
var fakeTransport: UInt32 = 0, fakeSource: UInt32 = 0, fakeName = ""
func deviceUInt32(_ id: AudioDeviceID, _ s: AudioObjectPropertySelector, _ scope: AudioObjectPropertyScope) -> UInt32? {
    s == kAudioDevicePropertyTransportType ? fakeTransport : fakeSource
}
func deviceString(_ id: AudioDeviceID, _ s: AudioObjectPropertySelector) -> String { fakeName }
'''

CASES = [  # transport, data source, name, private
    ("kAudioDeviceTransportTypeBluetooth", "0", "Kitchen Speaker", False),
    ("kAudioDeviceTransportTypeBluetoothLE", "0", "SoundLink Flex", False),
    ("kAudioDeviceTransportTypeBluetooth", "0", "Sam's AirPods Pro", True),
    ("kAudioDeviceTransportTypeBluetooth", "0", "Studio Buds", True),
    ("kAudioDeviceTransportTypeBluetooth", "0", "Office Headset", True),
    ("kAudioDeviceTransportTypeBuiltIn", "0x6864706E", "External Headphones", True),
    ("kAudioDeviceTransportTypeBuiltIn", "0x6864706E", "Kopfhörer", True),
    ("kAudioDeviceTransportTypeBuiltIn", "0x6973706B", "MacBook Pro Speakers", False),
]


@pytest.mark.skipif(shutil.which("swiftc") is None, reason="no Swift compiler")
def test_bluetooth_alone_does_not_count_as_headphones(tmp_path):
    function = re.search(r"^func outputIsPrivate\(.*?^}", HELPER.read_text(), re.S | re.M).group(0)
    calls = "".join(f'fakeTransport = {t}; fakeSource = {s}; fakeName = "{n}"; print(outputIsPrivate(1))\n'
                    for t, s, n, _ in CASES)
    source = tmp_path / "main.swift"
    source.write_text(FAKES + function + "\n" + calls)
    subprocess.run(["swiftc", "-o", str(tmp_path / "check"), str(source)], check=True, capture_output=True, timeout=300)
    out = subprocess.run([str(tmp_path / "check")], check=True, capture_output=True, text=True, timeout=30).stdout.split()
    assert {c[2]: o == "true" for c, o in zip(CASES, out)} == {c[2]: c[3] for c in CASES}
