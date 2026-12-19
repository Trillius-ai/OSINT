"""Validação de precisão e atualidade do estado recolhido.

Funções puras, sem rede: recebem o estado (dict) e devolvem problemas
encontrados. Não corrigem nada nem derrubam a recolha — servem para a
app saber (e mostrar em /health) se a informação está atualizada e é
plausível, em vez de apresentar dados velhos ou partidos como bons.

Níveis: "erro" = dado estruturalmente errado/impossível;
"aviso" = dado velho, em falta ou suspeito, mas utilizável com cautela.
"""
import math
from datetime import datetime, timedelta, timezone

from .history import PART_KEYS

# Tetos dos componentes do índice de tensão (collect.py). Soma = 100.
COMPONENT_CAPS = {
    "Conflitos ativos (War Map)": 28,
    "Sinais cruzados (anomalia + Polymarket)": 2,
    "Manchetes de conflito (30 dias)": 5,
    "Desastres e alertas": 12,
    "Mercados em queda": 15,
    "Movimentos militares": 10,
    "Cibersegurança": 10,
    "Espaço": 5,
    "Bens essenciais": 8,
    "Ar e mar": 5,
}

NEWS_CATS = {"Conflito", "Política", "Desastre", "Economia", "Humanitário", "Geral"}
WAR_ROOTS = {"15", "18", "19", "20"}
SHIP_KINDS = {"Combustível", "Militar", "Luxo"}
CREDIBILITY = {"corroborada", "fonte conhecida", "fonte única", "fonte não catalogada"}

# Idade máxima aceitável por domínio, em segundos. A recolha principal
# corre de 30 em 30 min (alerta > 75 min), os trajetos de 5 em 5 min e
# os domínios lentos de 6 em 6 h (alerta > 13 h, tolera uma falha).
FRESHNESS_LIMITS = {
    "updated": 75 * 60,
    "mil_tracks": 30 * 60,
    "ship_tracks": 30 * 60,
    "satellites_fetched": 13 * 3600,
    "market_history": 13 * 3600,
    "electricity_offers": 13 * 3600,
    "news_conflict_30d": 13 * 3600,
}
FUTURE_TOLERANCE = 600  # relógios das fontes podem adiantar uns minutos


def parse_ts(value):
    """Timestamp ISO, epoch (s) ou GDELT (YYYYMMDDHHMMSS) -> datetime UTC ou None."""
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return datetime.fromtimestamp(value, timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        v = value.strip()
        if len(v) == 14 and v.isdigit():
            try:
                return datetime.strptime(v, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
            except ValueError:
                return None
        try:
            dt = datetime.fromisoformat(v.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return None


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


class _Issues:
    def __init__(self):
        self.items = []

    def erro(self, domain, message):
        self.items.append({"level": "erro", "domain": domain, "message": message})

    def aviso(self, domain, message):
        self.items.append({"level": "aviso", "domain": domain, "message": message})


def _check_latlon(iss, domain, row, i, required=True):
    lat, lon = row.get("lat"), row.get("lon")
    if lat is None and lon is None and not required:
        return
    if not _num(lat) or not -90 <= lat <= 90:
        iss.erro(domain, f"[{i}] latitude inválida: {lat!r}")
    if not _num(lon) or not -180 <= lon <= 180:
        iss.erro(domain, f"[{i}] longitude inválida: {lon!r}")


def _rows(iss, state, key, domain=None):
    """Devolve a lista state[key] validando o tipo; [] se ausente/errada."""
    domain = domain or key
    v = state.get(key)
    if v is None:
        return []
    if not isinstance(v, list):
        iss.erro(domain, f"{key} devia ser lista, é {type(v).__name__}")
        return []
    for i, row in enumerate(v):
        if not isinstance(row, dict):
            iss.erro(domain, f"[{i}] devia ser objeto, é {type(row).__name__}")
    return [r for r in v if isinstance(r, dict)]


def _check_quakes(iss, state):
    for i, q in enumerate(_rows(iss, state, "quakes")):
        if not _num(q.get("mag")) or not 0 <= q["mag"] <= 10:
            iss.erro("quakes", f"[{i}] magnitude fora de 0..10: {q.get('mag')!r}")
        _check_latlon(iss, "quakes", q, i)
        if q.get("time") is not None and parse_ts(q["time"]) is None:
            iss.aviso("quakes", f"[{i}] time não parseável: {q['time']!r}")


def _check_news(iss, state):
    for i, n in enumerate(_rows(iss, state, "news")):
        if not isinstance(n.get("title"), str) or not n["title"].strip():
            iss.erro("news", f"[{i}] título em falta")
        if n.get("cat") is not None and n["cat"] not in NEWS_CATS:
            iss.aviso("news", f"[{i}] categoria desconhecida: {n['cat']!r}")
        if n.get("credibility") is not None and n["credibility"] not in CREDIBILITY:
            iss.aviso("news", f"[{i}] credibilidade desconhecida: {n['credibility']!r}")
        if n.get("corroboration") is not None and not (_num(n["corroboration"])
                                                       and n["corroboration"] >= 0):
            iss.erro("news", f"[{i}] corroboration inválida: {n['corroboration']!r}")


def _check_markets(iss, state):
    for i, m in enumerate(_rows(iss, state, "markets")):
        if not _num(m.get("close")) or m["close"] <= 0:
            iss.erro("markets", f"[{i}] {m.get('name')} close inválido: {m.get('close')!r}")
        if m.get("open") is not None and (not _num(m["open"]) or m["open"] <= 0):
            iss.erro("markets", f"[{i}] {m.get('name')} open inválido: {m['open']!r}")
        elif _num(m.get("close")) and _num(m.get("open")):
            chg = abs(m["close"] / m["open"] - 1) * 100
            if chg > 60:  # nenhum índice/commodity mexe 60% num dia sem ser erro da fonte
                iss.aviso("markets", f"[{i}] {m.get('name')} variação diária suspeita: {chg:.0f}%")


def _check_alerts_events(iss, state):
    for i, a in enumerate(_rows(iss, state, "alerts")):
        _check_latlon(iss, "alerts", a, i, required=False)
        if a.get("level") and str(a["level"]).lower() not in ("green", "orange", "red"):
            iss.aviso("alerts", f"[{i}] nível GDACS desconhecido: {a['level']!r}")
    for i, e in enumerate(_rows(iss, state, "events")):
        _check_latlon(iss, "events", e, i, required=False)


def _check_war(iss, state, now):
    war = _rows(iss, state, "war_events")
    for i, e in enumerate(war):
        _check_latlon(iss, "war_events", e, i)
        if str(e.get("root")) not in WAR_ROOTS:
            iss.erro("war_events", f"[{i}] root CAMEO inesperado: {e.get('root')!r}")
        if not _num(e.get("mentions")) or e["mentions"] < 3:
            iss.aviso("war_events", f"[{i}] mentions abaixo do mínimo do filtro: {e.get('mentions')!r}")
        if e.get("armed") is not True and str(e.get("root")) != "20":
            iss.aviso("war_events", f"[{i}] evento sem ator armado fora da raiz 20")
        ts = parse_ts(e.get("ts"))
        if ts is None:
            iss.erro("war_events", f"[{i}] ts inválido: {e.get('ts')!r}")
        elif ts < now - timedelta(days=8):
            iss.aviso("war_events", f"[{i}] evento com mais de 8 dias devia ter expirado")
    return war


def _check_tension(iss, state, war, now):
    t = state.get("tension")
    if t is None:
        iss.aviso("tension", "índice de tensão ainda não calculado")
        return
    if not isinstance(t, dict):
        iss.erro("tension", f"tension devia ser objeto, é {type(t).__name__}")
        return
    idx = t.get("index")
    if not _num(idx) or not 0 <= idx <= 100:
        iss.erro("tension", f"índice fora de 0..100: {idx!r}")
    parts = t.get("parts") or {}
    if not isinstance(parts, dict):
        iss.erro("tension", "parts devia ser objeto")
        return
    for name, cap in COMPONENT_CAPS.items():
        v = parts.get(name)
        if v is None:
            iss.aviso("tension", f"componente em falta: {name}")
        elif not _num(v) or not 0 <= v <= cap + 0.05:
            iss.erro("tension", f"componente {name} fora de 0..{cap}: {v!r}")
    for name in parts:
        if name not in COMPONENT_CAPS:
            iss.aviso("tension", f"componente desconhecido: {name}")
    if _num(idx) and parts:
        total = sum(v for v in parts.values() if _num(v))
        if abs(total - idx) > 1.5:  # componentes arredondados a 0,1 e índice a inteiro
            iss.erro("tension", f"soma dos componentes ({total:.1f}) != índice ({idx})")
    detail = t.get("detail") or {}
    if war and _num(detail.get("war24_events")):
        cut = now - timedelta(days=1)
        real = sum(1 for e in war if (parse_ts(e.get("ts")) or now) >= cut)
        tol = max(5, real * 0.1)
        if abs(real - detail["war24_events"]) > tol:
            iss.aviso("tension", f"detail.war24_events={detail['war24_events']} "
                                 f"mas há {real} eventos nas últimas 24 h")
    if _num(detail.get("news_share30")) and not 0 <= detail["news_share30"] <= 100:
        iss.erro("tension", f"news_share30 fora de 0..100%: {detail['news_share30']!r}")


def _check_military(iss, state):
    """Contagens militares têm de ser da lista completa e coerentes.

    Regiões somam o total, hot <= total, mil_count == total e a lista de
    exibição nunca passa de 300. Se isto falhar, voltou um regime de
    truncagem a contaminar contagens (ver military.py).
    """
    stats = state.get("mil_stats")
    if stats is None:
        if state.get("mil"):
            iss.aviso("mil", "mil_stats em falta (cache antiga?): contagens podem vir da lista truncada")
        return
    if not isinstance(stats, dict):
        iss.erro("mil", f"mil_stats devia ser objeto, é {type(stats).__name__}")
        return
    total, hot = stats.get("total"), stats.get("hot")
    if not _num(total) or total < 0:
        iss.erro("mil", f"mil_stats.total inválido: {total!r}")
        return
    if not _num(hot) or not 0 <= hot <= total:
        iss.erro("mil", f"mil_stats.hot fora de 0..total: {hot!r} (total {total})")
    regions = stats.get("regions") or {}
    if isinstance(regions, dict) and regions:
        soma = sum(v for v in regions.values() if _num(v))
        if soma != total:
            iss.erro("mil", f"regiões militares somam {soma}, total é {total} "
                            "(contagem sobre lista truncada?)")
    boxes = stats.get("hot_boxes") or {}
    if isinstance(boxes, dict) and boxes and _num(hot):
        soma = sum(v for v in boxes.values() if _num(v))
        if soma != hot:
            iss.erro("mil", f"zonas quentes somam {soma}, hot é {hot}")
    if _num(state.get("mil_count")) and state["mil_count"] != total:
        iss.erro("mil", f"mil_count={state['mil_count']} != mil_stats.total={total}")
    mil = state.get("mil")
    if isinstance(mil, list) and len(mil) > 300:
        iss.erro("mil", f"lista de exibição militar com {len(mil)} > 300")
    if stats.get("truncated"):
        iss.aviso("mil", "mil_stats de fallback truncado (sem lista completa)")


def _check_history(iss, state):
    """Última entrada do histórico instrumentado: parts somam o índice,
    stale/fresh_s só com chaves de componentes conhecidas."""
    hist = state.get("history")
    if not isinstance(hist, list) or not hist:
        return
    last = hist[-1]
    if not isinstance(last, dict) or not last.get("parts"):
        return  # entrada antiga (v2, só t/index) é válida
    parts = last["parts"]
    if not isinstance(parts, dict):
        iss.erro("history", "history[-1].parts devia ser objeto")
        return
    for short in parts:
        if short not in PART_KEYS:
            iss.aviso("history", f"componente desconhecido no histórico: {short}")
    if _num(last.get("index")):
        total = sum(v for v in parts.values() if _num(v))
        if abs(total - last["index"]) > 1.5:
            iss.erro("history", f"soma dos parts do histórico ({total:.1f}) "
                                f"!= índice ({last['index']})")
    for short in last.get("stale") or []:
        if short not in PART_KEYS:
            iss.aviso("history", f"stale desconhecido no histórico: {short}")
    fresh = last.get("fresh_s") or {}
    if isinstance(fresh, dict):
        for short, age in fresh.items():
            if age is not None and not (_num(age) and age >= 0):
                iss.erro("history", f"fresh_s.{short} inválido: {age!r}")


def _check_forecasts_signals(iss, state):
    for i, f in enumerate(_rows(iss, state, "forecasts")):
        for k in ("prob", "baseline"):
            if not _num(f.get(k)) or not 0 <= f[k] <= 1:
                iss.erro("forecasts", f"[{i}] {k} fora de 0..1: {f.get(k)!r}")
        if f.get("outcome") is not None:
            if f["outcome"] not in (0, 1):
                iss.erro("forecasts", f"[{i}] outcome inválido: {f['outcome']!r}")
            elif _num(f.get("prob")) and _num(f.get("brier")):
                if abs(f["brier"] - (f["prob"] - f["outcome"]) ** 2) > 0.001:
                    iss.erro("forecasts", f"[{i}] brier incoerente com prob/outcome")
    score = state.get("forecast_score")
    if isinstance(score, dict):
        for k in ("brier", "brier_baseline"):
            if score.get(k) is not None and not (_num(score[k]) and 0 <= score[k] <= 1):
                iss.erro("forecasts", f"forecast_score.{k} fora de 0..1: {score[k]!r}")
    for i, s in enumerate(_rows(iss, state, "signals")):
        if s.get("z") is not None and not _num(s["z"]):
            iss.erro("signals", f"[{i}] z inválido: {s['z']!r}")
    comp = state.get("composite")
    if isinstance(comp, dict) and comp.get("hot") is not None:
        if not _num(comp["hot"]) or comp["hot"] < 0:
            iss.erro("signals", f"composite.hot inválido: {comp['hot']!r}")


def _check_slow_domains(iss, state):
    off = state.get("electricity_offers")
    if isinstance(off, dict):
        for i, o in enumerate(off.get("top") or []):
            for k in ("kwh", "pot_day", "annual"):
                if not _num(o.get(k)) or o[k] <= 0:
                    iss.erro("electricity_offers", f"top[{i}].{k} inválido: {o.get(k)!r}")
            if _num(o.get("kwh")) and _num(o.get("pot_day")) and _num(o.get("annual")):
                esperado = 2500 * o["kwh"] + 365 * o["pot_day"]
                if abs(esperado - o["annual"]) > 1.0:
                    iss.aviso("electricity_offers",
                              f"top[{i}] annual {o['annual']} != 2500*kwh+365*pot ({esperado:.2f})")
        if _num(off.get("median_annual")) and off["median_annual"] <= 0:
            iss.erro("electricity_offers", "median_annual inválida")
    hist = state.get("market_history")
    if isinstance(hist, dict):
        for name, pts in (hist.get("series") or {}).items():
            if not isinstance(pts, list):
                iss.erro("market_history", f"série {name} não é lista")
                continue
            last_ts = None
            for pt in pts:
                if not (isinstance(pt, (list, tuple)) and len(pt) >= 2
                        and _num(pt[0]) and _num(pt[1]) and pt[1] > 0):
                    iss.erro("market_history", f"série {name} tem ponto inválido: {pt!r}")
                    break
                if last_ts is not None and pt[0] < last_ts:
                    iss.aviso("market_history", f"série {name} com timestamps fora de ordem")
                    break
                last_ts = pt[0]
    nc = state.get("news_conflict_30d")
    if isinstance(nc, dict):
        for k in ("share", "share7"):
            if nc.get(k) is not None and not (_num(nc[k]) and 0 <= nc[k] <= 100):
                iss.erro("news_conflict_30d", f"{k} fora de 0..100%: {nc[k]!r}")
        if nc.get("articles") is not None and not (_num(nc["articles"]) and nc["articles"] >= 0):
            iss.erro("news_conflict_30d", f"articles inválido: {nc['articles']!r}")
    for i, s in enumerate(_rows(iss, state, "satellites")):
        if _num(s.get("ecc")) and not 0 <= s["ecc"] < 1:
            iss.erro("satellites", f"[{i}] excentricidade fora de 0..1: {s['ecc']!r}")
        if _num(s.get("inc")) and not 0 <= s["inc"] <= 180:
            iss.erro("satellites", f"[{i}] inclinação fora de 0..180: {s['inc']!r}")


def _check_extra(iss, state):
    sw = state.get("space_weather")
    if isinstance(sw, dict) and sw.get("kp") is not None:
        if not _num(sw["kp"]) or not 0 <= sw["kp"] <= 9:
            iss.erro("space_weather", f"Kp fora de 0..9: {sw['kp']!r}")
    for i, a in enumerate(_rows(iss, state, "asteroids")):
        if _num(a.get("lunar")) and a["lunar"] < 0:
            iss.erro("asteroids", f"[{i}] distância lunar negativa")
    aq = state.get("air_quality")
    if isinstance(aq, dict):
        for k in ("european_aqi", "pm2_5", "pm10", "ozone", "nitrogen_dioxide", "uv_index"):
            if aq.get(k) is not None and not (_num(aq[k]) and aq[k] >= 0):
                iss.erro("air_quality", f"{k} inválido: {aq[k]!r}")
    mar = state.get("marine")
    if isinstance(mar, dict):
        if mar.get("wave_height") is not None and not (_num(mar["wave_height"])
                                                       and 0 <= mar["wave_height"] <= 30):
            iss.erro("marine", f"wave_height implausível: {mar['wave_height']!r}")
        if mar.get("sea_surface_temperature") is not None and _num(mar["sea_surface_temperature"]):
            if not -5 <= mar["sea_surface_temperature"] <= 40:
                iss.aviso("marine", f"temperatura do mar implausível: {mar['sea_surface_temperature']!r}")
    el = state.get("electricity")
    if isinstance(el, dict):
        for k in ("pt_now", "es_now", "pt_min", "pt_max", "pt_avg"):
            if el.get(k) is not None and not _num(el[k]):
                iss.erro("electricity", f"{k} inválido: {el[k]!r}")
        if _num(el.get("pt_min")) and _num(el.get("pt_avg")) and _num(el.get("pt_max")):
            if not el["pt_min"] - 0.1 <= el["pt_avg"] <= el["pt_max"] + 0.1:
                iss.aviso("electricity", "pt_avg fora do intervalo pt_min..pt_max")
    food = state.get("food")
    if isinstance(food, dict) and food.get("index") is not None:
        if not _num(food["index"]) or food["index"] <= 0:
            iss.erro("food", f"índice FAO inválido: {food['index']!r}")
    for i, p in enumerate(_rows(iss, state, "polymarket")):
        if not _num(p.get("prob")) or not 0 <= p["prob"] <= 1:
            iss.erro("polymarket", f"[{i}] prob fora de 0..1: {p.get('prob')!r}")
    for i, a in enumerate(_rows(iss, state, "mil")):
        _check_latlon(iss, "mil", a, i)
    for i, s in enumerate(_rows(iss, state, "ships")):
        _check_latlon(iss, "ships", s, i)
        if s.get("kind") is not None and s["kind"] not in SHIP_KINDS:
            iss.aviso("ships", f"[{i}] kind desconhecido: {s['kind']!r}")
    iss_pos = state.get("iss")
    if isinstance(iss_pos, dict):
        _check_latlon(iss, "iss", iss_pos, 0)


def domain_timestamps(state):
    """Timestamp (datetime UTC) mais recente conhecido por domínio, ou None."""
    out = {"updated": parse_ts(state.get("updated")),
           "satellites_fetched": parse_ts(state.get("satellites_fetched"))}
    for key in ("market_history", "electricity_offers", "news_conflict_30d"):
        v = state.get(key)
        out[key] = parse_ts(v.get("fetched")) if isinstance(v, dict) else None
    for key in ("mil_tracks", "ship_tracks"):
        tracks = state.get(key)
        last = None
        if isinstance(tracks, dict):
            for pts in tracks.values():
                for pt in pts or []:
                    if isinstance(pt, (list, tuple)) and len(pt) >= 3 and _num(pt[2]):
                        last = pt[2] if last is None else max(last, pt[2])
        out[key] = parse_ts(last)
    return out


def _check_freshness(iss, state, now):
    for domain, ts in domain_timestamps(state).items():
        if ts is None:
            if domain == "updated":
                iss.aviso(domain, "sem recolha concluída (updated em falta)")
            continue  # domínio lento ainda sem dados não é, por si, um problema
        age = (now - ts).total_seconds()
        if age < -FUTURE_TOLERANCE:
            iss.erro(domain, f"timestamp no futuro ({-age / 60:.0f} min adiantado)")
        elif age > FRESHNESS_LIMITS[domain]:
            iss.aviso(domain, f"dados velhos: {age / 60:.0f} min "
                              f"(limite {FRESHNESS_LIMITS[domain] // 60} min)")


def validate_state(state, now=None):
    """Valida o estado completo. Devolve {checked_at, ok, issues}.

    ok=False apenas com erros estruturais; avisos (frescura, suspeitas)
    mantêm ok=True mas aparecem em issues e degradam o /health.
    """
    now = now or datetime.now(timezone.utc)
    iss = _Issues()
    if not isinstance(state, dict):
        iss.erro("state", f"estado devia ser objeto, é {type(state).__name__}")
        return {"checked_at": now.isoformat(), "ok": False, "issues": iss.items}
    _check_quakes(iss, state)
    _check_news(iss, state)
    _check_markets(iss, state)
    _check_alerts_events(iss, state)
    war = _check_war(iss, state, now)
    _check_tension(iss, state, war, now)
    _check_military(iss, state)
    _check_history(iss, state)
    _check_forecasts_signals(iss, state)
    _check_slow_domains(iss, state)
    _check_extra(iss, state)
    _check_freshness(iss, state, now)
    return {"checked_at": now.isoformat(),
            "ok": not any(i["level"] == "erro" for i in iss.items),
            "issues": iss.items}


def health_report(state, now=None):
    """Relatório para /health: estado geral, idades por domínio, erros.

    Sem segredos nem dados pessoais — só contagens, idades e problemas
    de validação. "ok" exige recolha fresca e sem erros de validação;
    caso contrário "degradado" (o servidor continua a responder).
    """
    now = now or datetime.now(timezone.utc)
    validation = validate_state(state, now) if isinstance(state, dict) else \
        {"ok": False, "issues": [{"level": "erro", "domain": "state",
                                  "message": "estado inválido"}]}
    domains = {}
    fresh = True
    for domain, ts in domain_timestamps(state if isinstance(state, dict) else {}).items():
        if ts is None:
            domains[domain] = {"age_seconds": None, "fresh": None}
            if domain == "updated":
                fresh = False
            continue
        age = round((now - ts).total_seconds())
        ok_domain = -FUTURE_TOLERANCE <= age <= FRESHNESS_LIMITS[domain]
        domains[domain] = {"age_seconds": age, "fresh": ok_domain}
        if domain == "updated" and not ok_domain:
            fresh = False
    errors = state.get("errors") if isinstance(state, dict) else None
    n_errors = len(errors) if isinstance(errors, list) else 0
    ok = bool(validation["ok"] and fresh)
    return {
        "status": "ok" if ok else "degradado",
        "checked_at": now.isoformat(),
        "updated": state.get("updated") if isinstance(state, dict) else None,
        "domains": domains,
        "source_errors": n_errors,
        "data_quality": "degraded" if n_errors or any(d["fresh"] is False for d in domains.values())
        or (isinstance(state, dict) and state.get("quality", {}).get("coverage", 100) < 100) else "ok",
        "validation": validation,
    }
