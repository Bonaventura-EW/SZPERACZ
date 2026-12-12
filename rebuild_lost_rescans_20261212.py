#!/usr/bin/env python3
"""
Jednorazowa naprawa dni, w których drugi (lub kolejny) skan dnia przepadł
w `daily_counts` — patrz CHANGELOG 2026-12-12 i §7 CLAUDE.md.

Kontekst: do 2026-12-12 `generate_dashboard_json()` aktualizował dzisiejszy wpis
`daily_counts` tylko gdy `count >= today_entry["count"]`. Skan dnia z mniejszą liczbą
ogłoszeń nie zapisywał NIC — ani `count`, ani `added`/`removed`, ani promocji/rozkładu
cen — choć `current_listings` i archiwum aktualizował normalnie. Kolejny skan porównywał
się już z nowym stanem, więc te ruchy znikały z wykresów na zawsze.

Źródło prawdy: historia gita. Każdy skan commituje `data/dashboard_data.json`, więc
różnica `current_listings` między migawką skanu a migawką poprzedniego skanu to dokładnie
flow tego skanu (CLAUDE.md §7 „Historia gita = dokładne migawki"):

    added   = ID w current(skan) − ID w current(poprzedni)
    removed = ID w current(poprzedni) − ID w current(skan)

To ta sama definicja co w scraperze: reaktywacje są `added`, ogłoszenia zachowane
z `missed_scans` (rotacja OLX) zostają w current i nie są `removed`, skan z błędem
nie zmienia current → 0/0 i nie zmienia wpisu dnia.

Skrypt:
  1. odtwarza dla każdego (profil, dzień) sumę flow wszystkich skanów dnia oraz stan
     ostatniego skanu dnia (count, promocje, rozkład cen),
  2. WALIDUJE metodę na dniach z jednym skanem (tych bug nie dotyczył — odtworzenie musi
     dać dokładnie zapisane added/removed/count),
  3. naprawia TYLKO dni, w których któryś skan przepadł: ostatni skan dnia nie trafił
     do wpisu (`timestamp` wpisu ≠ czas ostatniego skanu dnia).

Naprawiane pola wpisu dnia D: count, added, removed, timestamp, promoted_count,
promoted_percentage, promotion_breakdown, price_distribution (z migawki ostatniego
skanu dnia) oraz `change` dnia D i D+1. Ślad: `rescan_corrected: true` +
`rescan_original: {count, added, removed}`. `median_price` zostaje (mediana nowych
ogłoszeń skanu, który się zapisał — dalej prawdziwa liczba). Ledger
(`daily_summary.ndjson`) jest poprawny — zapisywał każdy skan — i NIE jest ruszany.

Wymaga historii gita od ~90 dni wstecz (checkout w Actions i sesjach Claude jest płytki):
    git fetch --shallow-since=<najstarszy dzień daily_counts - 3 dni> origin main

Użycie (na świeżym main — plik danych zmienia się przy każdym skanie):
    python rebuild_lost_rescans_20261212.py           # dry-run: walidacja + raport
    python rebuild_lost_rescans_20261212.py --apply   # zapis + przeliczenie trend_full.json

Idempotentny: po naprawie `timestamp` wpisu = czas ostatniego skanu dnia, więc dzień
nie jest już wykrywany.
"""

import json
import os
import subprocess
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import scraper  # noqa: E402
DATA_PATH = os.path.join(ROOT, "data", "dashboard_data.json")
REL_PATH = "data/dashboard_data.json"


def git(*args):
    return subprocess.run(["git", "-C", ROOT, *args], check=True,
                          capture_output=True, text=True).stdout


def scan_snapshots():
    """Migawki po skanach, chronologicznie: [(sha, last_scan, {profil: {id: listing}})]."""
    shas = git("rev-list", "--first-parent", "--reverse", "HEAD", "--", REL_PATH).split()
    snaps = []
    for sha in shas:
        try:
            d = json.loads(git("show", f"{sha}:{REL_PATH}"))
        except (subprocess.CalledProcessError, json.JSONDecodeError):
            continue
        last_scan = d.get("last_scan")
        if not last_scan:
            continue
        cur = {pk: {l["id"]: l for l in p.get("current_listings", [])}
               for pk, p in d.get("profiles", {}).items()}
        if snaps and snaps[-1][1] == last_scan:
            # Commit bez nowego skanu (naprawa danych, merge) — aktualizuje bazę porównania
            # tego samego skanu, nie jest osobnym skanem.
            snaps[-1] = (sha, last_scan, cur)
            continue
        snaps.append((sha, last_scan, cur))
    return snaps


def scan_state(listings):
    """Stan ze skanu: ogłoszenia z tej migawki bez `missed_scans` (= lista ze skanu)."""
    return [l for l in listings.values() if not l.get("missed_scans")]


def ledger_counts():
    """(profil, data, czas HH:MM) -> count z ledgera (zapisuje KAŻDY skan)."""
    out = {}
    for row in scraper._load_daily_ledger():
        out[(row["profile"], row["date"], row.get("time"))] = row["count"]
    return out


def main():
    apply = "--apply" in sys.argv
    data = json.load(open(DATA_PATH, encoding="utf-8"))
    snaps = scan_snapshots()
    if len(snaps) < 2:
        sys.exit("Za mało migawek w historii gita — zrób najpierw git fetch --shallow-since=...")
    print(f"Migawek skanów w historii: {len(snaps)} ({snaps[0][1]} … {snaps[-1][1]})")

    # (profil, dzień) -> {"added", "removed", "scans", "last": (last_scan, listings)}
    per_day = defaultdict(lambda: {"added": 0, "removed": 0, "scans": [], "last": None})
    for (_, _, prev), (sha, ts, cur) in zip(snaps, snaps[1:]):
        day = ts[:10]
        for pk, now in cur.items():
            before = prev.get(pk)
            if before is None:
                continue
            agg = per_day[(pk, day)]
            agg["added"] += len(now.keys() - before.keys())
            agg["removed"] += len(before.keys() - now.keys())
            agg["scans"].append(ts)
            agg["last"] = (ts, now)

    first_day = snaps[1][1][:10]
    ledger = ledger_counts()
    stats = {"single_ok": 0, "single_bad": [], "fixed": [], "multi_ok": 0, "skipped": []}
    for pk, pdata in data["profiles"].items():
        dc = pdata.get("daily_counts", [])
        for i, e in enumerate(dc):
            day = e.get("date")
            agg = per_day.get((pk, day))
            if not agg or day <= first_day:
                continue  # dzień bez pełnej bazy porównania w historii
            last_ts, last_listings = agg["last"]
            state = scan_state(last_listings)
            if len(agg["scans"]) == 1:
                ok = (e.get("added"), e.get("removed")) == (agg["added"], agg["removed"])
                if ok:
                    stats["single_ok"] += 1
                else:
                    stats["single_bad"].append((pk, day, (e.get("added"), e.get("removed")),
                                                (agg["added"], agg["removed"])))
                continue
            if e.get("timestamp") == last_ts:
                stats["multi_ok"] += 1
                continue
            # Ostatni skan dnia nie trafił do wpisu → dzień do naprawy.
            # count = wynik skanu z ledgera (autorytatywny); migawka bez missed_scans
            # musi dać to samo — inaczej dzień zostawiamy (nie zgadujemy).
            new_count = ledger.get((pk, day, last_ts[11:16]))
            if new_count is None or new_count != len(state):
                stats["skipped"].append((pk, day, new_count, len(state)))
                continue
            promoted = [l for l in state if l.get("is_promoted")]
            bd = defaultdict(int)
            for l in promoted:
                bd[scraper.promotion_breakdown_key(l)] += 1
            fix = {
                "count": new_count,
                "added": agg["added"],
                "removed": agg["removed"],
                "timestamp": last_ts,
                "promoted_count": len(promoted),
                "promoted_percentage": round(len(promoted) / new_count * 100, 1) if new_count else 0,
                "promotion_breakdown": dict(bd),
                "price_distribution": scraper.build_price_distribution(state),
            }
            stats["fixed"].append((pk, day, {k: e.get(k) for k in ("count", "added", "removed")},
                                   {k: fix[k] for k in ("count", "added", "removed")}, len(agg["scans"])))
            if apply:
                e.setdefault("rescan_original", {k: e.get(k) for k in ("count", "added", "removed")})
                e.update(fix)
                e["rescan_corrected"] = True
                if i > 0:
                    e["change"] = e["count"] - dc[i - 1]["count"]
                if i + 1 < len(dc):
                    dc[i + 1]["change"] = dc[i + 1]["count"] - e["count"]

    n_single = stats["single_ok"] + len(stats["single_bad"])
    print(f"\nWALIDACJA metody na dniach z jednym skanem: {stats['single_ok']}/{n_single} zgodnych 1:1")
    for row in stats["single_bad"][:15]:
        print("  niezgodne:", row)
    print(f"Dni z kilkoma skanami, zapisane poprawnie: {stats['multi_ok']}")
    for row in stats["skipped"]:
        print("  POMINIĘTO (ledger ≠ migawka):", row)
    print(f"\nDni do naprawy: {len(stats['fixed'])}")
    for pk, day, old, new, n in sorted(stats["fixed"], key=lambda r: (r[1], r[0])):
        print(f"  {day} {pk:22s} skanów={n}  było {old}  →  {new}")

    if not apply:
        print("\nDry-run — nic nie zapisano. Zapis: --apply")
        return
    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, sort_keys=True)
    scraper.generate_trend_full()
    print(f"\nZapisano {DATA_PATH} i przeliczono docs/api/trend_full.json")


if __name__ == "__main__":
    main()
