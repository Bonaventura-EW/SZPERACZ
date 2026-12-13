# CLAUDE.md

Przewodnik po projekcie dla Claude Code. Czytaj go na początku każdej sesji,
a po każdej istotnej zmianie **aktualizuj** (patrz sekcja "Utrzymywanie tego pliku").

> **Na początku każdej sesji przeczytaj też `CHANGELOG.md`** (zwłaszcza najnowsze
> wpisy u góry), żeby być na bieżąco z ostatnimi zmianami, naprawami i decyzjami.
> CLAUDE.md zawiera tylko zwięzłe reguły — pełny kontekst zmian jest w `CHANGELOG.md`
> oraz w raportach napraw (`ROOT_CAUSE_RAPORT_*`, `NAPRAWA_*`).

---

## 1. Czym jest SZPERACZ

Autonomiczny monitor ogłoszeń **OLX.pl**. Codziennie scrapuje wybrane profile
i kategorie, śledzi liczbę ogłoszeń, ceny, odświeżenia, promocje i archiwizację,
a wyniki zapisuje do plików w repo. Brak backendu — wszystko działa na
GitHub Actions + GitHub Pages.

Pętla działania:
1. GitHub Action (cron) uruchamia scraper.
2. Scraper pobiera dane z OLX i zapisuje `data/dashboard_data.json` + `data/szperacz_olx.xlsx` + `docs/api/*.json`.
3. Action commituje te pliki z powrotem do repo.
4. Dashboard (`docs/index.html`, GitHub Pages) czyta JSON i renderuje wykresy/tabele.
5. Co poniedziałek osobny Action wysyła raport email.

Język projektu i dokumentacji: **polski**. Pisz komunikaty/commity po polsku.

---

## 2. Stos technologiczny

- Python 3.11+ (Actions używają 3.12)
- `requests` + `beautifulsoup4` + `lxml` — scraping HTML
- `curl_cffi` — **wymagany**, impersonacja TLS przeglądarki; OLX blokuje `requests` po odcisku JA3 (patrz Gotchas)
- `playwright` — **fallback** scrapingu kategorii (gdy API OLX zawiedzie); od 2026-12-12 wszystkie
  profile, także kategoria, idą przez API OLX (`api/v1/offers`) na `curl_cffi`
- `brotli` — **wymagany**, OLX zwraca `Content-Encoding: br` (patrz Gotchas)
- `openpyxl` — generowanie Excela
- `matplotlib` — wykresy w mailu
- Dashboard: czysty HTML/CSS/JS (bez frameworków, bez build-stepu)

Pełna lista: `requirements.txt`.

---

## 3. Mapa plików

### Kod główny
- `main.py` — entry point / dispatcher CLI. Komendy: `--scan`, `--email`, `--status`, `--help`.
  Setup logowania, tworzenie `data/`, generowanie `docs/api/status.json` i `history.json`,
  obsługa błędów (zapis statusu failu do API).
- `scraper.py` — silnik (~2200 linii). Najważniejsze:
  - `PROFILES` — słownik monitorowanych profili/kategorii (patrz §5).
  - `OlxSession` + `get_session()`/`get_api_session()` — warstwa HTTP na `curl_cffi` z impersonacją
    TLS, ponawianiem 429/5xx i rotacją profilu impersonacji przy 403 (patrz §7).
  - `_api_get_json()` + `OlxApiError` — pobranie strony API OLX z ponowieniem i jawnym
    błędem zamiast cichego zera, gdy odpowiedź nie jest JSON-em (patrz §7).
  - `scrape_with_playwright_all()` — główny scrape wszystkich profili (nazwa historyczna). Profile
    użytkowników ORAZ kategorie z `api_params` idą przez API OLX (`scrape_user_via_api()` /
    `scrape_category_via_api()` → wspólne `_scrape_offers_api()`); Playwright tylko dla kategorii
    bez `api_params` albo jako fallback, gdy API kategorii podniesie wyjątek.
  - `classify_api_promotion()` — rodzaj promocji z API (`promotions_applied`): `top_ad`/`homepage`
    + `promotion_days` (3/7/30), pakiet, lista produktów, `pushup_time` (patrz §7).
    `promotion_breakdown_key()` → klucz `top_ad_7d` itd. `refresh_kind()` → `auto`/`paid`/`free`.
  - `scrape_with_crosscheck()` — scrape + weryfikacja liczby wyników z nagłówkiem strony.
  - `parse_card()` / `parse_listings_from_soup()` — parsowanie kart ogłoszeń (selektor `[data-cy="l-card"]` z fallbackami).
  - `detect_promoted_status()` / `promotion_dict_to_fields()` — wykrywanie płatnych promocji.
  - `generate_dashboard_json()` — scala nowy scan ze stanem: archiwizacja, ceny, refresh, reaktywacje, promocje, daily_counts.
    Na końcu **stabilna serializacja** (sort list po `id` + `sort_keys`) → mały diff w gicie.
  - `build_price_distribution()` — rozkład cen skanu do `daily_counts[].price_distribution`:
    **stały krok `PRICE_DIST_STEP` (25 zł)**, siatka od 0, zapis rzadki (tylko niepuste kubełki),
    pełny zakres cen — próg wyświetlania (1500 zł) jest wyłącznie w dashboardzie (patrz §7).
  - `recompute_daily_refresh_reactivation()` — przelicza `refreshed_count`/`reactivated_count`
    we wszystkich wpisach `daily_counts` jako projekcję historii ogłoszeń (backfill eventów
    wykrytych z opóźnieniem; liczniki tylko podnoszone — patrz §7).
  - `append_history()` — **append-only** zapis do ledgera `data/history/daily_summary.ndjson` (1 linia/skan/profil).
    Zachowuje ochronę „count==0/błąd scrapera nie psuje danych".
  - `build_excel_from_data()` — generuje Excel z `dashboard_data.json` + ledger **na żądanie** (do `/tmp`, NIE do repo).
  - `generate_trend_full()` — pisze `docs/api/trend_full.json`: pełna historia trendu (bez limitu 90 dni) pod kluczem
    `profiles` — dla KAŻDEGO dnia (1 punkt/dzień/profil) KOMPLET metryk wykresu: `count` (z ledgera) + `median_price`,
    `promoted_count`/`promoted_percentage`, `refreshed_count`/`reactivated_count`, `added`/`removed`
    (**rekonstrukcja** z per-ogłoszeniowej historii w `dashboard_data.json`: `first_seen`/`archived_date`,
    `refresh_history`/`reactivation_history`/`promotion_history`). Dni obecne w `daily_counts` (~90 dni) biorą
    AUTORYTATYWNE wartości z `daily_counts` (brak skoku przy przełączaniu), starsze — rekonstrukcję (metryki inne niż
    `count` sięgają tylko tak wstecz, jak dane per-ogłoszeniowe; starsze dni mogą mieć 0/None). Klucz `outflow`
    (per profil, `{date,count}` = liczba ogłoszeń zarchiwizowanych danego dnia; źródło: `archived_listings.archived_date`)
    — źródło wykresu „Odpływ ofert" na `trend.html`. Cały plik = źródło przycisku „Cała historia" na wykresie trendu.
  - `update_excel()` — **legacy, niewywoływane** (stary zapis xlsx do repo; zostawione na wszelki wypadek).
  - `generate_api_json()` — pisze `docs/api/status.json` + `history.json` (retencja 30 dni).
  - `run_scan()` — orkiestracja: scrape → **filter_price_outliers** → JSON → **append_history** → API → **trend_full** (bez zapisu xlsx do repo).
  - `verify_listing_active()` — przed archiwizacją sprawdza, czy ogłoszenie naprawdę zniknęło.
  - `listing_left_category()` — czy ŻYWE ogłoszenie wyszło poza monitorowaną kategorię
    (autor zmienił miasto/kategorię). Rozstrzyga po okruszkach na stronie ogłoszenia;
    `None` = nie ustalono → NIE archiwizujemy (patrz §7).
  - `listing_hidden_from_search()` — czy ŻYWE ogłoszenie w kategorii OLX ukrył w wyszukiwarce
    (brak w wyszukiwaniu API po sprzedawcy `user_id`). `None` = nie ustalono → NIE archiwizujemy (§7).
  - `is_incomplete_scrape()` + flagi `incomplete`/`incomplete_reason` — skan z awaryjnie
    urwaną paginacją (strona bez kart ogłoszeń, timeout) jest błędem scrapera niezależnie
    od progu `HEADER_SHORTFALL_RATIO` (patrz §7).
  - `filter_price_outliers()` — odrzuca ze skanu ogłoszenia z ceną >= `PRICE_OUTLIER_MULTIPLIER` (10)
    x średnia pozostałych ogłoszeń w profilu (leave-one-out, iteracyjnie). Takie dane nigdy nie
    trafiają do `dashboard_data.json`/ledgera/API (patrz §7).
- `migrate_xlsx_to_ndjson.py` — jednorazowa, zweryfikowana migracja starego xlsx → ledger NDJSON (idempotentna).
- `email_report.py` — raport tygodniowy. `SENDER_EMAIL = slowholidays00@gmail.com`,
  `RECEIVER_EMAIL = malczarski@gmail.com`. `build_report_html()` (podsumowanie rynku, wykresy,
  top spadki cen, nowe ogłoszenia, wiersze per profil), `send_report()` (SMTP Gmail + załącznik Excel
  **generowany na żądanie** przez `build_excel_from_data()` do `/tmp`; fallback: mail bez załącznika),
  `save_preview()` → `data/email_preview.html`.

### Skrypty pomocnicze (jednorazowe naprawy/migracje danych)
- `diagnose.py` — checklist diagnostyczny (linki do Actions).
- `diag_olx_tls.py` — diagnostyka blokady OLX: sprawdza, którym klientem HTTP da się dobić
  do OLX (kontrola na `requests`, przegląd profili impersonacji `curl_cffi`, pełna powierzchnia:
  API profilu / ogłoszenie żywe / ogłoszenie martwe / kategoria). Uruchamiana workflow-em
  `diag_olx_tls.yml`; sam odczyt. **Uruchom to najpierw**, gdy skan zacznie zwracać zera.
  Ogłoszenia testowe (żywe/martwe) dobiera z `data/dashboard_data.json` — `pick_test_listings()`
  — bo zaszyte na stałe linki gniją i dają fałszywe ❌ (patrz CHANGELOG 2026-09-08).
- `autofix.py` — pusty commit reaktywujący wyłączone scheduled workflows.
- `rebuild_historical_medians.py` — odtwarza `median_price` per dzień.
- `rebuild_daily_flows.py` — przelicza `added`/`removed` w `daily_counts`.
- `rebuild_refresh_history.py` / `rebuild_refresh_dedupe.py` / `rebuild_refreshed_count.py` — naprawa danych o odświeżeniach.
- `rebuild_archive_counters.py` / `rebuild_refresh_reactivation_counts.py` — liczniki refresh/reaktywacji.
- `rebuild_refresh_daily_backfill.py` — przeliczenie `daily_counts` z historii odświeżeń/reaktywacji
  (idempotentny; uruchomiony jednorazowo 2026-07-18).
- `rebuild_incident_20260711.py` — jednorazowe czyszczenie danych po incydencie skanu częściowego 11.07.
- `rebuild_api_history_30d.py` — jednorazowe uzupełnienie `docs/api/history.json` do 30 dni
  wstecz z `scan_history` (dry-run domyślnie, zapis na `--apply`).
- `rebuild_archived_dates_20260824.py` — korekta dat archiwizacji po blokadzie TLS: odtwarza
  realną datę zniknięcia z `missed_scans` (dry-run domyślnie, zapis na `--apply`, idempotentny).
- `rebuild_daily_removed_20260824.py` — druga połowa tej samej naprawy: przenosi dzienne
  liczniki `removed` w `daily_counts` zgodnie z poprawionymi datami archiwizacji (para
  `archived_date_original` → `archived_date`), żeby wykres „Przybyło/Zniknęło" nie miał
  piku lawiny. Dry-run domyślnie, zapis na `--apply`, idempotentny.
- `rebuild_price_distribution_25.py` — jednorazowe przeliczenie historycznych `price_distribution`
  (krok dynamiczny → siatka 25 zł). Dane bierze dokładnie: wprost z drobnych kubełków albo z migawki
  `dashboard_data.json` w historii gita, weryfikowanej starym algorytmem (patrz §7). Wymaga historii gita
  ~90 dni wstecz (`git fetch --shallow-since=...`). Dry-run domyślnie, zapis na `--apply`, idempotentny.
- `rebuild_lost_rescans_20261212.py` — jednorazowa naprawa 22 dni, w których kolejny skan dnia
  z mniejszą liczbą ogłoszeń przepadł w `daily_counts` (bug `count >= wpis_dnia`, patrz §7).
  Flow odtwarzany z różnic `current_listings` między migawkami skanów w historii gita,
  `count` z ledgera; walidacja na dniach z jednym skanem (650/650 zgodnych 1:1). Ślad:
  `rescan_corrected` + `rescan_original`. Dry-run domyślnie, `--apply`, idempotentny;
  wymaga `git fetch --shallow-since=...` ~90 dni wstecz.
- `backfill_prices.py` (przestarzały) / `backfill_price_distribution.py` — uzupełnianie historii cen
  (rozkład z REKONSTRUKCJI — przybliżony, patrz §7; tylko dla wpisów bez `price_distribution`).
  > Te skrypty modyfikują `data/*.json`. Uruchamiaj świadomie, rób kopię/commit przed.

### Dane (commitowane do repo!)
- `data/dashboard_data.json` — główny plik stanu (patrz §4). Pełne dane per-ogłoszenie (current + archiwum).
- `data/history/daily_summary.ndjson` — **append-only ledger** trendu: wieczna historia `count` (1 linia/skan/profil).
- `data/archive/szperacz_olx_archiwum_*.xlsx` — **zamrożony, jednorazowy** backup całego starego xlsx (literalny snapshot per-skan).
- `data/szperacz_olx.xlsx` — **NIE commitowany** (w `.gitignore`); generowany na żądanie przez `build_excel_from_data()`.
- `docs/api/status.json`, `docs/api/history.json` — lekki API dla dashboardu/aplikacji.
- `docs/api/trend_full.json` — pełna historia per profil: `profiles` (`count`/`date`, źródło przycisku „Cała historia"
  na wykresie trendu) + `outflow` (`count`/`date` = odpływ, ile ogłoszeń zniknęło danego dnia; źródło wykresu „Odpływ ofert" na `trend.html`).
  - `status.json` — stan ostatniego scanu: globalnie `total_listings`/`added`/`removed`/`price_changes`
    oraz per profil `count`/`added`/`removed`/`crosscheck`. `added`/`removed` = przybyło/zniknęło
    (czytane ze świeżego `daily_counts`; `null` = nie policzono, nie 0).
    Pole `alerts` + status `warning` (od 2026-07-11): anomalie ostatniego scanu — `mass_removal`
    (zniknęło ≥30% i ≥10 ogłoszeń w dobę), `header_shortfall` (pobrano <50% ogłoszeń z nagłówka
    OLX), `stale_listings` (od 2026-07-19: ogłoszenia z `missed_scans >= 12`, patrz §7),
    `scrape_incomplete` (od 2026-09-12: paginacja urwała się w połowie — pole `reason`
    mówi, na której stronie i dlaczego; patrz §7) oraz `profile_empty` (od 2026-08-24: profil zwrócił 0 ogłoszeń mimo niepustego `current_listings`
    — sygnatura awarii pobierania; taki profil ma też `ok: false`). `lastScan` niesie
    `http_impersonate`/`http_impersonate_rotations` — który odcisk TLS przeszedł i ile rotacji.
    Dashboard (`index.html`) i `scans.html` pokazują je jako czerwony baner.
  - `history.json` — skany z **ostatnich 30 dni** (`API_HISTORY_DAYS`; `scans` od najstarszego,
    `recent` = 10 najnowszych, `retention_days` w pliku), z added/removed per profil. Wpisy
    z `reconstructed: true` odtworzono jednorazowo z `scan_history` (`rebuild_api_history_30d.py`)
    i nie mają `duration_seconds`/`status`/`alerts` — `scans.html` pokazuje je z czasem „—”
    i pomija w wykresie czasu skanowania.
  - Generuje `generate_api_json()` w scraper.py. Opis: `docs/api/JAK_DZIALA_API.txt`, `README.md`, `openapi.yaml`.

### Dashboard
- `docs/index.html` (~2500 linii) — SPA czytająca `dashboard_data.json`, `docs/api/*` oraz (leniwie) `trend_full.json`.
  Karty profili, wykresy (słupkowy 7/14/30 dni, liniowy z zoomem, 5 metryk),
  sortowalne tabele aktywnych/archiwalnych, tryb jasny/ciemny, przycisk ręcznego scanu (przez GitHub PAT).
  Wykres „Trend w czasie": przycisk **📅 90 dni / 🗓️ Cała historia** — pełna historia działa dla WSZYSTKICH
  metryk (Ogłoszenia, Mediana ceny, % Promowanych, Odśw./Reakt., Przybyło/Zniknęło) z `trend_full.json`; metryki
  inne niż „Ogłoszenia" bywają rzadsze dla najstarszych dni (ograniczenie danych per-ogłoszeniowych).
  Histogram „💰 Rozkład cen" (suwak dnia): słupki co `HIST_STEP` = 25 zł, oferty powyżej `HIST_MAX_PRICE`
  = 1500 zł pominięte (tylko ich liczba w kafelku „Pow. 1500 zł"), oś wspólna dla wszystkich dni profilu,
  statystyki z dolnych granic kubełków. Dni w starym formacie (krok dynamiczny) rysuje zgrubnie z notką.
  Pod kafelkami profilu pasek „🎯 Rodzaje promocji" (np. „Wyróżnienie 7 dni: 17") i „🔄 Odświeżenia
  (7 dni)" wg rodzaju (płatne / auto z pakietu / bez płatnego podbicia); badge promocji w tabeli
  pokazuje czas trwania (`🔝30d`), tooltip odświeżenia — rodzaj ostatniego odświeżenia.
  W belce linki do podstron: **Skany** (`scans.html`) i **Trend** (`trend.html`).
- `docs/scans.html` — podstrona „Historia skanów" (czas/profil, crosscheck). Czyta `docs/api/status.json` + `history.json`.
- `docs/trend.html` — podstrona „Trend w czasie" w stylu betonometr.pl. **Wykresy na czystym canvasie (bez bibliotek)**:
  - Wykres 1 „liczba ogłoszeń": area + gradient, MAX/MIN w oknie, wartość bieżąca, statystyki 1D/1M/6M/1R,
    **drag-to-zoom** (+ „Reset zoom"), hover.
  - Wykres 2 „📉 Odpływ ofert – ile znika z rynku": słupki dziennego odpływu + pomarańczowa **średnia 7-dniowa**,
    rekord (MAX), statystyki (śr./dzień, rekord, suma w oknie), hover. Czyta `trend_full.json.outflow[profil]`
    (sparse `{date,count}` rozwijane po stronie klienta do ciągłej serii dziennej z zerami).
  - Wspólny jest tylko **wybór profilu** (selektor u góry). **Zakres każdego wykresu jest niezależny** — każdy ma
    własną pionową kolumnę przełączników z boku (1M/3M/6M/1R/Całość): główny steruje `currentDays`/`zoomRange`
    (+ drag-to-zoom), odpływ steruje osobnym `outDays`. Dane: `trend_full.json` + etykiety ze `status.json`
    (`is_category` rozpoznawane po kluczu `wszystkie_pokoje`). Konwencja chrome/motywu wspólna ze `scans.html`.

### Automatyzacja (`.github/workflows/`)
- `scan.yml` — `cron: '0 7 * * *'` (LATEM/CEST = 9:00 PL). Uruchamia scraper, commituje `data/` + `docs/api/`. Wymaga `permissions: contents: write`. Ma `concurrency` (skany po kolei) i push z ponowieniem + `pull --rebase -X theirs` (od 2026-11-19; wcześniej równoległe skany wywalały się na pushu).
- `weekly_report.yml` — `cron: '30 7 * * 1'` (poniedziałki). Uruchamia `email_report.py`. Wymaga sekretu `EMAIL_PASSWORD`.
- `keep-alive.yml` — `cron: '0 3 */50 * *'`. Pusty commit co 50 dni, żeby GitHub nie wyłączył crona po 60 dniach.
- `failsafe.yml` — `cron: '0 11 * * *'`. Sprawdza, czy dzisiejszy scan się udał; jeśli nie — dispatch `scan.yml`.
- `diag_olx_tls.yml` — bez crona (ręcznie / przy zmianie `diag_olx_tls.py`). Diagnostyka blokady OLX,
  `permissions: contents: read` — nic nie commituje.

### Dokumentacja
README.md, SETUP_GUIDE.md, PROJECT_STRUCTURE.md, QUICK_REFERENCE.md, TROUBLESHOOTING.md,
ARCHIWUM_DOCUMENTATION.md, ZMIANA_CZASU_REMINDER.md, GITHUB_UPLOAD_CHECKLIST.md,
CHANGELOG.md (pełna historia zmian) + raporty napraw (NAPRAWA_*, ROOT_CAUSE_RAPORT_*).

---

## 4. Struktura `dashboard_data.json`

```
{
  "profiles": {
    "<klucz>": {
      "label", "url", "is_category",
      "current_listings": [ {
        id, title, price, price_text, url, published, refreshed,
        first_seen, last_seen, first_price, price_change, previous_price,
        is_promoted, promotion_type, promoted_days_current, promoted_sessions_count, promotion_history[],
        promotion_days?, promotion_products?[], promotion_package?, pushup_time?,   // tylko z API (od 2026-12-12)
        user_uuid?,   // UUID sprzedawcy z API (od 2026-12-13) — do listing_hidden_from_search()
        image_url, refresh_count, refresh_history[],   // refresh_history[].kind? = auto|paid|free
        reactivated, reactivation_history[], reactivation_count,
        missed_scans   // tylko gdy ogłoszenie nieobecne w skanie, ale aktywne (rotacja OLX, §7)
      } ],
      "archived_listings": [ { ...jw. + archived_date, archived_reason? } ],   // BEZ LIMITU (paginacja po stronie dashboardu)
                                                             // archived_reason = "poza kategorią" gdy ogłoszenie żyje,
                                                             // ale opuściło monitorowaną kategorię, albo
                                                             // "ukryte przez OLX" — żyje, ale nie ma go w wyszukiwarce (§7)
      "price_history": { "<id>": [ {date, old_price, new_price, change} ] },
      "daily_counts": [ {date, count, change, added, removed, new_count, median_price,
                         price_distribution, refreshed_count, reactivated_count, promoted_count,
                         promotion_breakdown, refreshed_auto_count?, refreshed_paid_count?, refreshed_free_count?,
                         removed_corrected?, removed_original?, rescan_corrected?, rescan_original?} ], // limit 90 dni; pola *_corrected/*_original = ślad ręcznej korekty
                                                             // promotion_breakdown = {"top_ad_7d": n, "homepage_7d": n, ...} (od 2026-12-12)
                                                             // price_distribution = [{from, to, count}] co 25 zł,
                                                             // tylko niepuste kubełki, rosnąco po `from` (od 2026-11-03)
      "promotion_history": { "<id>": [ {start_date, end_date, days, session_number} ] }
    }
  },
  "scan_history": [ ... ],   // limit ~90
  "last_scan": "YYYY-MM-DD HH:MM:SS",
  "metadata": { created, version }
}
```

`promotion_type` (od 2026-12-12): `top_ad | homepage | highlight | urgent` (+ `promotion_days`).
Stare wartości `premium`/`pushup` mogą zostać w archiwum i `promotion_history` — to była błędna
klasyfikacja (wygląd strony / płatne odświeżenie, nie promocja widoczności; patrz §7).

---

## 5. Monitorowane profile (`PROFILES` w scraper.py)

`wszystkie_pokoje` (kategoria), `pokojewlublinie`, `poqui`, `artymiuk`, `dawny_patron`,
`mzuri`, `villahome`, `stylowe_pokoje_ania`, `myrent`, `mat`. Profile użytkowników mają `uuid` do API OLX; kategoria ma `is_category: True`.
Dodawanie profilu: dopisz wpis do `PROFILES` (url, label, is_category, `uuid` dla profilu użytkownika)
i uruchom scan. Kafelki dashboardu (`index.html`), `scans.html` i `trend.html` czytają profile
**dynamicznie** z danych — nie trzeba ich tam dopisywać. Pamiętaj natomiast o `PROFILE_ORDER`
w `email_report.py` (profile nieobecne na tej liście są pomijane w raporcie tygodniowym)
oraz o listach profili w `docs/api/README.md` i `docs/api/JAK_DZIALA_API.txt`.

---

## 6. Najczęstsze komendy

```bash
pip install -r requirements.txt
playwright install chromium      # wymagane raz dla scrapingu

python main.py --scan            # pełny scan (najczęstsze)
python main.py --email           # wyślij raport (wymaga EMAIL_PASSWORD)
python main.py --status          # status systemu
python scraper.py                # bezpośredni scan (tak robi Action)
```

Brak testów automatycznych i lintera w repo — weryfikacja przez `--scan`/`--status` i podgląd danych.

---

## 7. Gotchas / wiedza krytyczna (uczyć się na błędach z raportów)

- **Brotli jest obowiązkowy.** OLX zwraca `Content-Encoding: br`. Bez pakietu `brotli`
  `resp.text` to binarne śmieci → 0 ogłoszeń dla wszystkich profili. Nie usuwaj z requirements.
- **OLX blokuje po ODCISKU TLS (JA3) — `requests` dostaje 403 na wszystko (od 2026-08-12).**
  Warstwa HTTP do OLX to `curl_cffi` z impersonacją TLS przeglądarki (`OlxSession`), NIE `requests`.
  Blokada nie jest po nagłówkach ani po IP: przy tym samym IP egress `requests` z pełnym zestawem
  nagłówków przeglądarki i `httpx` z HTTP/2 dostają 403 na każdy adres olx.pl, a `curl_cffi`
  z `impersonate` dostaje 200. Potwierdzone na runnerze Actions — wszystkie 12 sprawdzonych profili
  impersonacji przechodzi, więc reputacja IP Azure nie jest czynnikiem. NIE wracaj do `requests`
  i NIE dokładaj własnego User-Agenta do `OlxSession`: `curl_cffi` ustawia nagłówki spójne
  z podszywaną przeglądarką, a np. Chrome'owy UA przy TLS Safari to sama w sobie niespójność,
  której szukają WAF-y. Przy 403 `OlxSession` rotuje profil impersonacji, a gdy padną wszystkie —
  **podnosi wyjątek zamiast zwrócić 403**; cicha 403 była właśnie tym, co przez 13 skanów udawało
  „profil ma 0 ogłoszeń". Gdy skany znów zaczną zwracać zera: `python diag_olx_tls.py`.
- **„2xx bez JSON-a" z API OLX to awaria pobierania, NIE pusty profil (od 2026-09-08).**
  Rotacja odcisku w `OlxSession` reaguje wyłącznie na 403, więc odpowiedź z kodem < 400
  i ciałem, które nie jest JSON-em, przechodzi przez nią bez reakcji — a `header_count`
  zostaje `None`, przez co crosscheck raportuje `PASS (scraped=0, header=None)`. Stary
  `except: break` w `scrape_user_via_api()` zamieniał to w „profil ma 0 ogłoszeń" dla
  9 profili naraz (incydent 2026-09-08, ~24-minutowa czkawka OLX = utracona doba danych).
  Teraz robi to `_api_get_json()`: loguje status/typ/kodowanie/początek ciała, ponawia
  `API_JSON_ATTEMPTS` (3) razy — **każde ponowienie po `OlxSession.reset_connections()`**,
  bo wszystkie profile dzielą jedną sesję z `get_api_session()` i zatrute połączenie
  z puli oddałoby ten sam błąd (sygnatura: seria odpowiedzi w ~7 ms, szybciej niż
  round-trip do OLX) — a na koniec podnosi `OlxApiError`. Wyjątek leci na dowolnej
  stronie, także drugiej i dalszych: wynik częściowy to zaniżony `count` przy poprawnie
  wyglądającym crosschecku, czyli sygnatura skanu częściowego z 2026-07-11. Nie wracaj
  do zwracania `count=0` z tej ścieżki.
- **Awaria warstwy HTTP uderza w DWA miejsca naraz — pamiętaj o archiwizacji.** Blokada 403 nie
  tylko wyzerowała 9 profili (`scrape_user_via_api`), ale też zatrzymała archiwizację: 403 to dla
  `verify_listing_active()` „status != 200" → fail-safe „zakładam aktywne" → `removed=0` przez
  13 dni i 351 martwych ogłoszeń wiszących w `current_listings`. Sprawdzając awarię pobierania,
  sprawdź ZAWSZE oba objawy — `count` profili ORAZ czy cokolwiek trafia do archiwum.
- **Nigdy nie nadpisuj danych przy count == 0.** Gdy scan zwróci 0 ogłoszeń (oznaka błędu/blokady),
  kod NIE archiwizuje i NIE nadpisuje `current_listings` — stare dane zostają. Zachowaj tę ochronę
  przy zmianach w `generate_dashboard_json()`.
- **Zmiana czasu = ręczna zmiana crona w `scan.yml`** (cel: 9:00 czasu PL przez cały rok):
  - czas letni (CEST, ~ostatnia niedziela marca): `cron: '0 7 * * *'`  ← **obecnie aktywne**
  - czas zimowy (CET, ~ostatnia niedziela października): `cron: '0 8 * * *'`
  Szczegóły w `ZMIANA_CZASU_REMINDER.md`.
- **GitHub Actions bywa opóźniony** (scany realnie lecą ~11:00 UTC mimo crona 7:00). `failsafe.yml`
  i `keep-alive.yml` to zabezpieczenia — nie usuwaj ich.
- **Dane są w gicie.** `data/*` i `docs/api/*` są commitowane. Przy ręcznych naprawach danych
  najpierw commit/backup — git history to jedyny backup.
- **Retencja ≠ okno scrapingu.** Scraper pobiera WSZYSTKIE ogłoszenia obecne na OLX *teraz* (bez okna
  czasowego). Przycinane są tylko agregaty: `daily_counts[-90:]` (scraper.py:1949) i `scan_history[-90:]`
  (scraper.py:2298) → wykresy trendów obejmują ~90 dni (w dashboardzie + `daily_counts`). Pełną historię `count`
  trzyma natomiast ledger `data/history/daily_summary.ndjson` (bez limitu) → przycisk „Cała historia". `current_listings`,
  `archived_listings` (nieograniczone!) oraz `price_history`/`refresh_history`/`promotion_history` rosną BEZ limitu →
  `dashboard_data.json` puchnie latami (główne źródło rozrostu repo po odpięciu binarnego `xlsx`).
- **Archiwizacja po znikinięciu** weryfikowana przez `verify_listing_active()` (false positives przy blokadach OLX).
- **`verify_listing_active()`: fraz nieaktywności szukaj TYLKO w widocznym tekście strony
  (od 2026-07-19).** Frazy dopasowywane są do `BeautifulSoup(...).get_text()`, NIE do surowego
  HTML-a — w blobie `__PRERENDERED_STATE__` komunikaty szablonu siedzą też na aktywnych stronach.
  NIE dodawaj do `INACTIVE_PHRASES` krótkich/ogólnych ciągów (usunięty literał `"404"` łapał ID
  i hashe aktywnych ogłoszeń → fałszywa archiwizacja; status 404 sprawdza `resp.status_code`).
  Gdy fraza przestanie pasować (OLX zmieni komunikat), martwe ogłoszenia wiszą w `current_listings`
  z rosnącym `missed_scans` — łapie to alert `stale_listings` (`missed_scans >= 12`,
  STALE_MISSED_SCANS_MIN) w `status.json`. Próg podniesiono z 5 na 12 (2026-07-22): przy 5 sama
  rotacja wyników OLX (żywe ogłoszenie chwilowo poza wynikami, verify=aktywne) generowała fałszywe
  alarmy prawie codziennie; dopiero ~2 tyg. nieobecności to realny sygnał. Alert niesie też pole
  `stale_items` (do 10 podejrzanych ogłoszeń: id/url/title/missed_scans) — do ręcznego sprawdzenia.
  Celowo BEZ auto-archiwizacji po N skanach (zasada „nie kasuj przy wątpliwości").
  Między weryfikacyjnymi GET-ami jest pauza 0,7 s.
  UWAGA (2026-08-24): `stale_listings` jest sygnałem POWOLNYM — przy progu 12 odpala dopiero
  po ~2 tygodniach awarii. Szybsza sygnatura tej samej klasy problemu to `removed == 0`
  utrzymujące się kilka dni z rzędu przy niezerowym `added` — zerowa archiwizacja przy żywym
  napływie ogłoszeń nie zdarza się naturalnie.
- **„Ile zniknęło dnia D" jest w danych DWA razy — korekta musi objąć obie kopie
  (2026-08-26).** `archived_listings[].archived_date` zasila wykres „Odpływ ofert"
  (`trend.html`), a `daily_counts[].removed` wykres „Przybyło/Zniknęło" (`index.html`,
  też widok „Cała historia" — `trend_full.json` bierze dla tych dni wartości autorytatywne
  z `daily_counts`). Po blokadzie TLS poprawiono tylko `archived_date`, więc odpływ wyglądał
  normalnie, a Przybyło/Zniknęło dalej pokazywało pik **362** z 24.08 i zera przez 12 dni
  wcześniej (naprawa: `rebuild_daily_removed_20260824.py`). Robiąc korektę danych po awarii,
  sprawdź OBA wykresy, nie jeden.
  Przenoś różnicowo (`archived_date_original` → `archived_date`), NIE przeliczaj `removed`
  jako „liczba ogłoszeń z `archived_date == D`": ogłoszenie zarchiwizowane i później
  reaktywowane wraca do `current_listings` i znika z archiwum, więc czysta projekcja
  zaniżyłaby stare dni. Nie ma też auto-backdatingu w scraperze i nie dodawaj go: poza
  awarią weryfikacji `missed_scans > 0` znaczy „sprawdzone, żyje" — cofanie takiej
  archiwizacji wstecz fałszowałoby normalne dni.
- **HTTP 410 (Gone) = ogłoszenie usunięte — tak samo jak 404 (od 2026-07-24).**
  OLX zwraca dla zdjętych/wygasłych ofert status **410**, nie 404. `verify_listing_active()`
  sprawdza `resp.status_code in (404, 410)` → `False` (nieaktywne). NIE cofaj tego do samego 404:
  strona 410 ma tylko generyczny placeholder (żadna `INACTIVE_PHRASES` nie pasuje), więc status
  HTTP jest jedynym sygnałem — przy obsłudze wyłącznie 404 martwe ogłoszenia (410) wisiały w
  `current_listings` w nieskończoność z rosnącym `missed_scans` i nigdy nie trafiały do archiwum
  (incydent `stylowe_pokoje_ania` 2026-07-24: 5 ogłoszeń „zniknęło" z kafelka, ale nie z archiwum;
  naprawa danych `rebuild_stylowe_410_20260724.py`). Inne statusy != 200 wciąż = aktywne (fail-safe).
- **Skan częściowy (scraped ≪ header) = błąd scrapera (od 2026-07-11).** Incydent: poranny skan
  11.07 pobrał 50 z 650 ogłoszeń `wszystkie_pokoje` (crosscheck `best_of_two` to przepuszczał!)
  i zarchiwizował 595 istniejących ogłoszeń (`verify_listing_active()` też dała false positives).
  Naprawa: `is_header_shortfall()` — skan z `count < 50% header_count` (HEADER_SHORTFALL_RATIO)
  jest traktowany jak błąd scrapera: bez archiwizacji, bez nadpisania `current_listings`, bez
  wpisu do ledgera, profil `ok:false` w API. Dodatkowo `generate_api_json()` emituje `alerts`
  (+ status `warning`) przy masowym zniknięciu ogłoszeń (`mass_removal`). Nie osłabiaj tej ochrony.
  Skutki uboczne incydentu w danych wyczyszczono skryptem `rebuild_incident_20260711.py`
  (patrz CHANGELOG 2026-07-11); ledger celowo nietknięty (append-only).
- **Strona paginacji bez kart ogłoszeń to AWARIA POBIERANIA, nie koniec wyników
  (od 2026-09-12).** OLX pod obciążeniem oddaje kolejną stronę kategorii wolno i bez
  `[data-cy="l-card"]` (throttling headless Chromium — im dłużej trwa sesja przeglądarki,
  tym wcześniej to przychodzi). `_scrape_one_profile_playwright()` robiło wtedy `break`
  i zwracało uzbierane ogłoszenia jak normalny wynik: 612 z 883 (skan 08:47) i 141 z 879
  (skan 11:21). Teraz każda strona ma `PAGE_LOAD_ATTEMPTS = 3` ponowienia (nawigacja
  i oczekiwanie na karty w jednej pętli), a awaryjne wyjście z paginacji ustawia
  `incomplete`/`incomplete_reason` w wyniku. NIE wracaj do cichego `break` — koniec
  wyników sygnalizuje BRAK linku „następna strona", nie brak kart.
- **Próg `HEADER_SHORTFALL_RATIO` (50%) nie wystarcza — urwana paginacja daje dowolny
  procent (od 2026-09-12).** Skan 612/883 to 69%, więc ochrona z 2026-07-11 go przepuściła
  i wbił fałszywy dołek -267 w oba wykresy trendu (`daily_counts` ORAZ ledger — pamiętaj,
  że „ile ogłoszeń dnia D" też jest w danych dwa razy). Dlatego obok `is_header_shortfall()`
  stoi `is_incomplete_scrape()` — ochrona zerojedynkowa, wpięta w te same trzy miejsca
  (`append_history`, `generate_dashboard_json`, `generate_api_json`). Dodając nową ścieżkę
  scrapingu, ustaw w wyniku `incomplete` przy każdym awaryjnym przerwaniu; samego progu
  procentowego nie obniżaj (nagłówek OLX bywa zawyżony — 30% fałszywych alarmów wróci).
  Dzień zapisany takim skanem naprawia się sam, jeśli tego samego dnia przejdzie poprawny
  skan (`failsafe.yml`) — tak było 2026-09-12. Jeśli nie przejdzie, korektę rób wzorcem
  z 2026-08-26: OBIE kopie („ile ogłoszeń dnia D" jest w `daily_counts` i w ledgerze),
  ledger wyłącznie przez dopisanie rekordu z późniejszym `time`.
- **Rotacja wyników OLX: ogłoszenia nieobecne w skanie, ale aktywne, są ZACHOWYWANE
  (naprawione 2026-07-18).** Gdy ogłoszenia nie ma w skanie, a `verify_listing_active()`
  potwierdzi, że istnieje, zostaje ono w `current_listings` z licznikiem `missed_scans`
  (rośnie co pominięty skan, znika przy powrocie do skanu) i NIE liczy się jako `removed`.
  Weryfikacja odbywa się PRZED policzeniem flow (`added`/`removed`) — nie przenoś jej z
  powrotem do pętli archiwizacji, bo `removed` znów będzie zawyżone. Wcześniej takie
  ogłoszenia znikały z danych bez śladu i wracały jako "nowe" z wyzerowaną historią
  (tak incydent 11.07 zgubił 11 ogłoszeń). Skutek uboczny: `current_listings` może być
  liczniejsze niż `count` ze skanu (`count` = wynik skanu, wykresy trendu bez zmian).
- **„Żywe" ≠ „nasze": ogłoszenie może wyjść poza monitorowaną kategorię (od 2026-09-13).**
  `verify_listing_active()` odpowiada tylko na pytanie „czy strona żyje". Autor może
  przeredagować ogłoszenie i zmienić miasto lub kategorię — strona dalej działa (HTTP 200,
  żadna `INACTIVE_PHRASES` nie pasuje), ale ogłoszenie NIGDY nie wróci do wyników. Przy
  samej weryfikacji „żyje" wisiało takie w `current_listings` w nieskończoność z rosnącym
  `missed_scans`, zawyżając stan profilu i odpalając co dzień fałszywy alert
  `stale_listings` (1c3kw4 „pokój dla studentki" przeniósł się z Lublina do Chełma
  i wisiał 16 skanów; dwa kolejne trafiły do `stancje-pokoje/szerokie`).
  Teraz po `CATEGORY_EXIT_CHECK_MISSED_SCANS` (3) nieobecnościach pytamy dodatkowo
  `listing_left_category()`: bierze okruszki (`[data-testid="breadcrumbs"] a[href]`)
  ze strony ogłoszenia i sprawdza, czy jest wśród nich ścieżka monitorowanej kategorii
  (`/nieruchomosci/stancje-pokoje/lublin`). Brak → archiwizacja z
  `archived_reason: "poza kategorią"` i zaliczenie do `removed` (dla monitorowanego
  rynku ogłoszenie faktycznie zniknęło).
  **Fail-safe jak wszędzie w tym projekcie:** funkcja zwraca `None` (brak okruszków,
  błąd sieci, zmiana HTML-a OLX) i wtedy NIE archiwizujemy — archiwizuje tylko twarde
  `True`. Sprawdzenie dotyczy WYŁĄCZNIE profili `is_category` (przy profilu użytkownika
  monitorujemy sprzedawcę, nie kategorię) i tylko ogłoszeń już nieobecnych od kilku
  skanów, więc kosztuje kilka GET-ów na skan. Przy progu 3 (nie 12) zwykła rotacja
  wyników OLX zdąży minąć, a „przeprowadzka" nie zdąży zafałszować stanu profilu.
  Zweryfikowane na żywych danych: 20/20 ogłoszeń OBECNYCH w wynikach Lublina daje
  `False` (także te z dzielnic, np. Czuby) — zero fałszywych archiwizacji.
- **„Żywe i w kategorii" ≠ „widoczne": OLX potrafi ukryć ogłoszenie w wyszukiwarce (od 2026-12-13).**
  Incydent `1doB1Q`: strona działa (`isActive: true`, okruszki Lublin), ale od 24 skanów brak
  w wynikach i alert `stale_listings` przy KAŻDYM skanie (status „anomalia" od 7.12). Wyszukiwanie
  API po sprzedawcy (`user_id`) zwracało 0 ogłoszeń — OLX ukrył konto/ogłoszenie (moderacja;
  powodu nie da się ustalić z zewnątrz). Teraz po `CATEGORY_EXIT_CHECK_MISSED_SCANS` nieobecnościach,
  gdy `listing_left_category()` = False, pytamy `listing_hidden_from_search()`: brak ogłoszenia
  w wyszukiwaniu po sprzedawcy → archiwizacja z `archived_reason: "ukryte przez OLX"` (liczy się
  do `removed`). Kontrola: 30/30 ogłoszeń obecnych w wynikach kategorii jest też w wyszukiwaniu
  po sprzedawcy + 8/8 przy odczycie UUID ze strony — zero fałszywych archiwizacji. UUID sprzedawcy:
  `user_uuid` z API, dla starych rekordów ze strony ogłoszenia (dokładnie 1 kandydat, inaczej None).
  Fail-safe: błąd/niepełny wynik/brak UUID → `None` → NIE archiwizujemy.
- **Kolejny skan tego samego dnia ZAWSZE aktualizuje wpis `daily_counts` (od 2026-12-12).**
  Był warunek `count >= today_entry["count"]`: drugi skan z mniejszą liczbą ogłoszeń nie
  zapisywał nic — także `added`/`removed` — a następny skan porównywał już z nowym stanem
  i dawał 0/0 (22 dni z utraconymi danymi w 90 dniach). Przy opóźnionym cronie GitHuba
  (§3 failsafe) dwa skany dziennie to norma. Nie przywracaj tego warunku: przed skanem
  częściowym chroni `is_scraper_error` (shortfall/incomplete), nie porównanie liczb.
- **Kategoria przez API OLX, nie przez stronę (od 2026-12-12).** `api/v1/offers?category_id=11&city_id=10119`
  zwraca ten sam zbiór co strona kategorii (test: 394/394 vs 392/394 z Playwrighta, ceny 1:1) w ~10 s
  zamiast ~80 s. **API wstawia ogłoszenia promowane na KAŻDĄ stronę wyników** — surowe wiersze mają
  duplikaty (426 wierszy = 391 ogłoszeń), więc koniec paginacji i liczba ogłoszeń liczone są po
  unikalnych ID (`_scrape_offers_api`). Nie wracaj do `len(all_ads) >= total` — przy duplikatach
  urywa paginację za wcześnie. Brak >3% vs `total_elements` po dwóch próbach = `incomplete`.
- **Promocja ≠ płatny wygląd strony ≠ płatne odświeżenie (od 2026-12-12).** W API OLX:
  `promotions_applied` = kupione produkty z czasem trwania (`topad3/7/30`, `homepage7`,
  `pushup`, `pushup_automatic`, `ad_page_customized`). Promocja widoczności to tylko `topad*`
  (`top_ad`) i `homepage*` (+ rzadkie `highlighted`/`urgent`). Flaga `premium_ad_page`
  (= `ad_page_customized`) to SAM wygląd strony — stare mapowanie liczyło ją jako „premium"
  i zawyżało % promowanych (mzuri: 72/73 „promowanych", faktycznie 0). `pushup`/`pushup_automatic`
  to płatne ODŚWIEŻENIA → `refresh_history[].kind` (`paid`/`auto`), reszta odświeżeń = `free`
  (głównie przedłużenie ogłoszenia: `valid_to = odświeżenie + 30 dni`). Rodzaj ustalamy po
  `pushup_time` (data ostatniego płatnego podbicia) == data odświeżenia.
  `last_refresh_time` w API jest ZAWSZE (dla nieodświeżanego = czas utworzenia / edycji kilka
  minut później) — `refreshed` ustawiamy tylko gdy różni się od utworzenia o ≥ 1 h.
  Przejście z kart Playwrighta na API nie generuje eventów odświeżeń wstecz (karta pokazywała
  datę odświeżenia tylko częściowo) — liczone są tylko odświeżenia od poprzedniego skanu.
  API nie podaje daty startu/końca promocji: sesje dalej wykrywa `promotion_history` po
  zniknięciu produktu między skanami; zmiana produktu (np. topad7 → topad30) = nowa sesja.
- **Excel NIE jest w repo.** Od 2026-05-31 `szperacz_olx.xlsx` jest w `.gitignore` i generowany na żądanie
  (`build_excel_from_data()`), bo binarny xlsx commitowany co scan rozdymał `.git`. Wieczny zapis trendu to
  append-only ledger `data/history/daily_summary.ndjson` (NIGDY nie przepisuj — tylko dopisuj). Literalny snapshot
  starej historii jest zamrożony w `data/archive/`. Nie przywracaj commitowania xlsx.
- **Email**: `EMAIL_PASSWORD` to 16-znakowy Gmail App Password (nie hasło konta), w GitHub Secrets.
- **Filtr outlierów cenowych (od 2026-07-01).** `filter_price_outliers()` w `run_scan()` odrzuca ze
  skanu ogłoszenia z ceną >= 10x średnia (leave-one-out) reszty ogłoszeń w profilu. Średnia MUSI
  liczyć się bez ceny sprawdzanego ogłoszenia, inaczej sam outlier zawyża własny punkt odniesienia
  i nigdy nie przekroczy progu. Wymaga min. 3 wycenionych ogłoszeń w profilu. Działa tylko na nowe
  skany — nie czyści retroaktywnie już zapisanych danych (wykryty jednorazowo błędny rekord
  usunięto ręcznie, patrz CHANGELOG 2026-07-01).
- **Dzienne liczniki odświeżeń/reaktywacji = projekcja historii, tylko w górę (od 2026-07-18).**
  Odświeżenie po porannej godzinie skanu jest wykrywane dopiero nazajutrz z wczorajszą datą
  `refreshed_at` — dlatego `recompute_daily_refresh_reactivation()` przelicza po każdym skanie
  całe `daily_counts` z `refresh_history`/`reactivation_history` (backfill wstecz). Liczniki są
  wyłącznie PODNOSZONE (max), nigdy zmniejszane — bug cichego gubienia ogłoszeń (wyżej) potrafi
  skasować historię i czysta projekcja wyzerowałaby prawdziwe stare dni. Event odświeżenia liczy
  też przejście `None → data`, a data `refreshed` jest chroniona przed regresją do `None`
  (jak `published`). Nie wracaj do liczenia „tylko eventy z refreshed_at == dzisiaj".
- **Rozkład cen: krok 25 zł w danych, próg 1500 zł TYLKO w dashboardzie (od 2026-11-03).**
  `build_price_distribution()` zapisuje kubełki co `PRICE_DIST_STEP` (25) zł od zera, rzadko (bez
  zerowych) i w pełnym zakresie cen. Odcięcie ofert > 1500 zł robi `docs/index.html`
  (`HIST_MAX_PRICE`) — nie przenoś go do scrapera, bo zmiana progu wymagałaby wtedy przeliczania
  historii. Uwaga: dla profili użytkowników próg ucina sporo (mzuri ma ~3/4 ofert > 1500 zł —
  całe mieszkania), co widać w kafelku „Pow. 1500 zł".
- **Historia gita = dokładne migawki danych skanu dnia D (2026-11-03).** Każdy skan commituje
  `dashboard_data.json`, więc `git show <commit skanu>:data/dashboard_data.json` daje
  `current_listings` z tego dnia — ogłoszenia bez `missed_scans` to dokładnie lista ze skanu.
  To właściwe źródło do przeliczania per-dniowych agregatów wstecz (tak przeliczono rozkłady
  cen; weryfikacja: stary algorytm na cenach z migawki odtworzył 623/623 zapisanych rozkładów 1:1).
  NIE używaj do tego rekonstrukcji z `first_seen`/`archived_date` (`backfill_price_distribution.py`)
  — myli się o 10–30% liczby ogłoszeń dnia (reaktywacje, rotacja wyników). Checkout w Actions
  i sesje Claude są płytkie: najpierw `git fetch --shallow-since=<data> origin main`.
- **`parse_price()` i ceny z groszami.** Cena z przecinkiem dziesiętnym (np. `"1 260,65 zł"`) NIE
  może trafić do `re.sub(r"[^\d]", ...)` przed odcięciem części po `.`/`,` — inaczej przecinek
  znika, a grosze doklejają się do złotówek (`"1260,65"` → `126065`, 10x realna cena). Zawsze
  najpierw `re.split(r"[.,]", ...)[0]`, dopiero potem usuwaj resztę niecyfrowych znaków.

---

## 8. Konwencje pracy w tym repo

- Gałąź robocza tej sesji: `claude/sharp-brahmagupta-t2fitt`. Commituj i pushuj tam.
- Commity i komunikaty po polsku, w stylu istniejącej historii.
- Nie dodawaj PR bez wyraźnej prośby.
- **Po skończonych zmianach pytaj, czy zmergować je do `main`** (sam nie pushuj do `main` ani nie otwieraj PR bez zgody).
- Edytuj istniejące pliki; nie twórz nowej dokumentacji bez potrzeby.

---

## 9. Utrzymywanie tego pliku (WAŻNE)

Ten plik ma odzwierciedlać **aktualny stan projektu**. Po każdej istotnej zmianie zaktualizuj
odpowiednią sekcję CLAUDE.md w tym samym commicie co zmianę kodu. W szczególności:

- Zmiana `cron` w workflow → zaktualizuj §3 i §7.
- Dodanie/usunięcie profilu → §5.
- Nowe pole w `dashboard_data.json` → §4.
- Nowa zależność / zmiana w pipeline → §2, §3.
- Nowy "gotcha" wykryty podczas debugowania → dopisz do §7 (to nasza pamięć instytucjonalna).

Dłuższe historie napraw zapisuj w `CHANGELOG.md` lub osobnym raporcie (jak `ROOT_CAUSE_RAPORT_*`),
a w CLAUDE.md zostaw tylko zwięzły wniosek/regułę. Cel: czytając sam ten plik, można zrozumieć
i bezpiecznie zmieniać projekt.

**Na start sesji:** przeczytaj CLAUDE.md **oraz** najnowsze wpisy w `CHANGELOG.md`,
żeby znać ostatnie zmiany i nie cofnąć cudzych napraw. Każdą istotną zmianę dopisuj
do `CHANGELOG.md` (najnowsze na górze) w tym samym commicie co kod.

## Propagacja zmian między repo-braćmi

To repo jest częścią rodziny podobnych projektów i czasem warto przenieść nasze
ulepszenia do rodzeństwa. Dlatego kiedy skończysz istotną zmianę — nową funkcję,
refactor, poprawę wydajności albo dostępności, ważną aktualizację zależności —
zostaw krótką notatkę dla repo-braci: co i dlaczego zmieniłeś. Zapisz ją w
`.propagation/changes/` według wzoru z `_TEMPLATE.md` i zacommituj razem ze
zmianą. Pomijaj to przy drobiazgach: literówkach, formatowaniu, rzeczach
istotnych tylko u nas.

Oceniaj uczciwie, na ile zmiana jest przenośna (pole `generality`). Jeśli coś
jest celowo lokalne i ma nas ODRÓŻNIAĆ od braci — tak to oznacz i dopisz dlaczego.
Rozjazd między projektami bywa zamierzony i system ma go szanować, nie zasypywać.

Plików `.propagation/decisions.jsonl` i `.propagation/state/` nie ruszaj ręcznie —
zarządzają nimi automatyczne przebiegi w tle.
