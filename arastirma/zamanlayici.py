"""Takip taramasını Windows Görev Zamanlayıcı'ya kurar / kaldırır.

Görev yalnızca kullanıcı oturumu açıkken çalışır (yönetici izni ve parola gerekmez). Bilgisayar kapalıyken ya da
uykudayken kaçırılan çalışma, açılınca bir kez yapılır (StartWhenAvailable). Program conhost --headless içinden
başlatılır: her taramada ekrana siyah pencere gelmez.

schtasks çıktısı Windows diline göre değişir; kararlar yalnızca dönüş kodlarından ve XML'den verilir.
"""
from __future__ import annotations

import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .yollar import DONDURULMUS, KOK

GOREV_ADI = "ArastirmaAraci Takip"
NS = "http://schemas.microsoft.com/windows/2004/02/mit/task"
CALISIYOR, HIC_CALISMADI = 267009, 267011     # 0x41301, 0x41303
SONUC_ACIKLAMA = {
    0: "başarılı",
    1: "hata (ayrıntı kayitlar\\calisma.log içinde)",
    2: "ayar hatası (ayarlar.yaml kontrol edilmeli)",
    4: "bazı kaynaklara erişilemedi; sonraki taramada o aralık yeniden denenir",
    CALISIYOR: "şu anda çalışıyor",
    HIC_CALISMADI: "henüz çalışmadı",
}
SIKLIKLAR = (1, 3, 6, 12, 24)
# True: conhost --headless ile pencere açılmadan çalışır. False: program doğrudan başlatılır (tarama sürerken bir
# konsol penceresi görünür). --headless Windows 10 1809'dan (derleme 17763) önce yoktur; 'D' denemesinde görev
# gizli başlamazsa PENCERELI_ISARET konur ve görev o bilgisayarda bundan sonra pencereli kurulur.
PENCERESIZ = True
HEADLESS_EN_AZ = 17763
PENCERELI_ISARET = KOK / "veri" / "gorev_pencereli"
# --takip her çalışmada başlangıç/bitiş/çıkış kodunu buraya yazar; 'D' görevin gerçekten çalıştığını buradan anlar
IZ = KOK / "veri" / "otomatik_calisma.json"
BASLAMADI = "başlamadı"


class ZamanlayiciHatasi(Exception):
    pass


@dataclass
class GorevDurumu:
    kurulu: bool
    saat: int = 0                 # kaç saatte bir
    tasinmis: bool = False        # görev başka bir klasördeki programı çalıştırıyor
    son_calisma: str = ""
    son_sonuc: int | None = None
    sonraki: str = ""
    penceresiz: bool = False      # kurulu görev conhost --headless ile mi başlıyor

    def sonuc_metni(self) -> str:
        if self.son_sonuc is None:
            return "bilinmiyor"
        return SONUC_ACIKLAMA.get(self.son_sonuc, f"kod {self.son_sonuc}")


def program_komutu() -> tuple[Path, str]:
    """(.exe ya da python, argümanlar). Geliştirme ortamında betik python ile çalıştırılır."""
    if DONDURULMUS:
        return Path(sys.executable), "--takip --sessiz"
    return Path(sys.executable), f'"{KOK / "arastirma_araci.py"}" --takip --sessiz'


def conhost() -> Path:
    return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "conhost.exe"


def penceresiz() -> bool:
    """Bu bilgisayarda kurulacak görev pencere açmadan mı çalışacak."""
    if not PENCERESIZ or PENCERELI_ISARET.exists():
        return False
    try:
        return sys.getwindowsversion().build >= HEADLESS_EN_AZ
    except AttributeError:      # Windows dışı (geliştirme)
        return True


def pencereli_yap() -> None:
    PENCERELI_ISARET.parent.mkdir(parents=True, exist_ok=True)
    PENCERELI_ISARET.write_text("conhost --headless bu bilgisayarda görevi başlatmadı; görev pencereli kurulur.\n",
                                encoding="utf-8")


def iz_yaz(**alan) -> None:
    try:
        IZ.parent.mkdir(parents=True, exist_ok=True)
        IZ.write_text(json.dumps(alan), encoding="utf-8")
    except OSError:
        pass                    # iz yalnızca 'D' içindir; yazılamaması taramayı durdurmaz


def iz_oku() -> dict:
    try:
        return json.loads(IZ.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def gorev_xml(saat: int, simdi: datetime | None = None) -> str:
    """Görev tanımı. Tetikleyici bir sonraki tam saatte başlar, `saat` saatte bir süresiz tekrarlanır."""
    simdi = simdi or datetime.now()
    baslangic = (simdi + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    program, argumanlar = program_komutu()

    ET.register_namespace("", NS)

    def el(ust, ad, metin=None, **ozellik):
        e = ET.SubElement(ust, f"{{{NS}}}{ad}", ozellik)
        if metin is not None:
            e.text = metin
        return e

    kok = ET.Element(f"{{{NS}}}Task", version="1.2")
    bilgi = el(kok, "RegistrationInfo")
    el(bilgi, "Description", "Forum ve Reddit Araştırma Aracı: takip taraması (yalnızca yeni konu ve yorumlar).")

    tetik = el(el(kok, "Triggers"), "TimeTrigger")
    tekrar = el(tetik, "Repetition")
    el(tekrar, "Interval", f"PT{saat}H")          # Duration verilmez → süresiz tekrar
    el(tekrar, "StopAtDurationEnd", "false")
    el(tetik, "StartBoundary", baslangic.strftime("%Y-%m-%dT%H:%M:%S"))   # yerel saat
    el(tetik, "Enabled", "true")

    kisi = el(el(kok, "Principals"), "Principal", id="Author")
    el(kisi, "LogonType", "InteractiveToken")
    el(kisi, "RunLevel", "LeastPrivilege")

    ayar = el(kok, "Settings")
    el(ayar, "MultipleInstancesPolicy", "IgnoreNew")
    el(ayar, "DisallowStartIfOnBatteries", "false")
    el(ayar, "StopIfGoingOnBatteries", "false")
    el(ayar, "StartWhenAvailable", "true")
    el(ayar, "RunOnlyIfNetworkAvailable", "false")
    el(el(ayar, "IdleSettings"), "StopOnIdleEnd", "false")
    el(ayar, "AllowStartOnDemand", "true")
    el(ayar, "Enabled", "true")
    el(ayar, "Hidden", "false")
    el(ayar, "ExecutionTimeLimit", "PT2H")        # takılan tarama sonraki çalışmaları günlerce engellemesin
    el(ayar, "Priority", "7")

    eylem = el(el(kok, "Actions", Context="Author"), "Exec")
    if penceresiz():
        el(eylem, "Command", str(conhost()))
        el(eylem, "Arguments", f'--headless "{program}" {argumanlar}')
    else:
        el(eylem, "Command", str(program))
        el(eylem, "Arguments", argumanlar)
    el(eylem, "WorkingDirectory", str(program.parent if DONDURULMUS else KOK))

    return '<?xml version="1.0" encoding="UTF-16"?>\n' + ET.tostring(kok, encoding="unicode")


def _schtasks(*arg: str) -> subprocess.CompletedProcess:
    # stdin açıkça boşa bağlanır: panel konsoldan ayrıldıktan sonra devralınacak geçerli bir giriş yoktur
    # (devralmaya çalışınca "[WinError 6] İşleyici geçersiz")
    return subprocess.run(["schtasks", *arg], stdin=subprocess.DEVNULL, capture_output=True,  # noqa: S603,S607
                          encoding="oem", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _hata(r: subprocess.CompletedProcess) -> str:
    return (r.stderr or r.stdout or "").strip() or f"schtasks {r.returncode} koduyla bitti"


def kur(saat: int) -> None:
    with tempfile.TemporaryDirectory() as gecici:
        dosya = Path(gecici) / "gorev.xml"
        dosya.write_text(gorev_xml(saat), encoding="utf-16")     # BOM'lu UTF-16, bildirimle uyumlu
        r = _schtasks("/create", "/tn", GOREV_ADI, "/xml", str(dosya), "/f")
    if r.returncode:
        raise ZamanlayiciHatasi(_hata(r))


def kaldir() -> None:
    r = _schtasks("/delete", "/tn", GOREV_ADI, "/f")
    if r.returncode:
        raise ZamanlayiciHatasi(_hata(r))


def simdi_calistir() -> None:
    r = _schtasks("/run", "/tn", GOREV_ADI)
    if r.returncode:
        raise ZamanlayiciHatasi(_hata(r))


def xml_coz(metin: str) -> tuple[int, str]:
    """Kurulu görevin XML'inden (kaç saatte bir, argümanlar)."""
    kok = ET.fromstring(metin.split("?>", 1)[-1].strip() if metin.lstrip().startswith("<?xml") else metin)
    n = {"t": NS}
    aralik = kok.findtext(".//t:Repetition/t:Interval", "", n)
    saat = 0
    if aralik.startswith("PT") and aralik.endswith("H") and aralik[2:-1].isdigit():
        saat = int(aralik[2:-1])
    elif aralik.startswith("P") and aralik.endswith("D") and aralik[1:-1].isdigit():
        saat = 24 * int(aralik[1:-1])
    komut = " ".join(filter(None, (kok.findtext(".//t:Exec/t:Command", "", n),
                                   kok.findtext(".//t:Exec/t:Arguments", "", n))))
    return saat, komut


def csv_coz(metin: str) -> tuple[str, int | None, str]:
    """`schtasks /query /v /fo csv /nh` satırı: (son çalışma, son sonuç, sonraki çalışma).
    Sütun başlıkları dile göre değişir ama sırası değişmez: 2 sonraki, 5 son çalışma, 6 son sonuç."""
    for satir in csv.reader(io.StringIO(metin)):
        if len(satir) > 6:
            sonuc = satir[6].strip()
            try:
                kod = int(sonuc, 16) if sonuc.lower().startswith("0x") else int(sonuc)
            except ValueError:
                kod = None
            return satir[5].strip(), kod, satir[2].strip()
    return "", None, ""


def _sade(s: str) -> str:
    # schtasks çıktısının kod sayfası Türkçe karakterleri bozabilir; karşılaştırma yalnızca ASCII ile yapılır
    return "".join(c for c in s.lower() if c.isascii() and c != "?")


def durum() -> GorevDurumu:
    r = _schtasks("/query", "/tn", GOREV_ADI, "/xml")
    if r.returncode:
        return GorevDurumu(kurulu=False)
    try:
        saat, argumanlar = xml_coz(r.stdout)
    except ET.ParseError:
        saat, argumanlar = 0, ""
    program, _ = program_komutu()
    # XML okunamadıysa "taşınmış" denmez; yanlış uyarı her açılışta yeniden kurdurur
    d = GorevDurumu(kurulu=True, saat=saat,
                    tasinmis=bool(argumanlar) and _sade(str(program)) not in _sade(argumanlar),
                    penceresiz="--headless" in argumanlar)
    r = _schtasks("/query", "/tn", GOREV_ADI, "/v", "/fo", "csv", "/nh")
    if not r.returncode:
        d.son_calisma, d.son_sonuc, d.sonraki = csv_coz(r.stdout)
    return d


def calismayi_bekle(t0: float, baslama_sn: int = 90, azami_sn: int = 1800, aralik: float = 2,
                    saat=time.time, uyu=time.sleep) -> tuple[int, float] | str | None:
    """`simdi_calistir` (t0 anında) sonrası programın izini bekler. Görev Zamanlayıcı'nın "son sonuç"una
    güvenilmez: conhost hemen dönüp başarılı görünebilir. Ölçüt, programın kendi yazdığı izdir.
    Döner: (çıkış kodu, bitiş zamanı) · BASLAMADI (baslama_sn içinde başlamadı) · None (azami_sn doldu).
    t0'dan önce başlamış ve hâlâ süren bir çalışma (zamanlanmış tarama o an çalışıyordu) da kabul edilir:
    görev aynı anda ikinci kez başlamaz (IgnoreNew), o çalışmanın bitişi beklenir."""
    while saat() - t0 < azami_sn:
        iz = iz_oku()
        basladi, bitti = iz.get("basladi", 0), iz.get("bitti", 0)
        if bitti >= t0 and basladi:
            return int(iz.get("kod", 1)), bitti
        suren = basladi > bitti and saat() - basladi < 2 * 3600
        if not suren and basladi < t0 and saat() - t0 > baslama_sn:
            return BASLAMADI
        uyu(aralik)
    return None
