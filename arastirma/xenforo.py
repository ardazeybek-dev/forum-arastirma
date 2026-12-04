"""XenForo 2 forumları için genel toplayıcı (Techolay, Technopat ve aynı altyapıdaki diğer forumlar).

Forumun BÖLÜM adresi verilir; kök adres, bölüm numarası ve site adı adresten/sayfadan çıkarılır.
Konu bulma:
  • Forumun robots.txt'si izin veriyorsa forumun kendi araması (başlıkta arama, alt bölümler dahil) — tüm geçmişi kapsar.
  • İzin vermiyorsa (ör. Techolay) bölümün konu listesi sayfa sayfa gezilir, başlıklar sorgulara göre süzülür.
robots.txt'nin yasakladığı hiçbir adrese (ör. Technopat'ta ?order=) istek atılmaz; Crawl-delay'e uyulur.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from . import filtre
from .ag import BaglantiHatasi, EngelHatasi, Istemci, RobotsYasagi, SayfaYanitsiz, uyu
from .model import ANMA, Aday, Alinti, Konu, Yorum

log = logging.getLogger(__name__)
LISTE_SURESI = 30 * 60
KONU_SURESI = 6 * 3600
ARAMA_TAVANI = 200            # XenForo bir aramada en fazla ~200 sonuç verir
TEK_KONU_SAYFA = 500          # yalnız bir konu istendiğinde alınacak en fazla sayfa (konu sınırı yerine)
ALINTI_EKI = re.compile(r"\s*\b(?:dedi|said|wrote|yazdı|schrieb|a dit)\s*:\s*$", re.I)   # "Ahmet said:" → "Ahmet"
SMILIE = {":D": "😀", ":)": "🙂", ":(": "🙁", ":rofl:": "🤣", ":hehehe:": "😆", ":unsure:": "😕",
          ":thumbsup:": "👍", ";)": "😉", ":P": "😛", ":cool:": "😎", ":oops:": "😳", ":giggle:": "🤭",
          ":LOL:": "😂", ":love:": "😍", ":censored:": "🤬", ":cry:": "😢", ":confused:": "😕"}


def bb_metin(kap: Tag) -> tuple[str, list[Alinti]]:
    """XenForo .bbWrapper → (düz metin, alıntılar). Bir kullanıcıya ait alıntılar metinden çıkarılır."""
    kap = BeautifulSoup(str(kap), "html.parser")
    for gereksiz in kap.select("script, style, .bbCodeBlock-expandLink, .bbCodeBlock-shrinkLink, "
                               ".bbCodeSpoiler-button"):
        gereksiz.decompose()
    for gizli in kap.select(".blockMessage"):    # 'Please, Giriş Yap or Kayıt Ol to view quote content!'
        if gizli.select_one("a[href*='login'], a[href*='register']"):
            gizli.replace_with(" [yalnız üyelere görünen içerik] ")
    for kart in kap.select(".js-unfurl"):    # link önizleme kartı: kartın başlığı/görseli değil, linkin kendisi kalır
        kart.replace_with(f"\n{kart['data-url']}\n" if kart.get("data-url") else "")
    for a in kap.select("a.username"):
        a.replace_with(ANMA.format(a.get_text(strip=True).lstrip("@")))   # kullanıcı anması → maskelenebilir işaret
    # Görseller alıntılar ayrılmadan önce: yoksa alıntıdaki ek bağlantısı 'Eki Görüntüle 283402' diye kalıyordu
    for img in kap.select("img"):
        alt = img.get("alt", "")
        img.replace_with(SMILIE.get(alt, alt) if "smilie" in (img.get("class") or []) else " [görsel] ")
    for v in kap.select("iframe, video, .bbMediaWrapper"):
        v.replace_with(" [video] ")
    for a in kap.select("a"):        # alıntıdaki ek: <a href=".../ek/283402/">Eki Görüntüle 283402</a> (İngilizcede attachments)
        if re.fullmatch(r"(?:Eki Görüntüle|Ekli dosyayı görüntüle|View attachment)\s*\d*", a.get_text(strip=True), re.I):
            a.replace_with(" [görsel] ")
    alintilar = []
    # Yalnız en dıştaki alıntılar: içteki alıntı (alıntının alıntısı) dıştakinin metnine karışmasın
    for q in [q for q in kap.select("blockquote.bbCodeBlock--quote")
              if not q.find_parent("blockquote", class_="bbCodeBlock--quote")]:
        baslik = q.select_one(".bbCodeBlock-title")
        yazar = ALINTI_EKI.sub("", baslik.get_text(" ", strip=True)) if baslik else ""
        icerik = q.select_one(".bbCodeBlock-content") or q
        for ic in icerik.select("blockquote.bbCodeBlock--quote"):
            ic.decompose()
        if not yazar:
            # Kimseye ait olmayan alıntı başka siteden yapıştırılmış metindir (haber, makale): mesajın parçasıdır.
            # Ayrılırsa konu metninde yalnız 'Full Story:' kalıyordu. Tırnak içinde kalır ki alıntı olduğu belli olsun
            ic = icerik.select_one(".bbCodeBlock-expandContent") or icerik
            ic.insert(0, "\x00A")
            ic.append("\x00B")
            q.name, q.attrs = "div", {}
            continue
        alintilar.append(Alinti(yazar=yazar, metin=_duz(icerik)))
        q.decompose()
    for a in kap.select("a[href^='http']"):
        yazi = a.get_text(strip=True)
        if yazi.startswith(("http", "www.")) or "..." in yazi or "…" in yazi:
            a.replace_with(a["href"])   # forumun kısalttığı link metni yerine tam adres
    metin = re.sub(r"\x00A\s*", "“", _duz(kap))
    return re.sub(r"\s*\x00B", "”", metin), alintilar


def sayfalari_al(ag: Istemci, adresler: list[str], baslik: str) -> list[str | None]:
    """Konunun sayfaları sırayla; açılmayan sayfa sonda bir kez daha denenir (DonanımHaber soğuk sayfayı ilk
    istekte 3 dk'da, ikincisinde 5 sn'de veriyor). Yine açılmayan None olur. Her turda tek istek: kalıcı bozuk
    sayfa (DH 1249 sayfalık konunun 33. sayfası) 4 × 30 sn zaman aşımıyla konuya +2 dk ekliyordu."""
    sayfalar: list[str | None] = []
    for adres in adresler:
        try:
            sayfalar.append(ag.get_text(adres, sure=KONU_SURESI, tek_deneme=True))
        except SayfaYanitsiz:
            sayfalar.append(None)
            log.warning("%s: %d. sayfa sitede açılmıyor, sonda yeniden denenecek", baslik[:50], len(sayfalar) + 1)
        # Uzun konu yavaş sitede dakikalarca satır yazmadan iniyordu (50 sayfa × 12 sn); program "takıldı" sanılıp
        # programı kapattı. Konu satırı ancak konu bitince yazıldığı için arada ilerleme bildirilir.
        if len(sayfalar) % 10 == 0 and len(sayfalar) < len(adresler):
            log.info("%s: uzun konu, %d/%d sayfa okundu", baslik[:50], len(sayfalar) + 1, len(adresler) + 1)
    for i in [i for i, s in enumerate(sayfalar) if s is None]:
        try:
            sayfalar[i] = ag.get_text(adresler[i], sure=KONU_SURESI, tek_deneme=True)
            log.info("%s: %d. sayfa ikinci denemede alındı", baslik[:50], i + 2)
        except SayfaYanitsiz:
            log.warning("%s: %d. sayfa sitede açılmıyor, atlandı", baslik[:50], i + 2)
    return sayfalar


def _duz(kap: Tag) -> str:
    for br in kap.select("br"):
        br.replace_with("\n")
    for blok in kap.select("div, p, li, pre, h1, h2, h3, h4"):
        blok.insert_after("\n")
    for li in kap.select("li"):
        li.insert(0, "• ")
    satirlar = [" ".join(s.split()) for s in kap.get_text().splitlines()]
    metin = "\n".join(satirlar)
    metin = re.sub(r"\[USER=\d+\]@?(.+?)\[/USER\]", lambda m: ANMA.format(m.group(1)), metin, flags=re.I)
    return re.sub(r"\n{3,}", "\n\n", metin).strip()


def _sayi(s: str) -> int:
    """'1.234' / '1,234' (binlik) → 1234; '1,5B' / '1.2K' / '1.5M' (ekli, ayraç ondalıktır) → 1500 / 1200 / 1500000."""
    m = re.match(r"([\d.,]+)\s*(b|k|m)?", s.strip().lower())
    if not m or not re.search(r"\d", m.group(1)):
        return 0
    if m.group(2):
        return int(float(m.group(1).replace(",", ".")) * {"b": 1000, "k": 1000, "m": 1_000_000}[m.group(2)])
    return int(re.sub(r"[.,]", "", m.group(1)))


def _baslik(el: Tag) -> str:
    """'Rehber' gibi forum etiketlerini başlıktan ayırır: '[Rehber] Her bütçeye…'."""
    etiketler = [e.get_text(strip=True) for e in el.select(".label")]
    for e in el.select(".label, .label-append"):
        e.decompose()
    ana = el.get_text(" ", strip=True)
    return "".join(f"[{e}] " for e in etiketler if e) + ana


def begeni_sayisi(mesaj: Tag) -> int:
    bar = mesaj.select_one(".reactionsBar-link")
    if not bar:
        return 0
    isim = len(bar.select("bdi"))
    diger = re.search(r"(?:ve|and)\s+([\d.,]+)\s+(?:kişi|diğer|others?)", bar.get_text(" ", strip=True))
    return isim + (_sayi(diger.group(1)) if diger else 0)


def kisalt(baslik: str, n: int = 60) -> str:
    return baslik if len(baslik) <= n else baslik[:n - 1].rstrip() + "…"


def _konu_id(url: str) -> str:
    m = re.search(r"\.(\d+)/?(?:[?#].*)?$", url) or re.search(r"/(\d+)/?(?:[?#].*)?$", url)
    return m.group(1) if m else url


def _konu_adresi(href: str, taban: str) -> str:
    """Arama sonucundaki '/konu/x.123/post-456' ya da '/konu/x.123/unread' gibi adresleri konunun kendisine indirger."""
    tam = urljoin(taban, href)
    m = re.match(r"(.*?\.\d+/)", tam) or re.match(r"(.*?/\d+/)", tam)
    return m.group(1) if m else tam


def _zaman(el: Tag | None) -> int:
    if not el:
        return 0
    if el.get("data-timestamp", "").isdigit():
        return int(el["data-timestamp"])
    if el.get("datetime"):
        try:
            return int(datetime.fromisoformat(el["datetime"]).timestamp())
        except ValueError:
            return 0
    return 0


class AramaYok(RuntimeError):
    """Forumda misafir araması kapalı ya da beklenen biçimde değil."""


class BicimHatasi(RuntimeError):
    """Verilen adres beklenen forum sayfası değil."""


def site_adi(netloc: str) -> str:
    """forums.tomshardware.com → Tomshardware, www.technopat.net → Technopat."""
    parca = netloc.lower().removeprefix("www.").split(".")
    if len(parca) > 2 and parca[0] in {"forum", "forums", "community", "sosyal", "m", "board"}:
        parca = parca[1:]
    return parca[0].capitalize()


class XenForoToplayici:
    tur = "xenforo"

    def __init__(self, forum_url: str, istemci: Istemci, sayfa_siniri: int = 50):
        self.ag = istemci
        # Tarayıcıdan kopyalanan adreste sayfa numarası ('/page-3'), filtre ('?prefix_id=3') ya da '#' olabilir
        forum_url = forum_url.split("#")[0]
        if "index.php?" not in forum_url:
            forum_url = forum_url.split("?")[0]
        forum_url = re.sub(r"/page-\d+/?$", "/", forum_url)
        self.adres = forum_url if forum_url.endswith("/") else forum_url + "/"
        p = urlparse(self.adres)
        self.site = f"{p.scheme}://{p.netloc}"
        parcalar = [s for s in p.path.split("/") if s]
        # /sosyal/bolum/dizustu.29/ → kök /sosyal/ ; /forums/laptops.12/ → kök /
        self.kok = self.site + "/" + "".join(f"{s}/" for s in parcalar[:-2])
        m = re.search(r"\.(\d+)/?$", p.path) or re.search(r"/(\d+)/?$", p.path)
        self.bolum = m.group(1) if m else None
        self.bolum_yolu = re.escape(parcalar[-2]) if len(parcalar) >= 2 else "forums"   # "bolum" ya da "forums"
        self.dugumler = {self.bolum}
        self.site_adi = site_adi(p.netloc)
        self.ad = self.site_adi
        self.sayfa_siniri = sayfa_siniri
        self.yontem = ""
        self.tek_konu: Aday | None = None
        self._bas = (istemci.ag_istegi, istemci.onbellekten)

    @property
    def veri_yolu(self) -> str:
        return f"{self.site_adi} herkese açık forum sayfaları ({self.yontem or 'bölüm listesi'})"

    def istek_sayisi(self) -> int:
        return self.ag.ag_istegi - self._bas[0]

    def sayfa_sayisi(self) -> int:
        return self.istek_sayisi() + self.ag.onbellekten - self._bas[1]

    # ---- konu bulma ---------------------------------------------------
    def _bolum_sayfasi(self) -> BeautifulSoup:
        """Bölüm sayfasını getirir. Bölüm yerine bir KONU adresi verilmişse yalnız o konu alınır/izlenir →
        self.tek_konu dolar (konu sayfası olduğu anlaşılamazsa konunun bölümüne geçilir)."""
        if "index.php?" in self.adres:
            raise BicimHatasi(f"{self.adres}: bu forum adreslerini eski biçimde (index.php?…) kullanıyor; "
                              "bu biçimdeki forumlar desteklenmiyor.")
        if self.ag.robots is None:
            self.ag.robots_yukle(self.site)
        ilk = BeautifulSoup(self.ag.get_text(self.adres, sure=LISTE_SURESI), "html.parser")
        # Konu sayfasının altındaki "Benzer konular" da structItem kullanır; sayfa türü XenForo'nun kendi işaretinden okunur
        konu_mu = bool(ilk.html and (ilk.html.get("data-template") or "").startswith("thread_view"))   # + _type_article/_question…
        if konu_mu:
            # Kullanıcı tek bir konunun linkini verip "bu konudan veri çekecek mi" diye denedi; bölümün tamamı
            # taranıyordu (DH TTNET: 80 dk, 87 konu). Konu adresi = yalnız o konu, tüm sayfalarıyla.
            kanonik = ilk.select_one("link[rel=canonical]")
            url = (kanonik["href"] if kanonik and kanonik.get("href") else self.ag.son_url).split("?")[0].split("#")[0]
            url = re.sub(r"page-\d+/?$", "", url).rstrip("/") + "/"
            baslik_el = ilk.select_one(".p-title-value")
            baslik = _baslik(baslik_el) if baslik_el else url
            self._adlandir(ilk)
            self.ad = f"{self.site_adi} · Konu: {kisalt(baslik)}"
            self.tek_konu = Aday(kaynak="xenforo", kaynak_ad=self.ad, id=_konu_id(url), url=url, yorum=-1, tarih=0,
                                 baslik=baslik)
            self.sayfa_siniri = max(self.sayfa_siniri, TEK_KONU_SAYFA)
            self.yontem = "tek konu"
            log.info("%s: verilen adres bir konu; yalnız bu konu alınacak (tüm sayfaları): %s", self.site_adi,
                     self.tek_konu.baslik[:80])
            return ilk
        if konu_mu or not ilk.select_one(".structItem--thread, .structItemContainer"):
            # Bölüm yerine bir KONU adresi yapıştırılmışsa konunun bölümü (sayfa üstündeki yol) taranır.
            # Bölüm yolu foruma göre değişir (bolum, forums, forumlar…); kategoriler bölüm değildir.
            yol = [a["href"] for a in ilk.select(".p-breadcrumbs a[href]")
                   if re.search(r"/(?!kategori/|categories/)[^/#]+/[^/#]+\.\d+/?$", a["href"])]
            if not yol and konu_mu:
                raise BicimHatasi(f"{self.adres} bir konu sayfası ve konunun bölümü bulunamadı. Tarayıcıda konunun "
                                  "üstündeki bölüm adına tıklayıp açılan sayfanın adresini yazın.")
            if yol:
                bas = self._bas
                self.__init__(urljoin(self.site, yol[-1]), self.ag, self.sayfa_siniri)
                self._bas = bas
                log.info("Verilen adres bir konu; konunun bölümü taranıyor: %s", self.adres)
                ilk = BeautifulSoup(self.ag.get_text(self.adres, sure=LISTE_SURESI), "html.parser")
        if not ilk.select_one(".structItem--thread, .structItemContainer"):
            raise BicimHatasi(f"{self.adres} bir XenForo forum bölümü sayfası gibi görünmüyor. Forumun ana sayfasının "
                              "değil, konuların listelendiği BÖLÜM sayfasının adresini yazın.")
        return ilk

    def adaylar(self, ar) -> list[Aday]:
        ilk = self._bolum_sayfasi()
        if self.tek_konu:
            return [self.tek_konu]
        self._adlandir(ilk)
        # Bazı forumlar (ör. Technopat) misafir aramasında bölüm filtresini yok sayıp tüm siteden sonuç döndürür;
        # sonuçlar bu bölüm + sayfada görünen alt bölümleriyle sınırlanır.
        self.dugumler = {self.bolum} | {m.group(1) for a in ilk.select(".node-title a[href], a.subNodeLink[href]")
                                        if (m := re.search(r"\.(\d+)/?$", a["href"]))}
        gercek = [q for q in ar.sorgular if q.strip() != "*"]
        if self.bolum and gercek:
            try:
                sonuc = self._ara(ar, gercek)
                self.yontem = "forum içi arama"
                if "*" in [q.strip() for q in ar.sorgular]:
                    sonuc = filtre.birlestir([sonuc, self._liste_tara(ar, ilk)])
                if sonuc:
                    return sonuc
                # Forum araması kısa/sık kelimeleri ('ve', 3 harfli model adları) aramayabilir: boş dönmek yerine
                # bölüm listesinde başlıklara bakılır
                log.info("%s: forum aramasında sonuç yok; bölüm listesi taranacak", self.ad)
            except BaglantiHatasi:
                raise                     # bağlantı yoksa liste taraması da olmaz; "misafirlere kapalı" denmesin
            except (RobotsYasagi, EngelHatasi, FileNotFoundError, AramaYok) as e:
                neden = "sitenin robots.txt kuralı izin vermiyor" if isinstance(e, RobotsYasagi) else \
                    "misafirlere kapalı" if isinstance(e, EngelHatasi) else str(e) or "bulunamadı"
                log.info("%s: forum içi arama kullanılamıyor (%s); bölüm listesi taranacak", self.ad, neden)
        self.yontem = "bölüm listesi taraması"
        return self._liste_tara(ar, ilk)

    def _adlandir(self, s: BeautifulSoup) -> None:
        site = s.select_one("meta[property='og:site_name']")
        if site and site.get("content"):
            # "ShiftDelete.Net Forum - Türkiye'nin en iyi teknoloji forumu" → "ShiftDelete.Net Forum" (slogan atılır)
            self.site_adi = re.split(r"\s+[-|–]\s+", site["content"].strip())[0]
        bolum = s.select_one(".p-title-value")
        self.ad = f"{self.site_adi} · {bolum.get_text(' ', strip=True)}" if bolum else self.site_adi

    # Forumun kendi araması ---------------------------------------------
    def _ara(self, ar, sorgular: list[str]) -> list[Aday]:
        url = self.kok + "search/search"
        hedef = min(max(ar.konu_sayisi * 4, 100), ARAMA_TAVANI)
        listeler = []
        for q in sorgular:
            # search_type olmadan XenForo bölüm kısıtını (c[nodes]) yok sayıp tüm siteden sonuç döndürür
            params = {"keywords": q, "search_type": "post", "c[title_only]": 1, "c[nodes][0]": self.bolum,
                      "c[child_nodes]": 1, "o": "date"}
            html = self._arama_sayfasi(url, params)
            if not self.ag.izinli(self.ag.son_url):
                raise RobotsYasagi(self.ag.son_url)
            sonuc: list[Aday] = []
            while True:
                s = BeautifulSoup(html, "html.parser")
                if not s.select("li.block-row") and s.select_one("input[name='keywords']") \
                        and not s.select_one(".blockMessage"):
                    raise AramaYok("arama sonucu yerine arama formu döndü")
                sonuc += self._arama_satirlari(s)
                sonraki = s.select_one(".pageNav-jump--next")
                if len(sonuc) >= hedef or not sonraki or not sonraki.get("href"):
                    break
                html = self.ag.get_text(urljoin(self.site, sonraki["href"]), sure=LISTE_SURESI)
            log.info("%s · “%s”: forum aramasında %d konu", self.ad, q, len(sonuc))
            listeler.append(sonuc)
        adaylar = filtre.birlestir(listeler)
        # Arama tarih sıralı döner; alaka için önce başlığın sorguya uyumu, sonra aramadaki sıra
        adaylar.sort(key=lambda a: (-filtre.baslik_puani(a.baslik, ar.sorgular), a.sira))
        for i, a in enumerate(adaylar):
            a.sira = i
        return adaylar

    def _arama_sayfasi(self, url: str, params: dict) -> str:
        """Misafir aramalarında forum 'X saniye bekleyin' diyebilir; o kadar bekleyip tekrar dener."""
        html = ""
        for _ in range(3):
            html = self.ag.get_text(url, params, sure=LISTE_SURESI)
            hata = BeautifulSoup(html, "html.parser").select_one(".blockMessage--error")
            m = re.search(r"(\d+)\s*(saniye|second)", hata.get_text(" ", strip=True), re.I) if hata else None
            if not m:
                return html
            self.ag._yol(url, params).unlink(missing_ok=True)
            log.info("%s: forum, arama için %s sn beklenmesini istedi", self.ad, m.group(1))
            uyu(int(m.group(1)) + 2)
        return html

    def _arama_satirlari(self, s: BeautifulSoup) -> list[Aday]:
        out = []
        for row in s.select("li.block-row"):
            a = row.select_one(".contentRow-title a[href]")
            if not a:
                continue
            dugum = next((m.group(1) for x in row.select(".contentRow-minor a[href]")
                          if (m := re.search(rf"/{self.bolum_yolu}/[^/]*\.(\d+)/?$", x["href"]))), None)
            if dugum and dugum not in self.dugumler:
                continue
            url = _konu_adresi(a["href"], self.site)
            yorum = -1
            for li in row.select(".contentRow-minor li"):
                m = re.fullmatch(r"[^:#]{2,20}:\s*([\d.,]+\s*[KkBbMm]?)", li.get_text(" ", strip=True))
                if m:
                    yorum = _sayi(m.group(1))
            out.append(Aday(kaynak="xenforo", kaynak_ad=self.ad, id=_konu_id(url),
                            baslik=_baslik(BeautifulSoup(str(a), "html.parser")), url=url,
                            yorum=yorum, tarih=_zaman(row.select_one("time"))))
        return out

    # Bölüm listesi taraması ---------------------------------------------
    def _liste_tara(self, ar, ilk: BeautifulSoup) -> list[Aday]:
        sira_param = {"yorum": {"order": "reply_count", "direction": "desc"},
                      "tarih": {"order": "post_date", "direction": "desc"}}.get(ar.siralama)
        if sira_param and not self.ag.izinli(self.adres, sira_param):
            sira_param = None          # robots.txt sıralama parametresini yasaklıyor: varsayılan sırayla gezilir
        sira_ad = sira_param["order"] if sira_param else "last_post_date"
        adaylar: dict[str, Aday] = {}
        for sayfa in range(1, ar.liste_sayfasi + 1):
            if sayfa == 1 and not sira_param:
                s = ilk
            else:
                url = self.adres if sayfa == 1 else urljoin(self.adres, f"page-{sayfa}")
                s = BeautifulSoup(self.ag.get_text(url, sira_param, sure=LISTE_SURESI), "html.parser")
            satirlar = [it for it in s.select(".structItem--thread")
                        if not it.find_parent(class_="structItemContainer-group--sticky")]
            if not satirlar:
                break
            for it in satirlar:
                a = self._liste_satiri(it, ar)
                if a and a.id not in adaylar:
                    a.sira = len(adaylar)
                    adaylar[a.id] = a
            if sayfa % 5 == 0:
                log.info("%s: %d liste sayfası tarandı, %d uygun başlık", self.ad, sayfa, len(adaylar))
            # Erken bitiş: forumun sıralaması gereği sonraki sayfalarda uygun konu kalmadıysa dur
            if sira_ad == "reply_count" and ar.min_yorum:
                yorumlar = [_sayi(dd[0].get_text()) for it in satirlar if (dd := it.select(".structItem-cell--meta dd"))]
                if yorumlar and max(yorumlar) < ar.min_yorum:
                    break
            if ar.tarih_bas and sira_ad in ("last_post_date", "post_date"):
                sec = ".structItem-latestDate" if sira_ad == "last_post_date" else ".structItem-startDate time"
                zamanlar = [_zaman(it.select_one(sec)) for it in satirlar]
                if zamanlar and max(zamanlar) < ar.tarih_bas:
                    break
            # Yalnız '*' ile her başlık uygundur: sıra yorum sayısına göre değilse ilk sayfalar yeter
            yeter = sira_param or (ar.siralama != "yorum" and all(q.strip() == "*" for q in ar.sorgular))
            if yeter and len(filtre.uygula(list(adaylar.values()), ar)[0]) >= ar.konu_sayisi * 2:
                break
            if not s.select_one(".pageNav-jump--next"):
                break
        liste = list(adaylar.values())
        if ar.siralama == "alaka" or not sira_param:
            # Alaka: önce başlığı sorguya tam uyanlar, sonra forumun sırası
            liste.sort(key=lambda a: (-filtre.baslik_puani(a.baslik, ar.sorgular, ar.forum_kelimeleri), a.sira))
            for i, a in enumerate(liste):
                a.sira = i
        log.info("%s: liste taraması bitti, %d uygun başlık", self.ad, len(liste))
        return liste

    def _liste_satiri(self, it: Tag, ar) -> Aday | None:
        a = self._satir(it)
        if a and not filtre.baslik_puani(a.baslik, ar.sorgular, ar.forum_kelimeleri):
            return None
        return a

    def _satir(self, it: Tag) -> Aday | None:
        a = it.select_one(".structItem-title a[data-tp-primary]") or \
            next((x for x in reversed(it.select(".structItem-title a[href]")) if "prefix_id" not in x["href"]), None)
        if not a:
            return None
        baslik = _baslik(BeautifulSoup(str(it.select_one(".structItem-title")), "html.parser"))
        dd = it.select(".structItem-cell--meta dd")
        url = urljoin(self.site, a["href"])
        sayfalar = [int(x.get_text()) for x in it.select(".structItem-pageJump a") if x.get_text().strip().isdigit()]
        return Aday(kaynak="xenforo", kaynak_ad=self.ad, id=_konu_id(url), baslik=baslik, url=url,
                    yorum=_sayi(dd[0].get_text()) if dd else -1,
                    tarih=_zaman(it.select_one(".structItem-startDate time")),
                    son_mesaj=_zaman(it.select_one(".structItem-latestDate")), son_sayfa=max(sayfalar, default=1))

    # ---- takip --------------------------------------------------------
    def takip_listesi(self, alt_sinir: int, sayfa_tavani: int) -> tuple[list[Aday], bool]:
        """Son mesajı alt_sinir'dan yeni olan tüm konular (başlığa bakılmaz), alt bölümler dahil (araştırmadaki forum
        araması da alt bölümleri kapsıyor). İkinci değer: sayfa tavanına takılıp eski kısım taranamadıysa True.
        Konu adresi verildiyse yalnız o konu döner (son sayfası ve son mesaj zamanıyla): yeni yorumları izlenir."""
        ilk = self._bolum_sayfasi()          # desteklenmeyen adreste açık uyarı
        if self.tek_konu:
            a = self.tek_konu
            a.son_sayfa = max((int(x.get_text()) for x in ilk.select(".pageNav-page a")
                               if x.get_text().strip().isdigit()), default=1)
            son = ilk if a.son_sayfa == 1 else BeautifulSoup(
                self.ag.get_text(urljoin(a.url, f"page-{a.son_sayfa}")), "html.parser")
            a.son_mesaj = max((m.tarih for m in self._mesajlar(son)), default=0)
            return [a], False
        sonuc: dict[str, Aday] = {}
        sira, gezilen, eksik = [self.adres], set(), False
        while sira and len(gezilen) < 30:
            dugum = sira.pop(0)
            if dugum in gezilen:
                continue
            gezilen.add(dugum)
            alt_dugumler, dolu = self._dugum_tara(dugum, alt_sinir, sayfa_tavani, sonuc, ilk=dugum == self.adres)
            eksik = eksik or dolu
            sira += [d for d in alt_dugumler if d not in gezilen]
        return list(sonuc.values()), eksik

    def _dugum_tara(self, adres: str, alt_sinir: int, sayfa_tavani: int, sonuc: dict, ilk: bool) -> tuple[list, bool]:
        """Bir bölümün konu listesini son mesaj sırasıyla gezer; sayfadaki konuların hepsi eskiyse durur.
        Döndürür: (alt bölüm adresleri, sayfa tavanına takıldı mı)."""
        alt_dugumler = []
        for sayfa in range(1, sayfa_tavani + 1):
            url = adres if sayfa == 1 else urljoin(adres, f"page-{sayfa}")
            s = BeautifulSoup(self.ag.get_text(url), "html.parser")
            if sayfa == 1:
                if ilk and not s.select_one(".structItem--thread, .structItemContainer"):
                    raise BicimHatasi(f"{self.adres} bir XenForo forum bölümü sayfası gibi görünmüyor.")
                if ilk:
                    self._adlandir(s)
                alt_dugumler = [urljoin(self.site, a["href"]) for a in s.select(".node-title a[href], a.subNodeLink[href]")
                                if re.search(r"[./]\d+/?$", a["href"])]
            normal = []
            for it in s.select(".structItem--thread"):
                a = self._satir(it)
                if not a:
                    continue
                a.kaynak_ad = self.ad
                if not it.find_parent(class_="structItemContainer-group--sticky"):
                    normal.append(a.son_mesaj)
                if a.son_mesaj >= alt_sinir:
                    sonuc.setdefault(a.id, a)
            if not normal or max(normal) < alt_sinir or not s.select_one(".pageNav-jump--next"):
                return alt_dugumler, False
        return alt_dugumler, True

    def sayfa_mesajlari(self, a: Aday, sayfa: int) -> list[Yorum]:
        url = a.url if sayfa == 1 else urljoin(a.url, f"page-{sayfa}")
        return self._mesajlar(BeautifulSoup(self.ag.get_text(url), "html.parser"))

    # ---- konu içi -----------------------------------------------------
    def konu_cek(self, a: Aday) -> Konu:
        s = BeautifulSoup(self.ag.get_text(a.url, sure=KONU_SURESI), "html.parser")
        sayfalar = [int(x.get_text()) for x in s.select(".pageNav-page a") if x.get_text().strip().isdigit()]
        son = max(sayfalar, default=1)
        mesajlar = self._mesajlar(s)
        if not mesajlar:
            # Sunucuda bozuk/silinmiş konu: site 200 koduyla kendi hata sayfasını ("Oops! We ran into some
            # problems") verir → konu sanılıp boş içerikle rapora girmesin; atlanır, yerine sıradaki alınır
            hata = s.select_one(".blockMessage:not(.blockMessage--important)")
            raise ValueError("sitede açılmıyor" + (f": {hata.get_text(' ', strip=True)[:120]}" if hata else ""))
        sayfa_basi = max(len(mesajlar), 1)
        alinacak = min(son, self.sayfa_siniri)
        sayfalar = sayfalari_al(self.ag, [urljoin(a.url, f"page-{p}") for p in range(2, alinacak + 1)], a.baslik)
        bozuk = sayfalar.count(None)
        for sayfa in filter(None, sayfalar):
            mesajlar += self._mesajlar(BeautifulSoup(sayfa, "html.parser"))
        # Çekim sırasında yeni mesaj gelirse sayfa sınırı kayar, aynı mesaj iki sayfada görünür
        gorulen: set[str] = set()
        mesajlar = [m for m in mesajlar if not m.id or not (m.id in gorulen or gorulen.add(m.id))]
        eksik = (son - alinacak + bozuk) * sayfa_basi
        if son > alinacak:
            log.info("%s: konu çok uzun (%d sayfa), ilk %d sayfa alındı", a.baslik[:50], son, alinacak)

        baslik_el = s.select_one(".p-title-value")
        ilk = mesajlar[0] if mesajlar else Yorum("", "", 0, 0, "")
        cevaplar = mesajlar[1:]
        return Konu(
            kaynak="xenforo", kaynak_ad=self.ad, id=_konu_id(a.url),
            baslik=_baslik(baslik_el) if baslik_el else a.baslik,
            url=a.url, yazar=ilk.yazar, tarih=ilk.tarih or a.tarih, puan=ilk.puan,
            yorum_sayisi=len(cevaplar) + eksik, metin=ilk.metin, alintilar=ilk.alintilar,
            yorumlar=cevaplar, eksik_yorum=eksik,
        )

    def _mesajlar(self, s: BeautifulSoup) -> list[Yorum]:
        sonuc = []
        # Makale tipi konularda (haber/duyuru) ilk mesaj message--article olarak gelir
        for m in s.select("article.message.message--post, article.message.message--article"):
            bb = m.select_one(".message-body .bbWrapper") or m.select_one(".bbWrapper")
            if not bb:
                continue
            metin, alintilar = bb_metin(bb)
            t = m.select_one(".message-attribution time[data-timestamp]") or m.select_one("time[data-timestamp]")
            sonuc.append(Yorum(
                id=(m.get("data-content") or "").removeprefix("post-"),
                yazar=m.get("data-author") or "?", tarih=_zaman(t),
                puan=begeni_sayisi(m), metin=metin, alintilar=alintilar,
            ))
        return sonuc


