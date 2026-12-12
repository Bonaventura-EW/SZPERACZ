---
id: 2026-12-12-category-api-promotion-kinds
repo: Bonaventura-EW/SZPERACZ
family: scrapery-olx
date: 2026-12-12
category: feature
what: Strona kategorii OLX skanowana przez API `api/v1/offers` zamiast Playwrighta, z podziałem promocji na rodzaje i czas trwania oraz odświeżeń na płatne/automatyczne/darmowe.
why: Playwright był wolny (~80 s), gubił 1–2 ogłoszenia na skan i bywał dławiony; stare mapowanie promocji brało płatny wygląd strony (`premium_ad_page`) i płatne odświeżenie (`pushup`) za promocję, co zawyżało % promowanych (u jednego sprzedawcy 72/73 zamiast 0).
how: `api/v1/offers?category_id=..&city_id=..` z dedupem po ID (API powtarza ogłoszenia promowane na każdej stronie, więc warunek końca paginacji liczy unikalne ID). Rodzaj promocji z `promotions_applied` (`topadN` → top_ad N dni, `homepageN`), płatne odświeżenie rozpoznane po `pushup_time` równym dacie odświeżenia (`pushup_automatic` → auto). Playwright zostaje fallbackiem; migracja nie tworzy eventów odświeżeń wstecz.
surface: scraper.py (PROFILES, _scrape_offers_api, scrape_category_via_api, classify_api_promotion, refresh_kind, _parse_ads_json, generate_dashboard_json, recompute_daily_refresh_reactivation), docs/index.html
generality: family
propagate: yes
commit: (uzupełnić po merge'u)
---

# Kontekst

Weryfikacja: dwa równoległe przebiegi Playwright vs API (Lublin, stancje-pokoje): API 394/394
w 4–9 s, Playwright 392/394 w ~80 s, ceny i tytuły 1:1. Id kategorii/miasta odczytasz z dowolnego
ogłoszenia w API (`category.id`, `location.city.id`).

Pułapki: `last_refresh_time` jest zawsze (dla nieodświeżanego ≈ czas utworzenia — traktuj jak brak
odświeżenia, jeśli różnica < 1 h); API nie podaje daty startu/końca promocji, tylko produkt;
`ad_page_customized` to NIE promocja widoczności. Przy przejściu z HTML na API spodziewaj się
skoku w % promowanych — oznacz go jako zmianę metody.
