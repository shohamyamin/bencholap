"""Process runtime (no docker): image layer handling, process management, Colab driver helpers."""

import io
import os
import tarfile
import time

import pytest

from bencholap import colab, images, procs, profiles


def _layer(entries: list[tuple[str, str, bytes | str | None]]) -> io.BytesIO:
    """A gzip tar layer from (kind, name, data) entries: kind file / dir / sym."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for kind, name, data in entries:
            ti = tarfile.TarInfo(name)
            if kind == "dir":
                ti.type, ti.mode = tarfile.DIRTYPE, 0o555
                tar.addfile(ti)
            elif kind == "sym":
                ti.type, ti.linkname = tarfile.SYMTYPE, data
                tar.addfile(ti)
            else:
                ti.size, ti.mode = len(data), 0o444
                tar.addfile(ti, io.BytesIO(data))
    buf.seek(0)
    return buf


@pytest.mark.parametrize("ref,expected", [
    ("trinodb/trino:484", ("docker.io", "trinodb/trino", "484")),
    ("alpine", ("docker.io", "library/alpine", "latest")),
    ("ghcr.io/me/bencholap-trino:git-abc", ("ghcr.io", "me/bencholap-trino", "git-abc")),
    ("localhost:5000/x/y@sha256:" + "0" * 64, ("localhost:5000", "x/y", "sha256:" + "0" * 64)),
])
def test_split(ref, expected):
    assert images._split(ref) == expected


def test_layers_whiteouts_and_symlinks(tmp_path):
    root = tmp_path / "rootfs"
    root.mkdir()
    images._apply_layer(_layer([
        ("dir", "usr", None), ("dir", "usr/lib", None), ("file", "usr/lib/a.txt", b"a"),
        ("file", "usr/lib/gone.txt", b"x"), ("dir", "opt", None), ("file", "opt/old.txt", b"o"),
        ("sym", "usr/lib/jdk", "/usr/lib/a.txt"), ("file", "../escape.txt", b"no"),
    ]), root)
    images._apply_layer(_layer([
        ("file", "usr/lib/.wh.gone.txt", b""), ("file", "opt/.wh..wh..opq", b""), ("file", "opt/new.txt", b"n"),
    ]), root)
    assert (root / "usr/lib/a.txt").read_bytes() == b"a"
    assert not (root / "usr/lib/gone.txt").exists()                  # whiteout
    assert sorted(p.name for p in (root / "opt").iterdir()) == ["new.txt"]   # opaque directory
    assert os.readlink(root / "usr/lib/jdk") == "a.txt"               # absolute link made relative
    assert (root / "usr/lib/jdk").read_bytes() == b"a"
    assert not (tmp_path / "escape.txt").exists()                     # nothing outside the root
    assert os.access(root / "usr/lib", os.W_OK)                       # read-only dirs stay writable for later layers


def test_immutable_refs():
    assert images._immutable("ghcr.io/me/x:git-" + "a" * 40)
    assert images._immutable("trinodb/trino@sha256:" + "b" * 64)
    assert not images._immutable("trinodb/trino:latest")


def test_procs_start_stop(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCHOLAP_HOME", str(tmp_path))
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    procs.start("sleeper", ["bash", "-c", 'echo "token=${GITHUB_TOKEN:-none}"; sleep 60'])
    for _ in range(50):
        if "token=" in procs.tail("sleeper"):
            break
        time.sleep(0.1)
    assert procs.running("sleeper")
    assert "token=none" in procs.tail("sleeper")                     # secrets stay out of engine processes
    procs.stop("sleeper", timeout=5)
    assert not procs.running("sleeper")


def test_colab_profile_and_driver_helpers(tmp_path):
    prof = profiles.cluster("colab-highmem")
    assert colab.remote_of(prof) == {"kind": "colab", "high_mem": True}
    assert colab.remote_of(profiles.cluster("gh-standard")) is None
    with pytest.raises(ValueError):
        colab.remote_of({"name": "x", "remote": {"kind": "colab", "gpu": "V100"}})
    req = tmp_path / "request.json"
    req.write_text('{"targets": ["483", "image:ghcr.io/a/b:1", "pr:123", "github:me/trino@x"]}')
    assert colab._source_targets(req) == ["pr:123", "github:me/trino@x"]
    assert colab._rc("output\n@@bencholap rc=3\n") == 3
    assert colab._rc("no marker") == -1
