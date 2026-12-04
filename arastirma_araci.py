"""Forum ve Reddit Araştırma Aracı — giriş noktası.

Çift tıklayınca tarayıcıda kontrol paneli açılır. Komut satırından:
  ArastirmaAraci.exe --menu                   eski metin menüsü (panel yerine)
  ArastirmaAraci.exe --hepsi                  tüm aktif araştırmaları çalıştırır
  ArastirmaAraci.exe --arastirma "Laptop"     yalnızca adı verilen araştırma(lar)
  ArastirmaAraci.exe --rapor-yenile "Laptop"  ağa çıkmadan son veriden raporu yeniden üretir
  ArastirmaAraci.exe --takip                  tüm aktif takiplerin taramasını yapar (yalnızca yeni konu/yorumlar)
  ArastirmaAraci.exe --takip "Trading"        yalnızca adı verilen takip
  ArastirmaAraci.exe --takip --sessiz         Görev Zamanlayıcı'nın çalıştırdığı hâli: ekrana yazmaz, beklemez

Çıkış kodları: 0 tamam · 1 beklenmeyen hata · 2 ayar hatası · 4 bazı kaynaklara erişilemedi (o kaynağın durumu
ilerlemez, sonraki taramada aynı aralık yeniden denenir) · 130 kullanıcı durdurdu.
"""
from __future__ import annotations

import os
import sys

def konsolu_hazirla() -> None:
    # Türkçe karakter ve emoji eski Windows konsollarında (cp857) ya da dosyaya yönlendirmede bozulmasın
    for akis in (sys.stdout, sys.stderr):
        try:
            akis.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    if os.name == "nt":
        os.system("")   # Windows konsolunda renk/ANSI kodlarını aç
        # Hızlı Düzenleme modu: pencereye tıklanınca program "donmuş" gibi durur. Kapatılır.
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            girdi = k32.GetStdHandle(-10)
            mod = ctypes.c_uint32()
            if k32.GetConsoleMode(girdi, ctypes.byref(mod)):
                k32.SetConsoleMode(girdi, (mod.value & ~0x0040) | 0x0080)   # QUICK_EDIT kapalı, EXTENDED_FLAGS açık
        except (AttributeError, OSError):
            pass


def bekle(mesaj: str = "\n  Kapatmak için Enter'a basın…") -> None:
    """Pencere hemen kapanmasın; girdi yoksa (zamanlanmış görev, yönlendirme) beklemeden geçer."""
    try:
        input(mesaj)
    except (EOFError, RuntimeError, OSError):
        pass


konsolu_hazirla()

# Windows 260 karakterlik yol sınırı: program çok derin bir klasördeyse paketteki kütüphaneler (DLL) yüklenemez.
# Ağır kütüphaneler içe aktarılmadan ÖNCE anlaşılır bir mesajla durulur.
if getattr(sys, "frozen", False) and len(os.path.dirname(sys.executable)) > 170:
    print("\n  Program çok uzun bir klasör yolunun içinde; Windows bu uzunlukta dosyaları açamıyor.\n"
          f"  Şu anki yer ({len(os.path.dirname(sys.executable))} karakter):\n  {os.path.dirname(sys.executable)}\n\n"
          "  Çözüm: ArastirmaAraci klasörünü daha kısa bir yere taşıyın, örneğin:\n"
          "    C:\\ArastirmaAraci   ya da   Belgeler\\ArastirmaAraci\n")
    if "--sessiz" not in sys.argv:      # zamanlanmış görev girdi beklerken asılı kalmasın
        bekle()
    sys.exit(3)

import argparse  # noqa: E402
import logging  # noqa: E402
import logging.handlers  # noqa: E402
import subprocess  # noqa: E402
import traceback  # noqa: E402
from pathlib import Path  # noqa: E402

from arastirma import ayarlar as ayar_mod  # noqa: E402
from arastirma.calistir import RaporYazilmadi, calistir, rapor_yaz  # noqa: E402
from arastirma.yollar import DONDURULMUS, KOK  # noqa: E402

SURUM = "1.6"
log = logging.getLogger("arastirma")


def kayit_ac(sessiz: bool) -> Path:
    klasor = KOK / "kayitlar"
    klasor.mkdir(exist_ok=True)
    dosya = klasor / "calisma.log"
    kok = logging.getLogger()
    kok.setLevel(logging.INFO)
    h = logging.handlers.RotatingFileHandler(dosya, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    kok.addHandler(h)
    if not sessiz:
        k = logging.StreamHandler(sys.stdout)
        k.setFormatter(logging.Formatter("%(asctime)s  %(message)s", datefmt="%H:%M:%S"))
        kok.addHandler(k)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
    return dosya


def ayar_dosyasi(arg: str | None) -> Path:
    return Path(arg).resolve() if arg else KOK / "ayarlar.yaml"


def klasoru_ac(yol: Path) -> None:
    if os.name == "nt":
        try:
            os.startfile(yol)  # noqa: S606 — kullanıcının kendi çıktı klasörü
        except OSError:
            pass


def sec(ay: ayar_mod.Ayarlar, adlar: list[str]) -> list[ayar_mod.Arastirma]:
    secilen = []
    for ad in adlar:
        bulunan = [a for a in ay.arastirmalar if a.ad.lower() == ad.lower()] or \
                  [a for a in ay.arastirmalar if ad.lower() in a.ad.lower()]
        if not bulunan:
            raise ayar_mod.AyarHatasi(f"'{ad}' adlı araştırma ayarlar.yaml içinde yok. Var olanlar: "
                                      + ", ".join(a.ad for a in ay.arastirmalar))
        secilen += [b for b in bulunan if b not in secilen]
    return secilen


def calistir_hepsi(ay, liste) -> list[Path]:
    klasorler = []
    for i, ar in enumerate(liste, 1):
        if len(liste) > 1:
            log.info("(%d/%d)", i, len(liste))
        try:
            klasor = calistir(ar, ay)
            if klasor:
                klasorler.append(klasor)
        except KeyboardInterrupt:
            raise
        except RaporYazilmadi:      # nedeni calistir günlüğe yazdı
            pass
        except Exception:  # noqa: BLE001 — bir araştırma hata verirse sıradakiler yine çalışsın
            log.exception("'%s' araştırması tamamlanamadı", ar.ad)
    return klasorler


def sec_takip(ay: ayar_mod.Ayarlar, adlar: list[str]) -> list[ayar_mod.Takip]:
    if not adlar or "*" in adlar:
        return [t for t in ay.takipler if t.aktif]
    secilen = []
    for ad in adlar:
        bulunan = [t for t in ay.takipler if t.ad.lower() == ad.lower()] or \
                  [t for t in ay.takipler if ad.lower() in t.ad.lower()]
        if not bulunan:
            raise ayar_mod.AyarHatasi(f"'{ad}' adlı takip ayarlar.yaml içinde yok. Var olanlar: "
                                      + (", ".join(t.ad for t in ay.takipler) or "(hiç takip yok)"))
        secilen += [b for b in bulunan if b not in secilen]
    return secilen


def takipleri_calistir(ay, liste) -> tuple[list[Path], int]:
    """Yazılan takip dosyaları ve çıkış kodu (0 tamam, 4 bazı kaynaklara erişilemedi, 1 bir takip çöktü)."""
    from arastirma.takip import takip_calistir
    dosyalar, kod = [], 0
    for tk in liste:
        try:
            d, eksik = takip_calistir(tk, ay)
            if d:
                dosyalar.append(d)
            if eksik and not kod:
                kod = 4
        except KeyboardInterrupt:
            raise
        except Exception:  # noqa: BLE001 — bir takip hata verirse sıradakiler yine çalışsın
            log.exception("'%s' takibi tamamlanamadı", tk.ad)
            kod = 1
    return dosyalar, kod


def son_takip_taramasi(ay: ayar_mod.Ayarlar) -> int:
    """Aktif takiplerin hepsinin tarandığı son an (durum dosyalarından; hiç taranmamış takip varsa 0)."""
    from arastirma.takip import durum_yolu, durum_yukle
    return min((int(durum_yukle(durum_yolu(t, ay)).get("son_tarama") or 0) for t in ay.takipler if t.aktif),
               default=0)


def otomatik_dene(ay: ayar_mod.Ayarlar, z, d) -> None:
    """'D': görevi hemen çalıştırır, programın bıraktığı izden sonucunu söyler. Görev gizli pencerede hiç
    başlamazsa (o Windows'ta conhost --headless çalışmıyor) görev pencereli kurulup bir kez daha denenir."""
    import time
    from datetime import datetime
    kayit = KOK / "kayitlar" / "calisma.log"
    while True:
        t0 = time.time()
        z.simdi_calistir()
        print(f"  Arka planda başlatıldı{' (pencere açılmaması normal)' if d.penceresiz else ''}. "
              "Bitmesi bekleniyor —\n"
              "  yeni içerik çoksa birkaç dakika sürebilir. Beklemeyi bırakmak için Ctrl+C.")
        sonuc = z.calismayi_bekle(t0)
        if sonuc == z.BASLAMADI and d.penceresiz:
            print("  Bu bilgisayarda görev gizli pencerede başlamadı; pencereli çalışmaya geçiliyor.\n"
                  "  (Bundan sonra her taramada birkaç dakikalığına küçük bir pencere görünür, kendiliğinden kapanır.)")
            z.pencereli_yap()
            z.kur(d.saat if d.saat in z.SIKLIKLAR else 3)
            d = z.durum()
            continue
        break
    if sonuc == z.BASLAMADI:
        print("  ✗ Görev Zamanlayıcı programı başlatmadı.\n"
              f"    Görevin son sonucu: {z.durum().sonuc_metni()}. Ayrıntılar: {kayit}")
    elif sonuc is None:
        print(f"  ⚠ Tarama 30 dakikada bitmedi (arka planda sürüyor olabilir). Ayrıntı: {kayit}")
    else:
        kod, bitti = sonuc
        son = son_takip_taramasi(ay)   # bu çalışmada tarandıysa menüdeki "Son takip taraması" ile aynı saat
        saat = f"{datetime.fromtimestamp(son if son >= int(t0) else bitti):%H:%M}"
        if kod in (0, 4):
            print(f"  ✓ Otomatik tarama çalışıyor: tarama yapıldı (saat {saat}).\n"
                  f"    Yeni içerik varsa şu klasörde: {ay.cikti_klasoru / 'Takip'}")
            if kod == 4:
                print("  ⚠ Bazı kaynaklara erişilemedi; o kaynaklar bir sonraki taramada yeniden denenecek.")
        elif kod == 2:
            print(f"  ✗ Görev çalıştı ama ayar hatası yüzünden tarama yapılamadı ({saat}). "
                  f"Hatanın ne olduğu şu dosyanın sonunda yazıyor:\n    {kayit}")
        else:
            print(f"  ✗ Görev çalıştı ama tarama hata verdi ({saat}). Ayrıntılar: {kayit}")


def otomatik_menu(ay: ayar_mod.Ayarlar) -> None:
    """Görev Zamanlayıcı ile takip taramasını belirli aralıklarla kendiliğinden çalıştırma."""
    from datetime import datetime
    from arastirma import zamanlayici as z
    pencere = " (pencere açılmadan)" if z.penceresiz() else ""
    while True:
        try:
            d = z.durum()
        except OSError as e:
            print(f"  Görev Zamanlayıcı'ya ulaşılamadı: {e}")
            return
        print("\n  OTOMATİK TAKİP (Windows Görev Zamanlayıcı)")
        if d.kurulu:
            print(f"  Durum: KURULU — {d.saat or '?'} saatte bir; bilgisayar kapalıyken kaçırılan tarama açılınca yapılır.")
            if d.sonraki:
                print(f"  Sonraki çalışma: {d.sonraki}")
            son = son_takip_taramasi(ay)
            if son:
                print(f"  Son takip taraması: {datetime.fromtimestamp(son):%d.%m.%Y %H:%M}")
            if d.tasinmis:
                print("  ⚠ Program kurulumdan sonra başka bir klasöre taşınmış; görev eski yeri arıyor.\n"
                      "    Aşağıdan 'K' ile yeniden kurun.")
            print("\n   K) Sıklığı değiştir / yeniden kur\n   D) Şimdi bir kez arka planda dene\n"
                  "   X) Otomatik çalışmayı kaldır\n   G) Geri dön\n")
        else:
            print(f"  Durum: kurulu değil. Kurulursa takip taraması siz programı açmadan, arka planda{pencere}\n"
                  "  yapılır; yeni içerik Sonuçlar klasörüne yazılır. Yalnızca oturum açıkken çalışır.\n")
            print("   K) Kur\n   G) Geri dön\n")
        try:
            s = input("  Seçiminiz: ").strip().lower()
        except (EOFError, RuntimeError, OSError):
            return
        try:
            if s == "k":
                secenek = "/".join(str(x) for x in z.SIKLIKLAR)
                g = input(f"  Kaç saatte bir çalışsın? ({secenek}) [3]: ").strip() or "3"
                if not g.isdigit() or int(g) not in z.SIKLIKLAR:
                    print(f"  Geçersiz değer; şunlardan biri: {secenek}")
                    continue
                z.kur(int(g))
                print(f"  ✓ Kuruldu: {g} saatte bir. İlk çalışma bir sonraki tam saatte.\n"
                      "    İsterseniz 'D' ile şimdi bir kez deneyin.")
            elif s == "d" and d.kurulu:
                try:
                    otomatik_dene(ay, z, d)
                except KeyboardInterrupt:
                    print("\n  Beklemeyi bıraktınız; tarama arka planda sürüyor.")
            elif s == "x" and d.kurulu:
                z.kaldir()
                print("  ✓ Otomatik çalışma kaldırıldı.")
            elif s in ("g", "ç", "c", ""):
                return
            else:
                print("  Geçersiz seçim.")
        except z.ZamanlayiciHatasi as e:
            print(f"  ✗ Görev Zamanlayıcı hatası: {e}")


def menu(ay: ayar_mod.Ayarlar) -> list[ayar_mod.Arastirma] | str | None:
    aktif = [a for a in ay.arastirmalar if a.aktif]
    print("\n  FORUM VE REDDIT ARAŞTIRMA ARACI")
    print(f"  Ayar dosyası: {ay.dosya}\n")
    if not aktif:
        print("  ayarlar.yaml içinde aktif araştırma yok.")
    for i, a in enumerate(aktif, 1):
        print(f"  {i:>2}) {a.ad}")
        print(f"      {a.ozet()} · {', '.join(a.sorgular)}")
    takipler = [t for t in ay.takipler if t.aktif]
    if takipler:
        print("\n  Takipler (her taramada yalnızca son taramadan bu yana gelen yeni konu ve yorumlar):")
        for t in takipler:
            print(f"   • {t.ad} — {t.ozet()} · {', '.join(t.sorgular)}")
    print()
    if len(aktif) > 1:
        print("   H) Hepsini sırayla çalıştır")
    if takipler:
        print("   T) Takip taramasını şimdi çalıştır")
        print("   Z) Otomatik takip (Görev Zamanlayıcı): kur / kaldır / dene")
    print("   A) Ayar dosyasını aç (düzenleyip kaydedin, sonra programı yeniden açın)")
    print("   S) Sonuçlar klasörünü aç")
    print("   Ç) Çıkış\n")
    while True:
        try:
            s = input("  Seçiminiz: ").strip().lower()
        except (EOFError, RuntimeError, OSError):
            return None
        if s.isdigit() and 1 <= int(s) <= len(aktif):
            return [aktif[int(s) - 1]]
        if s == "h" and len(aktif) > 1:
            return aktif
        if s == "t" and takipler:
            return "takip"
        if s == "z" and takipler and os.name == "nt":
            otomatik_menu(ay)
            print()
            continue
        if s == "a":
            # .yaml uzantısının Windows'ta varsayılan programı yok; doğrudan Not Defteri ile açılır
            subprocess.Popen(["notepad.exe", str(ay.dosya)])  # noqa: S603,S607
            print("  Not Defteri açıldı. Değişiklikleri kaydedip programı yeniden başlatın.")
            continue
        if s == "s":
            ay.cikti_klasoru.mkdir(parents=True, exist_ok=True)
            klasoru_ac(ay.cikti_klasoru)
            continue
        if s in ("ç", "c", "q", "x", ""):
            return None
        print("  Geçersiz seçim, listedeki numaralardan birini yazın.")


def main(argv: list[str] | None = None) -> int:
    konsolu_hazirla()
    p = argparse.ArgumentParser(description="Forum ve Reddit araştırma aracı")
    p.add_argument("--ayar", help="ayar dosyası (varsayılan: programın yanındaki ayarlar.yaml)")
    p.add_argument("--hepsi", action="store_true", help="tüm aktif araştırmaları çalıştır")
    p.add_argument("--arastirma", action="append", default=[], metavar="AD", help="yalnızca bu araştırma")
    p.add_argument("--rapor-yenile", action="append", default=[], metavar="AD",
                   help="ağa çıkmadan son toplanan veriden raporu yeniden üret")
    p.add_argument("--takip", action="append", nargs="?", const="*", metavar="AD",
                   help="takip taramasını çalıştır (ad verilmezse tüm aktif takipler)")
    p.add_argument("--sessiz", action="store_true", help="ekrana yazma, sonda bekleme (zamanlanmış görev için)")
    p.add_argument("--menu", action="store_true", help="tarayıcı paneli yerine metin menüsü")
    a = p.parse_args(argv)
    etkilesimli = not (a.hepsi or a.arastirma or a.rapor_yenile or a.takip or a.sessiz)
    kayit = kayit_ac(a.sessiz)
    from arastirma import panel
    panel.varsayilan_ayar_olustur(ayar_dosyasi(a.ayar))
    if etkilesimli and not a.menu:
        try:
            return panel.baslat(ayar_dosyasi(a.ayar), SURUM)
        except Exception:  # noqa: BLE001 — panel açılamazsa sebebi görünsün
            log.error("Panel açılamadı:\n%s", traceback.format_exc())
            bekle()
            return 1

    kod = 0
    if a.takip:
        import time
        from arastirma import zamanlayici
        basladi = time.time()
        zamanlayici.iz_yaz(basladi=basladi)
    try:
        ay = ayar_mod.yukle(ayar_dosyasi(a.ayar))
        if a.rapor_yenile:
            for ar in sec(ay, a.rapor_yenile):
                rapor_yaz(ar, ay)
        elif a.takip:
            liste = sec_takip(ay, a.takip)
            if not liste:
                raise ayar_mod.AyarHatasi("ayarlar.yaml içinde aktif takip yok ('takipler:' bölümüne bakın).")
            kod = takipleri_calistir(ay, liste)[1]
        elif etkilesimli:
            liste = menu(ay)
            if liste == "takip":
                dosyalar, kod = takipleri_calistir(ay, sec_takip(ay, []))
                if dosyalar:
                    print(f"\n  ✓ Bitti. Yeni içerik yazıldı: {dosyalar[-1] if len(dosyalar) == 1 else dosyalar[-1].parent}")
                    klasoru_ac(dosyalar[-1].parent)
                else:
                    print("\n  ✓ Bitti. Son taramadan bu yana yeni içerik yok (ayrıntı yukarıda).")
                if kod == 4:
                    print("  ⚠ Bazı kaynaklara erişilemedi; o kaynaklar bir sonraki taramada yeniden denenecek.")
                elif kod:
                    print("  ⚠ Bir takip hata verdi (ayrıntı yukarıda ve kayitlar\\calisma.log içinde).")
            elif liste:
                klasorler = calistir_hepsi(ay, liste)
                if klasorler:
                    print(f"\n  ✓ Bitti. Sonuçlar: {klasorler[-1] if len(klasorler) == 1 else ay.cikti_klasoru}")
                    klasoru_ac(klasorler[-1] if len(klasorler) == 1 else ay.cikti_klasoru)
                else:
                    kod = 1
        else:
            liste = [x for x in ay.arastirmalar if x.aktif] if a.hepsi else sec(ay, a.arastirma)
            kod = 0 if calistir_hepsi(ay, liste) else 1
    except ayar_mod.AyarHatasi as e:
        log.error("AYAR HATASI: %s", e)
        kod = 2
    except KeyboardInterrupt:
        log.warning("Kullanıcı durdurdu. İndirilen sayfalar saklandı; tekrar çalıştırınca kaldığı yerden hızlı devam eder.")
        kod = 130
    except Exception:  # noqa: BLE001 — son çare: hatayı kayda yaz, pencere kapanmadan göster
        log.error("Beklenmeyen hata:\n%s", traceback.format_exc())
        log.error("Ayrıntı kayıt dosyasında: %s", kayit)
        kod = 1
    if a.takip:
        zamanlayici.iz_yaz(basladi=basladi, bitti=time.time(), kod=kod)
    if etkilesimli or (DONDURULMUS and not a.sessiz and kod):
        bekle()
    return kod


if __name__ == "__main__":
    sys.exit(main())
