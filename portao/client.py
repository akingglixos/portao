"""Cliente HTTP usado pela interface para falar com o serviço (guard) na porta local."""
import json
import os
import urllib.error
import urllib.request

PORT = int(os.environ.get("PORTAO_PORT", "47615"))
# Chamada local nunca deve passar por proxy do sistema.
_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class ApiClient:
    def __init__(self, port=None):
        self.base = f"http://127.0.0.1:{port or PORT}"

    def call(self, path, body=None, timeout=100):
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            self.base + path,
            data=data,
            method="GET" if body is None else "POST",
            headers={"X-Portao": "1", "Content-Type": "application/json"},
        )
        try:
            with _opener.open(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                return json.loads(e.read().decode("utf-8"))
            except ValueError:
                return {"ok": False, "message": f"Erro do serviço (HTTP {e.code})."}
        except (urllib.error.URLError, TimeoutError, OSError, ValueError):
            return {
                "ok": False,
                "offline": True,
                "message": "O serviço do Portão não está respondendo. Avise o responsável.",
            }

    def status(self, ui=False):
        return self.call("/api/status" + ("?ui=1" if ui else ""), timeout=4)
