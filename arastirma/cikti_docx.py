"""Word (.docx) çıktı: başlık stilleri (gezinti bölmesi), tıklanabilir içindekiler, yorum ağacı."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .bicim import BOS_RAPOR, URL, kaynak_satiri, kisalt, rapor_basligi, veri_notlari, parcala, puan_etiketi, sayi, tarih, yorum_etiketi
from .cikti_md import BAGLANTI_NOTU, elenen_metni
from .isle import kelime_deseni
from .model import Konu, Yorum, tum_yorumlar

MUREKKEP = RGBColor(0x1F, 0x23, 0x2B)
GRI = RGBColor(0x6B, 0x72, 0x80)
VURGU = RGBColor(0x0E, 0x6E, 0x6E)
DAL_RENK = ["2BA3A3", "8C7AE6", "E0A43B", "D9667B", "5B9BD5"]
PPR_SONRASI = ("w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap", "w:overflowPunct",
               "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi", "w:adjustRightInd",
               "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
               "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
               "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange")


def _sol_cizgi(p, renk: str) -> None:
    pPr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    sol = OxmlElement("w:left")
    for k, v in (("w:val", "single"), ("w:sz", "12"), ("w:space", "8"), ("w:color", renk)):
        sol.set(qn(k), v)
    bdr.append(sol)
    pPr.insert_element_before(bdr, *PPR_SONRASI)


def _alt_cizgi(p, renk: str = "D0D5DD") -> None:
    pPr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    alt = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "6"), ("w:color", renk)):
        alt.set(qn(k), v)
    bdr.append(alt)
    pPr.insert_element_before(bdr, *PPR_SONRASI)


def _yer_imi(p, ad: str, no: int) -> None:
    bas = OxmlElement("w:bookmarkStart")
    bas.set(qn("w:id"), str(no))
    bas.set(qn("w:name"), ad)
    son = OxmlElement("w:bookmarkEnd")
    son.set(qn("w:id"), str(no))
    p._p.insert(1 if p._p.pPr is not None else 0, bas)
    p._p.append(son)


def _baglanti(p, metin: str, *, url: str | None = None, yer_imi: str | None = None,
              renk: RGBColor = VURGU, boyut: float | None = None) -> None:
    h = OxmlElement("w:hyperlink")
    if url:
        h.set(qn("r:id"), p.part.relate_to(url, RT.HYPERLINK, is_external=True))
    else:
        h.set(qn("w:anchor"), yer_imi)
    r = OxmlElement("w:r")
    rPr = OxmlElement("w:rPr")
    c = OxmlElement("w:color")
    c.set(qn("w:val"), str(renk))
    rPr.append(c)
    if url:
        u = OxmlElement("w:u")
        u.set(qn("w:val"), "single")
        rPr.append(u)
    if boyut:
        sz = OxmlElement("w:sz")
        sz.set(qn("w:val"), str(int(boyut * 2)))
        rPr.append(sz)
    r.append(rPr)
    t = OxmlElement("w:t")
    t.text = metin
    t.set(qn("xml:space"), "preserve")
    r.append(t)
    h.append(r)
    p._p.append(h)


def _alan(p, kod: str) -> None:
    """Sayfa numarası gibi Word alanı ekler."""
    for tur, ic in (("begin", None), (None, kod), ("separate", None), (None, "1"), ("end", None)):
        r = OxmlElement("w:r")
        rPr = OxmlElement("w:rPr")
        for etiket, deger in (("w:color", "6B7280"), ("w:sz", "16")):
            e = OxmlElement(etiket)
            e.set(qn("w:val"), deger)
            rPr.append(e)
        r.append(rPr)
        if tur:
            f = OxmlElement("w:fldChar")
            f.set(qn("w:fldCharType"), tur)
            r.append(f)
        elif ic == kod:
            it = OxmlElement("w:instrText")
            it.set(qn("xml:space"), "preserve")
            it.text = kod
            r.append(it)
        else:
            t = OxmlElement("w:t")
            t.text = ic
            r.append(t)
        p._p.append(r)


def _hucre_zemin(hucre, renk: str) -> None:
    tcPr = hucre._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), renk)
    tcPr.append(shd)


def _metin(p, metin: str, desen, boyut: float | None = None, renk: RGBColor | None = None) -> None:
    for parca, vurgulu in parcala(metin, desen):
        r = p.add_run(parca)
        if vurgulu:
            r.bold = True
            r.font.color.rgb = VURGU
        elif renk:
            r.font.color.rgb = renk
        if boyut:
            r.font.size = Pt(boyut)


def _paragraflar(doc, metin: str, desen, girinti: float, renk_cizgi: str | None = None,
                 boyut: float | None = None, renk: RGBColor | None = None) -> None:
    for s in [s for s in metin.split("\n\n") if s.strip()] or [""]:
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(girinti)
        p.paragraph_format.space_after = Pt(3)
        for i, satir in enumerate(s.split("\n")):
            if i:
                p.add_run().add_break(WD_BREAK.LINE)
            _metin(p, satir, desen, boyut, renk)
        if renk_cizgi:
            _sol_cizgi(p, renk_cizgi)


def _yorum(doc, y: Yorum, derinlik: int, desen, etiket: str) -> None:
    gir = 0.2 + 0.75 * derinlik
    cizgi = DAL_RENK[derinlik % len(DAL_RENK)]
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(gir)
    p.paragraph_format.space_before = Pt(6)
    p.paragraph_format.space_after = Pt(1)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(y.yazar)
    r.bold = True
    r.font.size = Pt(9.5)
    r = p.add_run((f"   {etiket} {y.puan}  ·  " if etiket else "   ") + tarih(y.tarih))
    r.font.size = Pt(8.5)
    r.font.color.rgb = GRI
    _sol_cizgi(p, cizgi)
    for a in y.alintilar:
        q = doc.add_paragraph()
        q.paragraph_format.left_indent = Cm(gir)
        q.paragraph_format.space_after = Pt(1)
        r = q.add_run(f"↪ {a.yazar or 'bir mesaj'} alıntısına yanıt: “{kisalt(a.metin, 140)}”")
        r.italic = True
        r.font.size = Pt(8.5)
        r.font.color.rgb = GRI
        _sol_cizgi(q, cizgi)
    _paragraflar(doc, y.metin, desen, gir, cizgi, boyut=10)
    if y.eksik_cevap:
        _paragraflar(doc, f"(+{y.eksik_cevap} cevap daha var; kaynakta görülebilir)", None, gir, cizgi,
                     boyut=8.5, renk=GRI)
    for c in y.cocuklar:
        _yorum(doc, c, derinlik + 1, desen, etiket)


def _stiller(doc) -> None:
    st = doc.styles
    n = st["Normal"]
    n.font.name = "Calibri"
    n.element.rPr.rFonts.set(qn("w:eastAsia"), "Calibri")
    n.font.size = Pt(10.5)
    n.font.color.rgb = MUREKKEP
    n.paragraph_format.space_after = Pt(4)
    for ad, boyut, renk in (("Title", 26, MUREKKEP), ("Heading 1", 18, MUREKKEP),
                            ("Heading 2", 13.5, MUREKKEP), ("Heading 3", 11.5, VURGU)):
        s = st[ad]
        s.font.name = "Calibri"
        rf = s.element.rPr.rFonts
        for k in ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme"):
            if rf.get(qn(k)) is not None:
                del rf.attrib[qn(k)]
        rf.set(qn("w:ascii"), "Calibri")
        rf.set(qn("w:hAnsi"), "Calibri")
        s.font.size = Pt(boyut)
        s.font.color.rgb = renk
        s.font.bold = True


def yaz(rapor: dict, olusturma: datetime, hedef: Path) -> None:
    ist = rapor["ist"]
    ar = rapor["arastirma"]
    konular: list[Konu] = rapor["konular"]
    no = {id(k): i for i, k in enumerate(konular, 1)}
    doc = Document()
    _stiller(doc)
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2)
    sec.top_margin, sec.bottom_margin = Cm(1.8), Cm(1.8)
    alt = sec.footer.paragraphs[0]
    alt.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    r = alt.add_run("Araştırma Derlemesi  ·  sayfa ")
    r.font.size = Pt(8)
    r.font.color.rgb = GRI
    _alan(alt, "PAGE")

    # --- Kapak / özet ---------------------------------------------------
    p = doc.add_paragraph()
    r = p.add_run("ARAŞTIRMA DERLEMESİ")
    r.font.size, r.font.bold, r.font.color.rgb = Pt(9), True, VURGU
    doc.add_paragraph(ar.ad, style="Title")
    p = doc.add_paragraph()
    r = p.add_run(f"{rapor_basligi(ist)}  ·  {tarih(int(olusturma.timestamp()), saat=True)}  ·  "
                  f"Sorgular: {', '.join(f'“{s}”' for s in ar.sorgular)}  ·  Kaynaklar: {', '.join(ist.kaynak)}")
    r.font.color.rgb = GRI
    _alt_cizgi(p)

    kpi = [("Konu", ist.konu), ("Yorum / mesaj", ist.yorum),
           ("Elenen tekrar", ist.tekrar_konu + ist.tekrar_yorum),
           ("Kaynak", sum(1 for v in ist.kaynak.values() if v["durum"] == "tamam"))]
    t = doc.add_table(rows=2, cols=4)
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, (et, deger) in enumerate(kpi):
        for satir, (yazi, boy, renk, kalin) in enumerate(((sayi(deger), 22, MUREKKEP, True),
                                                          (et.upper(), 8, GRI, False))):
            c = t.cell(satir, i)
            c.width = Cm(4.25)
            _hucre_zemin(c, "F2F6F7")
            cp = c.paragraphs[0]
            cp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            rr = cp.add_run(yazi)
            rr.font.size, rr.font.bold, rr.font.color.rgb = Pt(boy), kalin, renk
    doc.add_paragraph()

    doc.add_heading("Özet", level=1)
    t = doc.add_table(rows=1, cols=5)
    t.style = "Table Grid"
    for c, yazi in zip(t.rows[0].cells, ("Kaynak", "Sorgu", "Konu", "Yorum", "Durum")):
        _hucre_zemin(c, "1F232B")
        rr = c.paragraphs[0].add_run(yazi)
        rr.font.bold, rr.font.color.rgb, rr.font.size = True, RGBColor(0xFF, 0xFF, 0xFF), Pt(9.5)
    for ad, v in ist.kaynak.items():
        hucre = t.add_row().cells
        degerler = (ad, v["sorgu"], sayi(v["konu"]), sayi(v["yorum"]),
                    "Toplandı" if v["durum"] == "tamam" else "Erişilemedi")
        for c, yazi in zip(hucre, degerler):
            c.paragraphs[0].add_run(str(yazi)).font.size = Pt(9.5)
    for c, w in zip(t.columns, (3.5, 4.5, 2, 2.5, 4.5)):
        for h in c.cells:
            h.width = Cm(w)

    for madde in (
        f"Filtreyle elenen: {elenen_metni(ist)}.",
        f"Elenen tekrar: {sayi(ist.tekrar_konu)} konu, {sayi(ist.tekrar_yorum)} yorum.",
        f"Temizlenen: {sayi(ist.silinen)} silinmiş/boş yorum, {sayi(ist.bot)} bot mesajı.",
        "Kullanıcı adları " + ("maskelendi (aynı kişi her yerde aynı numarayı taşır)." if rapor["maskeli"]
                               else "açık bırakıldı."),
        "Anahtar kelimeler kalın ve renkli. Yorumlar puana göre sıralı; girinti ve renkli çizgi kimin kime "
        "cevap verdiğini gösterir. ↪ satırı alıntılanan mesajı kısaca hatırlatır.",
    ) + tuple(f"Veri yolu: {n}" if ":" in n[:40] else n for n in veri_notlari(ist)) + ((f"Kaynakta {sayi(ist.eksik_yorum)} yorum daha var; site tek seferde göstermediği için alınamadı.",)
         if ist.eksik_yorum else ()):
        doc.add_paragraph(madde, style="List Bullet")

    if rapor["en_iyi_yorum"]:
        doc.add_heading("İlk bakışta", level=1)
        p = doc.add_paragraph()
        rr = p.add_run("Konuyla ilgili en çok oy/beğeni alan yorumlardan üçü")
        rr.font.size, rr.font.color.rgb = Pt(9.5), GRI
        for k, y in rapor["vitrin"]:
            _paragraflar(doc, f"“{kisalt(URL.sub('', y.metin), 230)}”", None, 0.3, "2BA3A3", boyut=10.5)
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.3)
            p.paragraph_format.space_after = Pt(8)
            rr = p.add_run(f"{y.yazar}, {puan_etiketi(k.kaynak).lower()} {y.puan}  —  " if yorum_etiketi(k.kaynak)
                           else f"{y.yazar}  —  ")
            rr.font.size, rr.font.color.rgb = Pt(8.5), GRI
            _baglanti(p, f"K-{no[id(k)]:02d} {kisalt(k.baslik, 70)}", yer_imi=f"K{no[id(k)]:03d}", boyut=8.5)
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        rr = p.add_run("En çok tartışılan konular")
        rr.font.size, rr.font.color.rgb = Pt(9.5), GRI
        for k in rapor["en_tartisilan"][:3]:
            p = doc.add_paragraph(style="List Bullet")
            _baglanti(p, k.baslik, yer_imi=f"K{no[id(k)]:03d}", renk=MUREKKEP, boyut=10)
            rr = p.add_run(f"   {sayi(sum(1 for _ in tum_yorumlar(k.yorumlar)))} yorum")
            rr.font.size, rr.font.color.rgb = Pt(8.5), GRI

    if not konular:
        doc.add_paragraph().add_run(BOS_RAPOR).bold = True

    # --- İçindekiler ----------------------------------------------------
    doc.add_heading("İçindekiler", level=1).paragraph_format.page_break_before = True
    for ad in ist.kaynak:
        ks = [k for k in konular if k.kaynak_ad == ad]
        if not ks:
            continue
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(8)
        rr = p.add_run(f"{ad}  ·  {len(ks)} konu")
        rr.bold = True
        for k in ks:
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.4)
            p.paragraph_format.space_after = Pt(1)
            rr = p.add_run(f"K-{no[id(k)]:02d}  ")
            rr.font.size, rr.font.color.rgb = Pt(9), GRI
            _baglanti(p, k.baslik, yer_imi=f"K{no[id(k)]:03d}", renk=MUREKKEP, boyut=10)
            rr = p.add_run(f"   {sum(1 for _ in tum_yorumlar(k.yorumlar))} yorum")
            rr.font.size, rr.font.color.rgb = Pt(8.5), GRI

    # --- Konular --------------------------------------------------------
    for ad in ist.kaynak:
        ks = [k for k in konular if k.kaynak_ad == ad]
        if not ks:
            continue
        doc.add_heading(f"{ad} — “{ist.kaynak[ad]['sorgu']}”", level=1).paragraph_format.page_break_before = True
        for j, k in enumerate(ks):
            desen = kelime_deseni(k.anahtar_kelimeler)
            et = puan_etiketi(k.kaynak)
            adet = sum(1 for _ in tum_yorumlar(k.yorumlar))
            h = doc.add_heading(f"K-{no[id(k)]:02d} · {k.baslik}", level=2)
            if j:
                h.paragraph_format.page_break_before = True
            _yer_imi(h, f"K{no[id(k)]:03d}", no[id(k)])
            p = doc.add_paragraph()
            rr = p.add_run(f"{kaynak_satiri(k.kaynak, k.kaynak_ad)}   |   {tarih(k.tarih)}   |   "
                           f"{et}: {sayi(k.puan)}   |   Yorum: {sayi(adet)}   |   Açan: {k.yazar}")
            rr.font.size, rr.font.color.rgb = Pt(8.5), GRI
            p = doc.add_paragraph()
            _baglanti(p, k.url, url=k.url, boyut=8.5)
            _alt_cizgi(p)
            if k.metin.strip():
                doc.add_heading("Konu metni", level=3)
                _paragraflar(doc, k.metin, desen, 0.2, "1F232B")
            if k.yorumlar:
                doc.add_heading(f"Yorumlar ({sayi(adet)})", level=3)
                for y in k.yorumlar:
                    _yorum(doc, y, 0, desen, yorum_etiketi(k.kaynak))
            if k.eksik_yorum:
                _paragraflar(doc, f"Kaynakta {k.eksik_yorum} yorum daha var; bağlantıdan görülebilir.",
                             None, 0, boyut=9, renk=GRI)

    # --- Öne çıkanlar ---------------------------------------------------
    doc.add_heading("Öne Çıkanlar", level=1).paragraph_format.page_break_before = True
    doc.add_heading("En çok oy/beğeni alan 10 yorum", level=2)
    for i, (k, y) in enumerate(rapor["en_iyi_yorum"], 1):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        rr = p.add_run(f"{i}.  " + (f"{puan_etiketi(k.kaynak)} {y.puan}  ·  " if yorum_etiketi(k.kaynak) else "")
                       + f"{y.yazar}  ·  ")
        rr.bold = True
        rr.font.size = Pt(9.5)
        _baglanti(p, f"K-{no[id(k)]:02d} {kisalt(k.baslik, 60)}", url=k.url, boyut=9.5)
        _paragraflar(doc, f"“{kisalt(y.metin, 320)}”", None, 0.5, "2BA3A3", boyut=10)
    doc.add_heading("En çok tartışılan 5 konu", level=2)
    for i, k in enumerate(rapor["en_tartisilan"], 1):
        p = doc.add_paragraph()
        p.add_run(f"{i}.  ")
        _baglanti(p, k.baslik, url=k.url)
        rr = p.add_run(f"  —  {k.kaynak_ad}, {sayi(sum(1 for _ in tum_yorumlar(k.yorumlar)))} yorum")
        rr.font.color.rgb = GRI

    # --- Paylaşılan bağlantılar ------------------------------------------
    liste = rapor.get("baglantilar") or []
    if liste:
        doc.add_heading("Paylaşılan Bağlantılar", level=1).paragraph_format.page_break_before = True
        _paragraflar(doc, BAGLANTI_NOTU.replace("**", ""), None, 0, boyut=9.5, renk=GRI)
        _paragraflar(doc, f"Toplam {sayi(len(liste))} farklı bağlantı"
                     + ("; en çok paylaşılan 60 tanesi aşağıda." if len(liste) > 60 else "."), None, 0, boyut=9.5, renk=GRI)
        for i, d in enumerate(liste[:60], 1):
            p = doc.add_paragraph()
            p.paragraph_format.space_before = Pt(8)
            p.paragraph_format.keep_with_next = True
            p.add_run(f"{i}.  ").bold = True
            _baglanti(p, d["ad"], url=d["url"])
            rr = p.add_run(f"  —  {d['kisi']} kişi · {d['kez']} kez  ·  ")
            rr.font.color.rgb = GRI
            for j, x in enumerate(x for x in d["konu"] if x):
                if j:
                    p.add_run(", ").font.color.rgb = GRI
                _baglanti(p, f"K-{x:02d}", yer_imi=f"K{x:03d}", boyut=9.5)
            for v in d.get("videolar") or []:
                pv = doc.add_paragraph()
                pv.paragraph_format.left_indent = Cm(0.5)
                pv.add_run("▶  ").font.size = Pt(9)
                _baglanti(pv, v["baslik"], url=v["url"], boyut=9.5)
            for c in d["cumle"]:
                _paragraflar(doc, f"“{c}”", None, 0.5, "2BA3A3", boyut=9.5)

    doc.core_properties.title = f"{ar.ad}: Araştırma Derlemesi"
    doc.core_properties.author = "Araştırma Derlemesi"
    doc.save(hedef)
