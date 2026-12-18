"""Storage providers behind URI handles on a pod's Blackboard (docs/agents-plugin.md, "Collaboration pods").

Data moves between pod members as URIs, never inline. A provider resolves a URI for a *reader* and says
what the reader may do with it:

* `pod://<pod>/<object-id>`: the pod store, bytes kept under `<data dir>/<pod>/objects/<object-id>` plus a
  `.json` metadata file. Readable by pod members and the creator; replaced or deleted by the author or creator.
* `file:///...`: a file on this machine, resolved with the *reader's* folder grants (the creator has all).
* anything else (`http(s)://`, unknown schemes): an opaque external reference the host does not fetch.

`Providers.resolve(uri, reader)` is the single entry point; new schemes plug in with `register`.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import mimetypes
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from mcp_host.plugins.agents.policy import RW, is_within, normalize_path

DEFAULT_MAX_MB = 50
_OBJECT_ID = re.compile(r"^[a-z0-9]{8,40}$")
_POD_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")


class ProviderError(ValueError):
    """A URI could not be resolved (a ValueError so tools and web routes report it as a plain error)."""


class AccessDenied(ProviderError):
    pass


class NotFound(ProviderError):
    pass


class External(ProviderError):
    """The URI is an external reference; the host does not fetch it."""


def default_data_dir() -> Path:
    env = os.environ.get("AGENTS_POD_DATA_DIR", "").strip()
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[4] / ".data" / "pods"  # repo root


def default_max_bytes() -> int:
    raw = os.environ.get("AGENTS_POD_MAX_OBJECT_MB", "").strip()
    try:
        mb = float(raw) if raw else DEFAULT_MAX_MB
    except ValueError:
        mb = DEFAULT_MAX_MB
    return int(max(mb, 0.001) * 1024 * 1024)


@dataclass
class Reader:
    """Who is reading: a handle, the pods they belong to and the folders they may touch.

    `creator` readers (the human, and orchestrators acting for them) may read every pod and every file.
    `grants` is [(normalized dir, mode)] as policy.granted_dirs returns it; ignored for creators.
    """

    handle: str
    creator: bool = False
    pods: frozenset[str] = frozenset()
    grants: list[tuple[str, str]] = field(default_factory=list)

    def in_pod(self, pod: str) -> bool:
        return self.creator or pod in self.pods

    def _containing(self, path: str) -> list[str]:
        candidates = {normalize_path(path)}
        try:
            candidates.add(normalize_path(os.path.realpath(path)))  # a symlink must not lead out of a grant
        except OSError:
            pass
        modes: list[str] | None = None
        for cand in candidates:
            found = [mode for d, mode in self.grants if is_within(cand, d)]
            modes = found if modes is None else [m for m in modes if m in found]
        return modes or []

    def may_read(self, path: str) -> bool:
        return self.creator or bool(self._containing(path))

    def may_write(self, path: str) -> bool:
        return self.creator or RW in self._containing(path)


@dataclass
class Resolved:
    uri: str
    path: Path
    mime: str
    size: int
    meta: dict[str, Any] = field(default_factory=dict)

    def read(self, offset: int = 0, limit: int | None = None) -> bytes:
        with open(self.path, "rb") as fh:
            fh.seek(max(offset, 0))
            return fh.read() if limit is None else fh.read(max(limit, 0))


class Provider(Protocol):
    def resolve(self, uri: str, reader: Reader) -> Resolved: ...


def guess_mime(name: str, default: str = "application/octet-stream") -> str:
    return mimetypes.guess_type(name)[0] or default


def decode_content(content: Any, encoding: str = "text") -> bytes:
    """Bytes of posted content: `text` as UTF-8, `base64` decoded."""
    if isinstance(content, (bytes, bytearray)):
        return bytes(content)
    if not isinstance(content, str):
        raise ValueError("content must be a string.")
    if (encoding or "text") == "text":
        return content.encode("utf-8")
    if encoding == "base64":
        try:
            return base64.b64decode(content, validate=False)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"content is not valid base64: {exc}") from exc
    raise ValueError("encoding must be 'text' or 'base64'.")


# ---- pod store --------------------------------------------------------------------------------------------

def parse_pod_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    pod, obj = parsed.netloc.lower(), parsed.path.lstrip("/")
    if parsed.scheme != "pod" or not _POD_NAME.match(pod) or not _OBJECT_ID.match(obj):
        raise ProviderError(f"Not a valid pod URI: {uri} (expected pod://<pod>/<object-id>)")
    return pod, obj


class PodStore:
    def __init__(self, root: str | Path | None = None, max_bytes: int | None = None) -> None:
        self.root = Path(root) if root is not None else default_data_dir()
        self.max_bytes = max_bytes if max_bytes is not None else default_max_bytes()
        self._lock = threading.Lock()

    def _paths(self, pod: str, obj: str) -> tuple[Path, Path]:
        base = self.root / pod / "objects"
        return base / obj, base / f"{obj}.json"

    def _check_size(self, size: int) -> None:
        if size > self.max_bytes:
            raise ProviderError(
                f"Object is {size} bytes; the pod store accepts at most {self.max_bytes} bytes (AGENTS_POD_MAX_OBJECT_MB).")

    def put(self, pod: str, data: bytes, mime: str, author: str, name: str = "") -> str:
        self._check_size(len(data))
        obj = uuid.uuid4().hex[:20]
        self._write(pod, obj, data, mime, author, name)
        return f"pod://{pod}/{obj}"

    def put_file(self, pod: str, src: Path, mime: str, author: str, name: str = "") -> str:
        size = src.stat().st_size
        self._check_size(size)
        obj = uuid.uuid4().hex[:20]
        data_path, _ = self._paths(pod, obj)
        data_path.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        with open(src, "rb") as fin, open(data_path, "wb") as fout:
            for block in iter(lambda: fin.read(1 << 20), b""):
                digest.update(block)
                fout.write(block)
        self._write_meta(pod, obj, mime, size, digest.hexdigest(), author, name or src.name)
        return f"pod://{pod}/{obj}"

    def _write(self, pod: str, obj: str, data: bytes, mime: str, author: str, name: str,
               created_at: str | None = None) -> None:
        data_path, _ = self._paths(pod, obj)
        data_path.parent.mkdir(parents=True, exist_ok=True)
        data_path.write_bytes(data)
        self._write_meta(pod, obj, mime, len(data), hashlib.sha256(data).hexdigest(), author, name, created_at)

    def _write_meta(self, pod: str, obj: str, mime: str, size: int, sha: str, author: str, name: str,
                    created_at: str | None = None) -> None:
        _, meta_path = self._paths(pod, obj)
        meta = {"mime": mime or "application/octet-stream", "size": size, "sha256": sha, "author": author,
                "name": name, "created_at": created_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        meta_path.write_text(json.dumps(meta), encoding="utf-8")

    def meta(self, uri: str) -> dict[str, Any]:
        pod, obj = parse_pod_uri(uri)
        data_path, meta_path = self._paths(pod, obj)
        if not data_path.is_file() or not meta_path.is_file():
            raise NotFound(f"No such object: {uri}")
        return json.loads(meta_path.read_text(encoding="utf-8"))

    def resolve(self, uri: str, reader: Reader) -> Resolved:
        pod, obj = parse_pod_uri(uri)
        if not reader.in_pod(pod):
            raise AccessDenied(f"Only members of #{pod} can read {uri}.")
        meta = self.meta(uri)
        return Resolved(uri, self._paths(pod, obj)[0], meta["mime"], int(meta["size"]), meta)

    def _may_modify(self, uri: str, reader: Reader) -> dict[str, Any]:
        meta = self.meta(uri)
        if not (reader.creator or reader.handle == meta.get("author")):
            raise AccessDenied(f"Only the author ({meta.get('author')}) or the creator can change {uri}.")
        return meta

    def replace(self, uri: str, data: bytes, reader: Reader, mime: str = "") -> dict[str, Any]:
        meta = self._may_modify(uri, reader)
        self._check_size(len(data))
        pod, obj = parse_pod_uri(uri)
        with self._lock:
            self._write(pod, obj, data, mime or meta["mime"], meta.get("author", ""), meta.get("name", ""),
                        meta.get("created_at"))
        return self.meta(uri)

    def delete(self, uri: str, reader: Reader) -> bool:
        self._may_modify(uri, reader)
        pod, obj = parse_pod_uri(uri)
        for path in self._paths(pod, obj):
            path.unlink(missing_ok=True)
        return True

    def delete_pod(self, pod: str) -> None:
        if _POD_NAME.match(pod):
            shutil.rmtree(self.root / pod, ignore_errors=True)


# ---- file:// ----------------------------------------------------------------------------------------------

def file_uri_path(uri: str) -> str:
    parsed = urlparse(uri)
    if parsed.scheme != "file":
        raise ProviderError(f"Not a file URI: {uri}")
    path = url2pathname(unquote(parsed.path))
    if parsed.netloc and parsed.netloc.lower() != "localhost":
        path = f"//{parsed.netloc}{parsed.path}"  # UNC share
    if not path:
        raise ProviderError(f"Empty path in {uri}")
    return path


def path_to_file_uri(path: str | Path) -> str:
    return Path(path).resolve().as_uri()


class FileProvider:
    def resolve(self, uri: str, reader: Reader) -> Resolved:
        path = file_uri_path(uri)
        if not reader.may_read(path):
            raise AccessDenied(f"{path} is outside the folders you may read; ask for it to be shared into the pod.")
        p = Path(path)
        if not p.is_file():
            raise NotFound(f"No such file: {path}")
        return Resolved(uri, p, guess_mime(p.name), p.stat().st_size, {"name": p.name})


class ExternalProvider:
    def resolve(self, uri: str, reader: Reader) -> Resolved:
        raise External(f"{uri} is an external reference; the host does not fetch it. Open it yourself or ask the "
                       "author to post the content into the pod.")


# ---- registry ---------------------------------------------------------------------------------------------

class Providers:
    """The pluggable registry: scheme -> provider, with the pod store built in."""

    def __init__(self, data_dir: str | Path | None = None, max_bytes: int | None = None) -> None:
        self.pods = PodStore(data_dir, max_bytes)
        self._providers: dict[str, Provider] = {"pod": self.pods, "file": FileProvider()}
        self._fallback: Provider = ExternalProvider()

    def register(self, scheme: str, provider: Provider) -> None:
        self._providers[scheme.lower()] = provider

    @staticmethod
    def scheme(uri: str) -> str:
        return urlparse(uri or "").scheme.lower()

    def resolve(self, uri: str, reader: Reader) -> Resolved:
        if not isinstance(uri, str) or "://" not in uri:
            raise ProviderError("uri must look like scheme://...")
        return self._providers.get(self.scheme(uri), self._fallback).resolve(uri, reader)

    def is_external(self, uri: str) -> bool:
        return self.scheme(uri) not in self._providers

    # -- minting content into the pod store -----------------------------------------------------------
    def mint(self, pod: str, data: bytes, mime: str, author: str, name: str = "") -> str:
        return self.pods.put(pod, data, mime or "text/plain", author, name)

    def mint_from_file(self, pod: str, path: str, reader: Reader, author: str) -> str:
        """Copy a file the reader may read into the pod store (so other members need no access to the folder)."""
        if not reader.may_read(path):
            raise AccessDenied(f"{path} is outside the folders you may read.")
        p = Path(path)
        if not p.is_file():
            raise NotFound(f"No such file: {path}")
        return self.pods.put_file(pod, p, guess_mime(p.name), author, p.name)

    def describe(self, uri: str, reader: Reader) -> dict[str, Any]:
        """{mime, size} of a reference, or {} for external ones. Raises when the reader cannot see it."""
        if self.is_external(uri):
            return {}
        res = self.resolve(uri, reader)
        return {"mime": res.mime, "size": res.size}

    def replace(self, uri: str, data: bytes, reader: Reader, mime: str = "") -> dict[str, Any]:
        return self.pods.replace(uri, data, reader, mime)

    def delete(self, uri: str, reader: Reader) -> bool:
        return self.pods.delete(uri, reader)


def read_slice(res: Resolved, offset: int = 0, limit: int = 65536) -> dict[str, Any]:
    """A slice of an object for an agent: utf-8 `text`, or `base64` when it is binary."""
    offset, limit = max(int(offset), 0), max(1, min(int(limit), 1 << 20))
    raw = res.read(offset, limit)
    out: dict[str, Any] = {"uri": res.uri, "mime": res.mime, "size": res.size, "offset": offset}
    text: str | None = None
    used = len(raw)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        if exc.end == len(raw) and exc.reason == "unexpected end of data" and exc.start > 0:
            used = exc.start  # the slice ends inside a multi-byte character: stop before it
            text = raw[:used].decode("utf-8", errors="strict")
    if text is not None and "\x00" not in text:
        out["text"] = text
    else:
        used = len(raw)
        out["base64"] = base64.b64encode(raw).decode("ascii")
    out["next_offset"] = offset + used
    out["eof"] = offset + used >= res.size
    return out


__all__ = [
    "AccessDenied", "External", "NotFound", "PodStore", "Provider", "ProviderError", "Providers", "Reader", "Resolved",
    "decode_content", "default_data_dir", "file_uri_path", "guess_mime", "parse_pod_uri", "path_to_file_uri", "read_slice",
]
