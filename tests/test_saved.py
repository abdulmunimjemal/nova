"""act says which files a step saved, and waits a moment for a download that is still being written."""
from novakit.hands import saved


def test_new_files_are_named_and_old_ones_are_not(tmp_path):
    (tmp_path / "old.pdf").write_bytes(b"x" * 10)
    before = saved.snapshot(tmp_path)
    (tmp_path / "book.epub").write_bytes(b"x" * 2048)
    assert saved.arrived(tmp_path, before, wait_s=0) == f"saved in {tmp_path.name}: book.epub (2 KB)"


def test_a_download_that_finishes_while_waiting_counts_as_saved(tmp_path):
    before = saved.snapshot(tmp_path)
    part = tmp_path / "song.mp3.crdownload"
    part.write_bytes(b"x")

    def sleep(_):                      # the browser finishes the file
        if part.exists():
            part.rename(tmp_path / "song.mp3")
    assert saved.arrived(tmp_path, before, wait_s=5, sleep=sleep).startswith(f"saved in {tmp_path.name}: song.mp3")


def test_one_still_coming_after_the_wait_is_said_so_and_nothing_new_says_nothing(tmp_path):
    before = saved.snapshot(tmp_path)
    assert saved.arrived(tmp_path, before, wait_s=0) == ""
    (tmp_path / "big.zip.crdownload").write_bytes(b"x")
    assert saved.arrived(tmp_path, before, wait_s=0) == "still downloading: big.zip"
    assert saved.arrived(None, before) == ""
