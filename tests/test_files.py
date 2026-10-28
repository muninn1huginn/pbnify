"""Server file manager: allowed directories, path escapes, editing with conflict detection, versions, batch
operations, transfers, SSH error reporting. Fake servers run the same code over a local directory."""

import hashlib
import io
import os
from datetime import timedelta

import paramiko
import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient

from apps.core.models import AuditLog
from apps.infra.files import paths
from apps.infra.files.errors import FileConflict, FileError, PathDenied, SshFailed
from apps.infra.files.fs import ConnectionPool
from apps.infra.files.manager import FileManager
from apps.infra.models import FileLock, FileVersion, HostingProvider, Server

pytestmark = pytest.mark.django_db


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def node(fakes, settings, tmp_path):
    """A fake server with one site, a symlink out of the root, and a secret next to the root."""
    settings.FILE_TRANSFER_DIR = tmp_path / "transfer"
    server = Server.objects.create(provider=fakes["hosting"], name="node-1", status=Server.Status.ACTIVE)
    root = (settings.LOCAL_DEPLOY_ROOT / "node-1" / "sites").resolve()
    site = root / "glow.test" / "current"
    site.mkdir(parents=True)
    (site / "index.html").write_text("<h1>Hello</h1>\n")
    (site / "index.html").chmod(0o644)
    (site / "style.css").write_text("body{}")
    (site / "logo.png").write_bytes(b"\x89PNG\r\n\x00\x00binary")
    (settings.LOCAL_DEPLOY_ROOT / "node-1" / "secret.txt").write_text("keys")
    (root / "escape").symlink_to(settings.LOCAL_DEPLOY_ROOT / "node-1")
    (root / "inside-link").symlink_to(site)
    return server, root, site


@pytest.fixture
def admin():
    return get_user_model().objects.create_superuser("root", password="pw-12345")


def client(user):
    c = APIClient()
    c.force_authenticate(user)
    return c


# --- allowed directories and path escapes -------------------------------------------------------------------
def test_listing_starts_at_the_sites_root_and_marks_links(node, admin):
    server, root, site = node
    r = FileManager(server, admin).listdir()
    assert r["path"] == str(root) and r["parent"] is None
    by_name = {e["name"]: e for e in r["entries"]}
    assert by_name["glow.test"]["type"] == "dir" and by_name["glow.test"]["mode"].startswith("d")
    assert by_name["inside-link"] == {**by_name["inside-link"], "type": "link", "target_type": "dir"}
    assert by_name["escape"]["target_type"] is None, "a link out of the root is shown but cannot be opened"
    files = {e["name"]: e for e in FileManager(server, admin).listdir(str(site))["entries"]}
    assert files["index.html"]["size"] == 15 and files["index.html"]["mode"] == "-rw-r--r--"


@pytest.mark.parametrize("bad", ["/etc", "/", "relative/path", "{root}/../secret.txt", "{root}/escape/secret.txt",
                                 "{root}/escape", "{root}/glow.test/../../secret.txt"])  # fmt: skip
def test_nothing_outside_the_roots_can_be_reached(node, admin, bad):
    server, root, _ = node
    with pytest.raises(PathDenied):
        FileManager(server, admin).read(bad.format(root=root))
    with pytest.raises(PathDenied):
        FileManager(server, admin).listdir(bad.format(root=root))


def test_roots_refuse_system_directories_and_can_be_narrowed(node, admin):
    server, root, site = node
    for bad in (["/"], ["/etc"], ["/usr/local"], ["/var/lib/caddy"], ["relative"]):
        with pytest.raises(FileError):
            paths.clean_roots(bad)
    assert paths.clean_roots(["/srv/sites/", "/srv/sites", "/var/log/caddy"]) == ["/srv/sites", "/var/log/caddy"]
    server.file_roots = [str(site)]
    server.save()
    fm = FileManager(server, admin)
    assert fm.listdir()["path"] == str(site)
    with pytest.raises(PathDenied):
        fm.listdir(str(root))


# --- reading and editing ------------------------------------------------------------------------------------
def test_read_text_refuse_binary_and_large(node, admin, settings):
    server, _, site = node
    fm = FileManager(server, admin)
    r = fm.read(str(site / "index.html"))
    assert r["content"] == "<h1>Hello</h1>\n" and r["language"] == "html" and r["bom"] is False
    assert r["sha256"] == sha(b"<h1>Hello</h1>\n")
    with pytest.raises(FileError, match="not UTF-8"):
        fm.read(str(site / "logo.png"))
    settings.FILE_MANAGER_MAX_EDIT_BYTES = 5
    with pytest.raises(FileError, match="download it"):
        fm.read(str(site / "index.html"))


def test_save_keeps_a_version_detects_conflicts_and_preserves_mode(node, admin):
    server, _, site = node
    path = site / "index.html"
    os.chmod(path, 0o640)
    fm = FileManager(server, admin)
    opened = fm.read(str(path))
    r = fm.save(str(path), "<h1>New</h1>\n", opened["sha256"])
    assert path.read_text() == "<h1>New</h1>\n" and r["sha256"] == sha(b"<h1>New</h1>\n")
    assert oct(path.stat().st_mode & 0o777) == "0o640", "the file keeps its permissions"
    assert not [p for p in site.iterdir() if p.name.endswith(".tmp")], "no temporary files left"
    v = FileVersion.objects.get(path=str(path))
    assert bytes(v.content) == b"<h1>Hello</h1>\n" and v.reason == "save" and v.saved_by == admin
    with pytest.raises(FileConflict):  # saved with the hash of what was opened before the first save
        fm.save(str(path), "<h1>Mine</h1>\n", opened["sha256"])
    assert path.read_text() == "<h1>New</h1>\n"
    assert fm.save(str(path), "<h1>New</h1>\n", r["sha256"])["unchanged"] is True
    assert FileVersion.objects.count() == 1
    log = AuditLog.objects.get(details__action="file_save")
    assert log.details["path"] == str(path) and log.actor == admin


def test_bom_is_kept_and_versions_are_capped(node, admin, settings):
    server, _, site = node
    settings.FILE_MANAGER_VERSIONS = 3
    path = site / "bom.txt"
    path.write_bytes(b"\xef\xbb\xbfhello")
    fm = FileManager(server, admin)
    r = fm.read(str(path))
    assert r["content"] == "hello" and r["bom"] is True
    for i in range(5):
        r = fm.save(str(path), f"v{i}", r["sha256"], bom=True)
    assert path.read_bytes() == b"\xef\xbb\xbfv4"
    assert FileVersion.objects.filter(path=str(path)).count() == 3


def test_a_save_in_progress_blocks_a_second_one_until_it_expires(node, admin):
    server, _, site = node
    path = str(site / "index.html")
    fm = FileManager(server, admin)
    opened = fm.read(path)
    FileLock.objects.create(server=server, path=path)
    with pytest.raises(FileConflict, match="someone else"):
        fm.save(path, "x", opened["sha256"])
    FileLock.objects.update(acquired_at=timezone.now() - timedelta(minutes=5))
    assert fm.save(path, "x", opened["sha256"])["sha256"] == sha(b"x")
    assert not FileLock.objects.exists()


def test_restore_puts_a_version_back_and_keeps_what_it_replaces(node, admin):
    server, _, site = node
    path = str(site / "style.css")
    fm = FileManager(server, admin)
    r = fm.save(path, "body{color:red}", fm.read(path)["sha256"])
    first = FileVersion.objects.get(path=path)
    fm.restore(first.pk, r["sha256"])
    assert (site / "style.css").read_text() == "body{}"
    assert list(FileVersion.objects.filter(path=path).values_list("reason", flat=True)) == ["restore", "save"]


# --- creating, renaming, moving, copying, deleting -----------------------------------------------------------
def test_make_rename_move_copy_and_remove(node, admin):
    server, root, site = node
    fm = FileManager(server, admin)
    fm.make(str(site), "about", "dir")
    fm.make(str(site / "about"), "index.html", "file")
    assert (site / "about" / "index.html").read_text() == ""
    for bad in ("..", ".", "a/b", "", "x" * 300):
        with pytest.raises(FileError):
            fm.make(str(site), bad, "file")
    with pytest.raises(FileError, match="already exists"):
        fm.make(str(site), "index.html", "file")
    assert fm.rename(str(site / "style.css"), "main.css")["path"] == str(site / "main.css")
    with pytest.raises(FileError, match="already exists"):
        fm.rename(str(site / "main.css"), "index.html")
    assert fm.copy([str(site / "index.html")], str(site))["paths"] == [str(site / "index copy.html")]
    assert fm.copy([str(site / "index.html")], str(site))["paths"] == [str(site / "index copy 2.html")]
    fm.copy([str(site / "about")], str(root))
    assert (root / "about" / "index.html").exists()
    fm.move([str(site / "main.css"), str(site / "index copy.html")], str(site / "about"))
    assert (site / "about" / "main.css").exists() and not (site / "main.css").exists()
    with pytest.raises(FileError, match="into itself"):
        fm.move([str(site / "about")], str(site / "about"))
    with pytest.raises(PathDenied):
        fm.move([str(site / "index.html")], "/tmp")
    fm.remove([str(site / "about"), str(site / "index copy 2.html")])
    assert not (site / "about").exists() and not (site / "index copy 2.html").exists()
    actions = set(AuditLog.objects.values_list("details__action", flat=True))
    assert {"file_make", "file_rename", "file_copy", "file_move", "file_remove"} <= actions


def test_remove_takes_a_link_not_what_it_points_to_and_never_a_root(node, admin, settings):
    server, root, _ = node
    fm = FileManager(server, admin)
    fm.remove([str(root / "escape")])
    assert (settings.LOCAL_DEPLOY_ROOT / "node-1" / "secret.txt").exists()
    with pytest.raises(PathDenied, match="itself"):
        fm.remove([str(root)])


def test_search_finds_names_and_does_not_follow_links_out(node, admin):
    server, root, _ = node
    r = FileManager(server, admin).search(str(root), "INDEX")
    assert [e["name"] for e in r["results"]] == ["index.html"]
    assert FileManager(server, admin).search(str(root), "secret")["results"] == []


# --- the API --------------------------------------------------------------------------------------------------
def test_api_edit_cycle_with_conflict_versions_and_restore(node, admin):
    server, _, site = node
    c, base = client(admin), f"/api/servers/{server.pk}/files"
    path = str(site / "index.html")
    assert [e["name"] for e in c.get(f"{base}/", {"path": str(site)}).json()["entries"]][:1] == ["index.html"]
    opened = c.get(f"{base}/read/", {"path": path}).json()
    r = c.post(f"{base}/save/", {"path": path, "content": "one", "expected_sha256": opened["sha256"]}, format="json")
    assert r.status_code == 200, r.json()
    r = c.post(f"{base}/save/", {"path": path, "content": "two", "expected_sha256": opened["sha256"]}, format="json")
    assert r.status_code == 409 and r.json()["error"] == "FileConflict"
    versions = c.get(f"{base}/versions/", {"path": path}).json()
    assert len(versions) == 1 and versions[0]["saved_by"] == "root"
    assert c.get(f"{base}/versions/{versions[0]['id']}/").json()["content"] == "<h1>Hello</h1>\n"
    r = c.post(f"{base}/versions/{versions[0]['id']}/restore/", {"expected_sha256": sha(b"one")}, format="json")
    assert r.status_code == 200 and (site / "index.html").read_text() == "<h1>Hello</h1>\n"
    assert c.get(f"{base}/read/", {"path": "/etc/passwd"}).status_code == 403
    assert c.get(f"{base}/read/", {"path": str(site / "logo.png")}).status_code == 400
    r = c.post(f"{base}/remove/", {"items": [path], "confirm": False}, format="json")
    assert r.status_code == 400 and (site / "index.html").exists(), "nothing is deleted without confirm"
    assert c.post(f"{base}/remove/", {"items": [path], "confirm": True}, format="json").status_code == 200
    assert c.delete(f"{base}/").status_code == 405, "no HTTP DELETE route deletes anything"


def test_api_upload_and_download_through_the_transfer_directory(node, admin, settings):
    server, _, site = node
    c, base = client(admin), f"/api/servers/{server.pk}/files"
    upload = io.BytesIO(b"\x00\x01binary data")
    upload.name = "data.bin"
    r = c.post(f"{base}/upload/", {"directory": str(site), "files": [upload]}, format="multipart")
    assert r.status_code == 201 and r.json()["uploaded"] == [str(site / "data.bin")]
    assert (site / "data.bin").read_bytes() == b"\x00\x01binary data"
    again = io.BytesIO(b"new")
    again.name = "data.bin"
    assert c.post(f"{base}/upload/", {"directory": str(site), "files": [again]}, format="multipart").status_code == 400
    again.seek(0)
    r = c.post(f"{base}/upload/", {"directory": str(site), "files": [again], "overwrite": "true"}, format="multipart")
    assert r.status_code == 201 and (site / "data.bin").read_bytes() == b"new"
    r = c.get(f"{base}/download/", {"path": str(site / "logo.png")})
    assert r.status_code == 200 and b"".join(r.streaming_content) == (site / "logo.png").read_bytes()
    assert 'filename="logo.png"' in r["Content-Disposition"]
    assert list(settings.FILE_TRANSFER_DIR.iterdir()) == [], "transfers leave nothing behind"
    settings.FILE_MANAGER_MAX_TRANSFER_BYTES = 3
    big = io.BytesIO(b"too big")
    big.name = "big.bin"
    assert c.post(f"{base}/upload/", {"directory": str(site), "files": [big]}, format="multipart").status_code == 413
    assert c.get(f"{base}/download/", {"path": str(site / "logo.png")}).status_code == 413


def test_api_roots_are_validated_and_audited(node, admin):
    server, _, site = node
    c, base = client(admin), f"/api/servers/{server.pk}/files"
    assert c.put(f"{base}/roots/", {"roots": ["/etc"]}, format="json").status_code == 400
    r = c.put(f"{base}/roots/", {"roots": [str(site)]}, format="json").json()
    assert r["roots"] == [str(site)] and r["custom"] is True
    assert AuditLog.objects.get(details__action="file_roots").details["new"] == [str(site)]
    assert c.put(f"{base}/roots/", {"roots": []}, format="json").json()["custom"] is False


def test_ssh_failures_reach_the_operator(monkeypatch, admin):
    own = HostingProvider.objects.create(name="own", api_type="manual")
    server = Server.objects.create(provider=own, name="n1", ssh_host="203.0.113.5", status=Server.Status.ACTIVE)

    def refuse(self, address, port):
        raise paramiko.AuthenticationException("no")

    monkeypatch.setattr("apps.infra.files.fs.SftpFs.__init__", refuse)
    with pytest.raises(SshFailed, match="run Prepare"):
        ConnectionPool().get(server)
    r = client(admin).get(f"/api/servers/{server.pk}/files/")
    assert r.status_code == 502 and "run Prepare" in r.json()["detail"]


def test_an_unreachable_server_is_answered_at_once_for_a_minute(monkeypatch, admin):
    from django.core.cache import cache

    own = HostingProvider.objects.create(name="own", api_type="manual")
    server = Server.objects.create(provider=own, name="n2", ssh_host="203.0.113.6", status=Server.Status.ACTIVE)
    tries = []

    def silent(self, address, port):
        tries.append(address)
        raise TimeoutError("timed out")

    monkeypatch.setattr("apps.infra.files.fs.SftpFs.__init__", silent)
    c = client(admin)
    try:
        for _ in range(3):
            r = c.get(f"/api/servers/{server.pk}/files/")
            assert r.status_code == 502 and "timed out" in r.json()["detail"]
        assert len(tries) == 1, "SSH is not tried again while the server is known to be unreachable"
        cache.delete(f"files:unreachable:{server.pk}")  # the minute is over
        c.get(f"/api/servers/{server.pk}/files/")
        assert len(tries) == 2
    finally:
        cache.delete(f"files:unreachable:{server.pk}")


def test_sftp_opens_new_files_writable_and_exclusive(monkeypatch):
    """paramiko's "x" alone creates a file it then refuses to write: "w" must be there too (found on a real node)."""
    from apps.infra.files.fs import SftpFs

    fs = SftpFs.__new__(SftpFs)
    opened = []
    fs.sftp = type("Sftp", (), {"open": lambda self, path, mode: opened.append(mode)})()
    fs.open_write("/srv/sites/x.tmp")
    assert "w" in opened[0] and "x" in opened[0]


def test_sites_list_links_admins_to_the_site_files(make_site, admin):
    from apps.core.jobs import create_job, run_job

    site = make_site()
    run_job(create_job("launch_site", site).pk)
    site.refresh_from_db()
    row = next(d for d in client(admin).get("/api/domains/").json()["results"] if d["name"] == "glow.test")
    assert row["site"]["server_id"] == site.server_id and row["site"]["files_path"] == site.remote_path
    listing = FileManager(site.server, admin).listdir(row["site"]["files_path"])
    assert "current" in {e["name"] for e in listing["entries"]}, "the link opens the site's own directory"
    from apps.projects.models import Project, ProjectMember

    operator = get_user_model().objects.create_user("op", password="pw-12345", is_staff=True)
    project = Project.objects.create(name="Shared", owner=admin)
    site.domain.project = project
    site.domain.save()
    ProjectMember.objects.create(project=project, user=operator)
    row = next(d for d in client(operator).get("/api/domains/").json()["results"] if d["name"] == "glow.test")
    assert row["site"]["id"] == site.pk and "files_path" not in row["site"], "operators see the site, not its path"
