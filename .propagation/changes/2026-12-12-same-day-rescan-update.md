---
id: 2026-12-12-same-day-rescan-update
repo: Bonaventura-EW/SZPERACZ
family: scrapery-olx
date: 2026-12-12
category: bugfix
what: Kolejny skan tego samego dnia zawsze aktualizuje dzienny wpis (liczba + przybyło/zniknęło), także gdy znalazł mniej ogłoszeń niż poprzedni.
why: Warunek `count >= wpis_dnia.count` porzucał cały wpis drugiego skanu z mniejszą liczbą ogłoszeń; jego przybyło/zniknęło przepadało, a następny skan pokazywał 0/0 (22 dni z utraconymi danymi w 90 dniach). Przy opóźnionym cronie GitHub Actions dwa skany dziennie stały się normą.
how: Usunięty warunek; wpis dnia = stan ostatniego skanu, flow sumowany. Ochronę przed skanem częściowym zapewnia osobna flaga błędu scrapera (niedobór względem nagłówka / urwana paginacja), nie porównanie liczb.
surface: scraper.py (generate_dashboard_json)
generality: family
propagate: yes
commit: (uzupełnić po merge'u)
---
