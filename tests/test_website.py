"""The checks of the finished website (website/check.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from website import check  # noqa: E402


def test_a_problem_is_one_line_and_never_the_end_of_the_checks(tmp_path):
    (tmp_path / "home").mkdir()
    (tmp_path / "home" / "a.css").write_text("a { background: url(x.svg?v=1#part) } b { mask: url(#m) } c { src: url(gone.woff2) }")
    (tmp_path / "home" / "x.svg").write_text("<svg/>")
    (tmp_path / "index.html").write_text("""<title>T</title><meta name="description" content="D"><meta property="og:image">
        <link rel="stylesheet" href="home/a.css?v=2"><a href="missing/?q=1">m</a><script type="application/ld+json">{oops</script>""")
    found = check.check(tmp_path)
    assert len(found) == 4 and any("og:image is empty" in f for f in found) and any("not JSON" in f for f in found) and any("missing/?q=1" in f for f in found) and any("gone.woff2" in f for f in found)
