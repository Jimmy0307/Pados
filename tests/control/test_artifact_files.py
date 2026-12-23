"""The artifact file route: only a recorded, unchanged, bounded file inside the artifact root, sent as a download."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import pytest

from pados.control import artifact_files
from pados.control.product_errors import ProductControlError
from pados.file_response import file_response

JOB = "44444444-4444-4444-8444-444444444444"


class _Session:
    def __init__(self, row: dict[str, Any] | None) -> None:
        self.row, self.params = row, {}

    def execute(self, _query: object, params: dict[str, Any]) -> _Session:
        self.params = params
        return self

    def mappings(self) -> _Session:
        return self

    def first(self) -> dict[str, Any] | None:
        return self.row


def _read(session: _Session, root: Path, kind: str = "stdout", sha256: str | None = None) -> artifact_files.ArtifactFile:
    return artifact_files.read_artifact_file(session, root, JOB, kind, sha256)  # type: ignore[arg-type]


def _recorded(path: Path, data: bytes) -> dict[str, Any]:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"path": path.as_posix(), "sha256": hashlib.sha256(data).hexdigest()}


def _refusal(row: dict[str, Any] | None, root: Path, **kwargs: Any) -> tuple[str, int]:
    with pytest.raises(ProductControlError) as caught:
        _read(_Session(row), root, **kwargs)
    return caught.value.code, caught.value.status


@pytest.mark.parametrize(("name", "media"), [
    ("a.md", "text/markdown; charset=utf-8"), ("a.CSV", "text/csv; charset=utf-8"), ("a.json", "application/json"),
    ("a.png", "image/png"), ("a.pdf", "application/pdf"), ("a.html", "application/octet-stream"),
    ("a.svg", "application/octet-stream"), ("a", "application/octet-stream")])
def test_the_media_type_comes_from_a_closed_list(tmp_path: Path, name: str, media: str) -> None:
    found = _read(_Session(_recorded(tmp_path / "jobs" / name, b"<script>alert(1)</script>")), tmp_path)
    assert (found.name, found.media_type) == (name, media)


def test_a_recorded_digest_picks_the_file(tmp_path: Path) -> None:
    row = _recorded(tmp_path / "jobs" / "a.txt", b"text")
    session = _Session(row)
    assert _read(session, tmp_path, sha256=row["sha256"].upper()).data == b"text"
    assert session.params == {"id": JOB, "type": "stdout", "sha256": row["sha256"]}


def test_what_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "artifacts"
    good = _recorded(root / "jobs" / "a.txt", b"text")
    assert _refusal(good, root, kind="handoff_json") == ("ARTIFACT_TYPE_NOT_READABLE", 422)
    assert _refusal(good, root, kind="added_later") == ("ARTIFACT_TYPE_NOT_READABLE", 422)
    assert _refusal(good, root, sha256="' OR 1=1") == ("INVALID_IDENTIFIER", 422)
    assert _refusal(None, root) == ("ARTIFACT_NOT_FOUND", 404)
    assert _refusal({**good, "sha256": "0" * 64}, root) == ("ARTIFACT_INTEGRITY_MISMATCH", 409)
    assert _refusal({**good, "path": (root / "gone.txt").as_posix()}, root) == ("ARTIFACT_UNAVAILABLE", 409)
    outside = _recorded(tmp_path / "elsewhere.txt", b"text")
    assert _refusal(outside, root) == ("ARTIFACT_PATH_OUTSIDE_ROOT", 403)
    assert _refusal({**outside, "path": (root / ".." / "elsewhere.txt").as_posix()}, root)[1] == 403
    leaked = _recorded(root / "jobs" / "b.txt", b"postgresql" + b"://user:synthetic-value@localhost/db")
    assert _refusal(leaked, root) == ("ARTIFACT_CONTAINS_SECRET", 409)
    bare_token = _recorded(root / "jobs" / "c.txt", b"pushed with gh" + b"p_" + b"A1b2" * 9)
    assert _refusal(bare_token, root) == ("ARTIFACT_CONTAINS_SECRET", 409)
    monkeypatch.setattr(artifact_files, "FILE_MAX_BYTES", 3)
    assert _refusal(good, root) == ("ARTIFACT_TOO_LARGE", 413)


def test_the_answer_is_a_download_that_a_browser_does_not_run() -> None:
    sent = file_response('報告 "x"\r\nSet-Cookie: a.pdf', "application/pdf", "a" * 64, b"%PDF")
    assert sent.body == b"%PDF"
    assert sent.headers["content-type"] == "application/pdf"
    assert sent.headers["content-disposition"].startswith('attachment; filename="_x_Set-Cookie_a.pdf"; filename*=UTF-8')
    assert "\r" not in sent.headers["content-disposition"] and "\n" not in sent.headers["content-disposition"]
    assert sent.headers["x-content-type-options"] == "nosniff"
    assert sent.headers["cache-control"] == "no-store"
    assert sent.headers["content-security-policy"] == "sandbox; default-src 'none'"
    assert sent.headers["x-pados-sha256"] == "a" * 64
