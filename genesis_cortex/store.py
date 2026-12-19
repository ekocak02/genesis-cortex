"""An isolated temporary generation store for local transactions."""

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4

from . import forget

try:
    import fcntl
except ImportError:
    fcntl = None


_FILES = {"markdown": "records.md", "date": "date.json", "digest": "digest.json", "index": "index.json",
          "votes": "votes.json", "night": "night.json", "vectors": "vectors.json", "origins": "origins.json"}
_MANIFEST = "manifest.json"
_ARCHIVE = "archive.json"
_VERSION = re.compile(r"[a-f0-9]{32}:[a-f0-9]{64}")
_OPEN_FILE = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


def _require(condition):
    if not condition:
        raise ValueError("Invalid generation, state, or approval")


def _digest(raw):
    return sha256(raw).hexdigest()


def _version(value):
    _require(type(value) is str and _VERSION.fullmatch(value))
    return value.split(":", 1)


def _read(path):
    try:
        fd = os.open(path, _OPEN_FILE)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
            return stream.read()
    except OSError:
        raise ValueError("Cannot read generation file") from None


def _write(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())


def _sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _approval(operation, version, binding):
    return forget._digest(["genesis-cortex:store:v1", operation, version, binding])


class _GenerationStore:
    _files = _FILES
    _validate = staticmethod(forget.validate_state)

    def _paths(self, root):
        self._root = root
        self._generations = root / "generations"
        self._current_file = root / "CURRENT"
        self._lock_file = root / "lock"

    def __init__(self, root, initial):
        self._paths(root)
        self._generations.mkdir(mode=0o700)
        _write(self._lock_file, b"")
        self._publish(initial)

    @contextmanager
    def _lock(self, mode):
        fd = os.open(self._lock_file, _OPEN_FILE)
        try:
            info = os.fstat(fd)
            _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
            fcntl.flock(fd, mode)
            yield
        finally:
            os.close(fd)

    def _generation(self, version):
        identifier, digest = _version(version)
        folder = self._generations / identifier
        _require(folder.resolve() == folder and folder.is_dir())
        manifest = _read(folder / _MANIFEST)
        _require(_digest(manifest) == digest)
        files = json.loads(manifest)
        names = set(self._files.values())
        _require(type(files) is dict and names <= files.keys() <= names | {_ARCHIVE}
                 and {path.name for path in folder.iterdir()} == files.keys() | {_MANIFEST})
        contents = {name: _read(folder / name) for name in files}
        _require(all(_digest(raw) == files[name] for name, raw in contents.items()))
        state = {key: contents[name].decode("utf-8") if key == "markdown" else json.loads(contents[name])
                 for key, name in self._files.items()}
        self._validate(state)
        archive = json.loads(contents[_ARCHIVE]) if _ARCHIVE in contents else None
        if _ARCHIVE in contents:
            _require(type(archive) is dict and archive.keys() == {"previous", "digest"}
                     and type(archive["digest"]) is str and re.fullmatch(r"[a-f0-9]{64}", archive["digest"]))
            _version(archive["previous"])
        return state, archive

    def _active(self):
        raw = _read(self._current_file)
        _require(raw.endswith(b"\n"))
        version = raw[:-1].decode("ascii")
        state, archive = self._generation(version)
        return version, state, archive

    def _publish(self, state, archive=None):
        self._validate(state)
        _require(state.keys() == self._files.keys())
        content = {name: state[key].encode("utf-8") if key == "markdown" else forget._encode(state[key])
                   for key, name in self._files.items()}
        if archive is not None:
            content[_ARCHIVE] = forget._encode(archive)
        manifest = forget._encode({name: _digest(raw) for name, raw in content.items()})
        identifier = uuid4().hex
        version = f"{identifier}:{_digest(manifest)}"
        with TemporaryDirectory(prefix=".stage-", dir=self._generations) as temporary:
            stage = Path(temporary)
            for name, raw in content.items():
                _write(stage / name, raw)
            _write(stage / _MANIFEST, manifest)
            _sync(stage)
            os.rename(stage, self._generations / identifier)
        _sync(self._generations)

        pointer = None
        try:
            with NamedTemporaryFile(prefix=".current-", dir=self._root, delete=False) as target:
                pointer = Path(target.name)
                target.write((version + "\n").encode("ascii"))
                target.flush()
                os.fsync(target.fileno())
            os.replace(pointer, self._current_file)
            _sync(self._root)
        finally:
            if pointer is not None:
                pointer.unlink(missing_ok=True)
        return version

    def state(self):
        with self._lock(fcntl.LOCK_SH):
            return self._active()[1]

    def version(self):
        with self._lock(fcntl.LOCK_SH):
            return self._active()[0]

    def archive(self):
        """Return the opaque receipt for the currently active forget operation."""
        with self._lock(fcntl.LOCK_SH):
            version, _, archive = self._active()
            return {"previous": archive["previous"], "current": version} if archive is not None else None

    def plan_forget(self, identifier):
        with self._lock(fcntl.LOCK_SH):
            version, state, _ = self._active()
            _, binding, _ = forget._candidate(state, identifier)
            return _approval("forget", version, binding)

    def forget(self, identifier, confirm):
        with self._lock(fcntl.LOCK_EX):
            version, state, _ = self._active()
            reduced, binding, _ = forget._candidate(state, identifier)
            _require(forget._matches_digest(confirm, _approval("forget", version, binding)))
            archive = forget._archive(state, reduced, identifier, binding)
            current = self._publish(reduced, {"previous": version, "digest": forget._digest(archive)})
            return reduced, {"previous": version, "current": current}

    def _restore_values(self, receipt):
        version, state, archive = self._active()
        _require(archive is not None and type(receipt) is dict
                 and receipt == {"previous": archive["previous"], "current": version})
        previous, earlier_archive = self._generation(archive["previous"])
        removed = previous["origins"].keys() - state["origins"].keys()
        _require(len(removed) == 1)
        identifier, = removed
        reduced, binding, _ = forget._candidate(previous, identifier)
        reconstructed = forget._archive(previous, reduced, identifier, binding)
        _require(reduced == state and forget._digest(reconstructed) == archive["digest"])
        return previous, earlier_archive, _approval("restore", version, archive["digest"])

    def plan_restore(self, receipt):
        with self._lock(fcntl.LOCK_SH):
            return self._restore_values(receipt)[2]

    def restore(self, receipt, confirm):
        with self._lock(fcntl.LOCK_EX):
            previous, earlier_archive, expected = self._restore_values(receipt)
            _require(forget._matches_digest(confirm, expected))
            self._publish(previous, earlier_archive)
            return previous

    def append(self, markdown, expected_version):
        """Publish an approved Markdown append if its generation is still current."""
        with self._lock(fcntl.LOCK_EX):
            version, state, _ = self._active()
            _require(type(expected_version) is str and expected_version == version)
            state = forget.append_to_state(state, markdown)
            self._publish(state)
            return state


@contextmanager
def temporary_store(markdown: str | bytes, date: str, *, votes=None, vectors=None):
    """Open a private, disposable store backed by POSIX file locks."""
    if fcntl is None:
        raise ValueError("The temporary generation store requires POSIX file locking")
    initial = forget.build_state(markdown, date)
    if votes is not None or vectors is not None:
        initial = forget.attach_derivatives(initial, votes=votes, vectors=vectors)
    with TemporaryDirectory(prefix="genesis-cortex-") as temporary:
        yield _GenerationStore(Path(temporary).resolve(), initial)
