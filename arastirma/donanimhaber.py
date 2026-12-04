"""DonanımHaber forumu için toplayıcı (forum.donanimhaber.com).

Forumun BÖLÜM adresi verilir (ör. https://forum.donanimhaber.com/notebook-ultrabook-oyuncu-dizustu-tavsiye-bolumu--f2035).
Sitenin araması robots.txt ile yasak (/search.asp); konular bölüm listesi sayfa sayfa gezilerek bulunur ve başlıklar
sorgulara göre süzülür. robots.txt'nin yasakladığı adreslere (/api/, /alintila, …) istek atılmaz.

Sitenin iki özelliği:
  • Liste sayfası kayan penceredir: ?sayfa=N, 20·(N−1)+1. konudan başlayan 60 konu gösterir. Bu yüzden 1, 4, 7…
    sayfaları istenir; her istek 60 yeni konu getirir.
  • Listedeki tarih SON MESAJ zamanıdır, açılış değil. Açılış tarihi, cevapsız konulardan (son mesaj = açılış)
    toplanan "konu numarası → zaman" çapalarından tahmin edilir (konu numaraları zamanla artar); kesin tarih konu
    açılınca gelir ve aralık dışındaysa konunun geri kalanı indirilmez.
"""
from __future__ import annotations

import bisect
import logging
import re
from datetime import datetime, timedelta, timezone
from http.cookiejar import DefaultCookiePolicy
from urllib.parse import parse_qs, urljoin, urlparse

from bs4 import BeautifulSoup, Tag

from . import filtre
from .ag import BaglantiHatasi, EngelHatasi, Istemci
from .model import ANMA, Aday, Alinti, Konu, Yorum
from .xenforo import BicimHatasi, LISTE_SURESI, KONU_SURESI, TEK_KONU_SAYFA, _duz, _sayi, kisalt, sayfalari_al

log = logging.getLogger(__name__)
TR = timezone(timedelta(hours=3))     # Türkiye saati (yaz/kış uygulaması yok)
SAYFA_BASI = 20                       # konu sayfasında mesaj sayısı
PENCERE = 3                           # liste sayfası 60 konu = 3 adım (20'şer) gösterir
KATEGORI_SAYFA = 3                    # kategori adresinde bölüm başına en az bu kadar liste isteği (~180 konu)
AYLAR = {a: i for i, a in enumerate(["ocak", "şubat", "mart", "nisan", "mayıs", "haziran", "temmuz", "ağustos",
                                       "eylül", "ekim", "kasım", "aralık"], 1)}


def liste_zamani(metin: str, simdi: datetime | None = None) -> int:
    """'30 Eylül 2026; 17:12:11', 'Bugün; 22:03:31', 'Dün; 08:00:00' → unix zaman. Tanınmayan biçim → 0."""
    metin = " ".join(metin.split()).lower()
    simdi = simdi or datetime.now(TR)
    saat = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", metin)
    hms = (int(saat.group(1)), int(saat.group(2)), int(saat.group(3) or 0)) if saat else (0, 0, 0)
    if metin.startswith(("bugün", "dün")):
        gun = simdi.date() - timedelta(days=0 if metin.startswith("bugün") else 1)
        return int(datetime(gun.year, gun.month, gun.day, *hms, tzinfo=TR).timestamp())
    m = re.match(r"(\d{1,2})\s+(\w+)\s+(\d{4})", metin)
    if m and m.group(2) in AYLAR:
        return int(datetime(int(m.group(3)), AYLAR[m.group(2)], int(m.group(1)), *hms, tzinfo=TR).timestamp())
    return 0


def sira_duzelt(satirlar: list[dict], ust: int = 0) -> int:
    """Site, başka bir ayın aynı günündeki mesajı da 'Bugün; …' / 'Dün; …' diye gösteriyor (ör. 1 Eylül'deki mesaj
    1 Ekim'de 'Bugün'). Liste son mesaja göre azalan sıralı olduğundan bir satır öncekinden yeni olamaz: öyleyse
    gün ve saat korunarak ay geriye kaydırılır. ust: bir önceki sayfanın son satırının zamanı. Yeni ust'u döndürür.
    Sabit konular sıralamanın dışında, en üsttedir; hesaba katılmaz."""
    for r in satirlar:
        if r.get("sabit"):
            continue
        if r.get("goreli") and ust and r["son"] > ust:
            d = datetime.fromtimestamp(r["son"], TR)
            for geri in range(1, 13):
                yil, ay = divmod(d.year * 12 + d.month - 1 - geri, 12)
                try:
                    aday = int(d.replace(year=yil, month=ay + 1).timestamp())
                except ValueError:          # o ayda bu gün yok (ör. 31)
                    continue
                if aday <= ust:
                    r["son"] = aday
                    break
            else:
                r["son"] = ust
        if r["son"]:
            ust = r["son"]
    return ust


def _iso(el: Tag | None) -> int:
    try:
        return int(datetime.fromisoformat(el["datetime"]).timestamp()) if el and el.get("datetime") else 0
    except ValueError:
        return 0


def _gercek_adres(href: str) -> str:
    """/ExternalLinkRedirect?…&url=https%3a… → asıl adres (yönlendirme sayfasına istek atılmaz)."""
    if "externallinkredirect" in href.lower():
        return parse_qs(urlparse(href).query).get("url", [href])[0]
    return href


def dh_metin(kap: Tag) -> tuple[str, list[Alinti]]:
    """DonanımHaber .msg → (düz metin, alıntılar). Yeni (Quill) ve eski (tablo) mesaj biçimlerinin ikisi de okunur."""
    kap = BeautifulSoup(str(kap), "html.parser")
    for gereksiz in kap.select("script, style, img.countme, .ql-emoji, img.ap"):
        gereksiz.decompose()      # emoji görsellerinin alt yazısı konu başlığıdır; metne karışmasın
    for og in kap.select(".ql-og"):      # bağlantı önizleme kartı → yalnızca adres
        a = og.select_one("a[href]")
        og.replace_with(f" {_gercek_adres(a['href'])} " if a else " ")
    for sp in kap.select("span.mention"):
        ad = sp.get_text(strip=True).lstrip("@")
        sp.replace_with(ANMA.format(ad))
    alintilar = []
    for q in kap.select("blockquote.quote"):
        if q.find_parent("blockquote", class_="quote"):
            continue                      # iç içe alıntı: dıştaki ile birlikte gider
        satirlar = _duz(q).splitlines()
        yazar, govde = "", []
        for i, s in enumerate(satirlar):
            m = re.match(r"(?:orijinalden\s+)?alıntı:\s*(.*)$", s.strip(), re.I)
            if m:
                yazar, govde = m.group(1).strip(), satirlar[i + 1:]
                break
        else:
            govde = [s for s in satirlar if s.strip().lower() != "quote:"]
        alintilar.append(Alinti(yazar=yazar, metin="\n".join(govde).strip()))
        q.decompose()
    for img in kap.select("img"):
        img.replace_with(" [görsel] ")
    for v in kap.select("iframe, video"):
        v.replace_with(" [video] ")
    for a in kap.select("a[href]"):
        adres = _gercek_adres(a["href"])
        yazi = a.get_text(strip=True)
        if adres.startswith("http") and (yazi.startswith(("http", "www.")) or "..." in yazi or "…" in yazi):
            a.replace_with(adres)
    return _duz(kap), alintilar


class TarihCapalari:
    """Konu numarası → açılış zamanı. Numaralar zamanla arttığı için iki çapa arasındaki konunun zamanı doğrusal
    olarak tahmin edilir; çapaların dışında kalan konu için en yakın çapa bir sınırdır."""

    def __init__(self):
        self._n: list[int] = []
        self._t: list[int] = []

    def ekle(self, n: int, t: int) -> None:
        i = bisect.bisect_left(self._n, n)
        if i < len(self._n) and self._n[i] == n:
            return
        self._n.insert(i, n)
        self._t.insert(i, t)

    def tahmin(self, n: int, ust_sinir: int = 0) -> int:
        """Açılış zamanı tahmini; ust_sinir (son mesaj zamanı) aşılmaz. Çapa yoksa 0 (bilinmiyor)."""
        if not self._n:
            return 0
        i = bisect.bisect_left(self._n, n)
        if i < len(self._n) and self._n[i] == n:
            t = self._t[i]
        elif i == 0:
            t = self._t[0]           # en eski çapadan da eski: en geç o zaman açılmış
        elif i == len(self._n):
            t = self._t[-1]          # en yeni çapadan da yeni: en erken o zaman açılmış
        else:
            n0, n1, t0, t1 = self._n[i - 1], self._n[i], self._t[i - 1], self._t[i]
            t = t0 + (t1 - t0) * (n - n0) // max(n1 - n0, 1)
        return min(t, ust_sinir) if ust_sinir else t


class DonanimHaberToplayici:
    tur = "donanimhaber"

    def __init__(self, forum_url: str, istemci: Istemci, sayfa_siniri: int = 50):
        self.ag = istemci
        # ASP.NET oturum çerezi (ASP.NET_SessionId) taşıyan istekler sunucuda sırayla kilitlenir: biri takılınca
        # sonrakiler de dakikalarca bekler. Çerezsiz istek nginx önbelleğinden gelir, siteyi de daha az yorar.
        istemci.oturum.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        istemci.oturum.cookies.clear()
        self.adres = forum_url.split("?")[0].split("#")[0].rstrip("/")
        p = urlparse(self.adres)
        self.site = f"{p.scheme}://{p.netloc}"
        self.site_adi = "DonanımHaber"
        self.ad = self.site_adi
        self.sayfa_siniri = sayfa_siniri
        self.ar = None
        self.tek_konu: Aday | None = None
        self._bas = (istemci.ag_istegi, istemci.onbellekten)

    @property
    def veri_yolu(self) -> str:
        return f"{self.site_adi} herkese açık forum sayfaları (bölüm listesi taraması)"

    def istek_sayisi(self) -> int:
        return self.ag.ag_istegi - self._bas[0]

    def sayfa_sayisi(self) -> int:
        return self.istek_sayisi() + self.ag.onbellekten - self._bas[1]

    # ---- konu bulma ---------------------------------------------------
    def _bolum_sayfasi(self, kategori_olur: bool = False) -> BeautifulSoup | list[str]:
        """Bölüm sayfasını getirir. KONU adresi verilmişse yalnız o konu alınır/izlenir → self.tek_konu dolar.
        kategori_olur (araştırma): 'Finans Forumları' gibi yalnız alt bölümleri listeleyen bir KATEGORİ adresiyse alt
        bölümlerin adresleri döner (kategori verilince altındaki bölümlerin hepsinde aranır)."""
        if self.ag.robots is None:
            self.ag.robots_yukle(self.site)
        sayfa = self.ag.get_text(self.adres, sure=LISTE_SURESI)
        ilk = BeautifulSoup(sayfa, "html.parser")
        konu = re.search(r"^(.*--(\d+))(?:-\d+)?$", urlparse(self.adres).path)
        if konu and not ilk.select(".kl-icerik-satir .kl-konu a[href]") and self._mesajlar(ilk):
            # Kullanıcı tek bir konunun linkini verip "bu konudan veri çekecek mi" diye denedi; bölümün tamamı
            # taranıyordu (TTNET: 80 dk, 87 konu). Konu adresi = yalnız o konu, tüm sayfalarıyla.
            h1 = ilk.select_one("h1")
            url = self.site + konu.group(1)
            baslik = " ".join(h1.get_text(" ", strip=True).split()) if h1 else url
            self.ad = f"{self.site_adi} · Konu: {kisalt(baslik)}"
            self.tek_konu = Aday(kaynak=self.tur, kaynak_ad=self.ad, id=konu.group(2), url=url, yorum=-1, tarih=0,
                                 baslik=baslik)
            self.sayfa_siniri = max(self.sayfa_siniri, TEK_KONU_SAYFA)
            log.info("%s: verilen adres bir konu; yalnız bu konu alınacak (tüm sayfaları): %s", self.site_adi,
                     self.tek_konu.baslik[:80])
            return ilk
        if not ilk.select(".kl-icerik-satir .kl-konu a[href]"):
            # Bölüm yerine bir KONU adresi yapıştırılmışsa konunun bölümü (içerik haritasındaki son bölüm) taranır
            yol = re.findall(r'"item"\s*:\s*"(https://forum\.donanimhaber\.com/[^"#?]+--f\d+)"', sayfa)
            if yol:
                self.adres = yol[-1]
                log.info("Verilen adres bir konu; konunun bölümü taranıyor: %s", self.adres)
                ilk = BeautifulSoup(self.ag.get_text(self.adres, sure=LISTE_SURESI), "html.parser")
        if not ilk.select(".kl-icerik-satir .kl-konu a[href]"):
            alt = list(dict.fromkeys(urljoin(self.site, x["href"]) for x in ilk.select(".forumkonusuicerigi a[href]")
                                     if re.search(r"--f\d+$", x["href"])))
            if alt and kategori_olur:
                return alt
            raise BicimHatasi(f"{self.adres} bir DonanımHaber forum bölümü sayfası gibi görünmüyor. Konuların "
                              "listelendiği BÖLÜM sayfasının adresini yazın (ör. …/notebook-…-bolumu--f2035)."
                              + (" Kategori adresleri yalnız araştırmada kullanılabilir; takip için alt bölümün "
                                 "adresini verin." if alt else ""))
        return ilk

    def adaylar(self, ar) -> list[Aday]:
        ilk = self._bolum_sayfasi(kategori_olur=True)
        if self.tek_konu:
            return [self.tek_konu]          # self.ar boş kalır: açıkça verilen konu tarih aralığıyla elenmez
        self.ar = ar
        if not isinstance(ilk, list):
            return self._bolum_adaylari(ar, ilk)
        kategori, alt = self.adres, ilk
        # Başlıkta "Finans Forumları + Yeni Alt Forum Aç ?": kategori adı başlıktaki bağlantıdır
        h1 = BeautifulSoup(self.ag.get_text(kategori, sure=LISTE_SURESI), "html.parser").select_one("h1")
        kat = h1 and (h1.select_one("a") or h1)
        kat_ad = " ".join(kat.get_text(" ", strip=True).split()) if kat else "kategori"
        # Liste sayfası bütçesi bölümlere paylaştırılır: 18 bölüm × 30 sayfa yavaş sitede ~1,5 saat sürerdi
        sayfa = max(KATEGORI_SAYFA, ar.liste_sayfasi // len(alt))
        log.info("%s · %s bir kategori: altındaki %d bölümün hepsi taranacak", self.site_adi, kat_ad, len(alt))
        hepsi: list[Aday] = []
        for u in alt:
            self.adres = u
            try:
                hepsi += self._bolum_adaylari(ar, BeautifulSoup(self.ag.get_text(u, sure=LISTE_SURESI), "html.parser"),
                                              sayfa)
            except (BaglantiHatasi, EngelHatasi):
                if not hepsi:
                    raise
                break
            except Exception as e:  # noqa: BLE001 — tek alt bölüm (kaldırılmış vb.) kategorinin tamamını düşürmesin
                log.warning("%s: alt bölüm taranamadı, atlandı (%s): %s", self.site_adi, u, e)
        self.adres, self.ad = kategori, f"{self.site_adi} · {kat_ad} ({len(alt)} bölüm)"
        # Üst bölüm alt bölümün konularını da listeleyebiliyor: aynı konu iki kez indirilmesin
        tekil: dict[str, Aday] = {}
        for a in hepsi:
            tekil.setdefault(a.id, a)
        hepsi = list(tekil.values())
        # Bölümler iç içe: her bölümün en uygun başlıkları öne, aynı güçte olanlar bölüm sırasıyla
        hepsi.sort(key=lambda a: (-filtre.baslik_puani(a.baslik, ar.sorgular, ar.forum_kelimeleri), a.sira))
        for i, a in enumerate(hepsi):
            a.sira = i
        return hepsi

    def _bolum_adaylari(self, ar, ilk: BeautifulSoup, liste_sayfasi: int | None = None) -> list[Aday]:
        kanonik = ilk.select_one("link[rel=canonical]")
        self.adres = (kanonik["href"] if kanonik and kanonik.get("href") else self.ag.son_url).split("?")[0]
        bolum = ilk.select_one("h1")
        if bolum:
            self.ad = f"{self.site_adi} · {' '.join(bolum.get_text(' ', strip=True).split())}"
        son_sayfa = max((int(m.group(1)) for a in ilk.select("a[href*='sayfa=']")
                         if (m := re.search(r"sayfa=(\d+)", a["href"]))), default=1)

        capalar = TarihCapalari()
        satirlar: dict[str, dict] = {}
        ust = 0
        for istek in range(liste_sayfasi or ar.liste_sayfasi):
            sayfa = 1 + istek * PENCERE
            if sayfa > son_sayfa:
                break
            s = ilk if sayfa == 1 else BeautifulSoup(
                self.ag.get_text(self.adres, {"sayfa": sayfa}, sure=LISTE_SURESI), "html.parser")
            okunan = [r for it in s.select(".kl-icerik-satir:not(.reklam)") if (r := self._liste_satiri(it))]
            if not okunan:
                break
            ust = sira_duzelt(okunan, ust)
            for r in okunan:
                if r["yorum"] == 0 and r["son"]:
                    capalar.ekle(int(r["id"]), r["son"])     # cevapsız konu: son mesaj = açılış
                satirlar.setdefault(r["id"], r)
            if (istek + 1) % 5 == 0:
                log.info("%s: %d liste sayfası tarandı, %d konu görüldü", self.ad, istek + 1, len(satirlar))
            # Liste son mesaja göre dizili: sayfadaki tüm konular aralığın başından eskiyse sonrakiler de eskidir
            zamanlar = [r["son"] for r in okunan if r["son"] and not r["sabit"]]
            if ar.tarih_bas and zamanlar and max(zamanlar) < ar.tarih_bas:
                break
            # Yalnız '*' ile her başlık uygundur: sıra yorum sayısına göre değilse ilk sayfalar yeter
            if ar.siralama != "yorum" and all(q.strip() == "*" for q in ar.sorgular) and \
                    len(filtre.uygula([Aday(kaynak=self.tur, kaynak_ad=self.ad, id=r["id"], baslik=r["baslik"],
                                            url=r["url"], yorum=r["yorum"], metin=r["ozet"],
                                            tarih=capalar.tahmin(int(r["id"]), r["son"]))
                                       for r in satirlar.values()], ar)[0]) >= ar.konu_sayisi * 2:
                break

        adaylar = []
        for r in satirlar.values():
            if not filtre.baslik_puani(r["baslik"], ar.sorgular, ar.forum_kelimeleri):
                continue
            adaylar.append(Aday(kaynak=self.tur, kaynak_ad=self.ad, id=r["id"], baslik=r["baslik"], url=r["url"],
                                yorum=r["yorum"], tarih=capalar.tahmin(int(r["id"]), r["son"]),
                                sira=len(adaylar), metin=r["ozet"], son_mesaj=r["son"]))
        # Alaka: önce başlığı sorguya tam uyanlar, sonra forumun sırası (son mesaj)
        adaylar.sort(key=lambda a: (-filtre.baslik_puani(a.baslik, ar.sorgular, ar.forum_kelimeleri), a.sira))
        for i, a in enumerate(adaylar):
            a.sira = i
        log.info("%s: liste taraması bitti, %d konu içinde %d uygun başlık", self.ad, len(satirlar), len(adaylar))
        return adaylar

    def _liste_satiri(self, it: Tag) -> dict | None:
        a = it.select_one(".kl-konu a[href]")
        m = re.search(r"--(\d+)$", a["href"]) if a else None
        if not m:
            return None                  # reklam ya da konu olmayan satır
        cevap = it.select_one(".kl-cevap")
        son = it.select_one(".kl-sonmesaj span")
        son_metin = son.find(string=True, recursive=False) if son else None
        zaman = liste_zamani(str(son_metin or ""))
        if son_metin and not zaman:
            log.debug("Tanınmayan liste tarihi: %r", str(son_metin).strip())
        return {"id": m.group(1), "url": urljoin(self.site, a["href"]),
                "baslik": " ".join(a.get_text(" ", strip=True).split()),
                "ozet": a.get("title", ""), "yorum": _sayi(cevap.get_text()) if cevap else -1, "son": zaman,
                "goreli": str(son_metin or "").strip().lower().startswith(("bugün", "dün")),
                "sabit": a.get_text(" ", strip=True).lower().startswith("sabit konu")}

    # ---- takip --------------------------------------------------------
    def takip_listesi(self, alt_sinir: int, sayfa_tavani: int) -> tuple[list[Aday], bool]:
        """Son mesajı alt_sinir'dan yeni olan tüm konular (başlığa bakılmaz). İkinci değer: sayfa tavanına takılıp
        eski kısım taranamadıysa True. Listedeki 'Bugün; …' saatleri şimdiki zamanı geçemez (gece yarısı kayması).
        Konu adresi verildiyse yalnız o konu döner (son sayfası ve son mesaj zamanıyla): yeni yorumları izlenir."""
        ilk = self._bolum_sayfasi()
        if self.tek_konu:
            a = self.tek_konu
            a.son_sayfa = max((int(m.group(1)) for x in ilk.select("a[href]")
                               if (m := re.search(rf"--{a.id}-(\d+)$", x["href"]))), default=1)
            son = ilk if a.son_sayfa == 1 else BeautifulSoup(self.ag.get_text(f"{a.url}-{a.son_sayfa}"), "html.parser")
            a.son_mesaj = max((m.tarih for m in self._mesajlar(son)), default=0)
            return [a], False
        simdi = int(datetime.now(TR).timestamp())
        sonuc: dict[str, Aday] = {}
        son_sayfa, ust = 1, 0
        for istek in range(sayfa_tavani):
            sayfa = 1 + istek * PENCERE
            if sayfa > son_sayfa:
                return list(sonuc.values()), False
            s = BeautifulSoup(self.ag.get_text(self.adres, {"sayfa": sayfa} if sayfa > 1 else None), "html.parser")
            if sayfa == 1:
                if not s.select(".kl-icerik-satir .kl-konu a[href]"):
                    raise BicimHatasi(f"{self.adres} bir DonanımHaber forum bölümü sayfası gibi görünmüyor.")
                kanonik = s.select_one("link[rel=canonical]")
                self.adres = (kanonik["href"] if kanonik and kanonik.get("href") else self.ag.son_url).split("?")[0]
                bolum = s.select_one("h1")
                if bolum:
                    self.ad = f"{self.site_adi} · {' '.join(bolum.get_text(' ', strip=True).split())}"
                son_sayfa = max((int(m.group(1)) for x in s.select("a[href*='sayfa=']")
                                 if (m := re.search(r"sayfa=(\d+)", x["href"]))), default=1)
            okunan = [r for it in s.select(".kl-icerik-satir:not(.reklam)") if (r := self._liste_satiri(it))]
            if not okunan:
                return list(sonuc.values()), False
            ust = sira_duzelt(okunan, ust)
            for r in okunan:
                son = min(r["son"], simdi)
                if son >= alt_sinir and r["id"] not in sonuc:
                    sonuc[r["id"]] = Aday(kaynak=self.tur, kaynak_ad=self.ad, id=r["id"], baslik=r["baslik"],
                                          url=r["url"], yorum=r["yorum"], tarih=0, metin=r["ozet"], son_mesaj=son,
                                          son_sayfa=r["yorum"] // SAYFA_BASI + 1 if r["yorum"] >= 0 else 1)
            zamanlar = [r["son"] for r in okunan if r["son"] and not r["sabit"]]
            if zamanlar and max(zamanlar) < alt_sinir:
                return list(sonuc.values()), False
        return list(sonuc.values()), True

    def sayfa_mesajlari(self, a: Aday, sayfa: int) -> list[Yorum]:
        url = a.url if sayfa == 1 else f"{a.url}-{sayfa}"
        return self._mesajlar(BeautifulSoup(self.ag.get_text(url), "html.parser"))

    # ---- konu içi -----------------------------------------------------
    def konu_cek(self, a: Aday) -> Konu:
        s = BeautifulSoup(self.ag.get_text(a.url, sure=KONU_SURESI), "html.parser")
        kanonik = s.select_one("link[rel=canonical]")
        url = (kanonik["href"] if kanonik and kanonik.get("href") else self.ag.son_url).split("?")[0].split("#")[0]
        if urlparse(url).netloc != urlparse(self.site).netloc:
            # Haberin yorum konusu: kanonik adres haber sitesini (www.donanimhaber.com) gösteriyor, sonraki sayfalar
            # orada 404 verip konu atlanıyordu (bir denemede 96 konudan 10'u)
            url = self.ag.son_url.split("?")[0].split("#")[0]
        mesajlar = self._mesajlar(s)
        ilk = next((m for m in mesajlar if m.id == a.id), mesajlar[0] if mesajlar else Yorum("", "", 0, 0, ""))
        if self.ar and ilk.tarih and filtre.tarih_disi(ilk.tarih, self.ar):
            raise filtre.TarihDisi(a.url)     # geri kalan sayfalar boşuna indirilmesin

        son = max((int(m.group(1)) for x in s.select("a[href]")
                   if (m := re.search(rf"--{a.id}-(\d+)$", x["href"]))), default=1)
        alinacak = min(son, self.sayfa_siniri)
        gorulen = {m.id for m in mesajlar}
        sayfalar = sayfalari_al(self.ag, [f"{url}-{p}" for p in range(2, alinacak + 1)], a.baslik)
        bozuk = sayfalar.count(None)
        for sayfa in filter(None, sayfalar):
            for m in self._mesajlar(BeautifulSoup(sayfa, "html.parser")):
                if m.id not in gorulen:
                    gorulen.add(m.id)
                    mesajlar.append(m)
        cevaplar = [m for m in mesajlar if m is not ilk]
        eksik = bozuk * SAYFA_BASI
        if son > alinacak:
            eksik = max(a.yorum - len(cevaplar), 0) if a.yorum >= 0 else (son - alinacak) * SAYFA_BASI
            log.info("%s: konu çok uzun (%d sayfa), ilk %d sayfa alındı", a.baslik[:50], son, alinacak)

        h1 = s.select_one("h1")
        return Konu(
            kaynak=self.tur, kaynak_ad=self.ad, id=a.id,
            baslik=" ".join(h1.get_text(" ", strip=True).split()) if h1 else a.baslik,
            url=url, yazar=ilk.yazar, tarih=ilk.tarih or a.tarih, puan=ilk.puan,
            yorum_sayisi=len(cevaplar) + eksik, metin=ilk.metin, alintilar=ilk.alintilar,
            yorumlar=cevaplar, eksik_yorum=eksik,
        )

    def _mesajlar(self, s: BeautifulSoup) -> list[Yorum]:
        sonuc = []
        for m in s.select("article.kl-icerik-satir"):
            govde = m.select_one(".icerik .msg")
            if not govde:
                continue
            bolum = m.select_one("section[id^=messTable_]")
            capa = m.select_one(".ki-cevaphakkinda a[name]")
            mid = bolum["id"].removeprefix("messTable_") if bolum else (capa["name"] if capa else "")
            yazar = m.select_one(".ki-kullaniciadi")
            begeni = m.select_one(".mesaj-topluluk .like")
            metin, alintilar = dh_metin(govde)
            sonuc.append(Yorum(
                id=mid, yazar=yazar.get_text(strip=True) if yazar else "?",
                tarih=_iso(m.select_one(".ki-cevaptarihi time")),
                puan=_sayi(begeni.get_text()) if begeni else 0, metin=metin, alintilar=alintilar,
            ))
        return sonuc
