"""Peças de teste para atualização: um 'GitHub' falso e uma instalação (pasta raiz) de mentira."""
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import zipfile

PROJECT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, PROJECT)

from portao import updater  # noqa: E402

PKG = os.path.join(PROJECT, "portao")


def package_zip(version, extra=None, drop=(), mutate=None):
    """Zip de uma versão, feito a partir do código atual (com o número de versão trocado)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(os.listdir(PKG)):
            if not f.endswith(".py") or f in drop:
                continue
            with open(os.path.join(PKG, f), encoding="utf-8") as fh:
                text = fh.read()
            if f == "__init__.py":
                text = re.sub(r'__version__ = "[^"]+"', f'__version__ = "{version}"', text)
            if mutate and f in mutate:
                text = mutate[f](text)
            z.writestr(f"portao/{f}", text)
        for name, data in (extra or {}).items():
            z.writestr(name, data)
    return buf.getvalue()


class FakeGitHub:
    def __init__(self, repo="dono/portao"):
        self.repo, self.files, self.release, self.calls = repo, {}, None, []

    def publish(self, version, zip_bytes=None, level=1, notes="Notas da versão", sha=None, tag=None):
        zip_bytes = package_zip(version) if zip_bytes is None else zip_bytes
        base = f"https://github.com/{self.repo}/releases/download/v{version}/"
        manifest = {"version": version, "sha256": sha or hashlib.sha256(zip_bytes).hexdigest(), "installer_level": level}
        self.files = {base + f"portao-{version}.zip": zip_bytes, base + "manifest.json": json.dumps(manifest).encode()}
        self.release = {
            "tag_name": tag or f"v{version}", "body": notes,
            "assets": [{"name": f"portao-{version}.zip", "browser_download_url": base + f"portao-{version}.zip"},
                       {"name": "manifest.json", "browser_download_url": base + "manifest.json"}],
        }

    def get(self, url, limit, timeout=25, accept="*/*"):
        self.calls.append(url)
        if url.endswith("/releases/latest"):
            if self.release is None:
                raise updater.UpdateError("Não achei versões publicadas nesse repositório.")
            return json.dumps(self.release).encode()
        if url in self.files:
            if len(self.files[url]) > limit:
                raise updater.UpdateError("O arquivo da atualização é grande demais.")
            return self.files[url]
        raise updater.UpdateError("404")


def make_root(current="1.1.0", previous=None):
    """Instalação de mentira: <raiz>/current.txt, previous.txt e versions/X/portao/__init__.py."""
    r = tempfile.mkdtemp(prefix="portao-root-")
    for v in filter(None, (current, previous)):
        d = os.path.join(r, "versions", v, "portao")
        os.makedirs(d)
        with open(os.path.join(d, "__init__.py"), "w") as f:
            f.write(f'__version__ = "{v}"\n')
    updater.write_pointer("current", current, r)
    if previous:
        updater.write_pointer("previous", previous, r)
    return r


def stage_dirs(root):
    return [n for n in os.listdir(os.path.join(root, "versions")) if n.startswith(".stage-")]
