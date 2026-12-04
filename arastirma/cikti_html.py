"""Görsel rapor: tek dosya rapor.html (veri sayfanın içine gömülür)."""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from .bicim import AYLAR, URL, veri_notlari, kisalt, puan_etiketi, tarih
from .isle import kucuk, sik_kelimeler
from .model import Konu, Yorum, tum_yorumlar
from .yollar import kaynak_dosya

SABLON = kaynak_dosya("sablon_rapor.html")


def _ozet_yorumlar(yorumlar: list[Yorum], kok: int = 4, cocuk: int = 2) -> list[dict]:
    out = []
    for y in yorumlar[:kok]:
        out.append({"d": 0, "yazar": y.yazar, "puan": y.puan, "metin": kisalt(y.metin, 420)})
        for c in y.cocuklar[:cocuk]:
            out.append({"d": 1, "yazar": c.yazar, "puan": c.puan, "metin": kisalt(c.metin, 300)})
    return out


def _zaman(konular: list[Konu], kaynaklar: list[str]) -> dict:
    tarihler = [datetime.fromtimestamp(k.tarih) for k in konular if k.tarih]
    if not tarihler:
        return {"birim": "yil", "etiketler": [], "seri": {}}
    ilk, son = min(tarihler), max(tarihler)
    aylik = (son.year - ilk.year) * 12 + son.month - ilk.month <= 24
    if aylik:
        anahtarlar, y, m = [], ilk.year, ilk.month
        while (y, m) <= (son.year, son.month):
            anahtarlar.append((y, m))
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        etiket = [f"{AYLAR[m - 1][:3]} {y}" for y, m in anahtarlar]
        kf = lambda d: (d.year, d.month)  # noqa: E731
    else:
        anahtarlar = list(range(ilk.year, son.year + 1))
        etiket = [str(y) for y in anahtarlar]
        kf = lambda d: d.year  # noqa: E731
    seri = {}
    for ad in kaynaklar:
        say = Counter(kf(datetime.fromtimestamp(k.tarih)) for k in konular if k.kaynak_ad == ad and k.tarih)
        if say:
            seri[ad] = [say.get(a, 0) for a in anahtarlar]
    return {"birim": "ay" if aylik else "yil", "etiketler": etiket, "seri": seri}


def yaz(rapor: dict, olusturma: datetime) -> str:
    ist = rapor["ist"]
    konular: list[Konu] = rapor["konular"]
    adlar = list(ist.kaynak)
    kaynaklar = [{"ad": ad, "sorgu": v["sorgu"], "durum": v["durum"], "konu": v["konu"], "yorum": v["yorum"],
                  "renk": i % 3} for i, (ad, v) in enumerate(ist.kaynak.items())]

    one = None
    vitrin = rapor["vitrin"]
    if vitrin:
        k, y = vitrin[0]
        one = {"metin": kisalt(URL.sub("", y.metin), 300), "yazar": y.yazar, "puan": y.puan, "kaynak": k.kaynak_ad,
               "etiket": puan_etiketi(k.kaynak), "baslik": kisalt(k.baslik, 80), "url": k.url}

    liste = []
    for no, k in enumerate(konular, 1):
        tum = [y for _, y in tum_yorumlar(k.yorumlar)]
        ara = kucuk(" ".join([k.baslik, k.metin] + [y.metin for y in tum]))
        liste.append({
            "no": no, "baslik": k.baslik, "kaynak": k.kaynak_ad, "url": k.url, "tarih": k.tarih,
            "tarih_yazi": tarih(k.tarih), "puan": k.puan, "yorum": len(tum), "etiket": puan_etiketi(k.kaynak),
            "ozet": kisalt(k.metin, 600) if k.metin.strip() else "", "yorumlar": _ozet_yorumlar(k.yorumlar),
            "ara": ara,
        })

    veri = {
        "tarih": tarih(int(olusturma.timestamp())), "tarih_saat": tarih(int(olusturma.timestamp()), saat=True),
        "maskeli": rapor["maskeli"], "notlar": veri_notlari(ist), "sinir": rapor["sinir"],
        "ad": rapor["arastirma"].ad,
        "kaynaklar": kaynaklar, "one_cikan": one,
        "kpi": {"konu": ist.konu, "yorum": ist.yorum, "tekrar": ist.tekrar_konu + ist.tekrar_yorum,
                "tekrar_konu": ist.tekrar_konu, "tekrar_yorum": ist.tekrar_yorum,
                "kaynak": sum(1 for v in ist.kaynak.values() if v["durum"] == "tamam"),
                "sayfa": rapor.get("sayfa", 0), "silinen": ist.silinen, "bot": ist.bot},
        "zaman": _zaman(konular, adlar), "kelimeler": sik_kelimeler(konular, 25), "konular": liste,
        "baglantilar": (rapor.get("baglantilar") or [])[:60], "baglanti_sayisi": len(rapor.get("baglantilar") or []),
    }
    # '<' tamamen kaçırılır: yorumdaki '</script>' ya da '<!--<script>' raporu bozmasın
    js = json.dumps(veri, ensure_ascii=False).replace("<", "\\u003c")
    return SABLON.read_text(encoding="utf-8").replace("/*__VERI__*/", js)
