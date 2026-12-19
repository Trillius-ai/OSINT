"""Servidor HTTP em porta efémera: /health, /api slim e gzip. Sem rede externa."""
import gzip
import json
import threading
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer

import pytest

from osint_mundo import state as state_mod
from osint_mundo.server import Handler
from tests.conftest import make_state


@pytest.fixture
def server():
    saved = dict(state_mod.state)
    state_mod.state.clear()
    state_mod.state.update(make_state(datetime.now(timezone.utc)))
    # trajeto longo para testar o slimming do /api
    state_mod.state["mil_tracks"] = {
        "abc": [[50.0 + i * 0.001, 30.0, 1700000000 + i] for i in range(100)]}
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    state_mod.state.clear()
    state_mod.state.update(saved)


def _get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


def test_health_ok(server):
    status, headers, body = _get(server + "/health")
    assert status == 200
    report = json.loads(body)
    assert report["status"] == "ok"
    assert report["domains"]["updated"]["fresh"] is True
    assert "validation" in report


def test_health_degradado_503(server):
    state_mod.state["updated"] = "2020-01-01T00:00:00+00:00"
    status, _, body = _get(server + "/health")
    assert status == 503
    assert json.loads(body)["status"] == "degradado"


def test_api_slim_e_gzip(server):
    status, headers, body = _get(server + "/api", {"Accept-Encoding": "gzip"})
    assert status == 200
    assert headers.get("Content-Encoding") == "gzip"
    data = json.loads(gzip.decompress(body))
    pts = data["mil_tracks"]["abc"]
    assert 0 < len(pts) <= 26  # downsample de 100 para ~25
    assert all(len(pt) == 2 for pt in pts)  # timestamps removidos
    assert "ukraine_front" not in data
    # Histórico instrumentado: API só leva t/index/v/parts (inputs e
    # frescura ficam na cache, para a resposta não inchar).
    hist = data["history"][-1]
    assert hist["v"] == 3 and hist["parts"]["military"] == 7.4
    assert "inputs" not in hist and "fresh_s" not in hist and "stale" not in hist


def test_api_sem_gzip(server):
    status, headers, body = _get(server + "/api")
    assert status == 200
    assert headers.get("Content-Encoding") is None
    assert json.loads(body)["tension"]["index"] == 54


def test_404(server):
    status, _, _ = _get(server + "/nao-existe")
    assert status == 404


def test_pagina_sem_tradutor_hardcoded(server):
    status, _, body = _get(server + "/")
    assert status == 200
    html = body.decode()
    assert "tdg.lan" not in html
    assert "__OSINT_TRANSLATOR_URL_JSON__" not in html
    # Sem configuração: URL vazia injetada e fallback hostname:8091 no JS.
    assert 'const configuredTrUrl="";' in html
    assert "':8091/translate'" in html


def test_pagina_injeta_url_tradutor_configurada(monkeypatch):
    from osint_mundo import server as server_mod
    monkeypatch.setattr(server_mod, "TRANSLATOR_URL",
                        "https://tradutor.exemplo.com/translate")
    html = server_mod.render_page()
    assert 'const configuredTrUrl="https://tradutor.exemplo.com/translate";' in html
    assert "tdg.lan" not in html


def test_render_page_escapa_url():
    from osint_mundo.server import render_page
    html = render_page('https://x/</script><script>alert(1)')
    assert "</script><script>alert(1)" not in html
    assert "\\u003c/script>" in html


def test_pagina_textos_atualizados(server):
    _, _, body = _get(server + "/")
    html = body.decode()
    assert "recolha 30/30 min no Pi" not in html
    assert "sem ligação ao Pi" not in html
    assert "corroboration===1?L('editor relacionado','related publisher'):L('editores relacionados','related publishers')" in html


def test_pagina_i18n_ingles(server):
    _, _, body = _get(server + "/")
    html = body.decode()
    # Nível/partes/categorias/credibilidade/rodapé traduzem via mapas+L()
    for needle in ("'Moderado':'Moderate'", "'Conflito':'Conflict'",
                   "'fonte única':'single source'",
                   "'fonte não catalogada':'uncatalogued source'",
                   "L('NÍVEL: ','LEVEL: ')", "tr(t.level)",
                   "L('fontes com falha: ','failing sources: ')",
                   "'percentil','percentile'"):
        assert needle in html, needle
