from apps.builder.static_builder import validate_build
from apps.wayback.postprocess import Report, sweep_broken_links

PAGE = """<html><body>
<p>See <a href="gone.html">the old page</a> and <a href="ok%20file.html#top">this</a>.</p>
<img src="/img/missing.png"><img src="img/here.png">
<script>document.write('<a href="script-string.html">x</a>')</script>
<a href="https://other.example/">out</a> <a href="#local">anchor</a> <a href="mailto:a@b.c">mail</a>
<video poster="none.jpg" data-src="nope.mp4"></video>
</body></html>"""


def site(tmp_path):
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "here.png").write_bytes(b"PNG")
    (tmp_path / "ok file.html").write_text("<html></html>")
    (tmp_path / "index.html").write_text(PAGE)
    return tmp_path


def test_build_check_reads_links_like_a_browser(tmp_path):
    problems = validate_build(site(tmp_path), ("index.html",))
    # script strings and percent-encoded names are not false alarms; real broken links are reported
    assert sorted(p.split("link ")[1] for p in problems) == ["/img/missing.png", "gone.html", "none.jpg", "nope.mp4"]


def test_sweep_leaves_no_broken_internal_link(tmp_path):
    root = site(tmp_path)
    report = Report()
    sweep_broken_links(root, report)
    html = (root / "index.html").read_text()
    assert "gone.html" not in html and "the old page" in html  # link unwrapped, text kept
    assert "missing.png" not in html and 'src="img/here.png"' in html
    assert "poster" not in html and "data-src" not in html and "<video" in html
    assert 'href="https://other.example/"' in html and 'href="#local"' in html
    assert report.links_swept == 4 and report.broken_links_removed == 1 and report.missing_assets_removed == 1
    assert validate_build(root, ("index.html",)) == []
