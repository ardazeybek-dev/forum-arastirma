"""Dosya yolları: hem `python arastirma_araci.py` hem de PyInstaller .exe ile aynı çalışır.

Görev Zamanlayıcı programı C:\\Windows\\System32 içinden başlatır; bu yüzden hiçbir yol çalışma klasörüne
(CWD) göre çözülmez, her şey programın kendi klasörüne göredir.
"""
from __future__ import annotations

import sys
from pathlib import Path

DONDURULMUS = getattr(sys, "frozen", False)

# Kullanıcının gördüğü klasör: .exe'nin yanı ya da proje kökü
KOK = Path(sys.executable).resolve().parent if DONDURULMUS else Path(__file__).resolve().parent.parent
# Programla birlikte paketlenen dosyalar (HTML şablonu vb.)
PAKET = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def kaynak_dosya(ad: str) -> Path:
    return PAKET / "arastirma" / ad


def kokten(yol: str | Path) -> Path:
    """Ayar dosyasındaki göreli yolları programın klasörüne göre çözer; tam yol verilmişse dokunmaz."""
    # Windows'un "Yol olarak kopyala"sı tırnaklı verir ("C:\Users\x\Rapor"): tırnaklar atılır
    p = Path(str(yol).strip().strip("\"'").strip()).expanduser()
    return p if p.is_absolute() else KOK / p
