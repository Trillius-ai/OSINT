"""Recolha principal de 30 em 30 minutos e índice de tensão."""
import json
import logging
import math
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone

from .backfill import backfill
from .config import CACHE_FILE, COLLECT_SECONDS
from .credibility import score_news
from .cyber import collect_cyber_panel, cyber_points, kev_stats
from .extra import collect_extra
from .fetch import fetch, fetch_json, friendly_error
from .forecast import update_forecasts
from .gdelt import GdeltDoc
from .history import FORMULA_VERSION, append_history, build_entry
from .intelligence import invalidate_intelligence
from .military import hot_baseline, military_points, stats_from_display
from .news import RSS_FEEDS, categorize, merge_news, parse_rss, prune_cached_news, safe_url
from .quality import apply_quality
from .signals import update_signals
from .state import lock, state
from .storage import record_snapshot, save_cache
from .validate import validate_state
from .war import collect_war
from .weather import collect_weather

logger = logging.getLogger(__name__)


def collect():
    errors = []
    quakes, news, markets, cyber, alerts, events = [], [], [], [], [], []
    # Sucesso por fonte nesta recolha, para a frescura por componente do
    # histórico: componente calculado sem a fonte é stale/em falta, mesmo
    # que o estado continue a mostrar os dados antigos.
    fetched_ok = set()
    try:
        d = fetch_json("https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson")
        for f in d.get("features", [])[:40]:
            p, c = f["properties"], f["geometry"]["coordinates"]
            quakes.append({"mag": p["mag"], "place": p["place"], "lat": c[1], "lon": c[0],
                           "time": datetime.fromtimestamp(p["time"] / 1000, timezone.utc).isoformat(),
                           "url": p["url"], "tsunami": bool(p.get("tsunami"))})
        fetched_ok.add("quakes")
    except Exception as e:
        errors.append(f"USGS: {e}")
    # GDELT DOC com circuit breaker persistente e pedidos raros:
    # manchetes no máximo de 2 em 2 h (antes: cada recolha de 30 min,
    # ~48/dia, o que mantinha o IP assinalado com 429). Enquanto
    # limitado, RSS é a fonte primária e o stale GDELT só preenche.
    gdelt = GdeltDoc(state.setdefault("gdelt_doc", {}))
    stale = prune_cached_news(state.get("news") or [], state.get("news_fetched"))
    stale_age = time.time() - (state.get("news_fetched") or 0)
    gdelt_used = False
    if not gdelt.blocked() and stale_age > 2 * 3600:
        gdelt_used = True
        q = "(war OR conflict OR crisis OR attack OR protest OR coup OR ceasefire OR earthquake OR flood)"
        d = gdelt.get("https://api.gdeltproject.org/api/v2/doc/doc?query=" + urllib.request.quote(q)
                      + "&mode=ArtList&maxrecords=60&format=json&timespan=24h&sort=DateDesc")
        if d:
            reports = []
            for a in d.get("articles", [])[:60]:
                t = (a.get("title") or "").strip()
                if t and safe_url(a.get("url")):
                    reports.append({"title": t, "url": a.get("url"), "domain": a.get("domain"),
                                 "country": a.get("sourcecountry") or "", "cat": categorize(t),
                                 "published": None, "observed": a.get("seendate"), "collector": "gdelt"})
            news = merge_news(reports, [])
            if news:
                state["news_fetched"] = time.time()
                state["news_source"] = "gdelt"
    if not news and (gdelt.blocked() or stale_age > 2 * 3600):
        rss = []
        for feed, domain in RSS_FEEDS:
            try:
                rss += parse_rss(fetch(feed, timeout=20), domain)
            except Exception as e:
                errors.append(f"RSS {domain}: {e}")
        if rss:
            news = merge_news(rss, stale if stale_age < 24 * 3600 else [])
            state["news_source"] = "rss"
            # RSS acabou de ser recolhido: sem isto, news_fetched ficava
            # no último sucesso GDELT e a UI dizia "cache de há 1689 min"
            # com manchetes frescas (19-12-2026).
            state["news_fetched"] = time.time()
    if not news and stale and stale_age < 24 * 3600:
        news = [dict(n) for n in stale]
        state["news_source"] = "cache"
    if not news:
        state["news_source"] = "unavailable"
    news = score_news(news[:60])
    try:
        xml = fetch("https://www.gdacs.org/xml/rss.xml", timeout=25)
        for item in re.findall(r"<item>(.*?)</item>", xml, re.S)[:25]:
            t = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", item, re.S)
            link = re.search(r"<link>(.*?)</link>", item, re.S)
            lat = re.search(r"<geo:lat>(.*?)</geo:lat>", item)
            lon = re.search(r"<geo:long>(.*?)</geo:long>", item)
            level = re.search(r"<gdacs:alertlevel>(.*?)</gdacs:alertlevel>", item)
            if t:
                alerts.append({"title": re.sub(r"<[^>]+>", "", t.group(1)).strip(),
                               "url": link.group(1).strip() if link else "",
                               "level": level.group(1) if level else "",
                               "lat": float(lat.group(1)) if lat else None,
                               "lon": float(lon.group(1)) if lon else None})
        fetched_ok.add("alerts")
    except Exception as e:
        errors.append(f"GDACS: {e}")
    try:
        d = fetch_json("https://eonet.gsfc.nasa.gov/api/v3/events?status=open&limit=30", timeout=30)
        for ev in d.get("events", []):
            geo = (ev.get("geometry") or [{}])[-1]
            coords = geo.get("coordinates") or [None, None]
            if isinstance(coords[0], list):
                coords = coords[0]
            events.append({"title": ev["title"], "cat": ev["categories"][0]["title"],
                           "lon": coords[0], "lat": coords[1], "url": ev.get("link", "")})
        fetched_ok.add("events")
    except Exception as e:
        errors.append(f"EONET: {e}")
    for symbol, name in [("^GSPC", "S&P 500"), ("^DJI", "Dow Jones"), ("^IXIC", "Nasdaq"),
                         ("CL=F", "Petróleo WTI"), ("GC=F", "Ouro"), ("EURUSD=X", "EUR/USD"),
                         ("BTC-USD", "Bitcoin"), ("^VIX", "VIX"), ("NG=F", "Gás natural"), ("ZW=F", "Trigo")]:
        try:
            d = fetch_json("https://query1.finance.yahoo.com/v8/finance/chart/"
                           + urllib.request.quote(symbol) + "?range=1d&interval=1d", timeout=15)
            meta = d["chart"]["result"][0]["meta"]
            markets.append({"name": name, "close": meta["regularMarketPrice"],
                            "open": meta.get("chartPreviousClose") or meta.get("previousClose")})
        except Exception as e:
            errors.append(f"Mercados {name}: {e}")
    kev = {}
    try:
        d = fetch_json("https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json", timeout=30)
        kev = kev_stats(d.get("vulnerabilities", []))
        fetched_ok.add("cyber")
        cyber = kev["recent"]
    except Exception as e:
        errors.append(f"CISA: {e}")
        kev = (state.get("cyber_kev") or {})
        cyber = kev.get("recent") or []
    cyber_panel = collect_cyber_panel(state, errors)
    # Manchetes de conflito dos últimos 30 dias (GDELT timelinevolraw):
    # quota de artigos de conflito no total monitorizado, não só o dia atual.
    nc30 = state.get("news_conflict_30d") or {}
    if time.time() - nc30.get("fetched", 0) > 24 * 3600 and not gdelt.blocked() and not gdelt_used:
        try:
            q30 = "(war OR conflict OR attack OR invasion OR ceasefire)"
            d30 = gdelt.get("https://api.gdeltproject.org/api/v2/doc/doc?query="
                            + urllib.request.quote(q30)
                            + "&mode=timelinevolraw&timespan=30d&format=json") or {}
            rows = (d30.get("timeline") or [{}])[0].get("data") or []
            tot = sum(r.get("value") or 0 for r in rows)
            norm = sum(r.get("norm") or 0 for r in rows)
            last7 = rows[-7:]
            tot7 = sum(r.get("value") or 0 for r in last7)
            norm7 = sum(r.get("norm") or 0 for r in last7)
            if norm and norm7:
                nc30 = {"fetched": time.time(), "articles": tot, "days": len(rows),
                        "share": round(tot / norm * 100, 2),
                        "share7": round(tot7 / norm7 * 100, 2)}
        except Exception:
            pass  # stale de 30 dias serve; o breaker trata da pausa
    extra = collect_extra(errors)
    if nc30:
        # Persistir (ou manter) a quota de 30 dias no estado; sem isto,
        # cada recolha voltava a pedir ao GDELT e arriscava um 429.
        extra["news_conflict_30d"] = nc30
    extra.update(collect_weather(errors))
    extra.update(collect_war(errors))
    # Índice de tensão transparente, 0 a 100
    conflict = sum(1 for n in news if n["cat"] == "Conflito")
    strong = sum(1 for q in quakes if q["mag"] >= 6)
    orange_red = sum(1 for a in alerts if a["level"].lower() in ("orange", "red"))
    drops = []
    for m in markets[:3]:
        if m["open"]:
            drops.append(max(0.0, -(m["close"] - m["open"]) / m["open"] * 100))
    # Militares: contagens da lista completa (mil_stats, military.py),
    # venham da recolha de 30 min ou do loop de 5 min — nunca recontar a
    # lista de exibição truncada a 300.
    mil_stats = extra.get("mil_stats") or state.get("mil_stats") \
        or stats_from_display(state.get("mil") or [])
    # Novos domínios: espaço, bens essenciais, ar e mar
    sw = extra.get("space_weather") or {}
    kp = sw.get("kp") or 0
    ast = extra.get("asteroids") or []
    ast_close = min([a.get("lunar", 99) for a in ast], default=99)
    space_pts = min(5, max(0, (kp - 3)) * 1.2 + (2 if ast_close < 1 else 1 if ast_close < 3 else 0))
    el = extra.get("electricity") or {}
    fd = extra.get("food") or {}
    comm = []
    for m in markets:
        if m["name"] in ("Petróleo WTI", "Gás natural", "Trigo") and m.get("open"):
            comm.append(abs((m["close"] - m["open"]) / m["open"] * 100))
    ess_pts = min(8, max(0, ((el.get("pt_avg") or 100) - 100) / 25)
                  + max(0, (fd.get("change_pct") or 0)) * 1.5
                  + (sum(comm) / len(comm) if comm else 0) * 0.8)
    aq = extra.get("air_quality") or {}
    mar = extra.get("marine") or {}
    airsea_pts = min(10, max(0, ((aq.get("european_aqi") or 0) - 40) / 12)
                     + max(0, (mar.get("wave_height") or 0) - 2) * 1.5)
    # Conflitos ATIVOS (War Map/GDELT com ator armado), não manchetes:
    # intensidade ponderada por tipo e menções nas últimas 24 h, amplitude
    # geográfica e escalada (últimas 6 h contra as 18 h anteriores).
    war = extra.get("war_events") or state.get("war_events") or []
    now = datetime.now(timezone.utc)
    cut24 = (now - timedelta(days=1)).strftime("%Y%m%d%H%M%S")
    cut6 = (now - timedelta(hours=6)).strftime("%Y%m%d%H%M%S")
    weights = {"19": 3, "20": 6, "18": 2, "15": 1}
    def war_score(rows):
        return sum(weights.get(e.get("root"), 1)
                   * (1 + math.log10(max(1, e.get("mentions") or 1))) for e in rows)
    war24 = [e for e in war if e.get("ts", "") >= cut24]
    war6 = [e for e in war24 if e.get("ts", "") >= cut6]
    score24, score6 = war_score(war24), war_score(war6)
    prior_rate = (score24 - score6) / 18 if score24 > score6 else 0
    escalation = (score6 / 6) / prior_rate if prior_rate else 1.0
    war_countries = len({e.get("country") for e in war24 if e.get("country")})
    war_pts = min(28, 22 * (1 - math.exp(-score24 / 1800))
                  + min(3, war_countries / 15)
                  + min(3, max(0, escalation - 1) * 3))
    ships = extra.get("ships") or state.get("ships") or []
    ships_mil = sum(1 for a in ships if a.get("kind") == "Militar")
    # Componente militar v3: hot/regiões/escalada/navios, sem o total
    # bruto (mil_total/60 seguia o ciclo diurno). Escalada compara
    # mil_hot com a mesma hora em dias anteriores (só regime novo).
    mil_pts, mil_detail = military_points(
        mil_stats, ships_mil,
        baseline_hot=hot_baseline(state.get("signal_series"), now))
    vix = next((m["close"] for m in markets if m["name"] == "VIX"), 0) or 0
    ioda = extra.get("ioda") or state.get("ioda") or []
    ioda_bad = sum(1 for c in ioda if (c.get("score") or 0) > 50000)
    fires = sum(1 for e in events if "fire" in (e.get("cat", "") + e.get("title", "")).lower())
    # Mercados: não é só o dia. Drawdown desde o pico de 6 meses e tendência
    # de 3 meses dos índices contam mais do que uma sessão verde no meio
    # de uma correção.
    hist = (extra.get("market_history") or state.get("market_history") or {}).get("series") or {}
    drawdowns, ret3 = [], []
    for name in ("S&P 500", "Dow Jones", "Nasdaq"):
        closes = [pt[1] for pt in hist.get(name, []) if pt[1]]
        if len(closes) > 63:
            drawdowns.append(max(0.0, (1 - closes[-1] / max(closes)) * 100))
            ret3.append((closes[-1] / closes[-64] - 1) * 100)
    avg_dd = sum(drawdowns) / len(drawdowns) if drawdowns else 0
    avg_ret3 = sum(ret3) / len(ret3) if ret3 else 0
    markets_pts = min(15, min(4, (sum(drops) / len(drops) if drops else 0) * 2)
                      + min(6, avg_dd * 0.4)
                      + min(3, max(0, -avg_ret3) * 0.25)
                      + min(2, max(0, (vix - 20) / 4)))
    # Sinais cruzados: anomalia composta (sinais físicos) e mercados de
    # previsão geopolíticos entram no índice, com peso pequeno.
    hot = (state.get("composite") or {}).get("hot", 0)
    pm = extra.get("polymarket") or state.get("polymarket") or []
    pm_risk = max([min(p.get("prob") or 0, 1 - (p.get("prob") or 0)) for p in pm], default=0)
    cross_pts = min(2, hot * 0.5 + pm_risk * 1.5)
    cyber_pts, cyber_detail = cyber_points(kev, cyber_panel, ioda)
    parts = {
        "Conflitos ativos (War Map)": war_pts,
        "Sinais cruzados (anomalia + Polymarket)": cross_pts,
        "Manchetes de conflito (30 dias)": min(5, (nc30.get("share") or 0) * 0.3
                                               + min(1, max(0, (nc30.get("share7") or 0)
                                                            - (nc30.get("share") or 0)) * 0.5))
            if nc30.get("share") is not None else min(5, conflict * 0.8),
        "Desastres e alertas": min(12, strong * 4 + orange_red * 2
                                   + min(2.4, len(events) * 0.08) + min(1.6, fires * 0.24)),
        "Mercados em queda": markets_pts,
        "Movimentos militares": mil_pts,
        "Cibersegurança": cyber_pts,
        "Espaço": space_pts,
        "Bens essenciais": ess_pts,
        "Ar e mar": min(5, airsea_pts / 2),
    }
    # Frescura por componente para o histórico instrumentado: idade da
    # fonte realmente usada e quais componentes assentam em dados velhos
    # ou em falta (fallback do estado, fonte em baixo, cache antiga).
    def _age(ts):
        return max(0.0, time.time() - ts) if ts else None
    war_stamp = state.get("war_last_stamp") or ""
    try:
        war_age = _age(datetime.strptime(war_stamp, "%Y%m%d%H%M%S")
                       .replace(tzinfo=timezone.utc).timestamp())
    except ValueError:
        war_age = None
    mh_age = _age((extra.get("market_history") or state.get("market_history") or {}).get("fetched"))
    nc_age = _age(nc30.get("fetched")) if nc30.get("share") is not None else _age(state.get("news_fetched"))
    mil_age = _age(mil_stats.get("fetched"))
    fresh_s = {
        "war": war_age,
        "cross": 1800 if state.get("composite") else None,  # anomalia do ciclo anterior
        "news": nc_age,
        "disasters": 0 if {"quakes", "alerts"} <= fetched_ok else None,
        "markets": mh_age if drawdowns else (0 if markets else None),
        "military": mil_age,
        "cyber": 0 if "cyber" in fetched_ok and "ioda" in extra else None,
        "space": 0 if "space_weather" in extra else None,
        "essentials": 0 if "electricity" in extra else None,
        "airsea": 0 if "air_quality" in extra else None,
    }
    stale = []
    if war_age is None or war_age > 7200 or any(e.startswith("WarMap") for e in errors):
        stale.append("war")
    if not state.get("composite") or "polymarket" not in extra:
        stale.append("cross")
    if nc_age is None or nc_age > (30 * 3600 if nc30.get("share") is not None else 12 * 3600):
        stale.append("news")
    if not {"quakes", "alerts", "events"} <= fetched_ok:
        stale.append("disasters")
    if len(markets) < 10 or mh_age is None or mh_age > 13 * 3600:
        stale.append("markets")
    if mil_age is None or mil_age > 1800 or mil_stats.get("truncated"):
        stale.append("military")
    if "cyber" not in fetched_ok or "ioda" not in extra or any(
            (cyber_panel.get(key) is None or _age(cyber_panel.get(key)) is None
             or _age(cyber_panel.get(key)) > max_age)
            for key, max_age in (("sec_fetched", 13*3600), ("ransom_fetched", 13*3600), ("ai_fetched", 48*3600))):
        stale.append("cyber")
    if "space_weather" not in extra or "asteroids" not in extra:
        stale.append("space")
    if "electricity" not in extra or "food" not in extra or not comm or el.get("date") != now.date().isoformat():
        stale.append("essentials")
    if "air_quality" not in extra or "marine" not in extra:
        stale.append("airsea")
    parts, quality = apply_quality(parts, stale, state.get("tension") or {}, state.get("quality"))
    index = round(sum(parts.values()))
    level = "Baixo" if index < 30 else "Moderado" if index < 50 else "Elevado" if index < 70 else "Severo"
    inputs = {
        "war24": len(war24), "war_countries": war_countries,
        "war_esc": round(escalation, 2), "news_share30": nc30.get("share"),
        "news_share7": nc30.get("share7"), "quakes_m6": strong,
        "orange_red": orange_red, "markets_dd": round(avg_dd, 1),
        "markets_ret3m": round(avg_ret3, 1), "vix": vix,
        "mil_total": mil_detail["mil_total"], "mil_hot": mil_detail["mil_hot"],
        "mil_regions": mil_detail["mil_regions"], "mil_esc_z": mil_detail["mil_esc_z"],
        "ships_mil": ships_mil, "composite_hot": hot, "pm_risk": round(pm_risk, 3),
        "ioda_bad": ioda_bad, "cyber": cyber_detail, "kp": kp,
        "ast_lunar": ast_close if ast_close < 99 else None,
        "elec_pt_avg": el.get("pt_avg"), "food_chg": fd.get("change_pct"),
        "aqi": aq.get("european_aqi"), "wave": mar.get("wave_height"),
    }
    with lock:
        for key, val in [("quakes", quakes), ("news", news), ("markets", markets),
                         ("cyber", cyber), ("alerts", alerts), ("events", events)]:
            if val or key in fetched_ok or key == "news":
                state[key] = val
        invalidate_intelligence(state, news)
        state["quality"] = quality
        state["tension"] = {"index": index, "level": level, "v": FORMULA_VERSION,
                            "parts": {k: round(v, 1) for k, v in parts.items()},
                            "detail": {"war24_events": len(war24), "war_countries": war_countries,
                                       "war_escalation": round(escalation, 2),
                                       **mil_detail,
                                       "ships_mil": ships_mil, "vix": vix,
                                       "markets_drawdown": round(avg_dd, 1),
                                       "markets_ret3m": round(avg_ret3, 1),
                                       "news_share30": nc30.get("share"),
                                       "news_articles30": nc30.get("articles"), "cyber": cyber_detail}}
        state["cyber_kev"] = kev
        state["cyber_panel"] = cyber_panel
        state.update({k: v for k, v in extra.items() if v not in (None, [], {})})
        tracks = state.get("mil_tracks") or {}
        now_ts = datetime.now(timezone.utc).timestamp()
        for a in extra.get("mil", []):
            if a.get("hex"):
                pts = tracks.setdefault(a["hex"], [])
                if not pts or abs(pts[-1][0] - a["lat"]) + abs(pts[-1][1] - a["lon"]) > 0.01:
                    pts.append([a["lat"], a["lon"], now_ts])
                tracks[a["hex"]] = [pt for pt in pts if now_ts - pt[2] < 21600][-80:]
        state["mil_tracks"] = {k: v for k, v in tracks.items() if v and now_ts - v[-1][2] < 21600}
        state.pop("ukraine_front", None)
        state["gdelt_status"] = gdelt.status()
        state["errors"] = [friendly_error(e) for e in errors]
        # Histórico instrumentado: parts, inputs, frescura/stale por
        # componente e versão da fórmula (history.py). A API emagrece-o.
        entry = build_entry(datetime.now(timezone.utc), index, parts, inputs, fresh_s, stale)
        entry["coverage"] = quality["coverage"]
        append_history(state, entry)
        update_signals(datetime.now(timezone.utc), index, news, markets)
        update_forecasts(datetime.now(timezone.utc), index, news, quakes, war24, quality=quality)
        state["updated"] = datetime.now(timezone.utc).isoformat()
        # Validação de precisão/atualidade, não-fatal: fica em
        # state["validation"] e os erros graves juntam-se a errors.
        try:
            validation = validate_state(state)
            state["validation"] = validation
            for issue in validation["issues"]:
                if issue["level"] == "erro":
                    errors.append(f"Validação [{issue['domain']}]: {issue['message']}")
            state["errors"] = [friendly_error(e) for e in errors]
        except Exception as e:
            errors.append(f"Validação: {e}")
            state["errors"] = [friendly_error(e) for e in errors]
        try:
            save_cache(CACHE_FILE, state)
            record_snapshot(CACHE_FILE, state)
        except Exception:
            logger.exception("Falha ao persistir recolha")


def loop():
    try:
        with open(CACHE_FILE) as f:
            state.update(json.load(f))
    except FileNotFoundError:
        pass
    except Exception:
        logger.exception("Falha ao carregar cache")
    try:
        backfill()
    except Exception:
        logger.exception("Falha no backfill")
    while True:
        started = time.monotonic()
        try:
            collect()
        except Exception:
            logger.exception("Falha na recolha principal")
        time.sleep(max(5, COLLECT_SECONDS - (time.monotonic() - started)))
