"""Hacker News (news.ycombinator.com): global teknoloji / girişim / yatırım forumu.

Veri Hacker News'ün resmî arama servisi Algolia'dan (hn.algolia.com) alınır: anahtar gerekmez, sayfa kazınmaz.
Arama tek istekte konu listesini, /items/<id> tek istekte konunun tüm yorum ağacını verir.
"""
from __future__ import annotations

import logging

from . import filtre
from .ag import Istemci
from .model import Aday, Konu, Yorum
from .reddit import _html_metin

log = logging.getLogger("arastirma")

API = "https://hn.algolia.com/api/v1"
SITE = "https://news.ycombinator.com"
AD = "Hacker News"
SAYFA_BOYU = 100
ARAMA_SURESI = 3 * 3600         # arama sonuçları önbellekte en fazla 3 saat; aynı gün tekrar çalıştırınca yeniler gelir
KONU_SURESI = 6 * 3600          # konunun yorum ağacı 6 saat (diğer kaynaklarla aynı); sonra yeni yorumlarla tekrar alınır


def konu_adresi(kid) -> str:
    return f"{SITE}/item?id={kid}"


def _zaman_filtresi(bas: int | None, son: int | None) -> str:
    f = []
    if bas:
        f.append(f"created_at_i>={bas}")
    if son:
        f.append(f"created_at_i<={son}")
    return ",".join(f)


def _metin(s: str) -> str:
    return _html_metin((s or "").replace("<p>", "\n\n"))


def yorum_agaci(cocuklar: list[dict]) -> list[Yorum]:
    out = []
    for c in cocuklar or []:
        if c.get("type") not in (None, "comment"):
            continue
        metin = _metin(c.get("text"))
        alt = yorum_agaci(c.get("children"))
        if not metin and not alt:          # silinmiş ve cevapsız
            continue
        out.append(Yorum(id=str(c["id"]), yazar=c.get("author") or "[silindi]", tarih=int(c.get("created_at_i") or 0),
                         puan=int(c.get("points") or 0), metin=metin or "[silindi]", cocuklar=alt))
    return out


def konu_olustur(d: dict, yorumlar: list[Yorum], yorum_sayisi: int | None = None) -> Konu:
    metin = _metin(d.get("text") or d.get("story_text"))
    if d.get("url"):
        metin = (metin + "\n\n" if metin else "") + f"Paylaşılan bağlantı: {d['url']}"
    kid = str(d.get("id") or d.get("objectID"))
    return Konu(kaynak="hackernews", kaynak_ad=AD, id=kid, baslik=d.get("title") or "(başlıksız)",
                url=konu_adresi(kid), yazar=d.get("author") or "", tarih=int(d.get("created_at_i") or 0),
                puan=int(d.get("points") or 0),
                yorum_sayisi=int(yorum_sayisi if yorum_sayisi is not None else d.get("num_comments") or 0),
                metin=metin, yorumlar=yorumlar)


class HackerNewsToplayici:
    tur = "hackernews"

    def __init__(self, ag: Istemci):
        self.ag = ag
        self.ad = AD
        self.adres = SITE
        self.veri_yolu = "Hacker News resmî arama servisi (hn.algolia.com): konu ve tüm yorum ağacı"
        self._bas = (ag.ag_istegi, ag.onbellekten)

    def istek_sayisi(self) -> int:
        return self.ag.ag_istegi - self._bas[0]

    def sayfa_sayisi(self) -> int:
        return self.istek_sayisi() + self.ag.onbellekten - self._bas[1]

    def ara(self, sorgu: str, uc: str, etiket: str, numerik: str, sayfa: int = 0, sure: float | None = ARAMA_SURESI):
        p = {"query": sorgu, "tags": etiket, "hitsPerPage": SAYFA_BOYU, "page": sayfa}
        if numerik:
            p["numericFilters"] = numerik
        return self.ag.get_json(f"{API}/{uc}", p, sure=sure)

    def _aday(self, h: dict, sira: int) -> Aday:
        return Aday(kaynak="hackernews", kaynak_ad=AD, id=str(h["objectID"]), baslik=h.get("title") or "(başlıksız)",
                    url=konu_adresi(h["objectID"]), yorum=int(h.get("num_comments") or 0),
                    tarih=int(h.get("created_at_i") or 0), sira=sira, metin=_metin(h.get("story_text")))

    def adaylar(self, ar) -> list[Aday]:
        uc = "search_by_date" if ar.siralama == "tarih" else "search"
        numerik = _zaman_filtresi(ar.tarih_bas, ar.tarih_son)
        hedef = max(ar.konu_sayisi * 2, 50)
        listeler = []
        for q in ar.sorgular:
            adaylar, sayfa = [], 0
            while len(adaylar) < hedef and sayfa < 10:
                j = self.ara(q, uc, "story", numerik, sayfa)
                adaylar += [self._aday(h, len(adaylar) + i) for i, h in enumerate(j.get("hits") or [])]
                sayfa += 1
                if sayfa >= int(j.get("nbPages") or 0):
                    break
            log.info("%s · “%s”: %d konu", AD, q, len(adaylar))
            listeler.append(adaylar)
        return filtre.birlestir(listeler)

    def konu_cek(self, a: Aday) -> Konu:
        d = self.ag.get_json(f"{API}/items/{a.id}", sure=KONU_SURESI)
        return konu_olustur(d, yorum_agaci(d.get("children")), a.yorum if a.yorum >= 0 else None)
