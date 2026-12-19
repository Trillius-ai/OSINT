"""Peças de domínio: filtro war, credibilidade, previsões/Brier, índice."""
from datetime import timedelta

from osint_mundo import state as state_mod
from osint_mundo.credibility import score_news
from osint_mundo.forecast import update_forecasts
from osint_mundo.validate import COMPONENT_CAPS
from osint_mundo.war import ARMED, is_armed_event


def test_filtro_ator_armado():
    assert is_armed_event(["MIL", "", ""], "19") is True
    assert is_armed_event(["", "", "REB"], "18") is True
    assert is_armed_event(["GOV", "MED", ""], "19") is False  # crime interno/ruído
    assert is_armed_event(["CVL"], "20") is True  # violência em massa entra sempre
    assert is_armed_event([], "15") is False
    assert ARMED == {"MIL", "UAF", "REB", "INS", "SEP", "SPY"}


def test_credibilidade_corroboracao_e_fonte_conhecida():
    news = [
        {"title": "Missile attack hits port city overnight", "domain": "reuters.com", "url": "https://reuters.com/test-1"},
        {"title": "Missile attack hits port city, officials say", "domain": "bbc.com", "url": "https://bbc.com/test-2"},
        {"title": "Missile attack on port city reported", "domain": "blog.example", "url": "https://blog.example/test-3"},
        {"title": "Local bakery wins award", "domain": "publico.pt", "url": "https://publico.pt/test-4"},
        {"title": "Unverified rumour spreads online", "domain": "unknown.example", "url": "https://unknown.example/test-5"},
    ]
    out = score_news([dict(n) for n in news])
    assert out[0]["trusted"] is True and out[0]["credibility"] == "fonte conhecida"
    assert out[3]["credibility"] == "fonte conhecida"
    assert out[4]["credibility"] == "fonte não catalogada"
    assert out[0]["corroboration"] >= 1
    assert out[0]["independent_confirmation"] is None
    assert out[0]["verification"] == "não verificada"
    assert out[4]["corroboration"] == 0


def test_forecast_resolucao_e_brier(now):
    st = state_mod.state
    saved = dict(st)
    try:
        st.clear()
        created = now - timedelta(days=7)
        st["forecasts"] = [{
            "id": f"tensao7-{created.date().isoformat()}", "created": created.isoformat(),
            "prob": 0.4, "baseline": 0.35, "outcome": None,
            "resolve_at": now.isoformat()}]
        st["tension"] = {"detail": {}}
        update_forecasts(now, index=60, news=[], quakes=[], war24=[])
        f = st["forecasts"][0]
        assert f["outcome"] == 1  # índice 60 > 50
        assert f["brier"] == round((0.4 - 1) ** 2, 4)
        assert f["brier_baseline"] == round((0.35 - 1) ** 2, 4)
        assert st["forecast_score"]["resolved"] == 1
        assert st["forecast_score"]["brier"] == f["brier"]
        # previsões novas do dia foram criadas com probabilidades válidas
        assert all(0 < x["prob"] < 1 for x in st["forecasts"])
    finally:
        st.clear()
        st.update(saved)


def test_indice_componentes_tetos_e_soma(good_state):
    parts = good_state["tension"]["parts"]
    assert set(parts) == set(COMPONENT_CAPS)
    for name, cap in COMPONENT_CAPS.items():
        assert 0 <= parts[name] <= cap
    assert abs(sum(parts.values()) - good_state["tension"]["index"]) <= 1.5
    assert 0 <= good_state["tension"]["index"] <= 100
