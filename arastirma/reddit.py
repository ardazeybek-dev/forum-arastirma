"""Reddit toplayıcı. Resmi API kullanılmaz, giriş yapılmaz.

İki yol (config.yaml → reddit.yontem):
  rss_arsiv (varsayılan): konular Reddit'in herkese açık RSS aramasıyla bulunur; konu bilgisi ve tam yorum
             ağacı Arctic Shift araştırma arşivinden alınır. Arşivde olmayan konu için RSS yorumlarına düşülür.
  json:      Reddit'in herkese açık .json uçları (girişsiz istemcilere 403 dönebiliyor).
"""
from __future__ import annotations

import html
import itertools
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime

from . import filtre
from .ag import BaglantiHatasi, EngelHatasi, InternetYok, Istemci, MesgulHatasi, uyu
from .model import Aday, Alinti, Konu, Yorum

log = logging.getLogger(__name__)
KOK = "https://www.reddit.com"
ARSIV = "https://arctic-shift.photon-reddit.com/api"
ATOM = {"a": "http://www.w3.org/2005/Atom"}
MORE_PARTI = 100
LISTE_SURESI = 30 * 60        # arama sonuçları 30 dk önbellekte kalır (yarıda kalan araştırma hızlı devam etsin)
KONU_SURESI = 6 * 3600        # konu bilgisi ve yorumlar 6 saat
SIRALAMA = {"alaka": "relevance", "yorum": "comments", "tarih": "new"}
REDDIT_TAVANI = 250           # Reddit araması tek sorguda bundan fazlasını vermiyor
ARSIV_SAYFA_TAVANI = 5        # filtreler sıkıysa arşivde sorgu başına en fazla 5 × 100 konu taranır (fazlası arşivi yoruyor)
ARSIV_SURE_TAVANI = 120       # arşivle tamamlama kaynak başına en fazla 2 dk (arşiv meşgulken her ifade dakikalar sürüyor)
# Birleşik aramada payı az kalan sorgu tek başına aranır; girişsiz Reddit her aramayı ~1 dk bekletir. 30 ifadelik
# araştırmada bu tek bir subreddit'te 25 dk tutuyordu: en az konusu olanlardan en çok bu kadarı tek başına aranır,
# kalanları arşivin kısa ifade aramasıyla tamamlanır.
TEK_ARAMA_TAVANI = 5
ARSIV_YEDEK_ARAMA = 2         # arşivin yanıt vermediği Reddit'te ayrıca aranacak en fazla kısa ifade


def _html_metin(s: str) -> str:
    s = re.sub(r"<br\s*/?>|</p>|</li>", "\n", s or "")
    s = re.sub(r"<li>", "• ", s)
    s = re.sub(r"<a [^>]*href=\"([^\"]+)\"[^>]*>(.*?)</a>",
               lambda m: m.group(2) if m.group(2).startswith("http") else f"{m.group(2)} ({m.group(1)})", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(" ".join(x.split()) for x in s.splitlines())).strip()


def md_sade(s: str) -> tuple[str, list[Alinti]]:
    """Reddit Markdown → düz metin + alıntılar ('>' satırları ayrı işaretlenir, metinden çıkar)."""
    s = html.unescape(s or "")
    alinti, govde, blok = [], [], []
    for satir in s.splitlines():
        if satir.lstrip().startswith(">"):
            blok.append(satir.lstrip().lstrip(">").strip())
            continue
        if blok:
            alinti.append(Alinti(yazar="", metin=" ".join(x for x in blok if x)))
            blok = []
        govde.append(satir)
    if blok:
        alinti.append(Alinti(yazar="", metin=" ".join(x for x in blok if x)))
    m = "\n".join(govde)
    m = re.sub(r"!\[(gif|img)\]\([^)]*\)", lambda x: " [gif] " if x.group(1) == "gif" else " [görsel] ", m)
    m = re.sub(r"@?\[([^\]]+)\]\(/?u(?:ser)?/[^)]*\)", lambda x: "@" + x.group(1).lstrip("@").removeprefix("u/"), m)
    m = re.sub(r"!?\[((?:[^\[\]]|\[[^\]]*\])*)\]\((https?://[^)\s]+)\)",
               lambda x: x.group(2) if not x.group(1) or x.group(1) == x.group(2) else f"{x.group(1)} ({x.group(2)})", m)
    m = re.sub(r"\[((?:[^\[\]]|\[[^\]]*\])*)\]\((/r/[^)\s]+)\)", lambda x: f"{x.group(1)} (https://www.reddit.com{x.group(2)})", m)
    m = re.sub(r"(\*\*|__)(.+?)\1", r"\2", m)
    m = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", m)
    m = re.sub(r"~~(.+?)~~", r"\1", m)
    m = re.sub(r"^#{1,6}\s*", "", m, flags=re.M)
    m = re.sub(r"^[ \t]*[-*][ \t]+", "• ", m, flags=re.M)
    m = re.sub("&#x200B;|\u200b", "", m)
    m = re.sub(r"\\([*_>#\[\]()~`])", r"\1", m)
    return re.sub(r"\n{3,}", "\n\n", m).strip(), [a for a in alinti if a.metin]


class Reddit:
    def __init__(self, reddit_ag: Istemci, arsiv_ag: Istemci | None = None, yontem: str = "rss_arsiv"):
        self.ag = reddit_ag
        self.arsiv = arsiv_ag
        if arsiv_ag:
            # Arşivin ağır aramaları doğası gereği 5-10 sn sürer; bu yavaşlatma değildir (meşgulken 422/429 der).
            # Fren açıkken bekleme 12 sn'ye çıkıp kalıyor, 23 konu ~1 dk yerine ~4,5 dk sürüyordu.
            arsiv_ag.yavas_izle = False
        self.yontem = yontem
        self._meta: dict[str, dict] = {}
        self.kaynak_notu = ("Reddit herkese açık RSS araması + Arctic Shift arşivi (konu ve yorumlar)"
                            if yontem == "rss_arsiv" else "Reddit herkese açık .json uçları")

    # ---- konu bulma ---------------------------------------------------
    def konu_bul(self, sub: str, sorgu: str, sinir: int, sort: str = "relevance", t: str = "all") -> list[str]:
        """Reddit aramasıyla konu id'leri (Reddit tek sorguda en fazla ~250 sonuç verir)."""
        if self.yontem == "json":
            return self._json_konu_bul(sub, sorgu, sinir)
        idler: list[str] = []
        after = None
        while len(idler) < sinir:
            params = {"q": sorgu, "restrict_sr": "on", "sort": sort, "t": t, "limit": 100}
            if after:
                params["after"] = after
            kok = ET.fromstring(self.ag.get_text(f"{KOK}/r/{sub}/search.rss", params, sure=LISTE_SURESI))
            yeni = [e.findtext("a:id", "", ATOM) for e in kok.findall("a:entry", ATOM)]
            yeni = [i.removeprefix("t3_") for i in yeni if i.startswith("t3_")]
            if not yeni:
                break
            idler += yeni
            after = "t3_" + yeni[-1]
            if len(yeni) < 100:
                break
        idler = list(dict.fromkeys(idler))[:sinir]
        try:
            self._meta_yukle(idler)
        except BaglantiHatasi:
            raise
        except Exception as e:  # noqa: BLE001 — başlıklar sonra konu açılınca gelir; Reddit'in bulduğu konular atılmasın
            log.debug("r/%s konu bilgileri: %s", sub, e)
            log.warning("r/%s: konu bilgileri arşivden alınamadı; konular yine de alınacak", sub)
        return idler

    def arsiv_ara(self, sub: str, sorgu: str, sinir: int, bas: int | None = None, son: int | None = None) -> list[str]:
        idler: list[str] = []
        for sayfa in self.arsiv_sayfalari(sub, sorgu, bas, son):
            idler += sayfa
            if len(idler) >= sinir:
                break
        return list(dict.fromkeys(idler))[:sinir]

    def arsiv_sayfalari(self, sub: str, sorgu: str, bas: int | None = None, son: int | None = None):
        """Arşivde başlıkta geçen konular, en yeniden eskiye 100'erli sayfalar halinde. Reddit aramasının ~250
        sonuç tavanını aşmak ve geçmiş tarih aralıklarına ulaşmak için kullanılır."""
        before = son
        while True:
            # Çok kelimeli aramada tırnaklı ifade: arşiv hem daha isabetli hem de zaman aşımına daha az düşüyor
            ifade = f'"{sorgu}"' if " " in sorgu.strip() and not sorgu.startswith('"') else sorgu
            params = {"subreddit": sub, "title": ifade, "limit": 100, "sort": "desc"}
            if bas:
                params["after"] = bas
            if before:
                params["before"] = before
            veri = self.arsiv_json(f"{ARSIV}/posts/search", params, sure=LISTE_SURESI)
            if not veri:
                return
            for p in veri:
                self._meta.setdefault(p["id"], p)
            yield [p["id"] for p in veri]
            if len(veri) < 100:
                return
            before = int(veri[-1]["created_utc"])

    def arsiv_json(self, url: str, params: dict, sure: float | None = None) -> list:
        """Arşiv meşgulken 200 + {"error": "Timeout..."} dönebiliyor: bu cevap önbelleğe kalmasın, tekrar dene."""
        for deneme in range(self.arsiv.deneme):
            veri = self.arsiv.get_json(url, params, sure=sure)
            if isinstance(veri, dict) and veri.get("data") is not None:
                return veri["data"]
            self.arsiv._yol(url, params).unlink(missing_ok=True)
            bekle = 5 * (deneme + 1)
            log.debug("Arşiv yanıtı: %s", (veri or {}).get("error"))
            log.info("Reddit arşivi şu an çok yoğun; %d sn bekleyip tekrar deniyoruz (normal bir bekleme)", bekle)
            uyu(bekle)
        raise MesgulHatasi("Reddit arşivi (Arctic Shift) şu an yanıt vermiyor")

    def _meta_yukle(self, idler: list[str]) -> None:
        """Arşivden konu bilgilerini topluca alır (100'erli)."""
        idler = [i for i in idler if i not in self._meta]
        for i in range(0, len(idler), 100):
            for p in self.arsiv_json(f"{ARSIV}/posts/ids", {"ids": ",".join(idler[i:i + 100])}, sure=KONU_SURESI):
                self._meta[p["id"]] = p

    # ---- konu içi -----------------------------------------------------
    def konu_cek(self, sub: str, konu_id: str, kaynak_ad: str) -> Konu:
        if self.yontem == "json":
            return self._json_konu_cek(sub, konu_id, kaynak_ad)
        p = self._meta.get(konu_id)
        agac = []
        if p:
            try:
                agac = self.arsiv_json(f"{ARSIV}/comments/tree", {"link_id": konu_id, "limit": 9999}, sure=KONU_SURESI)
            except Exception as e:  # noqa: BLE001 — arşiv hatası (zaman aşımı, 5xx) konuyu kaybettirmesin
                log.debug("%s arşiv yorumları: %s", konu_id, e)
                log.warning("%s: yorumlar arşivden alınamadı, Reddit'in kendi akışından alınıyor", konu_id)
                return self._rss_yedek(sub, konu_id, kaynak_ad, p)
        if not p or (not agac and int(p.get("num_comments") or 0) > 0):
            log.info("%s arşivde eksik, RSS yorumlarına düşülüyor", konu_id)
            return self._rss_yedek(sub, konu_id, kaynak_ad, p)
        yorumlar, eksik = self._agac(agac, "t3_" + konu_id)
        return self._konu(p, kaynak_ad, yorumlar, eksik)

    def _rss_yedek(self, sub: str, konu_id: str, kaynak_ad: str, p: dict | None) -> Konu:
        """Reddit kısa süreli engellediğinde (403) konu, arşivdeki bilgileriyle yorumsuz alınır; yoksa tüm kaynak
        düşer ve o ana kadar toplanan konular da kaybolurdu."""
        try:
            return self._rss_konu_cek(sub, konu_id, kaynak_ad)
        except BaglantiHatasi:
            raise
        except EngelHatasi as e:
            if not p:
                raise
            log.debug("%s Reddit yorumları: %s", konu_id, e)
            log.warning("%s: Reddit şu an yorumları vermiyor; konu yorumları olmadan alındı", konu_id)
            return self._konu(p, kaynak_ad, [], 0)

    def _konu(self, p: dict, kaynak_ad: str, yorumlar: list[Yorum], eksik: int) -> Konu:
        return Konu(
            kaynak="reddit", kaynak_ad=kaynak_ad, id=p["id"], baslik=html.unescape(p["title"]),
            url=KOK + p["permalink"], yazar=p.get("author") or "[deleted]",
            tarih=int(p.get("created_utc", 0)), puan=int(p.get("score") or 0),
            yorum_sayisi=int(p.get("num_comments") or 0),
            metin=md_sade(p.get("selftext") or "")[0] or (p.get("url") if not p.get("is_self") else ""),
            yorumlar=yorumlar, eksik_yorum=eksik,
        )

    def _rss_konu_cek(self, sub: str, konu_id: str, kaynak_ad: str) -> Konu:
        """Yedek yol: RSS'te puan ve cevap ilişkisi yoktur; yorumlar düz liste olur."""
        kok = ET.fromstring(self.ag.get_text(f"{KOK}/r/{sub}/comments/{konu_id}/.rss", {"limit": 500, "sort": "top"}))
        girisler = kok.findall("a:entry", ATOM)
        bas = girisler[0] if girisler else None

        def zaman(e):
            return int(datetime.fromisoformat(e.findtext("a:updated", "", ATOM)).timestamp())

        def yazar(e):
            return (e.findtext("a:author/a:name", "", ATOM) or "[deleted]").removeprefix("/u/")

        metin = _html_metin(bas.findtext("a:content", "", ATOM)) if bas is not None else ""
        metin = re.split(r"\s*submitted by\s", metin)[0].strip()
        yorumlar = [Yorum(id=e.findtext("a:id", "", ATOM).removeprefix("t1_"), yazar=yazar(e), tarih=zaman(e),
                          puan=0, metin=_html_metin(e.findtext("a:content", "", ATOM)))
                    for e in girisler[1:]]
        return Konu(kaynak="reddit", kaynak_ad=kaynak_ad, id=konu_id,
                    baslik=bas.findtext("a:title", "", ATOM) if bas is not None else konu_id,
                    url=f"{KOK}/r/{sub}/comments/{konu_id}/", yazar=yazar(bas) if bas is not None else "?",
                    tarih=zaman(bas) if bas is not None else 0, puan=0, yorum_sayisi=len(yorumlar),
                    metin=metin, yorumlar=yorumlar)

    # ---- .json yolu ---------------------------------------------------
    def _json_konu_bul(self, sub: str, sorgu: str, sinir: int) -> list[str]:
        idler: list[str] = []
        after = None
        while len(idler) < sinir:
            params = {"q": sorgu, "restrict_sr": 1, "sort": "relevance", "t": "all",
                      "limit": min(100, sinir), "raw_json": 1}
            if after:
                params["after"] = after
            veri = self.ag.get_json(f"{KOK}/r/{sub}/search.json", params)["data"]
            idler += [c["data"]["id"] for c in veri["children"] if c["kind"] == "t3"]
            after = veri.get("after")
            if not after:
                break
        return list(dict.fromkeys(idler))[:sinir]

    def _json_konu_cek(self, sub: str, konu_id: str, kaynak_ad: str) -> Konu:
        veri = self.ag.get_json(f"{KOK}/r/{sub}/comments/{konu_id}.json",
                                {"limit": 500, "sort": "top", "raw_json": 1})
        p = veri[0]["data"]["children"][0]["data"]
        yorumlar, eksik = self._agac(veri[1]["data"]["children"], p["name"])
        return self._konu(p, kaynak_ad, yorumlar, eksik)

    # ---- ortak: yorum ağacı -------------------------------------------
    def _agac(self, cocuklar: list[dict], link_id: str) -> tuple[list[Yorum], int]:
        """Yorum ağacını kurar; 'more' düğümlerini açmayı dener, açılamayanı sayar."""
        yorumlar: list[Yorum] = []
        eksik = 0
        for c in cocuklar:
            if c["kind"] == "t1":
                yorumlar.append(self._yorum(c["data"], link_id))
            elif c["kind"] == "more":
                acilan, kalan = self._more(c["data"], link_id)
                yorumlar += acilan
                eksik += kalan
        return yorumlar, eksik

    def _yorum(self, d: dict, link_id: str) -> Yorum:
        cevaplar = d.get("replies")
        cocuklar, eksik = ([], 0)
        if isinstance(cevaplar, dict):
            cocuklar, eksik = self._agac(cevaplar["data"]["children"], link_id)
        body = d.get("body") or ""
        metin, alintilar = (body, []) if body.strip() in ("[deleted]", "[removed]") else md_sade(body)
        return Yorum(
            id=d["id"], yazar=d.get("author") or "[deleted]", tarih=int(d.get("created_utc", 0)),
            puan=int(d.get("score") or 0), metin=metin, alintilar=alintilar,
            cocuklar=cocuklar, eksik_cevap=eksik,
        )

    def _more(self, d: dict, link_id: str) -> tuple[list[Yorum], int]:
        idler = d.get("children") or []
        if not idler or self.yontem != "json":   # arşiv ağacı zaten tamdır; "more" yalnızca .json yolunda açılır
            return [], int(d.get("count", 0))
        duz: list[dict] = []
        try:
            for i in range(0, len(idler), MORE_PARTI):
                r = self.ag.get_json(f"{KOK}/api/morechildren.json", {
                    "api_type": "json", "link_id": link_id, "children": ",".join(idler[i:i + MORE_PARTI]),
                    "sort": "top", "raw_json": 1})
                duz += [t["data"] for t in r["json"]["data"]["things"] if t["kind"] == "t1"]
        except Exception as e:  # noqa: BLE001 — açılamazsa sayıyı raporlarız, sessizce atlamayız
            log.debug("'more' açılamadı (%s): %s", link_id, e)
            log.info("Bazı derin cevaplar alınamadı; raporda “+N cevap daha var” diye belirtilir")
            return [], int(d.get("count", len(idler)))
        nesne = {x["id"]: Yorum(id=x["id"], yazar=x.get("author") or "[deleted]",
                                tarih=int(x.get("created_utc", 0)), puan=int(x.get("score", 0)),
                                metin=x.get("body") or "") for x in duz}
        kokler = []
        for x in duz:
            ebeveyn = x.get("parent_id", "")[3:]
            (nesne[ebeveyn].cocuklar if ebeveyn in nesne else kokler).append(nesne[x["id"]])
        return kokler, max(0, int(d.get("count", 0)) - len(duz))


def arsiv_ifadeleri(sorgular: list[str]) -> list[str]:
    """Arşiv başlıkta birebir ifade arar: uzun cümle ('teknik analiz nasıl öğrenilir') neredeyse hiç bulunmaz.
    Sorgunun kendisinden sonra dolgu kelimeleri atılmış ardışık ikilileri de aranır ('teknik analiz',
    'analiz öğrenilir'); ilgisiz çıkanları alaka kapısı (filtre.alakali) eler."""
    ifadeler: list[str] = []
    for q in sorgular:
        ifadeler.append(q)
        if q.strip() == "*" or q.strip().startswith('"'):
            continue
        # '-oyun', 'NOT oyun', 'title:' gibi arama sözdizimi arşivde olumlu kelime olarak aranmasın
        k = [w for w in re.findall(r"\w+", filtre.arama_disi_temizle(q)) if filtre.sadelestir(w) not in filtre.DOLGU]
        if k and len(k) < len(re.findall(r"\w+", q)):        # 'kripto para nedir' → 'kripto para'
            ifadeler.append(" ".join(k))
        if len(k) >= 3:
            ifadeler += [f"{a} {b}" for a, b in zip(k, k[1:])]
    return list(dict.fromkeys(ifadeler))


def _gruplar(q: str) -> list[str]:
    """Bir sorgunun birleşik aramadaki karşılığı. Reddit düz aramada kelimelerin ÇOĞUNU arar, parantez içindeki
    grupta HEPSİNİ: '(halka arz katılım)' 0 sonuç verirken 'halka arz katılım' 16 verir. Bu yüzden 3+ kelimelik
    sorgu bir kelimesi eksik alt gruplarına açılır: '(halka arz) OR (halka katılım) OR (arz katılım)' düz aramayla
    aynı 16 konuyu verir (4+ kelimede düz aramanın fazlası zaten alaka kapısında eleniyor; ölçüldü)."""
    q = " ".join(q.split())
    kelimeler = q.split()
    # Tırnak, '-kelime', NOT/OR/AND, 'title:' gibi arama sözdizimi olduğu gibi kalır
    if len(kelimeler) <= 2 or re.search(r'["():]|(?:^|\s)-\S|\b(?:NOT|OR|AND)\b', q):
        return [f"({q})"]
    # Gruplar yalnız anlamlı kelimelerden: alaka kapısı da dolgu kelimesine ('için', 'ne', 'hangi') bakmaz; dolgulu
    # grup ('(analiz için ne)') kapıda elenecek yüzlerce konu getirip listeyi doldurur
    temiz = [re.sub(r"[?!.,;]+$", "", w) for w in kelimeler]
    anlamli = [w for w in temiz if w and filtre.sadelestir(w) not in filtre.DOLGU] or temiz
    # 'temel analiz ve teknik analiz': aynı kelime iki kez gruba girmesin ('(temel analiz analiz)')
    tekil: dict[str, str] = {}
    for w in anlamli:
        tekil.setdefault(filtre.sadelestir(w), w)
    anlamli = list(tekil.values())
    # Niyet/fiil kelimeleri ('izlemeliyiz', 'önerisi') grupta zorunlu olursa asıl konudaki başlıklar gelmez
    asil = [w for w in anlamli if not filtre.niyet_mi(filtre.sadelestir(w))]
    if len(asil) >= 2:
        anlamli = asil
    if len(anlamli) <= 2:
        return [f"({' '.join(anlamli)})"]
    return [f"({' '.join(c)})" for c in itertools.combinations(anlamli, len(anlamli) - 1)]


def birlesik_sorgular(sorgular: list[str], tavan: int = 450) -> list[str]:
    """Girişsiz Reddit dakikada ~1 arama veriyor: 7 sorgu × 4 subreddit = 28 dk. Sorgular '(a) OR (b)' biçiminde
    tek aramada sorulur (Reddit arama kutusu ~512 karakter alır, uzun listeler parçalanır). '*' tek başına kalır."""
    if len(sorgular) < 2 or any(q.strip() == "*" for q in sorgular):
        return list(sorgular)
    parcalar, simdiki = [], ""
    for p in dict.fromkeys(g for q in sorgular for g in _gruplar(q)):
        if simdiki and len(simdiki) + len(p) + 4 > tavan:
            parcalar.append(simdiki)
            simdiki = ""
        simdiki = f"{simdiki} OR {p}" if simdiki else p
    return parcalar + [simdiki]


def zaman_penceresi(bas: int | None, son: int | None, simdi: float | None = None) -> str:
    """Reddit aramasının 't' parametresi: tarih aralığı yakın geçmişse arama ona daraltılır, gerisi yerelde süzülür."""
    simdi = simdi or time.time()
    if not bas or (son and son < simdi - 86400):
        return "all"
    gun = (simdi - bas) / 86400
    for sinir, t in ((1, "day"), (7, "week"), (31, "month"), (365, "year")):
        if gun <= sinir:
            return t
    return "all"


class RedditToplayici:
    """Bir subreddit'i araştırmanın tüm sorgularıyla arar; sonuçları birleştirip aday listesi döndürür."""
    tur = "reddit"

    def __init__(self, sub: str, reddit_ag: Istemci, arsiv_ag: Istemci):
        self.sub = sub
        self.ad = f"r/{sub}"
        self.adres = f"{KOK}/r/{sub}/"
        self.rd = Reddit(reddit_ag, arsiv_ag, "rss_arsiv")
        self.veri_yolu = self.rd.kaynak_notu
        self._bas = (reddit_ag.ag_istegi, arsiv_ag.ag_istegi, reddit_ag.onbellekten, arsiv_ag.onbellekten)

    def istek_sayisi(self) -> int:
        return self.rd.ag.ag_istegi + self.rd.arsiv.ag_istegi - self._bas[0] - self._bas[1]

    def sayfa_sayisi(self) -> int:
        return self.istek_sayisi() + self.rd.ag.onbellekten + self.rd.arsiv.onbellekten - self._bas[2] - self._bas[3]

    def adaylar(self, ar) -> list[Aday]:
        """1) Reddit araması (alaka sırası buradan gelir; girişsiz kullanımda dakikada ~1 istek verildiği için
        yalnızca gerektiği kadar sayfa istenir). 2) Filtrelerden sonra konu yetmiyorsa arşivin başlık aramasıyla
        tamamlanır (tarih aralığı arşive doğrudan verilir)."""
        t = zaman_penceresi(ar.tarih_bas, ar.tarih_son)
        reddit_hedef = min(max(ar.konu_sayisi * 2, 100), REDDIT_TAVANI)
        listeler = []
        reddit_hatasi = None
        dolu = False
        for q in birlesik_sorgular(ar.sorgular):
            try:
                idler = self.rd.konu_bul(self.sub, q, reddit_hedef, SIRALAMA[ar.siralama], t)
                dolu = dolu or len(idler) >= reddit_hedef
            except BaglantiHatasi:
                raise
            except (EngelHatasi, MesgulHatasi) as e:
                reddit_hatasi = e
                # Reddit kısa sürede çok arama yapılınca bir süre 403 verir; konular arşivden bulunur
                log.debug("Reddit araması: %s", e)
                log.warning("%s · “%s”: Reddit araması şu an yanıt vermiyor; arşivle devam ediliyor", self.ad, q)
                idler = []
            log.info("%s · “%s”: Reddit aramasında %d konu", self.ad, q if len(q) <= 160 else q[:157] + "…",
                     len(idler))
            listeler.append([self._aday(i) for i in idler])
        adaylar = filtre.birlestir(listeler)
        birlesik = len(ar.sorgular) > 1 and not any(q.strip() == "*" for q in ar.sorgular)

        gecen = filtre.uygula(adaylar, ar)[0]
        # Büyük subreddit'te birleşik arama sınıra dayanınca bir sorgunun sonuçları listeyi doldurur, ötekiler hiç
        # görünmez (r/Yatirim: 'halka arz' 100'ü doldurdu, 'temettü veren hisseler'in normal aramadaki 43 alakalı
        # konusundan biri bile yoktu). Payına az düşen sorgu arşivden önce tek başına, düz aranır: sonuçlar normal
        # Reddit aramasıyla örtüşsün. Liste sınıra dayanmadıysa ek arama yapılmaz (her biri ~1 dk): düz aramanın ek
        # farkıyla bulduğu konular ('analizi' ↔ 'Analiz') arşivin kısa ifade aramasından gelir.
        if birlesik and dolu and not reddit_hatasi:
            pay = max(1, -(-ar.konu_sayisi // len(ar.sorgular)))
            sayilar = {q: sum(filtre.alakali(a.baslik, a.metin, [q]) for a in gecen) for q in ar.sorgular}
            az = sorted((q for q in ar.sorgular if sayilar[q] < pay), key=lambda q: sayilar[q])
            if len(az) > TEK_ARAMA_TAVANI:
                log.info("%s: %d ifadenin payına az konu düştü; en az konusu olan %d tanesi tek başına aranacak "
                         "(her Reddit araması ~1 dk sürüyor), kalanlar arşivle tamamlanacak",
                         self.ad, len(az), TEK_ARAMA_TAVANI)
            for q in az[:TEK_ARAMA_TAVANI]:
                try:
                    idler = self.rd.konu_bul(self.sub, q, reddit_hedef, SIRALAMA[ar.siralama], t)
                except BaglantiHatasi:
                    raise
                except (EngelHatasi, MesgulHatasi) as e:
                    log.debug("Tek başına arama: %s", e)
                    log.warning("%s · “%s”: tek başına arama şu an yapılamadı; arşivle devam ediliyor", self.ad, q)
                    break
                log.info("%s · “%s”: birleşik aramada payına az konu düştü; tek başına aramada %d konu",
                         self.ad, q, len(idler))
                listeler.append([self._aday(i) for i in idler])
            adaylar = filtre.birlestir(listeler)
            gecen = filtre.uygula(adaylar, ar)[0]
        kalan = len(gecen)
        # Tek aramada geniş sorgu ('Wyckoff') 100 sonucu tek başına doldurabilir: hiç konusu kalmayan sorgular
        # konu sayısı dolu olsa da arşivde aranır
        bos = [q for q in ar.sorgular if birlesik and not any(filtre.alakali(a.baslik, a.metin, [q]) for a in gecen)]
        if kalan < ar.konu_sayisi or bos:
            var = {a.id for a in adaylar}
            ekler = []
            # Kısa ifadeler önce: 'teknik analiz' çok konu getirir, uzun cümle başlıkta birebir nadiren geçer
            ifadeler = arsiv_ifadeleri(ar.sorgular if kalan < ar.konu_sayisi else bos)
            ifadeler, ust_uste_hata = sorted(ifadeler, key=lambda x: len(x.split())), 0
            basla, deneme = time.monotonic(), self.rd.arsiv.deneme
            # Konular yalnız arşivden gelebiliyorsa (tarih aralığı: Reddit araması aralığı bilmez; Reddit araması
            # yanıt vermedi) arşiv tam sabırla denenir. Öteki durumda meşgul arşivde dakikalarca beklenmez: kısa
            # deneme + süre sınırı. Arşiv aralıklı 422/429 verir, saniyeler sonra yanıt verir: iki hatada pes etmek
            # en verimli ifadeyi ('teknik analiz') de atlatıyordu, burada yalnız süre sınırı durdurur.
            yalniz_arsiv = bool(ar.tarih_bas or ar.tarih_son or reddit_hatasi)
            arsiv_hatasi, arsiv_yanitladi, yanitsiz = None, False, []
            for sira, q in enumerate(ifadeler):
                sabirli = yalniz_arsiv and not kalan
                self.rd.arsiv.deneme = deneme if sabirli else 2
                if (sabirli and ust_uste_hata >= 2) or (not sabirli and time.monotonic() - basla > ARSIV_SURE_TAVANI):
                    # Arşiv meşgulken her ifade dakikalarca denenir; uzun cümlelerden onlarca ifade çıkar
                    log.warning("%s: arşiv %s; kalan %d arama ifadesi atlandı, bulunanlarla devam ediliyor",
                                self.ad, "şu an meşgul" if ust_uste_hata >= 2 else "tamamlaması süre sınırına ulaştı",
                                len(ifadeler) - sira)
                    break
                yeni: list[str] = []
                try:
                    for n, sayfa in enumerate(self.rd.arsiv_sayfalari(self.sub, q, ar.tarih_bas, ar.tarih_son), 1):
                        sayfa = [i for i in sayfa if i not in var]
                        var.update(sayfa)
                        yeni += sayfa
                        kalan += len(filtre.uygula([self._aday(i) for i in sayfa], ar)[0])
                        if (kalan >= ar.konu_sayisi * 1.5 or n >= ARSIV_SAYFA_TAVANI
                                or time.monotonic() - basla > ARSIV_SURE_TAVANI):
                            break
                    ust_uste_hata, arsiv_yanitladi = 0, True
                except InternetYok:       # yalnız internet kopukken: takılan arşiv Reddit'in bulduklarını düşürmesin
                    self.rd.arsiv.deneme = deneme
                    raise
                except Exception as e:  # noqa: BLE001 — tamamlama yapılamazsa Reddit sonuçlarıyla devam
                    ust_uste_hata, arsiv_hatasi = ust_uste_hata + 1, e
                    yanitsiz.append(q)
                    log.debug("Arşiv araması: %s", e)
                    log.warning("%s · “%s”: Reddit arşivi şu an yanıt vermiyor; bulunanlarla devam ediliyor",
                                self.ad, q)
                ekler.append([self._aday(i) for i in yeni])
                log.info("%s · “%s”: arşivin başlık aramasıyla +%d konu", self.ad, q, len(yeni))
            self.rd.arsiv.deneme = deneme
            # Arşivin yanıt vermediği kısa ifadeler Reddit'in kendi aramasında denenir: kullanıcının 'teknik analiz
            # kanal önerisi' testinde arşiv aksadığı saatte r/Yatirim 55 yerine 5 konu getirdi (Reddit uzun ifadeye
            # 17 sonuç veriyor, kısa 'teknik analiz'i arşiv getiriyordu; arşiv başka bir ifadede yanıt verse de bu
            # ifade düşüyordu). Her Reddit araması ~1 dk: en çok 2 ifade.
            if yanitsiz and not yalniz_arsiv and kalan < ar.konu_sayisi:
                asil = {q.strip().lower() for q in ar.sorgular}
                for q in [x for x in yanitsiz if x.strip().lower() not in asil][:ARSIV_YEDEK_ARAMA]:
                    try:
                        idler = self.rd.konu_bul(self.sub, q, reddit_hedef, SIRALAMA[ar.siralama], t)
                    except BaglantiHatasi:
                        raise
                    except (EngelHatasi, MesgulHatasi) as e:
                        log.debug("Yedek Reddit araması: %s", e)
                        log.warning("%s · “%s”: Reddit araması da şu an yapılamadı", self.ad, q)
                        break
                    yeni = [i for i in idler if i not in var]
                    var.update(yeni)
                    arsiv_yanitladi = True     # kısa ifade Reddit'te soruldu: '0 alakalı konu' artık güvenilir
                    kazanc = len(filtre.uygula([self._aday(i) for i in yeni], ar)[0])
                    kalan += kazanc
                    ekler.append([self._aday(i) for i in yeni])
                    log.info("%s · “%s”: arşiv yanıt vermediği için Reddit aramasında denendi: +%d konu",
                             self.ad, q, len(yeni))
                    # Küçük topluluklarda (r/Finans) en kısa ifade bile uygun konu getirmediyse ikinci arama da
                    # getirmiyordu: her biri ~1 dk istek sınırı bekletir
                    if kalan >= ar.konu_sayisi or not kazanc:
                        break
            # Hiç konu kalmadı ve arşiv hiç yanıt vermediyse "0 konu" yanıltır: kullanıcı "o tarihte / bu konuda konu
            # yok" sanar. Reddit de yük altında saniyesinde boş liste dönebiliyor (r/Yatirim 'borsa': 0, az önce 100).
            # Kaynak "erişilemedi" sayılır.
            if arsiv_hatasi and not arsiv_yanitladi and not kalan:
                neden = ("bu aramada konular yalnız arşivden bulunabildiği için" if yalniz_arsiv else
                         "Reddit araması da tek başına uygun konu getirmediği için")
                raise MesgulHatasi(f"Arctic Shift arşivi şu an yanıt vermiyor; {neden} sonuç alınamadı. "
                                   "Biraz sonra tekrar deneyin.") from arsiv_hatasi
            ek = filtre.birlestir(ekler)
            for i, a in enumerate(ek):      # arşivden gelenler Reddit'in alaka sıralamasının arkasına dizilir
                a.sira = len(adaylar) + i
            adaylar += ek
        if birlesik:
            # Sonuçlar uydukları sorguya ayrılıp iç içe dizilir ki her sorgunun en alakalıları öne gelsin (Reddit
            # sırası, arkasından arşivden gelenler). Hiçbir sorguya uymayanlar sona kalır.
            dengeli = filtre.birlestir([[a for a in adaylar if filtre.alakali(a.baslik, a.metin, [q])]
                                        for q in ar.sorgular])
            secilen = {a.id for a in dengeli}
            adaylar = dengeli + [a for a in adaylar if a.id not in secilen]
            for i, a in enumerate(adaylar):
                a.sira = i
        if not adaylar and reddit_hatasi:     # arşiv de bir şey veremediyse kaynak "erişilemedi" sayılır
            raise reddit_hatasi
        return adaylar

    def _aday(self, kid: str) -> Aday:
        p = self.rd._meta.get(kid) or {}
        return Aday(kaynak="reddit", kaynak_ad=self.ad, id=kid, baslik=html.unescape(p.get("title") or kid),
                    url=KOK + p["permalink"] if p.get("permalink") else f"{KOK}/r/{self.sub}/comments/{kid}/",
                    yorum=int(p["num_comments"]) if "num_comments" in p else -1,
                    tarih=int(p.get("created_utc") or 0), metin=p.get("selftext") or "")

    def konu_cek(self, a: Aday) -> Konu:
        return self.rd.konu_cek(self.sub, a.id, self.ad)
