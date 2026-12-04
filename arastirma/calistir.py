"""Bir araştırmayı baştan sona çalıştırır: kaynaklar → aday konular → filtre → sıralama → konular → çıktılar.

Klasörler:
  Sonuçlar/<araştırma adı>/<tarih_saat>/   kullanıcının çıktıları (her çalıştırma ayrı, hiçbiri ezilmez)
  veri/ham/<araştırma adı>/<kaynak>.json    son çalıştırmanın ham verisi (raporu ağa çıkmadan yeniden üretmek için)
  veri/onbellek/                            indirilen sayfalar (yarıda kalan araştırma kaldığı yerden hızlı devam eder)
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from . import beni_oku, bol, cikti_docx, cikti_html, cikti_md, filtre, ozet
from .ag import DURDUR, BaglantiHatasi, Durduruldu, EngelHatasi, InternetYok, Istemci, MesgulHatasi, internet_var
from .ayarlar import Arastirma, Ayarlar
from .isle import baglanti_sonuc, isle, kanallara_bagla, kelime_deseni, kopya_konu, yukle
from .model import Aday, Konu, konu_from, tum_yorumlar
from .xenforo import BicimHatasi

log = logging.getLogger("arastirma")


class RaporYazilmadi(RuntimeError):
    """Hiçbir kaynağa ulaşılamadı; mesaj kullanıcıya gösterilecek nedeni taşır (internet mi, site mi)."""

VARSAYILAN_AG = {
    "reddit_bekleme_sn": 6.5, "arsiv_bekleme_sn": 1.5, "forum_bekleme_sn": 2.5, "hn_bekleme_sn": 0.5,
    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) forum-arastirma/1.0",
    "reddit_user_agent": "windows:forum-arastirma:v1.0 (research aggregator)",
}


class Istemciler:
    """Aynı siteye giden tüm istekler tek istemciden geçer; böylece bekleme süresi site başına korunur."""

    def __init__(self, ayarlar: Ayarlar):
        self.ag = {**VARSAYILAN_AG, **ayarlar.ag}
        self.kok = ayarlar.onbellek_klasoru / "onbellek"
        self.konu_sayfa_siniri = ayarlar.konu_sayfa_siniri
        self._hepsi: dict[str, Istemci] = {}

    def al(self, anahtar: str, bekleme_sn: float, user_agent: str | None = None) -> Istemci:
        if anahtar not in self._hepsi:
            self._hepsi[anahtar] = Istemci(user_agent or self.ag["user_agent"], bekleme_sn,
                                           self.kok / re.sub(r"[^\w.-]", "_", anahtar))
        return self._hepsi[anahtar]


def toplayicilar(ar: Arastirma, ist: Istemciler) -> list:
    from .reddit import RedditToplayici
    sonuc = []
    for sub in ar.reddit:
        sonuc.append(RedditToplayici(
            sub,
            ist.al("reddit.com", ist.ag["reddit_bekleme_sn"], ist.ag["reddit_user_agent"]),
            ist.al("arctic-shift", ist.ag["arsiv_bekleme_sn"], ist.ag["reddit_user_agent"]),
        ))
    for url in ar.forumlar:
        host = urlparse(url).netloc.lower().removeprefix("www.")
        if host.endswith("donanimhaber.com"):
            from .donanimhaber import DonanimHaberToplayici
            sonuc.append(DonanimHaberToplayici(url, ist.al(host, ist.ag["forum_bekleme_sn"]), ist.konu_sayfa_siniri))
        else:
            from .xenforo import XenForoToplayici
            sonuc.append(XenForoToplayici(url, ist.al(host, ist.ag["forum_bekleme_sn"]), ist.konu_sayfa_siniri))
        sonuc[-1].girdi = url          # panelin "Kaynaklarım" kartı bu adresle bölümün gerçek adını bulur
    if getattr(ar, "hackernews", False):
        from .hackernews import HackerNewsToplayici
        sonuc.append(HackerNewsToplayici(ist.al("hn.algolia.com", ist.ag["hn_bekleme_sn"])))
    return sonuc


def _kaynak_ozeti(t, ar: Arastirma) -> dict:
    return {"ad": t.ad, "tur": t.tur, "sorgu": " · ".join(ar.sorgular), "adres": getattr(t, "adres", "")}


def kaynak_topla(t, ar: Arastirma, onceki: list[Konu] | None = None, ara_kayit=None) -> dict:
    """onceki: yarıda kalan çalıştırmada bu kaynaktan alınmış konular (yeniden indirilmez).
    ara_kayit(konular): her yeni konudan sonra çağrılır; elektrik kesilse de alınanlar diskte kalır.
    Kullanıcı durdurursa alınanlarla "yarim" durumunda döner."""
    bas = time.monotonic()
    log.info("── %s: konular aranıyor (%d sorgu)", t.ad, len(ar.sorgular))
    adaylar = t.adaylar(ar)
    # Kullanıcı bir konunun adresini verdiyse o konu istenmiştir: kelime, en az yorum, tarih ve hariç filtreleri
    # uygulanmaz (kelimeler raporda yine kalın yazılır)
    tek = getattr(t, "tek_konu", None) is not None
    kalan, elenen = (adaylar, {}) if tek else filtre.uygula(adaylar, ar)
    sirali = filtre.sirala(kalan, ar.siralama)
    if ar.siralama == "alaka":      # başlığında kelimeler geçenler, yalnızca metninde geçenlerin önüne
        sirali.sort(key=lambda a: (a.kaynak in filtre.ALAKA_KAYNAKLARI and a.baslik != a.id
                                   and not filtre.baslikta(a.baslik, ar.sorgular), a.sira))
        for i, a in enumerate(sirali):
            a.sira = i
    hedef = min(ar.konu_sayisi, len(sirali))
    log.info("%s: %d konu bulundu%s → %d konu çekilecek", t.ad, len(adaylar),
             f" (elenen: {filtre.ozet(elenen)})" if elenen else "", hedef)
    konular: list[Konu] = list(onceki or [])
    alinmis = {k.id for k in konular}
    if konular:
        log.info("%s: önceki çalıştırmada alınan %d konu yeniden indirilmeyecek", t.ad, len(konular))
    atlanan, durduruldu = 0, False
    haric = kelime_deseni(ar.haric)
    for a in sirali:
        if len(konular) >= ar.konu_sayisi:
            break
        if a.id in alinmis:
            continue
        if DURDUR.is_set():
            durduruldu = True
            break
        try:
            k = t.konu_cek(a)
            # Aramada başlık/yorum sayısı bilinmiyordu (arşiv yanıt vermedi): hariç kelime, en az yorum ve alaka
            # kontrolleri konu açılınca gerçek bilgiyle yapılır
            if tek:
                pass
            elif k.kaynak == "reddit" and filtre.kaldirilmis_bos(k.metin, sum(1 for _ in tum_yorumlar(k.yorumlar))):
                elenen["kaldirilmis"] += 1     # arşiv listesinde metin/yorum bilgisi yoktu; açılınca anlaşıldı
                continue
            elif a.baslik == a.id or a.yorum < 0:
                neden = filtre.elenme_nedeni(Aday(kaynak=a.kaynak, kaynak_ad=a.kaynak_ad, id=a.id, baslik=k.baslik,
                                                  url=a.url, yorum=k.yorum_sayisi, tarih=k.tarih, metin=k.metin),
                                             ar, haric)
                if neden:
                    elenen[neden] += 1
                    continue
            elif haric and haric.search(f"{k.baslik}\n{k.metin}"):
                # Forum listesi yalnız başlığı verir: hariç kelime ilk mesajda (yapıştırılmış haber dahil) geçiyorsa
                # konu ancak açılınca elenebilir
                elenen["haric"] += 1
                continue
            if not tek and filtre.tarih_disi(k.tarih, ar):
                raise filtre.TarihDisi(a.url)
        except filtre.TarihDisi:
            # Listede açılış tarihi tahmin edilebiliyordu; gerçeği aralık dışı → elenir, yerine sıradaki alınır
            elenen["tarih"] += 1
            continue
        except Durduruldu:
            durduruldu = True
            break
        except BaglantiHatasi as e:
            if not konular:
                raise
            # Bağlantı yarıda koptu: alınan konular korunur, kalanlar için her biri dakikalarca denenmez
            log.error("%s: bağlantı koptu; %d konu alındı, kalanlar alınamadı (%s)", t.ad, len(konular), e)
            break
        except EngelHatasi as e:
            if not konular:
                raise
            log.error("%s: site istekleri reddetmeye başladı; %d konu alındı, kalanlar alınamadı (%s)",
                      t.ad, len(konular), e)
            break
        except Exception as e:  # noqa: BLE001 — tek konu (silinmiş vb.) tüm araştırmayı durdurmasın
            atlanan += 1
            log.debug("Konu hatası (%s): %r", a.url, e)
            log.warning("%s: konu alınamadı, atlandı (%s): %s", t.ad, a.url,
                        "sayfa bulunamadı (silinmiş ya da taşınmış)" if isinstance(e, FileNotFoundError) else e)
            continue
        k.sira = a.sira
        # Aynı konu iki kez paylaşılmışsa (HN'de aynı haber) rapor aşamasında biri düşer ve istenen sayı eksik
        # kalırdı: yorumu çok olan tutulur, kopya istenen sayıya sayılmaz
        es = next((i for i, s in enumerate(konular) if kopya_konu(k, s) or kopya_konu(s, k)), None)
        if es is not None:
            log.info("%s: '%s' aynı konunun tekrarı; yorumu çok olan tutuldu", t.ad, k.baslik[:60])
            if k.yorum_sayisi > konular[es].yorum_sayisi:
                k.sira = konular[es].sira
                konular[es] = k
                _ara_kaydet(ara_kayit, konular, t.ad)
            continue
        konular.append(k)
        log.info("%s: %d/%d %s (%d yorum)", t.ad, len(konular), hedef, k.baslik[:60], k.yorum_sayisi)
        _ara_kaydet(ara_kayit, konular, t.ad)
    if durduruldu:
        log.warning("%s: durduruldu; %d konu alındı", t.ad, len(konular))
    return {"durum": "yarim" if durduruldu else "tamam", "sure_sn": round(time.monotonic() - bas), "bulunan": len(adaylar),
            "elenen": dict(elenen), "atlanan": atlanan, "istek": t.istek_sayisi(), "sayfa": t.sayfa_sayisi(),
            "veri_yolu": t.veri_yolu, "konular": [k.sozluk() for k in konular]}


def kaynak_adlari_yolu(ay: Ayarlar) -> Path:
    return ay.onbellek_klasoru / "kaynak_adlari.json"


def kaynak_adi_kaydet(ay: Ayarlar, girdi: str, ad: str) -> None:
    """Elle eklenen forum adresinin sitedeki bölüm adı ('DonanımHaber · Döviz Yatırımları'): panel bu adresi
    "Kaynaklarım" kartında bu adla gösterir. Yazılamazsa araştırma etkilenmez."""
    yol = kaynak_adlari_yolu(ay)
    try:
        adlar = json.loads(yol.read_text(encoding="utf-8")) if yol.exists() else {}
        if adlar.get(girdi) != ad:
            adlar[girdi] = ad
            yol.parent.mkdir(parents=True, exist_ok=True)
            yol.write_text(json.dumps(adlar, ensure_ascii=False, indent=1), encoding="utf-8")
    except (OSError, ValueError):
        log.debug("Kaynak adı kaydedilemedi: %s", girdi, exc_info=True)


def _ara_kaydet(ara_kayit, konular: list[Konu], ad: str) -> None:
    if not ara_kayit:
        return
    try:
        ara_kayit(konular)
    except OSError:      # ara kayıt yazılamadı diye kaynak "erişilemedi" sayılmasın, alınanlar kaybolmasın
        log.warning("%s: ara kayıt yazılamadı (sonraki konuda yeniden denenecek)", ad, exc_info=True)


def ham_klasor(ar: Arastirma, ay: Ayarlar) -> Path:
    return ay.onbellek_klasoru / "ham" / ar.klasor_adi


DEVAM_SURESI = 24 * 3600     # yarıda kalan araştırma bu süre içinde aynı ayarlarla çalıştırılırsa kaldığı yerden sürer


def _imza(ar: Arastirma) -> str:
    """Araştırmanın sonucu etkileyen ayarları: değiştiyse yarım kalan veriyle devam edilmez, baştan başlanır."""
    alanlar = [ar.sorgular, ar.reddit, ar.forumlar, ar.hackernews, ar.konu_sayisi, ar.haric, ar.min_yorum,
               ar.tarih_metni, ar.siralama, ar.forum_kelimeleri, ar.liste_sayfasi]
    return hashlib.sha1(json.dumps(alanlar, ensure_ascii=False, default=str).encode()).hexdigest()


def _durum_yolu(ar: Arastirma, ay: Ayarlar) -> Path:
    h = ham_klasor(ar, ay)
    return h.with_name(h.name + ".durum")      # ham klasörünün içinde değil: rapor *.json'ları okurken karışmasın


def yarim_bilgi(ar: Arastirma, ay: Ayarlar) -> dict | None:
    """Araştırma aynı ayarlarla, son 24 saatte yarıda kaldıysa (durduruldu, elektrik kesildi, program kapandı)
    {'zaman', 'konu'}; yoksa None. Panel her yoklamada sorar: ham veriyi değil küçük durum dosyasını okur."""
    try:
        d = json.loads(_durum_yolu(ar, ay).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if d.get("durum") != "yarim" or d.get("imza") != _imza(ar) or time.time() - d.get("zaman", 0) > DEVAM_SURESI:
        return None
    return {"zaman": d.get("zaman", 0), "konu": d.get("konu", 0)}


def _durum_yaz(ar: Arastirma, ay: Ayarlar, durum: str, konu: int = 0) -> None:
    try:
        _yaz(_durum_yolu(ar, ay), {"durum": durum, "imza": _imza(ar), "zaman": time.time(), "konu": konu})
    except OSError:
        log.warning("Araştırma durumu kaydedilemedi", exc_info=True)


def _kaynak_dosyasi(hedef: Path, sira: int, t) -> Path:
    # Ad, konular aranınca kesinleşir ('DonanımHaber' → 'DonanımHaber · Döviz Yatırımları'): yazarken hesaplanır
    ad = re.sub(r"[^\w.-]", "_", t.ad)
    return hedef / f"{sira:02d}_{ad}.json"


def _kaynak_yaz(hedef: Path, sira: int, t, kayit: dict) -> None:
    dosya = _kaynak_dosyasi(hedef, sira, t)
    _yaz(dosya, kayit)
    for eski in hedef.glob(f"{sira:02d}_*.json"):     # aynı kaynağın önceki (kesinleşmemiş) adlı dosyası
        if eski != dosya:
            eski.unlink(missing_ok=True)


def topla(ar: Arastirma, ay: Ayarlar) -> tuple[int, bool, list[str]]:
    """Kaynakları toplayıp ham klasöre yazar; ulaşılabilen kaynak sayısını, internetin kopuk olup olmadığını ve
    erişilemeyen kaynakların hatalarını döndürür. İnternet yokken hiç konu alınamadıysa 0: önbellekten "0 konu"
    dönen kaynak yüzünden boş rapor yazılmasın."""
    hedef = ham_klasor(ar, ay)
    ulasilan, konu, internet_yok, hatalar = 0, 0, False, []
    hedef.mkdir(parents=True, exist_ok=True)
    yarim = yarim_bilgi(ar, ay)
    onceki: dict[int, dict] = {}
    if yarim:
        for f in hedef.glob("*.json"):
            try:
                onceki[int(f.name[:2])] = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
        log.info("Yarıda kalan araştırma kaldığı yerden sürüyor: %d konu daha önce alınmıştı", yarim["konu"])
    else:
        for eski in hedef.glob("*.json"):      # önceki çalıştırmanın artığı bu rapora karışmasın
            eski.unlink()
    sayac = {n: len(d.get("konular") or []) for n, d in onceki.items()}
    _durum_yaz(ar, ay, "yarim", sum(sayac.values()))   # bitene kadar "yarım": kesilirse sonraki çalıştırma sürer
    ist = Istemciler(ay)
    durduruldu = False
    for sira, t in enumerate(toplayicilar(ar, ist)):
        eski = onceki.get(sira)
        if eski and eski.get("durum") == "tamam":
            log.info("%s: önceki çalıştırmada tamamlanmıştı (%d konu), atlanıyor", eski["kaynak"]["ad"],
                     len(eski.get("konular") or []))
            ulasilan += 1
            konu += len(eski.get("konular") or [])
            continue
        if durduruldu or DURDUR.is_set():
            durduruldu = True
            break
        eski_konular = [konu_from(k) for k in (eski or {}).get("konular") or []]
        if internet_yok and not internet_var():
            # İnternet kopukken her kaynak ayrı ayrı denenip bekleniyordu (5 kaynak ~3 dk); hemen atlanır
            log.error("%s erişilemedi: internet bağlantısı yok", t.ad)
            hatalar.append(f"{t.ad}: internet bağlantısı yok")
            kayit = {"durum": "erisilemedi", "hata": "internet bağlantısı yok", "konular": [k.sozluk() for k in eski_konular]}
            konu += len(kayit["konular"])
            sayac[sira] = len(kayit["konular"])
            try:
                _kaynak_yaz(hedef, sira, t, {"kaynak": _kaynak_ozeti(t, ar), "sira": sira, **kayit})
            except OSError:
                log.error("%s: kayıt dosyası yazılamadı", t.ad, exc_info=True)
            continue

        def ara_kayit(konular, t=t, sira=sira):
            _kaynak_yaz(hedef, sira, t, {"kaynak": _kaynak_ozeti(t, ar), "sira": sira, "durum": "yarim",
                                         "konular": [k.sozluk() for k in konular]})
            sayac[sira] = len(konular)
            _durum_yaz(ar, ay, "yarim", sum(sayac.values()))
        try:
            kayit = kaynak_topla(t, ar, eski_konular, ara_kayit)
        except Durduruldu:
            # Konular aranırken durduruldu: bu kaynaktan önceden alınmış konu varsa dosyası olduğu gibi kalır
            durduruldu = True
            break
        except (EngelHatasi, MesgulHatasi) as e:
            log.error("%s erişilemedi: %s", t.ad, e)
            internet_yok = internet_yok or isinstance(e, InternetYok)
            kayit = {"durum": "erisilemedi", "hata": str(e), "konular": []}
        except (BicimHatasi, FileNotFoundError) as e:   # kullanıcının adresiyle ilgili: hata dökümü gerekmez
            hata = str(e) if isinstance(e, BicimHatasi) else \
                f"{e} sayfası bulunamadı (silinmiş ya da adres yanlış yazılmış olabilir)"
            log.error("%s erişilemedi: %s", t.ad, hata)
            kayit = {"durum": "erisilemedi", "hata": hata, "konular": []}
        except Exception as e:  # noqa: BLE001 — bir kaynak çökerse diğerleri yine toplanır
            log.exception("%s toplanırken hata", t.ad)
            kayit = {"durum": "erisilemedi", "hata": "beklenmeyen bir hata oluştu (ayrıntı kayitlar\\calisma.log "
                     "içinde; bu dosyayı gönderirseniz bakabilirim)", "konular": []}
        if kayit["durum"] == "erisilemedi" and eski_konular:
            # Önceki çalıştırmada alınan konular, kaynak bu sefer açılmadı diye silinmesin
            kayit["konular"] = [k.sozluk() for k in eski_konular]
        ulasilan += kayit["durum"] != "erisilemedi"
        if kayit["durum"] != "erisilemedi" and getattr(t, "girdi", None):
            kaynak_adi_kaydet(ay, t.girdi, t.ad)
        if kayit["durum"] == "erisilemedi":
            hatalar.append(f"{t.ad}: {kayit['hata']}")
        konu += len(kayit["konular"])
        try:
            _kaynak_yaz(hedef, sira, t, {"kaynak": _kaynak_ozeti(t, ar), "sira": sira, **kayit})
        except OSError:
            log.error("%s: kayıt dosyası yazılamadı; son ara kayıt geçerli", t.ad, exc_info=True)
        sayac[sira] = len(kayit["konular"])
        if kayit["durum"] == "yarim":
            durduruldu = True
            break
    _durum_yaz(ar, ay, "yarim" if durduruldu else "bitti", sum(sayac.values()))
    return (0 if internet_yok and not konu else ulasilan), internet_yok, hatalar


def _yaz(dosya: Path, kayit: dict) -> None:
    # Önce geçici dosyaya: yazarken elektrik kesilirse eski kayıt bozulmasın
    gecici = dosya.with_suffix(".tmp")
    gecici.write_text(json.dumps(kayit, ensure_ascii=False, indent=1), encoding="utf-8",
                      errors="replace")        # sitedeki eşsiz surrogate kaynağı toptan düşürmesin
    for deneme in range(10):
        try:
            gecici.replace(dosya)
            return
        except PermissionError:          # Windows: dosya o an panelde/virüs tarayıcısında açık
            if deneme == 9:
                raise
            time.sleep(0.2)


def youtube_cozucu(ay: Ayarlar):
    """Video linkinin başlığını ve kanalını YouTube'un herkese açık oEmbed adresinden alır (önbellekli).
    İnternet yoksa ya da YouTube yanıt vermezse ilk hatada bırakılır; video "YouTube videosu" olarak kalır."""
    ist = Istemciler(ay).al("youtube-oembed", 0.3)
    ist.deneme = 2
    durdu = False

    def coz(url: str) -> dict | None:
        nonlocal durdu
        if durdu:
            return None
        try:
            return ist.get_json("https://www.youtube.com/oembed", {"url": url, "format": "json"})
        except (FileNotFoundError, EngelHatasi, MesgulHatasi, ValueError) as e:
            if isinstance(e, BaglantiHatasi):
                durdu = True
            return None              # silinmiş/gizli video (404/401) ya da bozuk yanıt
        except Exception:  # noqa: BLE001 — bağlantı bilgisi rapora ek; rapor bunun yüzünden düşmesin
            log.debug("oEmbed hatası: %s", url, exc_info=True)
            return None
    return coz


def rapor_yaz(ar: Arastirma, ay: Ayarlar, simdi: datetime | None = None) -> Path:
    simdi = simdi or datetime.now()
    konular, kaynaklar = yukle(ham_klasor(ar, ay))
    if not kaynaklar:
        raise RuntimeError(f"'{ar.ad}' için toplanmış veri yok; önce araştırmayı çalıştırın.")
    rapor = isle(konular, kaynaklar, ay, ar)
    rapor["baglantilar"] = baglanti_sonuc(kanallara_bagla(rapor["baglantilar"], youtube_cozucu(ay)))
    kok = ay.cikti_klasoru / ar.klasor_adi
    klasor, n = kok / f"{simdi:%Y-%m-%d_%H-%M}", 1
    while klasor.exists():        # aynı dakikada ikinci çalıştırma öncekini ezmesin
        n += 1
        klasor = kok / f"{simdi:%Y-%m-%d_%H-%M}_{n}"
    klasor.mkdir(parents=True)
    ad = f"{ar.klasor_adi}_{simdi:%Y-%m-%d}"

    md = cikti_md.yaz(rapor, simdi)
    (klasor / f"{ad}.md").write_text(md, encoding="utf-8")
    parcalar = bol.bol(md, ay.parca_karakter)
    if len(parcalar) > 1:
        pd = klasor / "parcalar"
        pd.mkdir(exist_ok=True)
        for i, p in enumerate(parcalar, 1):
            (pd / f"{ad}_bolum{i:02d}.md").write_text(p, encoding="utf-8")
    cikti_docx.yaz(rapor, simdi, klasor / f"{ad}.docx")
    (klasor / "rapor.html").write_text(cikti_html.yaz(rapor, simdi), encoding="utf-8")

    try:
        ozet.yaz(klasor, rapor, ar.sorgular)
    except Exception:  # noqa: BLE001 — panel grafiği yazılamasa da rapor tamamdır
        log.warning("Panel özeti (ozet.json) yazılamadı", exc_info=True)

    i = rapor["ist"]
    beni_oku.arastirma(klasor, ar, ad, simdi, i, len(parcalar), rapor["maskeli"])
    log.info("Rapor hazır: %d konu, %d yorum | elenen tekrar: %d konu + %d yorum | silinen: %d, bot: %d",
             i.konu, i.yorum, i.tekrar_konu, i.tekrar_yorum, i.silinen, i.bot)
    log.info("Klasör: %s (%s)", klasor, f"{len(parcalar)} bölüm" if len(parcalar) > 1 else "tek parça")
    return klasor


def calistir(ar: Arastirma, ay: Ayarlar) -> Path:
    """Araştırmanın rapor klasörü. Hiçbir kaynağa ulaşılamadıysa boş rapor yazılmaz: RaporYazilmadi."""
    log.info("════ Araştırma: %s ════", ar.ad)
    log.info("Sorgular: %s | Kaynaklar: %s", " · ".join(ar.sorgular), ar.ozet())
    ulasilan, internet_yok, hatalar = topla(ar, ay)
    if DURDUR.is_set():
        DURDUR.clear()          # rapor yazılırken YouTube kanal adı gibi istekler kesilmesin
        y = yarim_bilgi(ar, ay)
        if not y or not y["konu"]:
            log.warning("'%s' durduruldu; henüz konu alınmamıştı, rapor yazılmadı", ar.ad)
            raise RaporYazilmadi("Araştırma durduruldu; henüz konu alınmamıştı.")
        log.warning("'%s' durduruldu: şimdiye kadar alınan %d konuyla rapor yazılıyor. Aynı araştırmayı yeniden "
                    "çalıştırınca kaldığı yerden devam eder.", ar.ad, y["konu"])
        return _rapor_yaz_kesilmeden(ar, ay)
    if not ulasilan:
        # Site kapalı ya da arşiv meşgulken "internetinizi kontrol edin" yanıltır: neden kaynağın hatasından gelir
        neden = ("İnternet bağlantınızı kontrol edip tekrar çalıştırın." if internet_yok or not hatalar else
                 " · ".join(hatalar))
        log.error("'%s': kaynaklara ulaşılamadı, rapor yazılmadı. %s", ar.ad, neden)
        raise RaporYazilmadi(f"Kaynaklara ulaşılamadı. {neden}")
    return _rapor_yaz_kesilmeden(ar, ay)


def _rapor_yaz_kesilmeden(ar: Arastirma, ay: Ayarlar) -> Path:
    """Toplama bitti: rapor yazılırken basılan Durdur (YouTube kanal adı istekleri) raporu düşürmesin."""
    try:
        return rapor_yaz(ar, ay)
    except Durduruldu:
        DURDUR.clear()
        log.info("Toplama zaten bitmişti; rapor tamamlanıyor")
        return rapor_yaz(ar, ay)
