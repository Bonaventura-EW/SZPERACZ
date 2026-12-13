---
id: 2026-12-13-hidden-from-search-archiving
repo: Bonaventura-EW/SZPERACZ
family: scrapery-olx
date: 2026-12-13
category: bugfix
what: Ogłoszenie, którego strona działa, ale którego OLX nie pokazuje w wyszukiwarce (brak w wyszukiwaniu API po sprzedawcy), jest archiwizowane z powodem „ukryte przez OLX".
why: Takie ogłoszenie wisiało w stanie bieżącym w nieskończoność i codziennie odpalało alert o „zawieszonych" ogłoszeniach (status „anomalia" przy każdym skanie), bo test „strona żyje" i test „jest w kategorii" oba przechodziły.
how: Dla ogłoszeń nieobecnych od kilku skanów, po sprawdzeniu żywotności i kategorii, pobieramy `api/v1/offers?user_id=<uuid sprzedawcy>`; brak ogłoszenia = ukryte. UUID z danych API (`user.uuid`) albo ze strony ogłoszenia. Każda niepewność (błąd, wynik niepełny, brak UUID) = nie archiwizujemy.
surface: scraper.py (listing_hidden_from_search, _parse_ads_json, generate_dashboard_json)
generality: family
propagate: yes
commit: (uzupełnić po merge'u)
---

Kontrola przed wdrożeniem: 30/30 ogłoszeń widocznych w wynikach kategorii jest też w wyszukiwaniu
po sprzedawcy — brak tam to wiarygodny sygnał ukrycia, nie artefakt API.
