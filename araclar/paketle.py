"""Windows paketini üretir: dist/ArastirmaAraci/ (ArastirmaAraci.exe + BENİ OKU + Kullanım Rehberi .html/.pdf) ve zip'i.

ayarlar.yaml pakette ayrı dosya olarak YOKTUR: örnek ayar exe'nin içine gömülür, program ilk açılışta dosya yoksa
oluşturur. Böylece yeni sürüm eski klasörün üstüne açıldığında kullanıcının ayarları ezilmez.

Kullanım:  .venv\\Scripts\\python araclar\\paketle.py

Tek dosyalık (--onefile) yerine klasör modu: açılışı hızlı ve antivirüslerin yanlış alarm verme ihtimali daha düşük.
UPX sıkıştırması kapalı (Defender yanlış alarmlarının bilinen sebebi).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

KOK = Path(__file__).resolve().parent.parent
AD = "ArastirmaAraci"
DIST = KOK / "dist"
HEDEF = DIST / AD

sys.path.insert(0, str(KOK))
from arastirma_araci import SURUM  # noqa: E402

SURUM_DOSYASI = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers=({SURUM.replace('.', ', ')}, 0, 0), prodvers=({SURUM.replace('.', ', ')}, 0, 0),
    mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('041F04B0', [
      StringStruct('FileDescription', 'Forum ve Reddit Arastirma Araci'),
      StringStruct('ProductName', 'Forum ve Reddit Arastirma Araci'),
      StringStruct('FileVersion', '{SURUM}'), StringStruct('ProductVersion', '{SURUM}'),
      StringStruct('OriginalFilename', '{AD}.exe'), StringStruct('InternalName', '{AD}')])]),
    VarFileInfo([VarStruct('Translation', [0x041F, 1200])])]
)
"""


def main() -> None:
    insa = KOK / "build"
    insa.mkdir(exist_ok=True)
    surum = insa / "surum.txt"
    surum.write_text(SURUM_DOSYASI, encoding="utf-8")
    ayir = ";" if sys.platform == "win32" else ":"
    varsayilan = insa / "varsayilan_ayarlar.yaml"
    varsayilan.write_text((KOK / "ayarlar.yaml").read_text(encoding="utf-8").replace("\r\n", "\n"),
                          encoding="utf-8", newline="\r\n")
    komut = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onedir", "--console", "--noupx",
        "--name", AD, "--version-file", str(surum),
        "--add-data", f"{KOK / 'arastirma' / 'sablon_rapor.html'}{ayir}arastirma",
        "--add-data", f"{KOK / 'arastirma' / 'panel.html'}{ayir}arastirma",
        "--add-data", f"{varsayilan}{ayir}arastirma",
        "--collect-data", "docx",
        "--collect-submodules", "arastirma",     # gerektiğinde içe aktarılan modüller (takip, donanimhaber) de girsin
        "--exclude-module", "lxml.isoschematron", "--exclude-module", "tkinter",
        "--distpath", str(DIST), "--workpath", str(insa / "pyinstaller"), "--specpath", str(insa),
        str(KOK / "arastirma_araci.py"),
    ]
    subprocess.run(komut, check=True, cwd=KOK)

    # Kullanıcının Not Defteri'yle açacağı dosyalar Windows satır sonuyla (CRLF) yazılır
    for kaynak in (KOK / "belgeler" / "BENİ OKU.txt",):
        metin = kaynak.read_text(encoding="utf-8").replace("\r\n", "\n")
        (HEDEF / kaynak.name).write_text(metin, encoding="utf-8", newline="\r\n")
    for ad in ("Kullanım Rehberi.html", "Kullanım Rehberi.pdf"):
        shutil.copy2(KOK / "belgeler" / ad, HEDEF)

    zip_yolu = DIST / f"{AD}.zip"     # kullanıcıya sürüm numaralı ad gitmiyor 
    with zipfile.ZipFile(zip_yolu, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(HEDEF.rglob("*")):
            ust = f.relative_to(HEDEF).parts[0]
            # Paket klasöründe exe denendiyse oluşan veri, kayıt, sonuç ve ayar dosyaları kullanıcıya gitmesin
            if ust in ("veri", "kayitlar", "Sonuçlar") or ust.startswith("ayarlar"):
                continue
            if f.is_file():
                z.write(f, Path(AD) / f.relative_to(HEDEF))
    print(f"\nPaket: {HEDEF}\nZip:   {zip_yolu} ({zip_yolu.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
