"""Teslim görselleri: rapor.html ekran görüntüsü (Chrome headless) + Word ilk sayfa (Word → PDF → PNG).

Geliştirme aracıdır; çalıştırmak için ek paketler: pip install pymupdf pywin32
Kullanım: python araclar/ekran_goruntusu.py output/arastirma_2026-10-01.docx output/rapor.html demo-cikti
"""
import subprocess
import sys
from pathlib import Path

CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def html_goruntu(html: Path, hedef: Path, genislik=1600, yukseklik=900, koyu=False) -> None:
    adres = html.resolve().as_uri() + ("#koyu" if koyu else "#acik")
    args = [CHROME, "--headless=new", "--hide-scrollbars", f"--window-size={genislik},{yukseklik}",
            "--virtual-time-budget=8000", f"--screenshot={hedef.resolve()}"]
    subprocess.run(args + [adres], check=True, capture_output=True, timeout=120)


def docx_ilk_sayfa(docx: Path, hedef: Path) -> None:
    import fitz  # pymupdf
    import win32com.client

    pdf = hedef.with_suffix(".pdf")
    word = win32com.client.DispatchEx("Word.Application")
    word.Visible = False
    try:
        belge = word.Documents.Open(str(docx.resolve()), ReadOnly=True)
        belge.ExportAsFixedFormat(str(pdf.resolve()), 17)  # 17 = PDF
        belge.Close(False)
    finally:
        word.Quit()
    with fitz.open(pdf) as d:
        for i in range(min(2, len(d))):
            d[i].get_pixmap(dpi=110).save(hedef.with_name(f"{hedef.stem}_s{i + 1}.png"))
    pdf.unlink()


if __name__ == "__main__":
    docx, html, klasor = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    klasor.mkdir(parents=True, exist_ok=True)
    html_goruntu(html, klasor / "rapor_ekran.png")
    html_goruntu(html, klasor / "rapor_ekran_koyu.png", koyu=True)
    html_goruntu(html, klasor / "rapor_ekran_tam.png", 1600, 2300)
    docx_ilk_sayfa(docx, klasor / "word")
    print("tamam")
