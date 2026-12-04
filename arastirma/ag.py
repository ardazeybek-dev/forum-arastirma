"""Nazik HTTP istemcisi: önbellek, istekler arası bekleme, 429/5xx'te geri çekilme."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

log = logging.getLogger(__name__)
# Doğrulama sayfasının başlığı tümüyle bu ifadedir ("Just a moment..."); "Bir dakika içinde şarj olan telefon |
# DonanımHaber" gibi konu başlıkları eşleşmesin diye başlığın sonuna kadar bakılır
DOGRULAMA = re.compile(r"<title>\s*(?:Checking your browser[^<]*|Just a moment\W*|Attention Required![^<]*Cloudflare|"
                       r"DDoS-Guard\W*|Bir dakika\W*|Güvenlik kontrolü\W*)</title>|cf-browser-verification|"
                       r"challenge-platform/h/", re.I)
SOGUMA = (30, 60, 120, 180)   # yanıt veren site susunca sırayla beklenen saniyeler (toplam ~6,5 dk)
BEKLEME_TAVANI = 300          # site "1 saat bekle" dese de tek beklemede en fazla 5 dk (deneme sayısı zaten sınırlı)
YAVAS_TAVAN = 12.0            # site yavaşlayınca istekler arası beklemenin çıkabileceği en üst değer (sn)


# Paneldeki "Durdur": istek öncesi ve her beklemede bakılır (Reddit'in ~1 dk'lık beklemesi de anında kesilir)
DURDUR = threading.Event()


class Durduruldu(BaseException):
    """Kullanıcı araştırmayı durdurdu. BaseException: tek konuyu/aramayı atlayan 'except Exception' blokları bunu
    yutmasın, toplama döngüsüne kadar çıksın."""


def uyu(sn: float) -> None:
    if sn > 0 and DURDUR.wait(sn):
        raise Durduruldu
    if DURDUR.is_set():
        raise Durduruldu


# Kullanıcıya sunucu adresi yerine sitenin bilinen adı gösterilir ("arctic-shift.photon-reddit.com meşgul (422)"
# yerine "Reddit arşivi şu an çok yoğun")
SITE_ADLARI = {"arctic-shift.photon-reddit.com": "Reddit arşivi (Arctic Shift)", "reddit.com": "Reddit",
               "old.reddit.com": "Reddit", "hn.algolia.com": "Hacker News", "forum.donanimhaber.com": "DonanımHaber",
               "technopat.net": "Technopat", "techolay.net": "Techolay", "forum.shiftdelete.net": "ShiftDelete",
               "forumfiber.com": "ForumFiber"}


def internet_var() -> bool:
    """Herkese açık küçük bir sayfa yanıt veriyor mu (yalnız bir kaynak 'internet yok' ile düştükten sonra sorulur)."""
    try:
        requests.head("https://www.google.com/generate_204", timeout=8)
        return True
    except requests.RequestException:
        return False


def site_adi(adres: str) -> str:
    host = (urlparse(adres).netloc if "//" in adres else adres).lower().removeprefix("www.")
    return SITE_ADLARI.get(host, host)


def durum_nedeni(kod: int) -> str:
    """HTTP kodunun kullanıcının anlayacağı karşılığı (kodun kendisi yalnız günlük dosyasına yazılır)."""
    if kod in (422, 429):
        return "şu an çok yoğun"
    if kod >= 500:
        return "sunucusunda geçici bir sorun var"
    if kod in (401, 403):
        return "bu sayfaya erişime izin vermedi (giriş istiyor ya da otomatik erişimi kısıtlıyor)"
    if kod == 404:
        return "sayfayı bulamadı (silinmiş ya da taşınmış olabilir)"
    return "beklenmeyen bir yanıt verdi"


class EngelHatasi(RuntimeError):
    """Site isteği reddetti (403 vb.) — atlatmaya çalışılmaz."""


class MesgulHatasi(RuntimeError):
    """Site defalarca "meşgul" (429/5xx) dedi. Yalnızca o istek başarısız sayılır (tek konu atlanır)."""


class SayfaYanitsiz(MesgulHatasi):
    """Site açık ama tek bir sayfa yanıt vermiyor (sunucuda bozuk sayfa). Konunun o sayfası atlanır."""


def _internet_var() -> bool:
    """Bilinen iki adresten biri çözülebiliyor mu (tek sitenin adı mı yanlış, yoksa internet mi yok)."""
    import socket
    for host in ("www.google.com", "www.cloudflare.com"):
        try:
            socket.getaddrinfo(host, 443)
            return True
        except OSError:
            pass
    return False


# Bir site hiç bağlanamadıysa, internet yoklaması da yanıtsızsa ve o andan beri hiçbir site yanıt vermediyse internet
# kopuktur: sonraki kaynaklar 5 denemeyi (~1,5 dk) baştan beklemez (4 kaynakta "internet yok" mesajı ~7 dk sürüyordu)
_son_kopma = 0.0
_son_yanit = 0.0
KOPMA_HATIRLA = 600


class BaglantiHatasi(EngelHatasi):
    """Siteye hiç bağlanılamadı (internet yok, DNS, zaman aşımı). Kaynak "erişilemedi" sayılır; takipte durumu
    ilerlemez, sonraki taramada aynı aralık yeniden denenir."""


class InternetYok(BaglantiHatasi):
    """Site de, internet yoklaması da yanıt vermedi."""


class RobotsYasagi(RuntimeError):
    """Sitenin robots.txt dosyası bu adresi yasaklıyor — istek atılmaz."""


class Istemci:
    def __init__(self, user_agent: str, bekleme_sn: float, onbellek: Path, deneme: int = 5):
        self.oturum = requests.Session()
        self.oturum.headers.update({"User-Agent": user_agent, "Accept-Language": "tr,en;q=0.8"})
        self.bekleme_sn = bekleme_sn
        self.onbellek = onbellek
        self.onbellek.mkdir(parents=True, exist_ok=True)
        self.deneme = deneme
        self._son_istek = 0.0
        self._izin_zamani = 0.0    # sunucunun "kota doldu, şu kadar bekle" dediği an
        self.ag_istegi = 0
        self.onbellekten = 0
        self.robots = None          # Robots nesnesi verilirse yasak adreslere istek atılmaz
        self.son_url = ""           # son isteğin yönlendirmeler sonrası adresi
        self.taze = False           # True: önbellek ne okunur ne yazılır (takip taraması hep güncel sayfayı görmeli)
        self.cevap_aldi = False     # site bu çalışmada en az bir kez yanıt verdiyse kopma = geçici koruma, internet değil
        self._ilk_sureler: list[float] = []   # sitenin olağan yanıt süresi (ilk istekler)
        self.yavas_izle = True      # yavaş yanıtı yoğun istek koruması sayıp beklemeyi artır

    def _site_acik(self, url: str) -> bool:
        """Sitenin küçük bir sayfası (robots.txt) yanıt veriyor mu: takılan tek sayfayı sitenin susmasından ayırır."""
        global _son_yanit
        p = urlparse(url)
        try:
            self.oturum.get(f"{p.scheme}://{p.netloc}/robots.txt", timeout=15)
            _son_yanit = time.monotonic()
            return True
        except requests.RequestException:
            return False

    def _internet_acik(self) -> bool:
        """Bağlanılamayan tek site mi, internet mi: herkese açık küçük bir sayfa (yalnız hata anında istenir)."""
        try:
            self.oturum.head("https://www.google.com/generate_204", timeout=8)
            return True
        except requests.RequestException:
            return False

    def _sure_izle(self, sure: float, netloc: str) -> None:
        """Yanıtlar sitenin olağan süresinin çok üstüne çıktıysa site yavaşlatıyordur (yoğun istek koruması):
        istekler arası bekleme artırılır. DonanımHaber ~45 hızlı istekten sonra önce yavaşlayıp sonra dakikalarca susuyor."""
        if not self.yavas_izle:
            return
        if len(self._ilk_sureler) < 3:
            self._ilk_sureler.append(sure)
            return
        olagan = sorted(self._ilk_sureler)[1]
        if sure > max(2.0, 4 * olagan) and self.bekleme_sn < YAVAS_TAVAN:
            self.bekleme_sn = min(YAVAS_TAVAN, max(self.bekleme_sn * 1.5, self.bekleme_sn + 1))
            log.info("%s yavaş yanıt veriyor; siteyi yormamak için istekler arası bekleme %.0f sn'ye çıkarıldı",
                     netloc, self.bekleme_sn)

    def tam_url(self, url: str, params: dict | None = None) -> str:
        return requests.Request("GET", url, params=params).prepare().url

    def izinli(self, url: str, params: dict | None = None) -> bool:
        return self.robots is None or self.robots.izinli(self.tam_url(url, params))

    def robots_yukle(self, kok: str) -> None:
        """Sitenin robots.txt'sini okur; Crawl-delay ayarımızdan uzunsa ona uyulur. Dosya yoksa her şey serbesttir."""
        from .robots import Robots
        try:
            metin = self.get_text(kok.rstrip("/") + "/robots.txt", sure=24 * 3600)
        except FileNotFoundError:
            metin = ""
        self.robots = Robots(metin)
        if self.robots.bekleme and self.robots.bekleme > self.bekleme_sn:
            log.info("%s robots.txt bekleme süresi: %.0f sn", urlparse(kok).netloc, self.robots.bekleme)
            self.bekleme_sn = self.robots.bekleme

    def _yol(self, url: str, params: dict | None) -> Path:
        anahtar = url + "?" + json.dumps(params or {}, sort_keys=True)
        return self.onbellek / (hashlib.sha1(anahtar.encode()).hexdigest() + ".cache")

    def _bekle(self) -> None:
        gecen = time.monotonic() - self._son_istek
        if gecen < self.bekleme_sn:
            uyu(self.bekleme_sn - gecen)
        kalan = self._izin_zamani - time.monotonic()
        if kalan > 0:
            log.info("Site istek sınırı: %.0f sn bekleniyor (engellenmemek için normal bir bekleme)", kalan)
            uyu(kalan)

    def _kota(self, r: requests.Response) -> float | None:
        """x-ratelimit-* başlıklarını okur; kota bittiyse sıfırlanmaya kadar bekleme süresi döner."""
        h = {k.lower(): v for k, v in r.headers.items()}
        try:
            reset = float(h.get("x-ratelimit-reset", ""))
        except ValueError:
            return None
        kalan = h.get("x-ratelimit-remaining")
        if kalan is not None and float(kalan) < 1:
            return min(reset + 1, BEKLEME_TAVANI)
        return None

    def get_text(self, url: str, params: dict | None = None, onbellek: bool = True,
                 sure: float | None = None, tek_deneme: bool = False) -> str:
        """sure: önbellekteki kopya en fazla kaç saniyelik olabilir (None = süresiz). Konu listeleri ve
        aramalar kısa süreli tutulur ki aynı gün tekrar çalıştırınca yeni konular gelsin.
        tek_deneme: site açıkken yanıt vermeyen sayfa ikinci kez beklenmez (çağıran sonra kendisi yeniden dener)."""
        if not self.izinli(url, params):
            raise RobotsYasagi(f"robots.txt bu adrese izin vermiyor: {self.tam_url(url, params)}")
        if DURDUR.is_set():
            raise Durduruldu
        yol = self._yol(url, params)
        self.son_url = self.tam_url(url, params)
        onbellek = onbellek and not self.taze
        if onbellek and yol.exists() and (sure is None or time.time() - yol.stat().st_mtime < sure):
            self.onbellekten += 1
            return yol.read_text(encoding="utf-8")

        global _son_kopma, _son_yanit
        gecikme = self.bekleme_sn
        baglanti_yok = 0
        for i in range(self.deneme):
            self._bekle()
            self._son_istek = time.monotonic()
            self.ag_istegi += 1
            netloc = urlparse(url).netloc
            basla = time.monotonic()
            try:
                r = self.oturum.get(url, params=params, timeout=30)
            except requests.RequestException as e:
                baglanti_yok += 1
                dns_hatasi = "NameResolution" in repr(e) or "getaddrinfo" in repr(e)
                if dns_hatasi and baglanti_yok >= 2 and _internet_var():
                    # Adres çözülemiyor ama internet çalışıyor: site yok ya da adres yanlış; dakikalarca denenmez
                    raise BaglantiHatasi(f"{netloc} adında bir site bulunamadı; adresin doğru yazıldığını "
                                         "kontrol edin")
                log.debug("Ağ hatası ayrıntısı (%s): %s", url, e)
                if (baglanti_yok >= 2 and not self.cevap_aldi and _son_yanit < _son_kopma
                        and time.monotonic() - _son_kopma < KOPMA_HATIRLA):
                    break
                if i + 1 == self.deneme:
                    break
                if self._site_acik(url):
                    self.cevap_aldi = True
                    # Site açık ama bu sayfa yanıt vermiyor: sunucu tarafında bozuk sayfa (DonanımHaber'de dev
                    # konuların bazı sayfaları herkese zaman aşımı veriyor). Bir kez daha denenir, sonra atlanır.
                    if baglanti_yok >= 2 or tek_deneme:
                        raise SayfaYanitsiz(f"{self.tam_url(url, params)} yanıt vermiyor (site açık)")
                    continue
                if self.cevap_aldi:
                    # Az önce yanıt veren site tümden sustu: yoğun istek koruması ya da kısa kesinti. Birkaç
                    # dakikada açılır; kısa denemelerle pes edilirse kalan konular boşuna kaybolur.
                    bekle = SOGUMA[min(i, len(SOGUMA) - 1)]
                    log.info("%s şu an yanıt vermiyor; %.0f sn bekleniyor, "
                             "sonra kaldığı yerden devam edilecek (normal bir bekleme)", site_adi(netloc), bekle)
                    uyu(bekle)
                    self.oturum.cookies.clear()   # takılan sunucu oturumuna bağlı kalınmasın
                    self.bekleme_sn = min(YAVAS_TAVAN, max(self.bekleme_sn * 2, 5))
                    continue
                if not self._internet_acik():
                    # Hiç cevap alınmamışken internet de yoksa 6+13+26+52 sn beklemek boşuna: hemen söylenir
                    _son_kopma = time.monotonic()
                    raise InternetYok(f"{site_adi(url)} sitesine bağlanılamadı; internet bağlantınızı kontrol edin")
                log.warning("%s ile bağlantı kurulamadı; %.0f sn sonra yeniden deneniyor", site_adi(netloc), gecikme)
                uyu(gecikme)
                gecikme *= 2
                continue
            self.cevap_aldi = True
            _son_yanit = time.monotonic()
            self._sure_izle(time.monotonic() - basla, netloc)

            kota = self._kota(r)
            if kota:
                self._izin_zamani = time.monotonic() + kota
            if r.status_code == 200:
                self.son_url = r.url
                if not r.encoding or r.encoding.lower() == "iso-8859-1":
                    # Başlıkta karakter seti yoksa sayfanın kendi <meta charset> bildirimine bak (DonanımHaber: windows-1254)
                    m = re.search(rb"""<meta[^>]+charset=["']?([\w-]+)""", r.content[:4096], re.I)
                    r.encoding = m.group(1).decode() if m else "utf-8"
                if DOGRULAMA.search(r.text[:5000]):
                    # 200 koduyla gelen "tarayıcınız kontrol ediliyor" sayfası: site otomatik erişimi engelliyor.
                    # Atlatmaya çalışılmaz, önbelleğe de yazılmaz.
                    raise EngelHatasi(f"{site_adi(url)} otomatik erişimi engelliyor (tarayıcı doğrulaması istiyor)")
                if onbellek:
                    yol.write_text(r.text, encoding="utf-8")
                return r.text
            yavasla = r.status_code == 422 and "slow down" in r.text.lower()   # arşiv sunucusunun meşgul yanıtı
            if r.status_code == 429 or r.status_code >= 500 or yavasla:
                bekle = r.headers.get("Retry-After")
                sure = min(float(bekle) if bekle and bekle.isdigit() else max(gecikme, kota or 0), BEKLEME_TAVANI)
                if (yavasla or r.status_code == 429) and not (bekle and bekle.isdigit()):
                    # "yavaşla"/"çok istek" diyen site birkaç saniyede toparlanır; 1,5-2 sn'de tekrar sormak boşa
                    sure = max(sure, 6.0)
                if yavasla or r.status_code == 429:
                    # Hızımız fazla geldi: bu çalışmanın geri kalanında istekler seyreltilir (arşiv 1,5 sn aralıkla
                    # sorulunca art arda 429 verip arama ifadelerinin çoğunu düşürüyordu)
                    self.bekleme_sn = max(self.bekleme_sn, 4.0)
                if i + 1 == self.deneme:
                    break
                log.debug("%s → HTTP %s (%d/%d)", url, r.status_code, i + 1, self.deneme)
                log.info("%s %s; %s bekleyip tekrar deniyoruz (normal bir bekleme)", site_adi(url),
                         durum_nedeni(r.status_code), f"{sure:.0f} sn" if sure >= 1 else "birkaç saniye")
                uyu(sure)
                gecikme *= 2
                continue
            log.debug("%s → HTTP %s", url, r.status_code)
            if r.status_code in (401, 403):
                raise EngelHatasi(f"{site_adi(url)} {durum_nedeni(r.status_code)}")
            if r.status_code == 404:
                raise FileNotFoundError(url)
            raise MesgulHatasi(f"{site_adi(url)} {durum_nedeni(r.status_code)}; biraz sonra tekrar deneyin")
        if baglanti_yok == i + 1 and not self.cevap_aldi:
            if self._internet_acik():
                raise BaglantiHatasi(f"{site_adi(url)} sitesine bağlanılamadı (internet çalışıyor: site şu an "
                                     "kapalı ya da sizin ağınızdan erişilemiyor olabilir)")
            _son_kopma = time.monotonic()
            raise InternetYok(f"{site_adi(url)} sitesine bağlanılamadı; internet bağlantınızı kontrol edin")
        if baglanti_yok == self.deneme and self.cevap_aldi:
            raise BaglantiHatasi(f"{site_adi(url)} yanıt vermeyi durdurdu ve beklemeye rağmen "
                                 "açılmadı; bir süre sonra tekrar çalıştırın")
        raise MesgulHatasi(f"{site_adi(url)} şu an yanıt vermiyor; biraz sonra tekrar deneyin")

    def get_json(self, url: str, params: dict | None = None, sure: float | None = None):
        return json.loads(self.get_text(url, params, sure=sure))
