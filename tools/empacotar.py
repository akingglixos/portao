"""Gera os arquivos de uma versão para publicar no GitHub (Releases).

    python tools/empacotar.py

Cria em dist/:
  portao-X.Y.Z.zip            só o código (portao/**/*.py): é o que o atualizador baixa
  manifest.json               versão, SHA-256 do zip e nível do instalador
  Portao-completo-X.Y.Z.zip   projeto inteiro, com instalador, para instalar do zero

Antes de empacotar roda o autoteste e os testes unitários; se algo falhar, não gera nada.
"""
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
SKIP_DIRS = {"__pycache__", ".git", ".github", "dist", ".pytest_cache", "site", ".wrangler"}  # o site é publicado pela Cloudflare


def read_init():
    with open(os.path.join(ROOT, "portao", "__init__.py"), encoding="utf-8") as f:
        text = f.read()
    version = re.search(r'__version__\s*=\s*"(\d+\.\d+\.\d+)"', text).group(1)
    level = int(re.search(r"INSTALLER_LEVEL\s*=\s*(\d+)", text).group(1))
    return version, level


def add(z, path, arcname):
    info = zipfile.ZipInfo(arcname.replace(os.sep, "/"), date_time=(2020, 1, 1, 0, 0, 0))  # datas fixas: o mesmo código dá o mesmo zip
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = 0o644 << 16
    with open(path, "rb") as f:
        z.writestr(info, f.read())


def walk(base):
    for dirpath, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(files):
            if not name.endswith((".pyc", ".pyo", ".tmp")):
                yield os.path.join(dirpath, name)


def main():
    version, level = read_init()
    print(f"Versão {version} (nível do instalador {level})")
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, PORTAO_DIR=tmp)
        env.pop("PORTAO_ROOT", None)
        for label, cmd in (("autoteste", [sys.executable, "-m", "portao", "selftest"]),
                           ("testes unitários", [sys.executable, "-m", "unittest", "discover", "-s", "tests"])):
            r = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, text=True)
            if r.returncode != 0:
                print(f"{label} FALHOU, nada foi gerado:\n{(r.stdout + r.stderr)[-1500:]}")
                sys.exit(1)
            print(f"{label}: ok")
    os.makedirs(DIST, exist_ok=True)

    code_zip = os.path.join(DIST, f"portao-{version}.zip")
    with zipfile.ZipFile(code_zip, "w") as z:
        for path in walk(os.path.join(ROOT, "portao")):
            if path.endswith(".py"):
                add(z, path, os.path.relpath(path, ROOT))
    with open(code_zip, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    manifest = {"version": version, "sha256": sha, "installer_level": level, "size": os.path.getsize(code_zip)}
    with open(os.path.join(DIST, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=1)

    full_zip = os.path.join(DIST, f"Portao-completo-{version}.zip")
    with zipfile.ZipFile(full_zip, "w") as z:
        for path in walk(ROOT):
            add(z, path, os.path.join("Portao", os.path.relpath(path, ROOT)))

    print(f"\nGerado em {DIST}:")
    for name in (os.path.basename(code_zip), "manifest.json", os.path.basename(full_zip)):
        print(f"  {name}  ({os.path.getsize(os.path.join(DIST, name)) // 1024} KB)")
    print(f"\nPara publicar (depois de aprovado):\n  gh release create v{version} dist/portao-{version}.zip dist/manifest.json "
          f"dist/Portao-completo-{version}.zip --title \"Portão {version}\" --notes \"O que mudou nesta versão\"")


if __name__ == "__main__":
    main()
