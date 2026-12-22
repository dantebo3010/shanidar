"""Downloads (resumable, checked against the pinned sha256), the llama-server builds and the local model store.

  ~/.shanidar/llama/<tag>-<backend>/   unpacked llama-server build
  ~/.shanidar/models/<name>/           model files + model.json (what was downloaded, from where, its sha256)
"""
import hashlib
import json
import os
import platform
import shutil
import subprocess
import tarfile
import time
import zipfile
from pathlib import Path

import httpx

from shanidar.runner import catalog

HOME = Path(os.environ.get("SHANIDAR_RUNNER_HOME", Path.home() / ".shanidar"))
CHUNK = 1 << 20


class StoreError(Exception):
    pass


def models_dir() -> Path:
    return HOME / "models"


def safe_name(model: str) -> str:
    """'qwen2.5-coder:7b' -> 'qwen2.5-coder_7b' (':' isn't allowed in Windows file names)."""
    out = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in model)
    if not out.strip("._") or out in (".", ".."):
        raise StoreError(f"bad model name {model!r}")
    return out


# ---------- downloading ----------
def fetch(url: str, dest: Path, size: int, sha256: str, progress=None, client: httpx.Client | None = None) -> Path:
    """Download to `dest`, resuming a partial `.part` file, and accept it only if size and sha256 match."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size == size and _sha(dest) == sha256:
        return dest
    part = dest.with_name(dest.name + ".part")
    http = client or httpx.Client(follow_redirects=True, timeout=httpx.Timeout(60, connect=15),
                                  headers={"User-Agent": "shanidar-runner"})
    for attempt in range(5):
        have = part.stat().st_size if part.exists() else 0
        if have > size:
            part.unlink()
            have = 0
        if have == size:
            break
        try:
            headers = {"Range": f"bytes={have}-"} if have else {}
            with http.stream("GET", url, headers=headers) as r:
                if r.status_code == 416:      # nothing left to send
                    break
                if r.status_code == 429 or r.status_code >= 500:   # the server is busy or broken right now: try again
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code} for {url}", request=r.request, response=r)
                if r.status_code not in (200, 206):
                    raise StoreError(f"download failed: HTTP {r.status_code} for {url}")
                if r.status_code == 200 and have:  # the server ignored the range: start again
                    have = 0
                with open(part, "ab" if have else "wb") as f:
                    for chunk in r.iter_bytes(CHUNK):
                        f.write(chunk)
                        have += len(chunk)
                        if progress:
                            progress(have, size)
            if have >= size:
                break
        except (httpx.HTTPError, OSError) as e:
            if attempt == 4:
                raise StoreError(f"download failed after 5 tries: {e}") from e
            time.sleep(2 * (attempt + 1))
    got = _sha(part)
    if part.stat().st_size != size or got != sha256:
        part.unlink(missing_ok=True)
        raise StoreError(f"{dest.name}: the download does not match its pinned checksum (got {got[:12]}...), "
                         "so it was deleted. Try again; if it keeps failing the file upstream has changed.")
    os.replace(part, dest)
    return dest


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def _inside(root: Path, name: str) -> Path:
    t = (root / name).resolve()
    if t != root.resolve() and root.resolve() not in t.parents:
        raise StoreError(f"refused: the archive tries to write outside its folder ({name!r})")
    return t


def extract(archive: Path, into: Path) -> None:
    """Unpack zip/tar.gz, refusing paths outside `into`, and links of any kind."""
    into.mkdir(parents=True, exist_ok=True)
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            for i in z.infolist():
                t = _inside(into, i.filename)
                if (i.external_attr >> 16) & 0o170000 == 0o120000:
                    raise StoreError(f"refused: the archive contains a link ({i.filename!r})")
                if i.is_dir():
                    t.mkdir(parents=True, exist_ok=True)
                    continue
                t.parent.mkdir(parents=True, exist_ok=True)
                with z.open(i) as src, open(t, "wb") as dst:
                    shutil.copyfileobj(src, dst, CHUNK)
        return
    with tarfile.open(archive) as tf:
        for m in tf.getmembers():
            _inside(into, m.name)
            if m.issym() or m.islnk():
                # upstream Linux/macOS builds link libfoo.so -> libfoo.so.1: allow only links that stay inside
                _inside(into, str(Path(m.name).parent / m.linkname))
            elif not (m.isfile() or m.isdir()):
                raise StoreError(f"refused: unexpected entry in the archive ({m.name!r})")
        tf.extractall(into, filter="data")  # Python's own safety filter as well


# ---------- llama-server ----------
def host_key() -> str:
    s = platform.system().lower()
    if s == "darwin":
        return "darwin-arm64" if platform.machine().lower() in ("arm64", "aarch64") else "darwin-x64"
    return s


def nvidia_driver() -> str | None:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=10)
        return r.stdout.strip().splitlines()[0] if r.returncode == 0 and r.stdout.strip() else None
    except (OSError, subprocess.SubprocessError, IndexError):
        return None


def pick_backend(host: str | None = None, driver: str | None = "probe", vendor: str | None = "probe") -> str:
    """The llama.cpp build for this PC's GPU:
      NVIDIA with a new enough driver  -> CUDA (CUDA 12.4 needs driver 551+ on Windows, 12.8 needs 570+ on Linux)
      AMD or Intel GPU, or an NVIDIA GPU with an older driver -> Vulkan (one build works on all three)
      Apple Silicon -> Metal (unified memory)
      no usable GPU -> CPU
    SHANIDAR_LLAMA_BACKEND forces one (e.g. "cpu", "vulkan"), if this OS has a pinned build for it."""
    host = host or host_key()
    forced = os.environ.get("SHANIDAR_LLAMA_BACKEND")
    if forced:
        if (host, forced) not in catalog.LLAMA_BUILDS:
            raise StoreError(f"SHANIDAR_LLAMA_BACKEND={forced} has no build for {host}")
        return forced
    if host == "darwin-arm64":
        return "metal"
    if host in ("windows", "linux"):
        drv = nvidia_driver() if driver == "probe" else driver
        need = 551 if host == "windows" else 570
        try:
            if drv and int(drv.split(".")[0]) >= need:
                return "cuda"
        except ValueError:
            pass
        if vendor == "probe":
            from shanidar.runner import gpu
            vendor = gpu.detect()["vendor"]
        if drv or vendor in ("nvidia", "amd", "intel"):
            return "vulkan"
    return "cpu"


def server_installed(backend: str) -> bool:
    """Is this pinned build already unpacked here? (server_binary would download it.)"""
    return (HOME / "llama" / f"{catalog.LLAMA_TAG}-{backend}" / ".complete").exists()


def server_binary(backend: str | None = None, progress=None) -> Path:
    """The pinned llama-server for this PC, downloaded and unpacked on first use."""
    host = host_key()
    backend = backend or pick_backend(host)
    builds = catalog.LLAMA_BUILDS.get((host, backend))
    if not builds and backend == "cpu" and (host, "metal") in catalog.LLAMA_BUILDS:
        # Apple Silicon has one build, Metal, and it runs on the CPU too (-ngl 0). Without this the CPU
        # fallback after a Metal failure would crash instead of running slower.
        backend, builds = "metal", catalog.LLAMA_BUILDS[(host, "metal")]
    if not builds:
        raise StoreError(f"no llama.cpp build for {host}/{backend}")
    root = HOME / "llama" / f"{catalog.LLAMA_TAG}-{backend}"
    exe = "llama-server.exe" if host == "windows" else "llama-server"
    found = next(iter(root.rglob(exe)), None) if root.exists() else None
    if found and (root / ".complete").exists():
        return found
    dl = HOME / "llama" / "downloads"
    for name, size, sha in builds:
        a = fetch(catalog.LLAMA_URL + name, dl / name, size, sha, progress)
        extract(a, root)
    found = next(iter(root.rglob(exe)), None)
    if not found:
        raise StoreError(f"{exe} not found in the downloaded build")
    if host != "windows":
        found.chmod(0o755)
    if host == "windows" and backend == "cuda":  # the CUDA runtime DLLs must sit next to the server
        for dll in root.rglob("*.dll"):
            if dll.parent != found.parent and not (found.parent / dll.name).exists():
                shutil.copy2(dll, found.parent / dll.name)
    (root / ".complete").write_text(catalog.LLAMA_TAG)
    for name, *_ in builds:  # keep the unpacked build, not the archives
        (dl / name).unlink(missing_ok=True)
    return found


# ---------- models ----------
def model_path(model: str) -> Path:
    return models_dir() / safe_name(catalog.canonical(model))


def installed(model: str) -> dict | None:
    meta = model_path(model) / "model.json"
    if not meta.exists():
        return None
    try:
        m = json.loads(meta.read_text(encoding="utf-8"))
    except ValueError:
        return None
    if not all((model_path(model) / f["path"]).exists() for f in m["files"]):
        return None
    return m


def list_models() -> list[dict]:
    out = []
    if models_dir().exists():
        for d in sorted(models_dir().iterdir()):
            meta = d / "model.json"
            if meta.exists():
                try:
                    m = json.loads(meta.read_text(encoding="utf-8"))
                except ValueError:
                    continue
                if installed(m["name"]):
                    out.append(m)
    return out


def pull(model: str, progress=None) -> dict:
    name = catalog.canonical(model)
    spec = catalog.MODELS.get(name)
    if spec is None:
        raise StoreError(f"'{model}' is not in Shanidar's model catalogue ({', '.join(sorted(catalog.MODELS))})")
    d = model_path(name)
    total, done_before = sum(f["size"] for f in spec["files"]), 0
    for f in spec["files"]:
        fetch(catalog.url(spec, f), d / f["path"], f["size"], f["sha256"],
              (lambda got, size, base=done_before: progress(base + got, total)) if progress else None)
        done_before += f["size"]
    meta = {"name": name, "repo": spec["repo"], "revision": spec["revision"], "caps": spec["caps"],
            "license": spec["license"], "files": spec["files"], "size": total, "pulled_at": time.time()}
    (d / "model.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return meta


def remove(model: str) -> bool:
    d = model_path(model)
    if not d.exists():
        return False
    shutil.rmtree(d)
    return True
