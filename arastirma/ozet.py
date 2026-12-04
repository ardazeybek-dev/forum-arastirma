"""Panelin grafikleri için her rapor klasörüne yazılan ozet.json: sayılar, kelime/konu/tarih/puan dağılımları."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from .isle import kelime_deseni, kucuk
from .model import tum_yorumlar

PUAN_ARALIK = [("≤0", None, 0), ("1-4", 1, 4), ("5-19", 5, 19), ("20-99", 20, 99), ("100+", 100, None)]


def _aylar(konular) -> list[list]:
    say = Counter(datetime.fromtimestamp(k.tarih).strftime("%Y-%m") for k in konular if k.tarih)
    if not say:
        return []
    ilk, son = min(say), max(say)
    y, a = map(int, ilk.split("-"))
    sonuc = []
    while f"{y:04d}-{a:02d}" <= son:
        sonuc.append([f"{y:04d}-{a:02d}", say.get(f"{y:04d}-{a:02d}", 0)])
        y, a = (y + 1, 1) if a == 12 else (y, a + 1)
    return sonuc[-24:]          # en fazla son 2 yıl; daha uzun aralık okunmaz hâle gelir


def yaz(klasor: Path, rapor: dict, sorgular: list[str]) -> None:
    ist, konular = rapor["ist"], rapor["konular"]
    yorumlar = [y for k in konular for _, y in tum_yorumlar(k.yorumlar) if y.yazar != "—"]
    kelimeler = []
    for kelime in rapor["arastirma"].vurgu_kelimeleri:
        desen = kelime_deseni([kelime])
        if desen:
            kelimeler.append([kelime, sum(1 for y in yorumlar if desen.search(kucuk(y.metin or "")))])
    kelimeler.sort(key=lambda x: -x[1])
    en_cok = sorted(((k.baslik, sum(1 for _ in tum_yorumlar(k.yorumlar))) for k in konular), key=lambda x: -x[1])
    puan = [[ad, sum(1 for y in yorumlar if (alt is None or y.puan >= alt) and (ust is None or y.puan <= ust))]
            for ad, alt, ust in PUAN_ARALIK]
    kaynak = ist.kaynak
    veri = {
        "ad": rapor["arastirma"].ad, "sorgular": sorgular, "konu": ist.konu, "yorum": ist.yorum, "tekrar_konu": ist.tekrar_konu,
        "tekrar_yorum": ist.tekrar_yorum, "silinen": ist.silinen, "bot": ist.bot,
        "bulunan": sum(k.get("bulunan") or 0 for k in kaynak.values()),
        "elenen": sum(sum((k.get("elenen") or {}).values()) for k in kaynak.values()),
        "sure_sn": sum(k.get("sure_sn") or 0 for k in kaynak.values()),
        "kaynaklar": {ad: {a: k.get(a) for a in ("durum", "hata", "bulunan", "elenen", "konu", "yorum", "sure_sn")}
                      for ad, k in kaynak.items()},
        "kelimeler": kelimeler[:15], "en_cok_yorum": [[b[:80], n] for b, n in en_cok[:12]],
        "aylik": _aylar(konular), "puan": puan,
        "konular": [{"baslik": k.baslik, "url": k.url, "kaynak": k.kaynak_ad, "tarih": k.tarih, "puan": k.puan,
                     "yorum": sum(1 for _ in tum_yorumlar(k.yorumlar))} for k in konular],
    }
    (klasor / "ozet.json").write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
