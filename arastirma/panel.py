"""Tarayıcıda açılan yerel kontrol paneli: araştırma/takip ekleme-düzenleme, çalıştırma, canlı günlük, sonuçlar,
otomatik takip (Görev Zamanlayıcı).

Yalnızca bu bilgisayardan erişilir (127.0.0.1). Host ve Origin başlıkları denetlenir; dosya açma/indirme yalnızca
sonuç klasörlerinin içindeki yollar için yapılır. Ayar dosyası önce geçici dosyaya yazılıp doğrulanır, hatasızsa
yerine konur: formdaki bir yanlış, 3 saatte bir çalışan otomatik taramayı bozmaz.
"""
from __future__ import annotations

import json
import logging
import mimetypes
import os
import shutil
import threading
import time
import traceback
import urllib.request
import webbrowser
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import yaml

from . import ayarlar as ayar_mod
from .ag import Durduruldu
from .yollar import KOK, kaynak_dosya

log = logging.getLogger("arastirma")

PORTLAR = range(8765, 8776)
GLOBAL_SUBLAR = {f"r/{s}" for s in (  # panel.html'deki "Global" kartlar; Türkçe kelimeyle boş kalınca uyarı verilir
    "investing stocks stockmarket wallstreetbets valueinvesting dividends etfs options daytrading personalfinance "
    "financialplanning economics finance cryptocurrency bitcoin ethereum cryptomarkets technology startups "
    "entrepreneur programming chatgpt openai localllama buildapc laptops suggestalaptop").split()}
SESSIZ_KAPANMA_SN = 180     # sekme kapandıktan sonra (tarayıcı arka plandaki sekmeyi dakikada bir uyandırır)
KIMLIK = "forum-arastirma-panel"
KOPAN_BAGLANTI = (ConnectionAbortedError, ConnectionResetError, BrokenPipeError)
YEDEK_ADI = "ayarlar.yedek.yaml"
CAKISMA = ("Ayarlar bu arada başka bir sekmede değiştirilmiş; üzerine yazılmadı. Sayfa güncellendi, "
           "değişikliğinizi tekrar yapın.")
BASLIK = """\
# ═══════════════════════════════════════════════════════════════════════════
#  FORUM VE REDDIT ARAŞTIRMA ARACI — AYAR DOSYASI
#  Bu dosya programın panelinden düzenlenir (ArastirmaAraci.exe → tarayıcıda açılan sayfa).
#  Elle düzenlemeniz gerekmez. Panel her kayıttan önce bir önceki hâli ayarlar.yedek.yaml olarak saklar.
# ═══════════════════════════════════════════════════════════════════════════

"""


# ---- ayar dosyası ------------------------------------------------------------
def varsayilan_ayar_olustur(dosya: Path) -> None:
    """Paket ayar dosyası olmadan gelir (güncellemede kullanıcının ayarı ezilmesin); yoksa örnekten oluşturulur."""
    if not dosya.exists():
        ornek = kaynak_dosya("varsayilan_ayarlar.yaml")
        if ornek.exists():
            shutil.copyfile(ornek, dosya)


def ham_oku(dosya: Path) -> dict:
    return yaml.safe_load(ayar_mod._metin(dosya)) or {}


class Dokucu(yaml.SafeDumper):
    """Listeler tek satırda ([a, b]), bölümler alt alta: elle okununca da anlaşılır kalsın."""


Dokucu.add_representer(list, lambda d, v: d.represent_sequence(
    "tag:yaml.org,2002:seq", v, flow_style=not any(isinstance(x, (dict, list)) for x in v)))


def _temiz(liste) -> list[dict]:
    if not isinstance(liste, list) or not all(isinstance(d, dict) for d in liste):
        raise ayar_mod.AyarHatasi("Panelden gelen liste beklenen biçimde değil.")
    return liste


def ayar_kaydet(dosya: Path, degisen: dict) -> None:
    """Yalnızca gelen bölümleri (arastirmalar / takipler / genel) değiştirir; 'ag' gibi diğerleri korunur."""
    ham = ham_oku(dosya) if dosya.exists() else {}
    if not isinstance(ham, dict):
        ham = {}
    for anahtar in ("arastirmalar", "takipler"):
        if anahtar in degisen:
            ham[anahtar] = _temiz(degisen[anahtar])
    if isinstance(degisen.get("genel"), dict):
        ham["genel"] = {**(ham.get("genel") or {}), **degisen["genel"]}
    sirali = {k: ham[k] for k in ("genel", "arastirmalar", "takipler") if k in ham}
    sirali.update({k: v for k, v in ham.items() if k not in sirali})
    metin = BASLIK + yaml.dump(sirali, Dumper=Dokucu,allow_unicode=True, sort_keys=False, width=110)
    gecici = dosya.with_name(dosya.name + ".yeni")
    gecici.write_text(metin, encoding="utf-8")
    try:
        ayar_mod.yukle(gecici)          # hatalıysa AyarHatasi; eski dosyaya dokunulmaz
    except Exception:
        gecici.unlink(missing_ok=True)
        raise
    if dosya.exists():
        shutil.copyfile(dosya, dosya.with_name(YEDEK_ADI))
    os.replace(gecici, dosya)


# ---- arka plan işi -------------------------------------------------------------
class Gunluk(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.satirlar: deque[tuple[int, str, str]] = deque(maxlen=3000)
        self.sayac = 0
        self.kilit = threading.Lock()

    def emit(self, kayit: logging.LogRecord) -> None:
        try:
            mesaj = kayit.getMessage()
        except Exception:  # noqa: BLE001
            mesaj = str(kayit.msg)
        if kayit.exc_info and kayit.levelno >= logging.ERROR:
            mesaj += " — " + str(kayit.exc_info[1])
        self.yaz(mesaj, kayit.levelname)

    def yaz(self, mesaj: str, seviye: str = "INFO") -> None:
        with self.kilit:
            self.sayac += 1
            self.satirlar.append((self.sayac, f"{datetime.now():%H:%M:%S}", f"{seviye}|{mesaj}"))

    def sonra(self, n: int) -> list[dict]:
        with self.kilit:
            return [{"n": i, "saat": s, "seviye": m.split("|", 1)[0], "metin": m.split("|", 1)[1]}
                    for i, s, m in self.satirlar if i > n]


class Is:
    """Aynı anda tek iş: araştırma, takip taraması ya da otomatik takip denemesi."""

    def __init__(self, gunluk: Gunluk, ayar_dosyasi: Path):
        self.gunluk = gunluk
        self.ayar_dosyasi = ayar_dosyasi
        self.durum: dict = {"calisiyor": False}
        self.kilit = threading.Lock()

    def baslat(self, tur: str, adlar: list[str], saat: int = 3) -> str | None:
        with self.kilit:
            if self.durum.get("calisiyor"):
                return f"Şu anda başka bir iş sürüyor: {self.durum.get('baslik')}. Bitmesini bekleyin."
            from .ag import DURDUR
            DURDUR.clear()
            baslik = {"arastirma": "Araştırma", "takip": "Takip taraması", "dene": "Otomatik takip denemesi",
                      "rapor": "Toplananlarla rapor"}[tur]
            if adlar:
                baslik += ": " + ", ".join(adlar)
            self.durum = {"calisiyor": True, "tur": tur, "baslik": baslik, "basladi": time.time(),
                          "adlar": list(adlar) or ["*"],
                          "ilk_satir": self.gunluk.sayac, "sonuc": "", "basarili": None, "yollar": []}
        threading.Thread(target=self._calis, args=(tur, adlar, saat), daemon=True).start()
        return None

    def durdur(self) -> str | None:
        """Yalnız araştırma durdurulur: o an indirilen konu bitince durur, alınanlarla rapor yazılır."""
        from .ag import DURDUR
        with self.kilit:
            if not self.durum.get("calisiyor"):
                return "Şu anda çalışan bir iş yok."
            if self.durum.get("tur") != "arastirma":
                return "Yalnız araştırma durdurulabilir."
            self.durum["durduruluyor"] = True
        DURDUR.set()
        log.warning("Durdurma istendi: o an indirilen konu bitince durulacak, alınanlarla rapor yazılacak")
        return None

    def _calis(self, tur: str, adlar: list[str], saat: int) -> None:
        sonuc, basarili, yollar = "", False, []
        try:
            ay = ayar_mod.yukle(self.ayar_dosyasi)
            if tur == "arastirma":
                sonuc, basarili, yollar = self._arastirma(ay, adlar)
            elif tur == "rapor":
                sonuc, basarili, yollar = self._rapor(ay, adlar)
            elif tur == "takip":
                sonuc, basarili, yollar = self._takip(ay, adlar)
            else:
                sonuc, basarili = self._dene(ay, saat)
        except ayar_mod.AyarHatasi as e:
            log.error("AYAR HATASI: %s", e)
            sonuc = f"Ayar hatası: {e}"
        except Durduruldu:
            sonuc = "Durduruldu."
        except Exception as e:  # noqa: BLE001 — iş çökse de panel açık kalsın
            logging.getLogger().error("Beklenmeyen hata:\n%s", traceback.format_exc())
            sonuc = f"Beklenmeyen hata: {e}. Ayrıntı kayitlar\\calisma.log içinde."
        with self.kilit:
            self.durum.update(calisiyor=False, bitti=time.time(), sonuc=sonuc, basarili=basarili,
                              yollar=[str(y) for y in yollar])

    def _rapor(self, ay, adlar):
        from .calistir import rapor_yaz
        klasorler = [rapor_yaz(ar, ay) for ar in ay.arastirmalar if ar.ad in adlar]
        if not klasorler:
            return "Rapor yazılacak araştırma bulunamadı.", False, []
        return (f"{Is._kaynak_ozeti(klasorler, adlar)[0]} Yarıda kalan araştırmanın şimdiye kadar alınan "
                "konularıyla yazıldı; araştırmayı yeniden çalıştırırsanız kaldığı yerden devam eder."), True, klasorler

    def _arastirma(self, ay, adlar):
        from .ag import DURDUR
        from .calistir import RaporYazilmadi, calistir
        liste = [a for a in ay.arastirmalar if a.ad in adlar] if adlar else [a for a in ay.arastirmalar if a.aktif]
        if not liste:
            return "Çalıştırılacak araştırma bulunamadı.", False, []
        from .ag import BaglantiHatasi
        klasorler, hata = [], None
        for i, ar in enumerate(liste, 1):
            if self.durum.get("durduruluyor"):
                log.info("Durduruldu: kalan %d araştırma çalıştırılmadı", len(liste) - i + 1)
                break
            if len(liste) > 1:
                log.info("(%d/%d)", i, len(liste))
            try:
                k = calistir(ar, ay)
                if k:
                    klasorler.append(k)
            except RaporYazilmadi as e:     # nedeni calistir günlüğe yazdı
                hata = e
            except Exception as e:  # noqa: BLE001 — bir araştırma hata verirse sıradakiler yine çalışsın
                hata = e
                log.exception("'%s' araştırması tamamlanamadı", ar.ad)
        durdu = bool(self.durum.get("durduruluyor"))
        DURDUR.clear()
        if not klasorler:
            if isinstance(hata, RaporYazilmadi):
                neden = str(hata)
            elif isinstance(hata, BaglantiHatasi) or hata is None:
                neden = "İnternet bağlantınızı kontrol edip tekrar deneyin."
            elif isinstance(hata, OSError):
                neden = (f"Sonuç klasörüne yazılamadı ({ay.cikti_klasoru}); klasörün var olduğunu ve yazma izni "
                         "olduğunu kontrol edin ya da Ayarlar'dan başka bir klasör seçin.")
            else:
                neden = f"Hata: {hata}"
            return f"Rapor yazılamadı (ayrıntı günlükte). {neden}", False, []
        metin, basarili = Is._kaynak_ozeti(klasorler, liste)
        if durdu:
            metin = ("Durduruldu. Şimdiye kadar alınan konularla rapor yazıldı; araştırmayı yeniden çalıştırırsanız "
                     "kaldığı yerden devam eder. " + metin.removeprefix("Bitti: "))
            basarili = False
        return metin, basarili, klasorler

    @staticmethod
    def _kaynak_ozeti(klasorler, liste) -> tuple[str, bool]:
        """Her kaynaktan kaç konu geldiği; boş kalan kaynak için kullanıcının anlayacağı neden."""
        parcalar, toplam, bos_global, bos_forum, erisilemeyen, ilgisiz = [], 0, False, False, False, False
        ilgisiz_n = 0
        for k in klasorler:
            try:
                o = json.loads((Path(k) / "ozet.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            toplam += o.get("konu") or 0
            turkce = any(c in "çğıöşüÇĞİÖŞÜ" for q in o.get("sorgular") or [] for c in q)
            for ad, v in (o.get("kaynaklar") or {}).items():
                if v.get("durum") == "erisilemedi":
                    erisilemeyen = True
                    parcalar.append(f"{ad}: erişilemedi")
                    continue
                parcalar.append(f"{ad}: {v.get('konu') or 0} konu")
                ilgisiz_n += (v.get("elenen") or {}).get("alaka") or 0
                if not v.get("konu") and (v.get("elenen") or {}).get("alaka"):
                    ilgisiz = True
                if not v.get("konu") and turkce and (ad == "Hacker News" or ad.lower() in GLOBAL_SUBLAR):
                    bos_global = True
                elif not v.get("konu") and not ad.startswith("r/") and ad != "Hacker News":
                    bos_forum = True
        metin = (f"Bitti: {toplam} konu toplandı." if toplam else
                 "Hiç konu bulunamadı. Kelimeleri değiştirmeyi ya da başka kaynak seçmeyi deneyin.")
        if parcalar:
            metin += " " + " · ".join(parcalar) + "."
        if bos_global:
            metin += " Not: Hacker News ve global Reddit toplulukları İngilizcedir; Türkçe kelimelerle sonuç çıkmaz."
        if ilgisiz_n:
            metin += (f" Sitenin aramasının getirdiği {ilgisiz_n} konu, başlığında ya da metninde aradığınız "
                      "kelimeler geçmediği için konuyla ilgisiz sayılıp alınmadı.")
        if ilgisiz:
            metin += (" Boş kalan kaynak için daha kısa ifadeler deneyin (ör. “teknik analiz nasıl öğrenilir” "
                      "yerine “teknik analiz eğitim”).")
        if bos_forum:
            metin += (" Forumlarda konu başlığında aranır: başlıkta bu kelimelerin hepsi geçmiyorsa konu bulunmaz. "
                      "Daha kısa, genel bir kelime ekleyin (ör. “fon krizi” yerine “fon”).")
        if erisilemeyen:
            metin += " Erişilemeyen kaynak bir sonraki çalıştırmada yeniden denenir."
        return metin, bool(toplam) and len(klasorler) == len(liste) and not erisilemeyen

    @staticmethod
    def _takip(ay, adlar):
        from .takip import takip_calistir
        liste = [t for t in ay.takipler if t.ad in adlar] if adlar else [t for t in ay.takipler if t.aktif]
        if not liste:
            return "Çalıştırılacak takip bulunamadı.", False, []
        dosyalar, eksik, hata = [], False, False
        for tk in liste:
            try:
                d, e = takip_calistir(tk, ay)
                if d:
                    dosyalar.append(d)
                eksik |= e
            except Exception:  # noqa: BLE001
                log.exception("'%s' takibi tamamlanamadı", tk.ad)
                hata = True
        metin = f"Bitti: {len(dosyalar)} yeni takip dosyası yazıldı." if dosyalar else \
            "Bitti: son taramadan bu yana yeni içerik yok."
        if eksik:
            metin += " Bazı kaynaklara erişilemedi; sonraki taramada yeniden denenecek."
        if hata:
            metin += " Bir takip hata verdi (ayrıntı günlükte)."
        return metin, not (eksik or hata), [d.parent for d in dosyalar]   # .md'nin varsayılan programı olmayabilir

    @staticmethod
    def _dene(ay, saat: int):
        from . import zamanlayici as z
        d = z.durum()
        if not d.kurulu:
            return "Otomatik takip kurulu değil.", False
        while True:
            t0 = time.time()
            z.simdi_calistir()
            log.info("Görev Zamanlayıcı'dan arka planda başlatıldı%s. Bitmesi bekleniyor (yeni içerik çoksa "
                     "birkaç dakika sürebilir).", " (pencere açılmaması normal)" if d.penceresiz else "")
            sonuc = z.calismayi_bekle(t0)
            if sonuc == z.BASLAMADI and d.penceresiz:
                log.warning("Bu bilgisayarda görev gizli pencerede başlamadı; pencereli çalışmaya geçiliyor.")
                z.pencereli_yap()
                z.kur(d.saat if d.saat in z.SIKLIKLAR else saat)
                d = z.durum()
                continue
            break
        if sonuc == z.BASLAMADI:
            return (f"Görev Zamanlayıcı programı başlatmadı (son sonuç: {z.durum().sonuc_metni()}). "
                    "kayitlar\\calisma.log dosyasını gönderin."), False
        if sonuc is None:
            return "Tarama 30 dakikada bitmedi (arka planda sürüyor olabilir).", False
        kod, bitti = sonuc
        saat_metni = f"{datetime.fromtimestamp(bitti):%H:%M}"
        if kod in (0, 4):
            ek = " Bazı kaynaklara erişilemedi; sonraki taramada yeniden denenecek." if kod == 4 else ""
            return f"Otomatik tarama çalışıyor: tarama yapıldı (saat {saat_metni}).{ek}", True
        if kod == 2:
            return f"Görev çalıştı ama ayar hatası yüzünden tarama yapılamadı ({saat_metni}).", False
        return f"Görev çalıştı ama tarama hata verdi ({saat_metni}). kayitlar\\calisma.log dosyasını gönderin.", False


# ---- sonuçlar --------------------------------------------------------------------
def _zaman(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0


def sonuclar(ay) -> dict:
    """Araştırma raporları (Sonuçlar/<ad>/<tarih>/) ve takip dosyaları (takibin klasörü/*.md)."""
    arastirma, takip = [], []
    kok = ay.cikti_klasoru
    takip_klasorleri = {t.klasor.resolve(): t.ad for t in ay.takipler if t.klasor}
    if kok.exists():
        for ad_k in kok.iterdir():
            if not ad_k.is_dir() or ad_k.name == "Takip":
                continue
            for calisma in ad_k.iterdir():
                if not calisma.is_dir():
                    continue
                dosyalar = sorted(f.name for f in calisma.iterdir() if f.is_file())
                ozet = {}
                if "ozet.json" in dosyalar:
                    try:
                        ozet = json.loads((calisma / "ozet.json").read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        pass
                md = next((calisma / f for f in dosyalar if f.lower().endswith(".md")), None)
                arastirma.append({"ad": ozet.get("ad") or ad_k.name, "klasor": str(calisma), "zaman": _zaman(calisma),
                                  "etiket": calisma.name, "dosyalar": dosyalar, "ozet": ozet,
                                  "md": str(md) if md else "", "md_boyut": md.stat().st_size if md else 0})
    klasorler = dict(takip_klasorleri)
    if (kok / "Takip").exists():
        for k in (kok / "Takip").iterdir():
            if k.is_dir():
                klasorler.setdefault(k.resolve(), k.name)
    for k, ad in klasorler.items():
        if k.exists():
            for f in k.glob("*.md"):
                takip.append({"ad": ad, "dosya": str(f), "zaman": _zaman(f), "etiket": f.name,
                              "boyut": f.stat().st_size})
    arastirma.sort(key=lambda x: -x["zaman"])
    takip.sort(key=lambda x: -x["zaman"])
    return {"arastirma": arastirma, "takip": takip[:300], "kok": str(kok)}


def kaynak_adlari(ay) -> dict:
    """Elle eklenen forum adreslerinin sitedeki bölüm adları ("Kaynaklarım" kartları için)."""
    from .calistir import kaynak_adlari_yolu
    try:
        veri = json.loads(kaynak_adlari_yolu(ay).read_text(encoding="utf-8"))
        return veri if isinstance(veri, dict) else {}
    except (OSError, ValueError):
        return {}


def izinli_mi(yol: Path, ay) -> bool:
    try:
        y = yol.resolve()
    except OSError:
        return False
    kokler = [ay.cikti_klasoru.resolve()] + [t.klasor.resolve() for t in ay.takipler if t.klasor]
    return any(y == k or k in y.parents for k in kokler)


# ---- HTTP --------------------------------------------------------------------------
class Panel(BaseHTTPRequestHandler):
    server_version = "ArastirmaPanel"
    uyg: "Uygulama"

    def log_message(self, *a) -> None:   # her isteği konsola yazmasın
        pass

    # güvenlik: yalnızca bu bilgisayardan, bu adresle
    def _host_dogru(self) -> bool:
        port = self.server.server_address[1]
        return self.headers.get("Host", "") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def _origin_dogru(self) -> bool:
        o = self.headers.get("Origin")
        port = self.server.server_address[1]
        return o is None or o in (f"http://127.0.0.1:{port}", f"http://localhost:{port}")

    def _gonder(self, kod: int, govde: bytes, tur: str, ek: dict | None = None) -> None:
        self.send_response(kod)
        self.send_header("Content-Type", tur)
        self.send_header("Content-Length", str(len(govde)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")        # başka bir site paneli çerçeve içine alamasın
        for k, v in (ek or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(govde)

    def _json(self, veri, kod: int = 200) -> None:
        self._gonder(kod, json.dumps(veri, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        if not self._host_dogru():
            return self._gonder(403, b"", "text/plain")
        self.uyg.son_istek = time.time()
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                return self._gonder(200, kaynak_dosya("panel.html").read_bytes(), "text/html; charset=utf-8",
                                    {"Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                     "script-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"})
            if u.path == "/api/kimlik":
                return self._json({"kimlik": KIMLIK})
            if u.path == "/api/durum":
                return self._json(self.uyg.durum())
            if u.path == "/api/gunluk":
                return self._json({"satirlar": self.uyg.gunluk.sonra(int(q.get("n", 0))),
                                   "is": self.uyg.is_.durum})
            if u.path == "/api/sonuclar":
                return self._json(sonuclar(self.uyg.ayarlar()))
            if u.path == "/api/otomatik":
                return self._json(self.uyg.otomatik())
            if u.path == "/dosya":
                return self._dosya(q.get("yol", ""), q.get("indir") == "1")
        except ayar_mod.AyarHatasi as e:
            return self._json({"hata": str(e)}, 400)
        except KOPAN_BAGLANTI:
            return      # tarayıcı yanıtı beklemeden sayfayı kapattı/yeniledi: hata değil, günlüğü korkutmasın
        except Exception as e:  # noqa: BLE001
            logging.getLogger().error("Panel isteği hata verdi:\n%s", traceback.format_exc())
            return self._json({"hata": f"{type(e).__name__}: {e}"}, 500)
        self._gonder(404, b"", "text/plain")

    def _dosya(self, yol: str, indir: bool) -> None:
        p = Path(yol)
        if not yol or not p.is_file() or not izinli_mi(p, self.uyg.ayarlar()):
            return self._gonder(404, "Dosya bulunamadı".encode(), "text/plain; charset=utf-8")
        tur = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix.lower() in (".md", ".txt"):
            tur = "text/plain; charset=utf-8"
        elif p.suffix.lower() == ".html":
            tur = "text/html; charset=utf-8"
        ek = {"Content-Disposition": f"{'attachment' if indir else 'inline'}; filename*=UTF-8''{quote(p.name)}"}
        # Her türe (svg, xml dahil): klasördeki bir dosya panelin adresinde kod çalıştıramasın
        ek["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data: https:"
        self._gonder(200, p.read_bytes(), tur, ek)

    def do_POST(self) -> None:  # noqa: N802
        if not self._host_dogru() or not self._origin_dogru() or \
                not self.headers.get("Content-Type", "").startswith("application/json"):
            return self._gonder(403, b"", "text/plain")
        try:
            uzunluk = int(self.headers.get("Content-Length") or 0)
            veri = json.loads(self.rfile.read(min(uzunluk, 5_000_000)) or b"{}")
            yanit = self.uyg.islem(urlparse(self.path).path, veri)
            if yanit is None:
                return self._gonder(404, b"", "text/plain")
            return self._json(yanit, 400 if "hata" in yanit else 200)
        except ayar_mod.AyarHatasi as e:
            return self._json({"hata": str(e)}, 400)
        except KOPAN_BAGLANTI:
            return      # tarayıcı yanıtı beklemeden sayfayı kapattı/yeniledi: hata değil, günlüğü korkutmasın
        except Exception as e:  # noqa: BLE001
            logging.getLogger().error("Panel isteği hata verdi:\n%s", traceback.format_exc())
            return self._json({"hata": f"{type(e).__name__}: {e}"}, 500)


class Uygulama:
    def __init__(self, ayar_dosyasi: Path, surum: str):
        self.ayar_dosyasi = ayar_dosyasi
        self.surum = surum
        self.gunluk = Gunluk()
        logging.getLogger("arastirma").addHandler(self.gunluk)
        logging.getLogger("arastirma").setLevel(logging.INFO)
        self.is_ = Is(self.gunluk, ayar_dosyasi)
        self.son_istek = time.time()
        self.kapat = None

    def ayarlar(self):
        return ayar_mod.yukle(self.ayar_dosyasi)

    def _takip_durumu_tasi(self, eski: str, yeni: str) -> None:
        """Takibin adı değişince 'son tarama' noktası yeni ada taşınır; yoksa takip baştan başlar ve son günün
        içeriği yeniden yazılır."""
        from .takip import durum_yolu
        ay = self.ayarlar()
        t = next((x for x in ay.takipler if x.ad == yeni), None)
        if not t or not eski:
            return
        hedef = durum_yolu(t, ay)
        kaynak = hedef.with_name(ayar_mod.klasor_adi(eski, "takip") + ".json")
        if kaynak != hedef and kaynak.exists() and not hedef.exists():
            os.replace(kaynak, hedef)
            log.info("Takibin adı değişti (%s → %s); kaldığı yerden devam edecek", eski, yeni)
        # Önceki takip dosyaları da yeni adın klasörüne geçsin (geçmiş iki klasöre bölünmesin). Klasörü kullanıcı
        # kendisi seçtiyse dokunulmaz.
        varsayilan = ay.cikti_klasoru / "Takip" / t.klasor_adi
        eski_k = varsayilan.with_name(ayar_mod.klasor_adi(eski, "takip"))
        if t.klasor == varsayilan and eski_k != varsayilan and eski_k.is_dir() and not varsayilan.exists():
            try:
                os.replace(eski_k, varsayilan)
            except OSError as e:     # klasör Explorer'da açıksa ya da kilitliyse eski yerinde kalır
                log.info("Eski takip klasörü taşınamadı (%s): %s", eski_k, e)

    def _damga(self) -> str:
        try:
            return str(self.ayar_dosyasi.stat().st_mtime_ns)
        except OSError:
            return ""

    def durum(self) -> dict:
        veri = {"surum": self.surum, "ayar_dosyasi": str(self.ayar_dosyasi), "hata": None, "damga": self._damga(),
                "yedek_var": self.ayar_dosyasi.with_name(YEDEK_ADI).exists(), "windows": os.name == "nt"}
        try:
            ham = ham_oku(self.ayar_dosyasi)
            veri.update(arastirmalar=ham.get("arastirmalar") or [], takipler=ham.get("takipler") or [],
                        genel=ham.get("genel") or {})
            ay = self.ayarlar()
            veri["cikti_klasoru"] = str(ay.cikti_klasoru)
            veri["kaynak_adlari"] = kaynak_adlari(ay)
            from .calistir import yarim_bilgi
            calisan = set(self.is_.durum.get("adlar") or []) if self.is_.durum.get("calisiyor") else set()
            veri["yarim"] = {ar.ad: y for ar in ay.arastirmalar
                             if not (calisan and (ar.ad in calisan or "*" in calisan)) and (y := yarim_bilgi(ar, ay))}
            veri["son_takip"] = {t.ad: self._son_tarama(t, ay) for t in ay.takipler}
        except ayar_mod.AyarHatasi as e:
            veri["hata"] = str(e)
        except yaml.YAMLError as e:
            veri["hata"] = f"ayarlar.yaml okunamadı: {e}"
        return veri

    @staticmethod
    def _son_tarama(t, ay) -> int:
        from .takip import durum_yolu, durum_yukle
        try:
            return int(durum_yukle(durum_yolu(t, ay)).get("son_tarama") or 0)
        except Exception:  # noqa: BLE001
            return 0

    def otomatik(self) -> dict:
        if os.name != "nt":
            return {"destek": False}
        from . import zamanlayici as z
        try:
            d = z.durum()
        except OSError as e:
            return {"destek": True, "hata": f"Görev Zamanlayıcı'ya ulaşılamadı: {e}"}
        return {"destek": True, "kurulu": d.kurulu, "saat": d.saat, "sonraki": d.sonraki, "tasinmis": d.tasinmis,
                "son_calisma": d.son_calisma, "son_sonuc": d.sonuc_metni() if d.kurulu else "",
                "penceresiz": z.penceresiz(), "sikliklar": list(z.SIKLIKLAR)}

    def islem(self, yol: str, v: dict) -> dict | None:
        if yol == "/api/ayarlar":
            # Panel iki sekmede açıksa eski sekmeden kayıt, öbüründe yapılan değişikliği ezmesin
            damga = v.pop("_damga", None)
            if damga is not None and damga != self._damga():
                return {"hata": CAKISMA}
            ad_degisti = v.pop("_ad_degisti", None)
            ayar_kaydet(self.ayar_dosyasi, v)
            if isinstance(ad_degisti, dict):
                self._takip_durumu_tasi(str(ad_degisti.get("eski") or ""), str(ad_degisti.get("yeni") or ""))
            return {"tamam": True}
        if yol == "/api/kapat":
            if self.is_.durum.get("calisiyor"):
                return {"hata": "Bir iş sürüyor; bitince kapatın."}
            if self.kapat:
                threading.Timer(0.5, self.kapat).start()
            return {"tamam": True}
        if yol == "/api/yedekten-don":
            yedek = self.ayar_dosyasi.with_name(YEDEK_ADI)
            if not yedek.exists():
                return {"hata": "Yedek dosyası yok."}
            ayar_mod.yukle(yedek)
            simdiki = self.ayar_dosyasi.read_bytes() if self.ayar_dosyasi.exists() else None
            shutil.copyfile(yedek, self.ayar_dosyasi)
            if simdiki is not None:
                yedek.write_bytes(simdiki)       # geri dönüş de geri alınabilsin
            return {"tamam": True}
        if yol == "/api/calistir":
            tur = v.get("tur")
            if tur not in ("arastirma", "takip", "dene", "rapor"):
                return {"hata": "Bilinmeyen iş türü."}
            adlar = [str(a) for a in v.get("adlar") or []]
            hata = self.is_.baslat(tur, adlar, int(v.get("saat") or 3))
            return {"hata": hata} if hata else {"tamam": True}
        if yol == "/api/durdur":
            hata = self.is_.durdur()
            return {"hata": hata} if hata else {"tamam": True}
        if yol == "/api/otomatik":
            from . import zamanlayici as z
            islem = v.get("islem")
            try:
                if islem == "kur":
                    saat = int(v.get("saat") or 3)
                    if saat not in z.SIKLIKLAR:
                        return {"hata": "Geçersiz sıklık."}
                    z.kur(saat)
                elif islem == "kaldir":
                    z.kaldir()
                else:
                    return {"hata": "Bilinmeyen işlem."}
            except z.ZamanlayiciHatasi as e:
                return {"hata": f"Görev Zamanlayıcı hatası: {e}"}
            return {"tamam": True}
        if yol == "/api/ac":
            hedef = Path(str(v.get("yol") or ""))
            if v.get("ne") == "ayar":
                hedef = self.ayar_dosyasi.parent
            elif v.get("ne") == "kayit":
                hedef = KOK / "kayitlar"
            elif not izinli_mi(hedef, self.ayarlar()):
                return {"hata": "Bu konum açılamaz."}
            if not hedef.exists():
                if hedef == self.ayarlar().cikti_klasoru:
                    hedef.mkdir(parents=True, exist_ok=True)
                else:
                    return {"hata": "Klasör/dosya bulunamadı."}
            if os.name == "nt":
                os.startfile(hedef)  # noqa: S606 — doğrulanmış, kullanıcının kendi sonuç klasörü
            return {"tamam": True}
        return None


def konsolu_birak() -> None:
    """Siyah pencere kapanır, program arka planda sürer: kullanıcı yalnızca tarayıcıdaki paneli görür.
    Ekrana yazan her şey (konsol günlüğü, print) boşa yönlendirilir; dosya günlüğü (kayitlar) sürer."""
    if os.name != "nt":
        return
    import ctypes
    import sys
    bos = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115 — program boyunca açık kalır
    for kok in (logging.getLogger(), logging.getLogger("arastirma")):
        for h in list(kok.handlers):
            if type(h) is logging.StreamHandler:
                kok.removeHandler(h)
    sys.stdout = sys.stderr = bos
    ctypes.windll.kernel32.FreeConsole()


def bekci(uyg: "Uygulama", sunucu) -> None:
    """Panel sekmesi kapandıktan bir süre sonra (iş sürmüyorsa) program kendini kapatır."""
    while True:
        time.sleep(10)
        if not uyg.is_.durum.get("calisiyor") and time.time() - uyg.son_istek > SESSIZ_KAPANMA_SN:
            log.info("Panel %d dakikadır açık değil; program kapanıyor.", SESSIZ_KAPANMA_SN // 60)
            sunucu.shutdown()
            return


class Sunucu(ThreadingHTTPServer):
    """Windows'ta Python varsayılanı (SO_REUSEADDR) ikinci bir programın aynı porta bağlanmasına izin verir; o zaman
    "program zaten açık" anlaşılamaz ve iki panel aynı adresi paylaşır. Port bu programa özel tutulur."""
    allow_reuse_address = False

    def server_bind(self) -> None:
        import socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def _bizim_mi(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/kimlik", timeout=2) as r:  # noqa: S310
            return json.loads(r.read()).get("kimlik") == KIMLIK
    except Exception:  # noqa: BLE001
        return False


def baslat(ayar_dosyasi: Path, surum: str, tarayici: bool = True) -> int:
    varsayilan_ayar_olustur(ayar_dosyasi)
    uyg = Uygulama(ayar_dosyasi, surum)
    sinif = type("PanelIstek", (Panel,), {"uyg": uyg})
    sunucu = None
    for port in PORTLAR:
        try:
            sunucu = Sunucu(("127.0.0.1", port), sinif)
            break
        except OSError:
            if _bizim_mi(port):          # program zaten açık: yalnızca tarayıcıda göster
                print(f"\n  Program zaten açık; panel tarayıcıda açılıyor: http://127.0.0.1:{port}")
                if tarayici:
                    webbrowser.open(f"http://127.0.0.1:{port}/")
                time.sleep(2)
                return 0
    if sunucu is None:
        print("  Panel için boş bir bağlantı noktası bulunamadı (8765-8775).")
        return 1
    sunucu.daemon_threads = True
    adres = f"http://127.0.0.1:{sunucu.server_address[1]}/"
    print(f"\n  FORUM VE REDDIT ARAŞTIRMA ARACI\n  Panel tarayıcınızda açılıyor: {adres}\n")
    log.info("Panel açıldı: %s", adres)
    if tarayici:
        webbrowser.open(adres)
        time.sleep(1.5)
        konsolu_birak()
    uyg.son_istek = time.time() + 60          # tarayıcının açılması için pay
    sinif.uyg = uyg
    threading.Thread(target=bekci, args=(uyg, sunucu), daemon=True).start()
    uyg.kapat = sunucu.shutdown
    try:
        sunucu.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        sunucu.server_close()
    return 0
