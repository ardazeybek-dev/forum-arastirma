"""ayarlar.yaml okuma ve doğrulama. Hatalar kullanıcının anlayacağı Türkçe mesajla, satır numarasıyla döner."""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import yaml

from .yollar import kokten

SIRALAMALAR = {"alaka": "alaka düzeyi", "yorum": "yorum sayısı", "tarih": "tarih (en yeni önce)"}
GECERSIZ_DOSYA_KARAKTERI = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WINDOWS_AYRILMIS = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)(\..*)?", re.I)
KLASOR_AD_TAVANI = 70    # ad yolda iki kez geçer (Sonuçlar\<ad>\<tarih>\<ad>_<tarih>.md); 260 karakter sınırı aşılmasın


def klasor_adi(ad: str, yedek: str) -> str:
    """Araştırma/takip adından klasör ve dosya adı: geçersiz karakterler '_', Windows'un ayrılmış adları (nul, con)
    '_' ekiyle, uzun adlar kısaltılır."""
    ad = GECERSIZ_DOSYA_KARAKTERI.sub("_", ad).strip(" .")[:KLASOR_AD_TAVANI].strip(" .")
    if WINDOWS_AYRILMIS.fullmatch(ad):
        ad += "_"
    return ad or yedek


def _vurgu(sorgular: list[str]) -> list[str]:
    """Raporda kalın yazılacak kelimeler: soru/dolgu kelimeleri ('nasıl', 'için') hariç."""
    from .filtre import DOLGU, arama_disi_temizle, sadelestir   # döngüsel içe aktarma olmasın diye burada
    # '-oyun' / 'NOT oyun' hariç tutulan kelimedir, vurgulanmaz
    return sorted({w for s in sorgular for w in arama_disi_temizle(s).split()
                   if (len(w) >= 3 or (len(w) == 2 and w.isupper())) and sadelestir(w) not in DOLGU},
                  key=str.lower)


class AyarHatasi(ValueError):
    """Ayar dosyasındaki hata; mesajı doğrudan kullanıcıya gösterilir."""


@dataclass
class Arastirma:
    ad: str
    sorgular: list[str]
    reddit: list[str] = field(default_factory=list)       # subreddit adları
    forumlar: list[str] = field(default_factory=list)     # forum bölümü adresleri
    hackernews: bool = False                              # Hacker News (global, İngilizce)
    konu_sayisi: int = 50                                 # her kaynak için
    haric: list[str] = field(default_factory=list)
    min_yorum: int = 0
    tarih_bas: int | None = None                          # unix zaman, dahil
    tarih_son: int | None = None
    tarih_metni: str = ""
    siralama: str = "alaka"
    vurgula: list[str] = field(default_factory=list)
    forum_kelimeleri: list[str] = field(default_factory=list)
    liste_sayfasi: int = 30                               # forum başına gezilecek en fazla liste sayfası
    aktif: bool = True

    @property
    def klasor_adi(self) -> str:
        return klasor_adi(self.ad, "arastirma")

    @property
    def vurgu_kelimeleri(self) -> list[str]:
        if self.vurgula:
            return self.vurgula
        return _vurgu(self.sorgular)

    def ozet(self) -> str:
        p = []
        if self.reddit:
            p.append("Reddit: " + ", ".join(f"r/{s}" for s in self.reddit))
        if self.forumlar:
            p.append("Forum: " + ", ".join(urlparse(f).netloc.removeprefix("www.") for f in self.forumlar))
        if getattr(self, "hackernews", False):
            p.append("Hacker News")
        return " · ".join(p)


@dataclass
class Takip:
    """Sürekli takip: ilk taramada başlangıç noktası konur, sonra yalnızca son taramadan bu yana gelen yeni konu ve
    yorumlar alınır."""
    ad: str
    sorgular: list[str]
    reddit: list[str] = field(default_factory=list)
    forumlar: list[str] = field(default_factory=list)
    hackernews: bool = False
    haric: list[str] = field(default_factory=list)
    min_yorum: int = 0
    forum_kelimeleri: list[str] = field(default_factory=list)
    baslangic_metni: str = "son 1 gün"
    baslangic: int = 0                                    # ilk taramada bu zamandan sonrası alınır (unix)
    klasor: Path | None = None                            # .md dosyalarının yazılacağı klasör
    liste_sayfasi: int = 200                              # uzun aradan sonra (PC kapalı kaldı) hareketli bölüm için geniş
    aktif: bool = True

    @property
    def klasor_adi(self) -> str:
        return klasor_adi(self.ad, "takip")

    @property
    def vurgu_kelimeleri(self) -> list[str]:
        return _vurgu(self.sorgular)

    def ozet(self) -> str:
        return Arastirma.ozet(self)


@dataclass
class Ayarlar:
    arastirmalar: list[Arastirma]
    cikti_klasoru: Path
    onbellek_klasoru: Path
    kullanici_maskele: bool = True
    parca_karakter: int = 300_000
    benzer_baslik_esigi: int = 90
    konu_sayfa_siniri: int = 50          # forum konusunda en fazla kaç sayfa okunur (~20 mesaj/sayfa)
    ag: dict = field(default_factory=dict)
    takipler: list[Takip] = field(default_factory=list)
    dosya: Path | None = None


# ---- yardımcılar ------------------------------------------------------------
def _liste(d: dict, ad: str, yer: str) -> list[str]:
    v = d.get(ad)
    if v is None or v == "":
        return []
    if isinstance(v, (str, int, float)):
        v = [v]
    if not isinstance(v, list):
        raise AyarHatasi(f"{yer}: '{ad}' bir liste olmalı, örnek: {ad}: [kelime1, kelime2]")
    return [str(x).strip() for x in v if x is not None and str(x).strip()]


def _sayi(d: dict, ad: str, yer: str, varsayilan: int, en_az: int = 0) -> int:
    v = d.get(ad, varsayilan)
    if v is None:
        return varsayilan
    try:
        n = int(v)
    except (TypeError, ValueError):
        raise AyarHatasi(f"{yer}: '{ad}' bir sayı olmalı (yazılan: {v!r})") from None
    if n < en_az:
        raise AyarHatasi(f"{yer}: '{ad}' en az {en_az} olmalı (yazılan: {n})")
    return n


def _tarih_coz(s: str) -> datetime:
    for bicim in ("%Y-%m-%d", "%d.%m.%Y", "%d/%m/%Y", "%Y.%m.%d"):
        try:
            return datetime.strptime(s.strip(), bicim)
        except ValueError:
            pass
    raise ValueError(s)


BIRIM = {"saat": 1 / 24, "gün": 1, "gun": 1, "hafta": 7, "ay": 30, "yıl": 365, "yil": 365, "sene": 365}


def tarih_araligi(metin, simdi: datetime | None = None) -> tuple[int | None, int | None]:
    """'son 6 ay' · 'son 30 gün' · '2025-01-01' (o günden bu yana) · '01.01.2025 - 30.06.2025'."""
    if metin in (None, "", "hepsi", "tümü", "tumu"):
        return None, None
    simdi = simdi or datetime.now()
    s = str(metin).strip().lower()
    try:
        return _tarih_araligi(s, simdi)
    except (OSError, OverflowError):
        # 1970 öncesi (Windows'ta timestamp hatası) ya da 'son 3000 yıl' gibi taşan değerler
        raise ValueError(metin) from None


def _tarih_araligi(s: str, simdi: datetime) -> tuple[int | None, int | None]:
    m = re.fullmatch(r"son\s+(\d+)\s*(saat|gün|gun|hafta|ay|yıl|yil|sene)", s)
    if m:
        return int((simdi - timedelta(days=int(m.group(1)) * BIRIM[m.group(2)])).timestamp()), None
    # '01.01.2025-30.06.2025' boşluksuz da yazılır (tarihin kendisi '-' içermiyorsa)
    m = re.fullmatch(r"(\d{1,2}[./]\d{1,2}[./]\d{4})\s*[-–]\s*(\d{1,2}[./]\d{1,2}[./]\d{4})", s)
    parca = list(m.groups()) if m else [p for p in re.split(r"\s+(?:-|–|ile|/)\s+|\s*\.\.\s*", s) if p]
    try:
        if len(parca) == 1:
            return int(_tarih_coz(parca[0]).timestamp()), None
        if len(parca) == 2:
            bas, son = _tarih_coz(parca[0]), _tarih_coz(parca[1]) + timedelta(days=1) - timedelta(seconds=1)
            if bas > son:
                raise ValueError
            return int(bas.timestamp()), int(son.timestamp())
    except ValueError:
        pass
    raise ValueError(s)


ARASTIRMA_ALANLARI = {"ad", "aktif", "sorgular", "sorgu", "kaynaklar", "konu_sayisi", "haric", "min_yorum", "tarih",
                      "siralama", "vurgula", "forum_kelimeleri", "liste_sayfasi"}
KAYNAK_ALANLARI = {"reddit", "forumlar", "hackernews"}


def _bilinmeyen(d: dict, gecerli: set[str], yer: str) -> None:
    """Yanlış yazılmış ayar adı sessizce yok sayılmasın (ör. 'min_yorm')."""
    for k in d:
        if k not in gecerli:
            yakin = difflib.get_close_matches(str(k), sorted(gecerli), n=1, cutoff=0.6)
            oneri = f" '{yakin[0]}' mı demek istediniz?" if yakin else f" Geçerli olanlar: {', '.join(sorted(gecerli))}"
            raise AyarHatasi(f"{yer}: '{k}' diye bir ayar yok.{oneri}")


def _sub_adi(s: str) -> str:
    s = s.strip().rstrip("/")
    m = re.search(r"(?:reddit\.com)?/?r/([A-Za-z0-9_]+)", s)
    ad = m.group(1) if m else s
    if not re.fullmatch(r"[A-Za-z0-9_]{2,21}", ad):
        raise ValueError(s)
    return ad


def _kaynaklar(d: dict, yer: str) -> tuple[list[str], list[str]]:
    kaynak = d.get("kaynaklar") or {}
    if not isinstance(kaynak, dict):
        raise AyarHatasi(f"{yer}: 'kaynaklar' altında 'reddit:' ve/veya 'forumlar:' satırları olmalı")
    reddit = []
    for s in _liste(kaynak, "reddit", yer):
        try:
            reddit.append(_sub_adi(s))
        except ValueError:
            raise AyarHatasi(f"{yer}: '{s}' geçerli bir subreddit adı değil (örnek: Yatirim ya da r/Yatirim)") from None
    forumlar = []
    for f in _liste(kaynak, "forumlar", yer):
        if not re.match(r"https?://", f):
            f = "https://" + f
        if not urlparse(f).netloc or "." not in urlparse(f).netloc:
            raise AyarHatasi(f"{yer}: '{f}' geçerli bir forum adresi değil")
        forumlar.append(f)
    hn = kaynak.get("hackernews") is True
    if not reddit and not forumlar and not hn:
        raise AyarHatasi(f"{yer}: en az bir kaynak gerekli ('kaynaklar' altında reddit:, forumlar: ya da hackernews: true)")
    return list(dict.fromkeys(reddit)), list(dict.fromkeys(forumlar)), hn


def _arastirma(d: dict, sira: int) -> Arastirma:
    if not isinstance(d, dict):
        raise AyarHatasi(f"{sira}. araştırma doğru yazılmamış (her araştırma '- ad: ...' satırıyla başlar)")
    ad = str(d.get("ad") or "").strip()
    yer = f"'{ad}' araştırması" if ad else f"{sira}. araştırma"
    _bilinmeyen(d, ARASTIRMA_ALANLARI, yer)
    _bilinmeyen(d.get("kaynaklar") if isinstance(d.get("kaynaklar"), dict) else {}, KAYNAK_ALANLARI, yer)
    if not ad:
        raise AyarHatasi(f"{yer}: 'ad' yazılmamış. Örnek: - ad: \"Laptop önerileri\"")
    sorgular = _liste(d, "sorgular", yer) or _liste(d, "sorgu", yer)
    if not sorgular:
        raise AyarHatasi(f"{yer}: en az bir arama kelimesi gerekli. Örnek: sorgular: [\"laptop önerisi\"]")

    reddit, forumlar, hn = _kaynaklar(d, yer)

    siralama = str(d.get("siralama") or "alaka").strip().lower()
    siralama = {"alaka düzeyi": "alaka", "yorum sayısı": "yorum", "yorum sayisi": "yorum", "yeni": "tarih",
                "en yeni": "tarih"}.get(siralama, siralama)
    if siralama not in SIRALAMALAR:
        raise AyarHatasi(f"{yer}: 'siralama' şunlardan biri olmalı: alaka, yorum, tarih (yazılan: {siralama})")
    try:
        bas, son = tarih_araligi(d.get("tarih"))
    except ValueError:
        raise AyarHatasi(f"{yer}: 'tarih' anlaşılamadı ({d.get('tarih')!r}). Örnekler: \"son 6 ay\", "
                         "\"son 30 gün\", \"01.01.2025 - 30.06.2025\" ya da boş bırakın") from None
    return Arastirma(
        ad=ad, sorgular=list(dict.fromkeys(sorgular)), reddit=reddit, forumlar=forumlar, hackernews=hn,
        konu_sayisi=_sayi(d, "konu_sayisi", yer, 50, en_az=1),
        haric=_liste(d, "haric", yer), min_yorum=_sayi(d, "min_yorum", yer, 0),
        tarih_bas=bas, tarih_son=son, tarih_metni=str(d.get("tarih") or "").strip(),
        siralama=siralama, vurgula=_liste(d, "vurgula", yer),
        forum_kelimeleri=_liste(d, "forum_kelimeleri", yer),
        liste_sayfasi=_sayi(d, "liste_sayfasi", yer, 30, en_az=1),
        aktif=d.get("aktif", True) is not False,
    )


TAKIP_ALANLARI = {"ad", "aktif", "sorgular", "sorgu", "kaynaklar", "haric", "min_yorum", "forum_kelimeleri",
                  "baslangic", "klasor", "liste_sayfasi"}


def _takip(d: dict, sira: int, cikti: Path) -> Takip:
    if not isinstance(d, dict):
        raise AyarHatasi(f"{sira}. takip doğru yazılmamış (her takip '- ad: ...' satırıyla başlar)")
    ad = str(d.get("ad") or "").strip()
    yer = f"'{ad}' takibi" if ad else f"{sira}. takip"
    _bilinmeyen(d, TAKIP_ALANLARI, yer)
    _bilinmeyen(d.get("kaynaklar") if isinstance(d.get("kaynaklar"), dict) else {}, KAYNAK_ALANLARI, yer)
    if not ad:
        raise AyarHatasi(f"{yer}: 'ad' yazılmamış. Örnek: - ad: \"Trading takibi\"")
    sorgular = _liste(d, "sorgular", yer) or _liste(d, "sorgu", yer)
    if not sorgular:
        raise AyarHatasi(f"{yer}: en az bir arama kelimesi gerekli. Örnek: sorgular: [\"trading\"]")
    reddit, forumlar, hn = _kaynaklar(d, yer)
    metin = str(d.get("baslangic") or "son 1 gün").strip()
    try:
        bas, son = tarih_araligi(metin)
        if not bas or son:
            raise ValueError
    except ValueError:
        raise AyarHatasi(f"{yer}: 'baslangic' anlaşılamadı ({metin!r}). Örnekler: \"son 1 gün\", \"son 12 saat\", "
                         "\"01.10.2026\"") from None
    t = Takip(ad=ad, sorgular=list(dict.fromkeys(sorgular)), reddit=reddit, forumlar=forumlar, hackernews=hn,
              haric=_liste(d, "haric", yer), min_yorum=_sayi(d, "min_yorum", yer, 0),
              forum_kelimeleri=_liste(d, "forum_kelimeleri", yer), baslangic_metni=metin, baslangic=bas,
              liste_sayfasi=_sayi(d, "liste_sayfasi", yer, 200, en_az=1), aktif=d.get("aktif", True) is not False)
    t.klasor = kokten(d["klasor"]) if d.get("klasor") else cikti / "Takip" / t.klasor_adi
    return t


def _metin(dosya: Path) -> str:
    # Eski Not Defteri "ANSI" (Türkçe Windows'ta cp1254) kaydeder; UTF-8 değilse o kodlamayla okunur
    try:
        return dosya.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return dosya.read_text(encoding="cp1254", errors="replace")


def _ad_cakismasi(liste: list, tur: str) -> None:
    """Klasör adına çevrilince aynı olan adlar ('a/b' · 'a_b' · 'Test.' · 'test') aynı sonuç klasörünü ve takip
    durum dosyasını paylaşırdı: biri ötekinin verisini ezer."""
    gorulen: dict[str, str] = {}
    for x in liste:
        anahtar = x.klasor_adi.lower()
        if anahtar in gorulen:
            ayni = "Aynı adla" if gorulen[anahtar].lower() == x.ad.lower() else \
                f"'{gorulen[anahtar]}' ile '{x.ad}' adları dosya adına çevrilince aynı oluyor;"
            raise AyarHatasi(f"{ayni} iki {tur} var. Adlardan birini değiştirin.")
        gorulen[anahtar] = x.ad


def yukle(dosya: Path) -> Ayarlar:
    if not dosya.exists():
        raise AyarHatasi(f"Ayar dosyası bulunamadı: {dosya}")
    metin = _metin(dosya)
    try:
        ham = yaml.safe_load(metin) or {}
    except yaml.MarkedYAMLError as e:
        satir = e.problem_mark.line + 1 if e.problem_mark else "?"
        ipucu = ""
        if "\t" in metin.splitlines()[int(satir) - 1 if satir != "?" else 0]:
            ipucu = " Satırda TAB karakteri var; girinti için boşluk kullanın."
        raise AyarHatasi(f"ayarlar.yaml {satir}. satırda yazım hatası.{ipucu} "
                         "Girintilerin (baştaki boşlukların) üstteki satırlarla hizalı olduğunu ve "
                         "iki nokta (:) içeren metinlerin tırnak içinde yazıldığını kontrol edin. "
                         f"(Teknik ayrıntı: {e.problem})") from None
    if not isinstance(ham, dict):
        raise AyarHatasi("ayarlar.yaml beklenen biçimde değil (en üstte 'genel:' ve 'arastirmalar:' olmalı)")

    g = ham.get("genel") or {}
    liste = ham.get("arastirmalar") or []
    if not isinstance(liste, list):
        raise AyarHatasi("'arastirmalar' altındaki her araştırma '- ad: ...' satırıyla başlamalı")
    arastirmalar = [_arastirma(d, i) for i, d in enumerate(liste, 1)]
    _ad_cakismasi(arastirmalar, "araştırma")
    for a in arastirmalar:
        if a.klasor_adi.lower() == "takip":
            raise AyarHatasi(f"'{a.ad}' adı kullanılamaz: Sonuçlar klasöründeki 'Takip' klasörü takip dosyalarına "
                             "ayrılmış. Araştırmaya başka bir ad verin.")

    cikti = kokten(g.get("cikti_klasoru") or "Sonuçlar")
    tliste = ham.get("takipler") or []
    if not isinstance(tliste, list):
        raise AyarHatasi("'takipler' altındaki her takip '- ad: ...' satırıyla başlamalı")
    takipler = [_takip(d, i, cikti) for i, d in enumerate(tliste, 1)]
    _ad_cakismasi(takipler, "takip")

    return Ayarlar(
        arastirmalar=arastirmalar,
        cikti_klasoru=cikti,
        onbellek_klasoru=kokten(g.get("onbellek_klasoru") or "veri"),
        kullanici_maskele=g.get("kullanici_maskele", True) is not False,
        parca_karakter=_sayi(g, "parca_karakter", "genel", 300_000, en_az=20_000),
        benzer_baslik_esigi=_sayi(g, "benzer_baslik_esigi", "genel", 90),
        konu_sayfa_siniri=_sayi(g, "konu_sayfa_siniri", "genel", 50, en_az=1),
        ag=ham.get("ag") or {},
        takipler=takipler,
        dosya=dosya,
    )
