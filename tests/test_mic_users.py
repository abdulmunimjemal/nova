"""Which app records from a microphone (novakit/platform/mic_users.py): a helper process counts as its app."""
from novakit.platform import mic_users


def test_a_helper_counts_as_the_app_it_lives_in():
    helper = "/Applications/Microsoft Teams.app/Contents/Helpers/Microsoft Teams ModuleHost.app/Contents/MacOS/x"
    assert mic_users.app_of_path(helper) == "Microsoft Teams"
    assert mic_users.app_of_path("/usr/libexec/corespeechd") == "corespeechd"
    assert mic_users.app_of_path("") == ""
