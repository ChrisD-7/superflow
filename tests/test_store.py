"""Downloading models, against a small web server on this computer."""

import hashlib
import json
import re
import threading
from collections import namedtuple
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from superflow.speech import store
from superflow.speech.catalogue import MODELS, SPEECH_DETECTOR, File, Model, make_model
from superflow.speech.store import Cancelled, Downloads, StoreError

BIG = bytes(range(256)) * 12_000  # About 3 MB.
SMALL = b'{"model_type": "test"}'


def sha256(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def git(data: bytes) -> str:
    return "git:" + hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


MODEL = Model(
    "test",
    "Test model",
    "whisper",
    "someone/test",
    "abc123",
    (
        File("config.json", len(SMALL), git(SMALL)),
        File("model.bin", len(BIG), sha256(BIG)),
        File("graphics.bin", len(SMALL), sha256(SMALL), "graphics"),
    ),
)


@pytest.fixture
def web(monkeypatch):
    """Start a server that behaves like Hugging Face, and can misbehave."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            start = int(re.sub(r"\D", "", self.headers.get("Range", "0")))
            server.asked.append((self.path, start))
            content = server.content.get(self.path)
            if content is None:
                return self.send_error(404)
            if server.failures:
                server.failures -= 1
                return self.send_error(503)
            if server.ignore_range:
                start = 0
            self.send_response(206 if start else 200)
            self.send_header("Content-Length", str(len(content) - start))
            self.end_headers()
            if 0 < server.cut_after < len(content):
                self.wfile.write(content[start : start + server.cut_after])
                server.cut_after = 0
                self.close_connection = True
            else:
                self.wfile.write(content[start:])

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = "/someone/test/resolve/abc123/"
    server.content = {base + "config.json": SMALL, base + "model.bin": BIG, base + "graphics.bin": SMALL}
    server.asked, server.failures, server.cut_after, server.ignore_range = [], 0, 0, False
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    monkeypatch.setattr(store, "HOST", f"http://127.0.0.1:{server.server_port}")
    monkeypatch.setattr(store.time, "sleep", lambda _: None)
    yield server
    server.shutdown()
    server.server_close()


def names() -> set[str]:
    return {path.name for path in store.folder(MODEL).glob("*") if not path.name.endswith(".lock")}


def unfinished():
    return store._unfinished(MODEL, MODEL.files[1])


def test_download(web):
    steps = []
    assert not store.is_installed(MODEL)
    store.fetch(MODEL, progress=lambda done, total: steps.append((done, total)))
    assert store.is_installed(MODEL)
    assert names() == {"config.json", "model.bin"}
    assert (store.folder(MODEL) / "model.bin").read_bytes() == BIG
    assert steps == sorted(steps)
    assert steps[-1] == (len(BIG) + len(SMALL),) * 2
    assert store.used_space(MODEL) == len(BIG) + len(SMALL)

    web.asked.clear()
    store.fetch(MODEL)
    assert web.asked == []  # Everything is here already.


def test_a_graphics_card_needs_more_files(web):
    store.fetch(MODEL)
    assert not store.is_installed(MODEL, graphics=True)
    web.asked.clear()
    store.fetch(MODEL, graphics=True)
    assert store.is_installed(MODEL, graphics=True)
    assert len(web.asked) == 1


def test_a_wrong_file_is_never_used(web):
    web.content["/someone/test/resolve/abc123/model.bin"] = BIG[:-1] + b"!"
    with pytest.raises(StoreError, match="not the file"):
        store.fetch(MODEL)
    assert names() == {"config.json"}
    assert not store.is_installed(MODEL)


def test_an_interrupted_download_continues(web):
    web.cut_after = 1_000_000
    store.fetch(MODEL)
    assert [start for path, start in web.asked if path.endswith("model.bin")] == [0, 1_000_000]
    assert (store.folder(MODEL) / "model.bin").read_bytes() == BIG


def test_a_server_that_cannot_continue_starts_again(web):
    web.cut_after, web.ignore_range = 1_000_000, True
    store.fetch(MODEL)
    assert [start for path, start in web.asked if path.endswith("model.bin")] == [0, 1_000_000]
    assert (store.folder(MODEL) / "model.bin").read_bytes() == BIG


def test_short_problems_of_the_server_are_waited_out(web):
    web.failures = store.TRIES - 1
    store.fetch(MODEL)
    assert store.is_installed(MODEL)


def test_long_problems_are_explained(web):
    web.failures = 100
    with pytest.raises(StoreError, match="internet connection"):
        store.fetch(MODEL)


def test_a_file_that_is_gone_is_not_tried_again(web):
    del web.content["/someone/test/resolve/abc123/config.json"]
    with pytest.raises(StoreError, match="404"):
        store.fetch(MODEL)
    assert len(web.asked) == 1


def test_cancel_and_continue(web):
    with pytest.raises(Cancelled):
        store.fetch(MODEL, cancelled=lambda: unfinished().exists() and unfinished().stat().st_size > 0)
    have = unfinished().stat().st_size
    assert 0 < have < len(BIG)
    store.fetch(MODEL)
    assert web.asked[-1][1] == have
    assert (store.folder(MODEL) / "model.bin").read_bytes() == BIG


def test_a_full_disk_is_noticed_before_the_download(web, monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(store.shutil, "disk_usage", lambda _: usage(0, 0, store.SPARE_DISK + 1000))
    with pytest.raises(StoreError, match="disk is too full"):
        store.fetch(MODEL)
    assert web.asked == []


def test_an_address_without_encryption_is_refused(web, monkeypatch):
    # Hugging Face sends large files from other addresses. A real one is always https.
    monkeypatch.setattr(store, "HOST", "https://huggingface.co")
    plain = f"http://127.0.0.1:{web.server_port}/someone/test/resolve/abc123/config.json"
    real = store.urllib.request.urlopen
    monkeypatch.setattr(store.urllib.request, "urlopen", lambda *_, **__: real(plain))
    with pytest.raises(StoreError, match="without encryption"):
        store.fetch(MODEL)
    assert names() == set()


@pytest.fixture
def old_cache(home):
    """Return the place where the Hugging Face library keeps the files of the test model."""
    blobs = home / ".cache" / "huggingface" / "hub" / "models--someone--test" / "blobs"
    blobs.mkdir(parents=True)
    return blobs


def test_files_in_the_hugging_face_cache_are_shared(web, old_cache):
    old = old_cache / MODEL.files[1].fingerprint.removeprefix("sha256:")
    old.write_bytes(BIG)
    store.fetch(MODEL)
    assert not any("model.bin" in path for path, _ in web.asked)
    assert (store.folder(MODEL) / "model.bin").samefile(old)
    store.delete(MODEL)
    assert old.read_bytes() == BIG
    assert not store.is_installed(MODEL)


def test_a_damaged_cache_is_not_used(web, old_cache):
    (old_cache / MODEL.files[1].fingerprint.removeprefix("sha256:")).write_bytes(BIG[:-1] + b"!")
    store.fetch(MODEL)
    assert (store.folder(MODEL) / "model.bin").read_bytes() == BIG


def test_background_download(web):
    changes = threading.Event()
    downloads = Downloads(lambda state: changes.set())
    assert downloads.status("test") is None
    downloads.start(MODEL, graphics=False)
    for _ in range(100):
        if downloads.status("test")["state"] != "downloading":
            break
        changes.wait(0.1)
        changes.clear()
    status = downloads.status("test")
    assert (status["state"], status["done"]) == ("done", status["total"])

    store.delete(MODEL)
    web.content.clear()
    downloads.start(MODEL, graphics=False)
    for thread in threading.enumerate():
        if thread.name == "download":
            thread.join(5)
    assert downloads.status("test")["state"] == "failed"
    assert "404" in downloads.status("test")["error"]


def answer(files: dict[str, bytes], **more) -> bytes:
    """Describe a repository the way Hugging Face does."""
    siblings = []
    for name, data in files.items():
        entry = {"rfilename": name, "size": len(data), "blobId": git(data)[4:]}
        if len(data) > 1000:
            entry["lfs"] = {"sha256": sha256(data)[7:], "size": len(data)}
        siblings.append(entry)
    return json.dumps({"id": "someone/test", "sha": "abc123", "siblings": siblings, **more}).encode()


def test_a_model_that_nobody_checked(web):
    files = {"model.safetensors": BIG, "config.json": SMALL, "pytorch_model.bin": BIG, "run_me.py": SMALL}
    base = "/someone/test/resolve/abc123/"
    web.content = {base + name: data for name, data in files.items()}
    web.content["/api/models/someone/test?blobs=true"] = answer(files, cardData={"license": "mit"})
    model = store.look_up("someone/test")
    assert (model.engine, model.revision, model.license, model.listed) == ("transformers", "abc123", "mit", False)
    assert {file.name for file in model.files} == {"model.safetensors", "config.json"}

    store.fetch(model)
    assert store.find("someone/test") == model
    assert [each.id for each in store.all_models()] == [*MODELS, "someone/test"]
    store.delete(model)
    with pytest.raises(StoreError):
        store.find("someone/test")


def test_whisper_models_of_others_are_recognized(web):
    files = {"model.bin": BIG, "config.json": SMALL, "vocabulary.json": SMALL, "README.md": SMALL}
    web.content["/api/models/someone/test?blobs=true"] = answer(files)
    model = store.look_up("someone/test")
    assert model.engine == "whisper"
    assert {file.name for file in model.files} == {"model.bin", "config.json", "vocabulary.json"}


def test_models_that_can_carry_a_program_are_refused(web):
    web.content["/api/models/someone/test?blobs=true"] = answer({"pytorch_model.bin": BIG, "config.json": SMALL})
    with pytest.raises(StoreError, match="safe format"):
        store.look_up("someone/test")


@pytest.mark.parametrize(
    "name", ["", "test", "../../etc", "a/../b", "a/..", "/etc/passwd", "a/b/c", "a/b?x=1", "a/b\n"]
)
def test_strange_names_are_refused(web, name):
    with pytest.raises(StoreError):
        store.look_up(name)
    with pytest.raises(StoreError):
        store.find(name)
    assert web.asked == []


def test_search(web):
    found = [{"id": "a/b", "downloads": 5, "likes": 1}, {"id": "<script>", "downloads": 1}]
    path = "/api/models?pipeline_tag=automatic-speech-recognition&sort=downloads&limit=12&search=whisper+%26+co"
    web.content[path] = json.dumps(found).encode()
    assert store.search(" whisper & co ") == [{"id": "a/b", "downloads": 5, "likes": 1}]


def test_the_catalogue_is_complete():
    for model in [*MODELS.values(), SPEECH_DETECTOR]:
        assert re.fullmatch(r"[0-9a-f]{40}", model.revision), model.id
        assert model.license in ("MIT", "Apache-2.0"), model.id
        assert model.credit
        for file in model.files:
            assert file.size > 0
            assert re.fullmatch(r"sha256:[0-9a-f]{64}|git:[0-9a-f]{40}", file.fingerprint), file.name
            assert file.size < 5_000_000 or file.fingerprint.startswith("sha256:"), file.name
            assert file.name.endswith((".onnx", ".json", ".txt", ".bin"))
        assert "hi" not in model.languages


def test_added_models_survive_a_round_trip():
    entry = {
        "id": "a/b",
        "name": "b",
        "engine": "whisper",
        "repo": "a/b",
        "revision": "1",
        "languages": [],
        "files": [],
    }
    assert make_model(entry, listed=False).languages == ()
