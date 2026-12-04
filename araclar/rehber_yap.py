"""belgeler/Kullanım Rehberi.html ve aynı içeriğin PDF'ini (Kullanım Rehberi.pdf) üretir.

Kullanım:  python araclar/rehber_yap.py
- Görseller belgeler/gorseller/*.png'den okunur ve HTML'in içine gömülür (tek dosya). Panelden 1440×860 alınır.
- Hazır kaynak listesi arastirma/panel.html'deki HAZIR dizisinden okunur; kart eklenince rehber kendiliğinden güncellenir.
- PDF, Chrome'un başsız yazdırmasıyla üretilir (Chrome kurulu değilse yalnız HTML yazılır).
"""
from __future__ import annotations

import base64
import html
import re
import shutil
import subprocess
import sys
from pathlib import Path

KOK = Path(__file__).resolve().parent.parent
GORSEL = KOK / "belgeler" / "gorseller"
HEDEF = KOK / "belgeler" / "Kullanım Rehberi.html"
PDF = HEDEF.with_suffix(".pdf")
CHROME = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
          r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"]

sys.path.insert(0, str(KOK))
from arastirma_araci import SURUM  # noqa: E402


def img(ad: str, alt: str) -> str:
    veri = base64.b64encode((GORSEL / f"{ad}.png").read_bytes()).decode()
    return f'<img class="ekran" alt="{alt}" src="data:image/png;base64,{veri}">'


def kaynaklar() -> tuple[str, int]:
    """panel.html'deki HAZIR listesinden grup grup kaynak tablosu."""
    js = (KOK / "arastirma" / "panel.html").read_text(encoding="utf-8")
    govde = js[js.index("const HAZIR = ["): js.index("const KAYNAK_SAYISI")]
    on = dict(re.findall(r'\b([A-Z]{2,3}) = "(https://[^"]+)"', js))
    gruplar, toplam = [], 0
    for parca in re.split(r"\{grup: ", govde)[1:]:
        grup = re.match(r'"([^"]+)"', parca).group(1)
        satir = []
        for m in re.finditer(r'r\("([^"]+)", "([^"]+)"\)|fm\((?:([A-Z]+) \+ "([^"]+)"|xf\("([^"]+)", "([^"]+)"\)), '
                             r'"([^"]+)", "([^"]+)"\)|\["hn", true, "([^"]+)", "([^"]+)"\]', parca):
            if m.group(1):
                satir.append((f"r/{m.group(1)}", "Reddit topluluğu", m.group(2)))
            elif m.group(9):
                satir.append((m.group(9), "Haber ve tartışma sitesi", m.group(10)))
            else:
                site = re.sub(r"^https?://(www\.)?|/.*$", "", on[m.group(3)] if m.group(3) else m.group(5))
                satir.append((m.group(7), f"Forum bölümü · {site}", m.group(8)))
        toplam += len(satir)
        govdeler = "".join(f"<tr><td><b>{html.escape(a)}</b></td><td>{html.escape(t)}</td><td>{html.escape(k)}</td></tr>"
                           for a, t, k in satir)
        gruplar.append(f'<h3>{html.escape(grup)} <small>{len(satir)} kaynak</small></h3>'
                       f'<table class="tablo"><thead><tr><th>Kart</th><th>Tür</th><th>Konusu</th></tr></thead>'
                       f'<tbody>{govdeler}</tbody></table>')
    return "".join(gruplar), toplam


SAYFA = r"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kullanım Rehberi</title>
<style>
  :root { --zemin:#f6f6f4; --kart:#fff; --yazi:#18181b; --soluk:#5b5f66; --cizgi:#e4e4e0; --vurgu:#ef4444;
          --vurgu-acik:#fef2f2; --yesil-acik:#ecfdf3; --yesil:#16a34a; --smart:#0c5a9e; }
  @media (prefers-color-scheme: dark) {
    :root { --zemin:#0f0f10; --kart:#18181a; --yazi:#ececec; --soluk:#a1a1aa; --cizgi:#2a2a2d; --vurgu-acik:#2a1515; --yesil-acik:#11261a; }
  }
  * { box-sizing: border-box; }
  body { margin:0; background:var(--zemin); color:var(--yazi); font:16px/1.65 "Segoe UI", system-ui, sans-serif; }
  .sayfa { max-width: 980px; margin: 0 auto; padding: 48px 16px 80px; }
  header h1 { font-size: 32px; line-height: 1.15; margin: 0 0 8px; letter-spacing: -0.02em; }
  header p { color: var(--soluk); margin: 0; }
  nav { margin: 26px 0 6px; display: flex; flex-wrap: wrap; gap: 8px; }
  nav a { text-decoration: none; color: var(--yazi); border: 1px solid var(--cizgi); background: var(--kart);
          border-radius: 999px; padding: 4px 12px; font-size: 14px; }
  nav a:hover { border-color: var(--vurgu); }
  section { background: var(--kart); border: 1px solid var(--cizgi); border-radius: 14px; padding: 28px; margin-top: 22px; }
  h2 { margin: 0 0 4px; font-size: 21px; display: flex; align-items: center; gap: 12px; }
  h3 { margin: 26px 0 6px; font-size: 17px; } h3 small { color: var(--soluk); font-weight: 400; font-size: 13px; }
  .no { flex: none; width: 30px; height: 30px; border-radius: 50%; background: var(--vurgu); color: #fff;
        display: grid; place-items: center; font-size: 15px; font-weight: 700; }
  .alt { color: var(--soluk); margin: 0 0 16px 42px; }
  ol, ul { padding-left: 22px; } li { margin: 6px 0; }
  b.d { border: 1px solid var(--cizgi); border-radius: 6px; padding: 1px 7px; font-weight: 600; white-space: nowrap; }
  code { font: 14px "Cascadia Mono", Consolas, monospace; background: var(--zemin); padding: 1px 5px; border-radius: 4px; overflow-wrap: anywhere; }
  pre { font: 13.5px/1.55 "Cascadia Mono", Consolas, monospace; background: var(--zemin); border: 1px solid var(--cizgi);
        border-radius: 8px; padding: 12px 14px; white-space: pre-wrap; margin: 12px 0; }
  .not { background: var(--vurgu-acik); border-left: 4px solid var(--vurgu); padding: 12px 16px; border-radius: 0 8px 8px 0; margin: 16px 0 0; }
  .ipucu { background: var(--yesil-acik); border-left: 4px solid var(--yesil); padding: 12px 16px; border-radius: 0 8px 8px 0; margin: 16px 0 0; }
  .ikili { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 16px; }
  @media (max-width: 700px) { .ikili { grid-template-columns: 1fr; } .alt { margin-left: 0; } section { padding: 20px 16px; } }
  figure { margin: 16px 0 0; } figcaption { font-size: 14px; color: var(--soluk); margin-top: 8px; }
  img.ekran { width: 100%; border-radius: 10px; border: 1px solid var(--cizgi); display: block; }
  .isaret { outline: 3px solid #f59e0b; outline-offset: 2px; border-radius: 3px; }
  .smart { background: var(--smart); color: #fff; padding: 22px 22px 18px; font: 14px "Segoe UI", sans-serif;
           border-radius: 8px; min-height: 220px; display: flex; flex-direction: column; }
  .smart h4 { font: 300 22px "Segoe UI", sans-serif; margin: 0 0 12px; }
  .smart p { margin: 0 0 8px; font-size: 13px; }
  .smart a { color: #fff; text-decoration: underline; align-self: flex-start; }
  .smart .dugmeler { margin-top: auto; display: flex; justify-content: flex-end; gap: 8px; padding-top: 12px; }
  .smart button { font: 13px "Segoe UI", sans-serif; padding: 6px 18px; border: 1px solid #fff; background: transparent; color: #fff; }
  .smart button.dolu { background: #fff; color: var(--smart); }
  .tablo-kap { overflow-x: auto; }
  table.tablo { width: 100%; border-collapse: collapse; font-size: 14.5px; margin: 10px 0 4px; }
  .tablo th, .tablo td { text-align: left; vertical-align: top; padding: 7px 10px; border-bottom: 1px solid var(--cizgi); }
  .tablo th { color: var(--soluk); font-weight: 600; font-size: 13px; }
  .akis { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin: 14px 0 4px; }
  .akis div { border: 1px solid var(--cizgi); border-radius: 10px; padding: 10px; font-size: 13.5px; background: var(--zemin); }
  .akis b { display: block; color: var(--vurgu); font-size: 12px; margin-bottom: 2px; }
  @media (max-width: 760px) { .akis { grid-template-columns: 1fr 1fr; } }
  details.sss { border-bottom: 1px solid var(--cizgi); padding: 10px 0; }
  details.sss summary { cursor: pointer; font-weight: 600; }
  details.sss[open] summary { margin-bottom: 6px; }
  footer { text-align: center; color: var(--soluk); font-size: 14px; margin-top: 40px; }
  @media print {
    :root { --zemin:#f6f6f4; --kart:#fff; --yazi:#18181b; --soluk:#5b5f66; --cizgi:#e4e4e0; --vurgu-acik:#fef2f2; --yesil-acik:#ecfdf3; }
    @page { margin: 14mm 12mm; }
    body { font-size: 11pt; background: #fff; }
    .sayfa { padding: 0; max-width: none; }
    section { border: 0; padding: 0; margin-top: 26px; break-before: page; }
    section:first-of-type { break-before: auto; }
    h2, h3 { break-after: avoid; } figure, pre, .not, .ipucu, tr, .akis { break-inside: avoid; }
    details.sss > *:not(summary) { display: block; }
    a { color: inherit; text-decoration: none; }
  }
</style>
</head>
<body>
<div class="sayfa">
  <header>
    <h1>Forum ve Reddit Araştırma Aracı<br>Kullanım Rehberi</h1>
    <p>Kurulumdan otomatik takibe kadar her özellik, ekranda göreceğiniz hâliyle. Sorduğunuz her soru da sonda.</p>
  </header>
  <nav>
    <a href="#kurulum">1 · Kurulum</a><a href="#uyari">2 · Windows uyarısı</a><a href="#panel">3 · Panel ve turlar</a>
    <a href="#mantik">4 · Nasıl çalışır?</a><a href="#yeni">5 · Yeni araştırma</a><a href="#kelime">6 · Kelime nasıl yazılır?</a>
    <a href="#calisma">7 · Çalıştırma, Durdur, Devam</a><a href="#arastirmalar">8 · Araştırmalar</a><a href="#rapor">9 · Raporlar</a>
    <a href="#yz">10 · Raporu yapay zekâya vermek</a><a href="#takip">11 · Takip</a><a href="#otomatik">12 · Otomatik takip</a>
    <a href="#ayarlar">13 · Ayarlar</a><a href="#klasor">14 · Klasörler ve dosyalar</a><a href="#kaynaklar">15 · Hazır kaynaklar</a>
    <a href="#sss">16 · Sık sorulan sorular</a><a href="#gunluk">17 · Günlükteki mesajlar</a><a href="#sinir">18 · Bilinen sınırlar</a>
    <a href="#sorun">19 · Sorun olursa</a>
  </nav>

  <section id="kurulum">
    <h2><span class="no">1</span>Kurulum</h2>
    <p class="alt">Kurulum gerektirmez; Python ya da başka bir program yüklemeniz gerekmez. Yalnızca internet bağlantısı yeter.</p>
    <ol>
      <li>Zip dosyasına <b>sağ tıklayın</b> → <b class="d">Tümünü ayıkla…</b> → <b class="d">Ayıkla</b>. Programı zip'in içinden çalıştırmayın.</li>
      <li>Çıkan <code>ArastirmaAraci</code> klasörünü kalıcı bir yere koyun (ör. <code>Belgeler</code> ya da <code>Masaüstü</code>). Klasörün içindekileri ayırmayın; <code>_internal</code> klasörü programın parçasıdır.</li>
      <li>Klasördeki <code>ArastirmaAraci.exe</code> dosyasına çift tıklayın. Kontrol paneli tarayıcınızda açılır.</li>
      <li>Masaüstüne kısayol için: exe'ye sağ tıklayın → <b class="d">Diğer seçenekleri göster</b> → <b class="d">Gönder</b> → <b class="d">Masaüstü (kısayol oluştur)</b>.</li>
    </ol>
    <h3>Önceki sürümden güncelleme</h3>
    <ol>
      <li>Programı kapatın (panelde sağ üstteki güç simgesi ya da sekmeyi kapatıp birkaç dakika bekleyin).</li>
      <li>Yeni zip'i herhangi bir yere ayıklayın (ör. İndirilenler). Çıkan <code>ArastirmaAraci</code> klasörünü açın, içindeki her şeyi seçip (<b class="d">Ctrl+A</b>) kopyalayın (<b class="d">Ctrl+C</b>).</li>
      <li>Eski programınızın klasörünü açıp yapıştırın (<b class="d">Ctrl+V</b>); Windows sorarsa <b class="d">Hedefteki dosyaları değiştir</b> deyin. Ayıkladığınız geçici klasörü sonra silebilirsiniz.</li>
      <li>Araştırmalarınız, takipleriniz, raporlarınız, eklediğiniz kaynaklar ve otomatik takip olduğu gibi korunur: ayar dosyası (<code>ayarlar.yaml</code>) zip'te yoktur, sizinki ezilmez.</li>
    </ol>
    <p class="not">Programı başka bir klasöre taşırsanız ve otomatik takip açıksa, panel bunu fark edip uyarır; Otomatik takip sayfasında <b class="d">Kaydet</b>'e bir kez basmanız yeterli.</p>
  </section>

  <section id="uyari">
    <h2><span class="no">2</span>İlk açılıştaki Windows uyarısı</h2>
    <p class="alt">İlk seferde mavi bir uyarı çıkabilir. Yalnızca bir kez sorulur.</p>
    <div class="ikili">
      <figure><div class="smart"><h4>Windows bilgisayarınızı korudu</h4>
        <p>Microsoft Defender SmartScreen, tanınmayan bir uygulamanın başlatılmasını engelledi…</p>
        <a class="isaret" href="#uyari">Ek bilgi</a><div class="dugmeler"><button class="dolu">Çalıştırma</button></div></div>
        <figcaption>Önce <b>Ek bilgi</b> yazısına tıklayın.</figcaption></figure>
      <figure><div class="smart"><h4>Windows bilgisayarınızı korudu</h4>
        <p>Uygulama: ArastirmaAraci.exe<br>Yayımcı: Bilinmeyen yayımcı</p>
        <div class="dugmeler"><button class="isaret">Yine de çalıştır</button><button class="dolu">Çalıştırma</button></div></div>
        <figcaption>Sonra <b>Yine de çalıştır</b> düğmesine tıklayın.</figcaption></figure>
    </div>
    <p class="not">Bu uyarı, program ücretli bir dijital imza sertifikasıyla imzalanmadığı için çıkar ve normaldir. Paket Microsoft Defender ile taranmıştır.</p>
  </section>

  <section id="panel">
    <h2><span class="no">3</span>Panel ve tanıtım turları</h2>
    <p class="alt">Program açılınca tarayıcınızda kontrol paneli açılır. Her şey buradan yapılır; terminal ya da ayar dosyası düzenlemeniz gerekmez.</p>
    <figure>{IMG:1_genel:Genel bakış}<figcaption>Genel bakış: araştırmalar, son raporlar, kaynaklar ve otomatik takibin durumu tek ekranda.</figcaption></figure>
    <ul>
      <li><b>Sol menü:</b> Genel bakış · Yeni araştırma · Araştırmalar · Raporlar · Takipler · Otomatik takip · Etkinlik · Ayarlar. Altta <b>Kaynaklar</b> listesi, programın veri topladığı siteleri gösterir; hepsi aktiftir. Birine tıklayınca o kaynakla yeni araştırma açılır (Hacker News'e tıklayınca form Hacker News seçili gelir).</li>
      <li><b>Hızlı başlat</b> kutusu: bir Reddit arama adresini (ör. <code>https://www.reddit.com/r/Yatirim/search/?q=trading</code>), bir Hacker News adresini, bir forum bölümünün ya da tek bir forum konusunun adresini yapıştırın veya yalnızca kelimeyi yazıp Enter'a basın. Form sizin için doldurulur; kontrol edip başlatırsınız. Tek konu adresinde kelime yazmanız gerekmez.</li>
      <li><b>Sağ üstteki üç simge:</b> <b>?</b> bulunduğunuz sayfanın turunu açar · <b>güneş</b> açık/koyu tema (seçim hatırlanır) · <b>güç</b> programı kapatır.</li>
      <li>Açılışta kısa bir an görünen siyah pencere <b>kendiliğinden kapanır</b>. İşiniz bitince tarayıcı sekmesini kapatmanız yeterli; program birkaç dakika içinde kendini kapatır. Panel açık değilken exe'ye tekrar çift tıklarsanız panel yeniden açılır (program zaten açıksa ikinci kopya açılmaz, aynı panel gösterilir).</li>
    </ul>
    <h3>Her sayfanın kendi turu</h3>
    <figure>{IMG:8_tur:Sayfa turu}<figcaption>Sayfa turu: her adım ilgili alanı vurgular ve ne işe yaradığını anlatır.</figcaption></figure>
    <ul>
      <li>Bir sayfaya <b>ilk kez</b> geldiğinizde o sayfanın turu kendiliğinden açılır: Genel bakış, Yeni araştırma, Yeni takip, Araştırmalar, Raporlar, tek bir rapor, Takipler, Otomatik takip, Etkinlik ve Ayarlar için ayrı ayrı. Her tur bir kez açılır.</li>
      <li>Sonradan istediğiniz an sağ üstteki <b>?</b> simgesine basın: hangi sayfadaysanız onun turu açılır.</li>
      <li>Turda <b class="d">İleri</b>/<b class="d">Geri</b> ya da klavyede sağ/sol ok tuşları; <b class="d">Esc</b> turu kapatır. Turların hiç kendiliğinden açılmasını istemezseniz kendiliğinden açılan bir turun ilk adımındaki <b>“Sayfa turları kendiliğinden açılmasın”</b> bağlantısına basın; “?” yine çalışır.</li>
    </ul>
  </section>

  <section id="mantik">
    <h2><span class="no">4</span>Program nasıl çalışır?</h2>
    <p class="alt">Bir araştırma çalıştırıldığında her seçili kaynak için şu adımlar izlenir.</p>
    <div class="akis">
      <div><b>1 · Arama</b>Kelimeleriniz kaynağın kendi aramasında sorulur (aramasız forumlarda bölümün konu listesi taranır).</div>
      <div><b>2 · Ayıklama</b>Kelimeleri başlıkta geçmeyen, filtrelere (tarih, en az yorum, hariç kelime) uymayan konular elenir. Başlığı uymayan konu hiç indirilmez. Kaç konunun hangi nedenle elendiği raporun Özet'inde yazar.</div>
      <div><b>3 · İndirme</b>Kalan konular sırayla, içindeki <b>tüm yorumlarla</b> indirilir; her konu diske kaydedilir.</div>
      <div><b>4 · Temizlik</b>Tekrarlanan konu ve yorumlar, silinmiş mesajlar ve bot yorumları ayıklanır.</div>
      <div><b>5 · Rapor</b>Hepsi tek dosyada birleşir: .md (yapay zekâ için), Word ve grafikli okuma görünümü.</div>
    </div>
    <h3>Veri nereden geliyor?</h3>
    <div class="tablo-kap"><table class="tablo"><thead><tr><th>Kaynak</th><th>Konular nasıl bulunur</th><th>İçerik ve yorumlar</th></tr></thead><tbody>
      <tr><td><b>Reddit</b></td><td>Reddit'in herkese açık kendi araması (tek ifade aradığınızda sıra, Reddit'te aynı sıralamayla elle aradığınızdakiyle aynıdır (kelimesi yalnız konu metninde geçenler sona alınır); birden fazla ifade tek birleşik aramada sorulur; o aramada payına az konu düşen en çok 5 ifade ayrıca tek başına aranır). Yetmezse Arctic Shift arşivinin başlık aramasıyla tamamlanır. Moderatörün kaldırdığı ve hiç yorumu olmayan paylaşımlar alınmaz.</td>
        <td>Arctic Shift arşivinden (Reddit'in herkese açık konu ve yorumlarının arşivi). Reddit girişsiz erişimde yorum verisini kapattığı için bu yol kullanılır; içerik aynı Reddit içeriğidir.</td></tr>
      <tr><td><b>XenForo forumları</b><br><small>Technopat, ShiftDelete, ForumFiber, TPC, yabancı forumlar</small></td><td>Forumun kendi araması, yalnız seçtiğiniz bölümde ve <b>yalnız başlıkta</b>.</td><td>Konu sayfaları doğrudan forumdan okunur (bir konudan en çok 50 sayfa; tek konu adresi verilirse 500 sayfa).</td></tr>
      <tr><td><b>Techolay</b></td><td>Misafire arama kapalı olduğu için bölümün konu listesi sayfa sayfa taranır, başlıklar kelimelerinizle karşılaştırılır.</td><td>Konu sayfaları doğrudan forumdan.</td></tr>
      <tr><td><b>DonanımHaber</b></td><td>Kendi araması yok; bölümün konu listesi taranır (en yeni 30 liste sayfası). Kategori adresi verilirse tüm alt bölümler.</td><td>Konu sayfaları doğrudan forumdan (bir konudan en çok 50 sayfa ≈ 1.000 mesaj; tek konu adresi verilirse 500 sayfa).</td></tr>
      <tr><td><b>Hacker News</b></td><td>Hacker News'ün resmî arama servisi (Algolia).</td><td>Aynı servisten, tüm yorum ağacıyla.</td></tr>
    </tbody></table></div>
    <ul>
      <li>Yalnızca <b>herkese açık</b> içerik okunur; hiçbir siteye giriş yapılmaz, şifre ya da API anahtarı gerekmez.</li>
      <li>Sitelerin <code>robots.txt</code> kurallarına uyulur: bir site bir bölümü yasaklıyorsa o bölüm okunmaz ve nedeni söylenir.</li>
      <li>Siteleri yormamak ve engellenmemek için istekler arasında beklenir. Bu yüzden program, elle gezmekten yavaş değil ama “anında” da değildir: Reddit'te topluluk başına birkaç dakika, forumlarda konu başına birkaç saniye.</li>
      <li>İnen sayfalar bir süre bilgisayarınızda saklanır; aynı araştırmayı kısa süre içinde yeniden çalıştırırsanız çok daha hızlı biter.</li>
    </ul>
  </section>

  <section id="yeni">
    <h2><span class="no">5</span>Yeni araştırma: alan alan</h2>
    <p class="alt">Sol menüde <b class="d">Yeni araştırma</b>. Üç bölümü doldurun, <b class="d">Kaydet ve çalıştır</b>'a basın.</p>
    <figure>{IMG:2_yeni:Yeni araştırma formu}<figcaption>Kelimeyi yazıp Enter'a basın, aramak istediğiniz yerlerin kartlarına tıklayın.</figcaption></figure>
    <h3>Ne aranacak?</h3>
    <ul>
      <li><b>Aranacak kelimeler:</b> kelimeyi ya da kısa ifadeyi yazıp <b class="d">Enter</b>'a basın; her biri bir etiket olur (× ile silinir, Backspace sonuncuyu siler). Virgülle ayrılmış bir listeyi yapıştırırsanız hepsi tek seferde eklenir. Forumlarda her etiket <b>ayrı</b> aranır; Reddit'te etiketler tek birleşik aramada sorulur. Sonuçlar birleşir, aynı konu iki kez gelmez. Yalnız <code>*</code> yazarsanız kelime aranmaz, kaynağın en yeni (ya da seçtiğiniz sıraya göre) konuları alınır. Nasıl yazılacağı için <a href="#kelime">6. bölüme</a> bakın.</li>
      <li><b>Ad</b> (isteğe bağlı): listede ve Sonuçlar klasöründe görünecek ad. Boş bırakırsanız ilk kelimeden ve kaynaktan verilir (ör. “teknik analiz · r/Yatirim”). Amacınızı anlatan bir ad verirseniz (ör. “TA eğitim kaynakları”) sonra Araştırmalar'dan tek tıkla tekrar çalıştırırsınız; adresleri yeniden yazmanız gerekmez.</li>
      <li><b>Aktif:</b> kapalıysa araştırma silinmez, yalnız <b class="d">Hepsini çalıştır</b>'da atlanır.</li>
    </ul>
    <h3>Nerede aranacak?</h3>
    <figure>{IMG:2b_kaynaklar:Kaynak kartları}<figcaption>Kaynak kartları konulara göre gruplanmıştır; karta tıklayınca seçilir.</figcaption></figure>
    <ul>
      <li><b>{KAYNAK_SAYISI} hazır kaynak</b> konulara göre gruplanmış kartlar hâlindedir. Grubun başlığına tıklayınca açılır; karta tıklayınca seçilir, tekrar tıklayınca kaldırılır. Grup başlığında kaç kartın seçili olduğu yazar. Tam liste <a href="#kaynaklar">15. bölümde</a>.</li>
      <li>Kartın altındaki yazı türünü söyler: <b>“Reddit · …”</b> bir topluluk, <b>“Forum · …”</b> bir forum bölümüdür.</li>
      <li><b>“Global”</b> gruplar İngilizcedir. Türkçe kelimeyle oralarda sonuç çıkmaz; kelimelerinizde ç, ğ, ı, ö, ş, ü varsa panel bunu fark edip uyarır (“borsa” gibi Türkçe harf içermeyen kelimelerde uyarı çıkmaz, siz dikkat edin). İngilizce karşılığını da ekleyin (ör. <i>technical analysis book</i>).</li>
      <li>Kartların altında <b>seçim özeti</b>: kaç kaynak seçtiğiniz ve tahmini süre. Tahmin kelime sayısını, konu sayısını ve aramasız forumların liste taramasını hesaba katar; çoğunlukla gerçek süreden uzundur.</li>
      <li><b>Fazla genel kelime uyarısı:</b> “önemli”, “soru”, “yardım”, “sorun” gibi neredeyse her başlıkta geçebilecek bir kelimeyi tek başına yazarsanız panel uyarır: bu kelime ilgisiz yüzlerce konu getirir. Konuya özgü bir kelimeyle birlikte yazın (ör. “önemli” yerine “laptop fan sorunu”).
      <li><b>DonanımHaber · Finans Forumları (tümü)</b> kartı, DonanımHaber'in 18 finans bölümünü (Yatırım Araçları, Borsa, Döviz, Kripto, Fonlar, Bankalar…) tek kaynakta birden tarar.</li>
    </ul>
    <h3>Listede olmayan kaynak eklemek</h3>
    <figure>{IMG:2c_ek:Listede olmayan kaynak}<figcaption>“+ Listede olmayan kaynak ekle” açıldığında: Reddit topluluğu, forum bölümü adresi ve forum başlık kelimeleri.</figcaption></figure>
    <ul>
      <li><b>Başka Reddit topluluğu:</b> topluluğun adını (ör. <code>Yatirim</code>) ya da adresini yapıştırın. Başına r/ yazmanız gerekmez.</li>
      <li><b>Başka forum bölümü ya da konusu:</b> tarayıcıda forumun ilgili <b>bölümünü</b> açın, adres çubuğundaki adresi kopyalayıp yapıştırın. Desteklenenler: XenForo altyapılı forumlar (Technopat, Techolay, ShiftDelete, ForumFiber, TPC, MacRumors ve benzerleri) ve DonanımHaber. Birden fazla adresi birlikte yapıştırabilirsiniz.</li>
      <li><b>DonanımHaber kategori adresi</b> (ör. <code>…/finans-forumlari--f2605</code>) verirseniz altındaki <b>tüm bölümler</b> taranır. Kategori adresi yalnız araştırmada kullanılır; takip için alt bölümün adresini verin.</li>
      <li><b>Tek bir konunun adresini</b> yapıştırırsanız (ör. bir DonanımHaber ya da Technopat konusu) program <b>yalnız o konuyu</b> alır: tüm sayfalarıyla (en çok 500 sayfa) ve tüm yorumlarıyla. Konu sayısı, en az yorum ve tarih filtreleri bu konuya uygulanmaz; raporda kaynak adı “Site · Konu: &lt;başlık&gt;” olur. Uzun konularda günlükte her 10 sayfada bir “uzun konu, N/M sayfa okundu” yazar. Yalnız konu adresi verip kelime yazmazsanız konunun tamamı alınır. Aynı formda bölüm adresi de varsa kelimeleriniz o bölümde aranır.</li>
      <li><b>Kaynaklarım:</b> bir kez elle eklediğiniz bölüm ya da topluluk, bir sonraki formda en üstte <b>“Kaynaklarım”</b> grubunda kart olarak çıkar; adını program ilk taramada bölümün sayfasından okur (ör. “DonanımHaber · Yatırım Araçları”). Adresi bir daha yazmazsınız.</li>
      <li><b>Forum başlık kelimeleri:</b> Techolay ve DonanımHaber'in kendi araması olmadığı için program konu listesini tarar. Buraya yazdığınız kelimelerden biri (ör. <i>öneri, tavsiye, hangi</i>) başlıkta geçen konular da alınır.</li>
    </ul>
    <h3>Filtreler</h3>
    <figure>{IMG:2d_filtre:Filtreler}<figcaption>Tarih aralığı, konu sayısı, en az yorum, sıralama ve hariç kelimeler.</figcaption></figure>
    <div class="tablo-kap"><table class="tablo"><thead><tr><th>Alan</th><th>Ne yapar</th><th>Öneri</th></tr></thead><tbody>
      <tr><td><b>Tarih aralığı</b></td><td>Yalnız bu aralıkta açılmış konular alınır. “Özel aralık”: <code>01.01.2025 - 30.06.2025</code>.</td><td>Güncel görüş için Son 1 yıl.</td></tr>
      <tr><td><b>Kaynak başına en çok konu</b></td><td>Her kaynaktan en fazla kaç konu indirileceği.</td><td>30–50. Yüksek sayı daha uzun sürer, dosya büyür.</td></tr>
      <tr><td><b>En az yorum</b></td><td>Bundan az yorumu olan konu alınmaz. 0 = hepsi.</td><td>Tartışma arıyorsanız 3–5.</td></tr>
      <tr><td><b>Konular neye göre seçilsin</b></td><td>Konu sayısı sınırına takılınca hangilerinin seçileceği: en alakalı, en çok yorum alan, en yeni.</td><td>Genelde “En alakalı”.</td></tr>
      <tr><td><b>Hariç tutulacak kelimeler</b></td><td>Başlığında ya da ilk mesajında bu kelimeler geçen konu alınmaz. Ekleri de yakalar.</td><td>Ör. <i>kripto, meme, satılık</i>.</td></tr>
    </tbody></table></div>
    <p><b class="d">Kaydet</b> yalnız kaydeder · <b class="d">Kaydet ve çalıştır</b> kaydedip hemen başlatır · <b class="d">Vazgeç</b> değişiklikleri atar.</p>
  </section>

  <section id="kelime">
    <h2><span class="no">6</span>Kelime nasıl yazılır?</h2>
    <p class="alt">En çok farkı yaratan şey budur. Program kelimeleri anlamıyla değil, <b>başlıkta geçip geçmediğiyle</b> eşleştirir.</p>
    <h3>Eşleşme kuralları</h3>
    <ul>
      <li><b>Büyük-küçük harf ve Türkçe harf fark etmez:</b> “Teknik Analiz”, “teknik analiz”, “TEKNİK ANALİZ”, “teknik analiz” aynıdır; ı/i, ö/o, ş/s, ç/c, ğ/g, ü/u eşitlenir. Kısa kısaltmalar (AI, ETF, GPU, TYT) kelime olarak aranır; böylece “AI”, “ain't” ya da “aile” ile karışmaz.</li>
      <li><b>Ekler sorun olmaz, iki yönde de:</b> “eğitim” → eğitimi, eğitimleri; “kanal” → kanalları, kanalına; “kanalları” yazsanız da “kanal” geçen başlık bulunur; “talebi” ↔ “talep”. Yalnız gerçek Türkçe ekler kabul edilir: “fon” → fonlar (ama “fonksiyon” değil), “elma” → elmalar (ama “elmas” değil), “kart” → kartı (ama “karton” değil).</li>
      <li><b>Rakam ve birimler:</b> rakam içeren kelime birebir aranır: “RTX 4060” yazınca 4090 gelmez. Bitişik/ayrı yazım fark etmez: “8GB” = “8 GB”, “RTX4060” = “RTX 4060”.</li>
      <li><b>Eş anlamlı:</b> “öneri” ile “tavsiye” birbirinin yerine geçer; birini yazmanız yeter.</li>
      <li><b>Soru ve dolgu kelimeleri sayılmaz:</b> nasıl, ne, neden, hangi, için, ile, ve, mi/mu, bir, en, gibi… (İngilizcede how, what, which, best, the…).</li>
      <li><b>Niyet kelimeleri</b> (öneri/önerisi, tavsiye, izle/izlemeliyiz, takip, yardım ve “öğrenmek, öğrenebilirim” gibi fiiller) geriye en az 2 asıl kelime kalıyorsa konuyu <b>elemez</b>, yalnız sıralamada öne alır. Böylece “Teknik analiz için hangi kanalları izlemeliyiz” = “teknik analiz kanal” gibi davranır.</li>
      <li><b>Konu ne zaman alınır:</b> 1–2 asıl kelimede hepsi başlıkta geçmeli; 3–4 asıl kelimede biri, 5 ve üstünde ikisi eksik olabilir (ör. “Teknik ve temel analiz hoca önerisi YouTube” → başlıkta teknik, temel, analiz geçen konular gelir). Reddit ve Hacker News'te kelimeler konu metninde aynı cümlede geçiyorsa da alınır.</li>
      <li>Her etiket ayrı aranır ve sonuçlar birleşir: birden fazla kısa ifade, tek uzun cümleden <b>her zaman</b> daha çok ve daha isabetli sonuç verir.</li>
    </ul>
    <h3>Örnek: sizin denediğiniz ifadeler</h3>
    <div class="tablo-kap"><table class="tablo"><thead><tr><th>Yazdığınız</th><th>Programın aradığı asıl kelimeler</th><th>Daha iyi sonuç için</th></tr></thead><tbody>
      <tr><td>teknik analiz kitap öneri / önerisi</td><td>teknik, analiz, kitap (öneri sıralamayı öne alır)</td><td>teknik analiz kitap · borsa kitap · trading kitap</td></tr>
      <tr><td>teknik analiz nasıl öğrenebilirim · teknik analiz öğrenmek</td><td>teknik, analiz</td><td>teknik analiz eğitim · teknik analiz kaynak · teknik analiz kurs</td></tr>
      <tr><td>teknik analiz hoca önerisi · trading uzman önerisi</td><td>teknik, analiz, hoca · trading, uzman</td><td>teknik analiz hoca · teknik analiz youtube · borsa youtube kanal</td></tr>
      <tr><td>Teknik analiz için hangi kanalları izlemeliyiz</td><td>teknik, analiz, kanal</td><td>teknik analiz kanal · borsa kanal (r/Yatirim'de bu cümle 30 konu getirdi)</td></tr>
      <tr><td>TYT hangi kanalları izliyorsunuz · TYT kanal/kaynak tavsiyeleri</td><td>TYT, kanal (· kaynak)</td><td>TYT kanal · TYT kaynak · YKS youtube — ve <b>eğitim kaynaklarını</b> seçin (DonanımHaber · TYT / AYT / YDT, Technopat · ÖSYM Sınavları). Yatırım topluluklarında TYT konusu yoktur.</td></tr>
      <tr><td>temel ve teknik analiz · hangi analiz türü: teknik mi temel analiz mi</td><td>temel, teknik, analiz</td><td>teknik temel analiz · temel analiz</td></tr>
      <tr><td>teknik analiz yalan mı · teknik analiz boş mu</td><td>teknik, analiz, yalan · teknik, analiz, boş</td><td>teknik analiz yalan · teknik analiz işe yarıyor · teknik analiz çöp</td></tr>
    </tbody></table></div>
    <p class="ipucu"><b>İyi bir araştırma tarifi:</b> 3–6 kısa ifade (2–3 kelime) + konuyla ilgili 2–5 kaynak + kaynak başına 30–50 konu. Yazmadan önce sitede elle bir arama yapıp başlıklarda hangi kelimelerin geçtiğine bakmak en iyi ipucudur: insanlar başlıkta “öneri” değil çoğunlukla “kitap”, “kanal”, “kaynak” yazar.</p>
  </section>

  <section id="calisma">
    <h2><span class="no">7</span>Çalıştırma, Etkinlik, Durdur ve Devam et</h2>
    <p class="alt">Bir araştırmayı başlattığınızda panel <b>Etkinlik</b> sayfasına geçer.</p>
    <figure>{IMG:6_etkinlik:Etkinlik sayfası}<figcaption>Etkinlik: işin adım adım canlı akışı, geçen süre ve Durdur düğmesi.</figcaption></figure>
    <ul>
      <li>Günlükte hangi kaynakta ne yapıldığı yazar: kaç konu bulundu, kaçı ilgisiz diye elendi, hangi konu kaç yorumla indirildi. Sayfadan ayrılabilirsiniz; iş arka planda sürer ve ekranın altında küçük bir ilerleme çubuğu görünür.</li>
      <li>Sarı/turuncu satırlar uyarıdır. “şu an çok yoğun; … bekleyip tekrar deniyoruz” gibi satırlar normaldir; program bekleyip yeniden dener (bkz. <a href="#gunluk">17. bölüm</a>).</li>
      <li>Bitince sonuç kutusu çıkar: kaç konu toplandığı, her kaynaktan kaç konu geldiği, boş kalan kaynağın nedeni. <b class="d">Raporu görüntüle</b> ve <b class="d">Klasörü aç</b> düğmeleri belirir.</li>
      <li>Aynı anda tek iş çalışır. Bir iş sürerken başka bir araştırma başlatmak isterseniz panel, işin bitmesini beklemenizi söyler.</li>
    </ul>
    <h3>Durdur</h3>
    <ul>
      <li><b class="d">Durdur</b>'a basınca program o an indirdiği konuyu bitirir, durur ve <b>o ana kadar toplananlarla raporu yazar</b>. Bekleme anında (site meşgulken) basarsanız beklemeyi de keser.</li>
      <li>Henüz hiç konu alınmadan durdurursanız rapor yazılmaz; günlükte “durduruldu; henüz konu alınmamıştı” yazar.</li>
      <li>Durdur araştırmalar içindir; takip taramaları kısa sürdüğü için kendiliğinden biter.</li>
    </ul>
    <h3>Yarıda kalan araştırma: Devam et</h3>
    <figure>{IMG:6b_yarim:Yarıda kalan araştırma}<figcaption>Durdurulan ya da elektrik kesintisiyle yarım kalan araştırma: “Yarıda kaldı” rozeti, “Devam et” ve “Toplananlarla rapor”.</figcaption></figure>
    <ul>
      <li>Program <b>her konu indirildikçe</b> diske kaydeder. Durdurduğunuzda, program kapandığında, bilgisayar kapandığında ya da elektrik kesildiğinde toplanan hiçbir şey kaybolmaz.</li>
      <li>Araştırmalar sayfasında o araştırmanın yanında <b>“Yarıda kaldı · N konu alındı”</b> rozeti çıkar ve düğme <b class="d">Devam et</b> olur. Basınca önceden alınan konular <b>yeniden indirilmez</b>, kaldığı yerden sürer (günlükte “önceki çalıştırmada alınan N konu yeniden indirilmeyecek” yazar).</li>
      <li><b class="d">Toplananlarla rapor</b>: beklemeden, o ana kadar alınanlarla raporu hemen yazar.</li>
      <li>Kaldığı yerden devam için iki koşul: <b>24 saat</b> içinde çalıştırılması ve araştırmanın ayarlarının (kelimeler, kaynaklar, filtreler) değişmemiş olması. Ayarları değiştirirseniz araştırma yeni ayarlarla baştan yapılır.</li>
    </ul>
  </section>

  <section id="arastirmalar">
    <h2><span class="no">8</span>Araştırmalar sayfası</h2>
    <p class="alt">Kaydettiğiniz tüm araştırmalar. Bir araştırma bir kez kurulur, istediğiniz kadar çalıştırılır.</p>
    <ul>
      <li>Her kartta ad, aranan kelimeler, kaynaklar ve filtre özeti görünür.</li>
      <li><b class="d">Çalıştır</b> (yarıdaysa <b class="d">Devam et</b>) · <b class="d">Düzenle</b> · çöp kutusu = <b>Sil</b>. Silmek yalnız kaydı kaldırır; önceki raporlar silinmez. Yanlışlıkla sildiyseniz hemen <b>Ayarlar → Önceki ayarlara dön</b> (yalnız son kayıttan önceki hâle döner; araya başka bir kayıt girerse silinen geri gelmez).</li>
      <li>Birden fazla aktif araştırma varsa <b class="d">Hepsini çalıştır</b> hepsini sırayla çalıştırır; her biri kendi raporunu yazar.</li>
      <li>Her çalıştırma ayrı bir rapor olur. Aynı araştırmayı bir hafta sonra yeniden çalıştırırsanız eski rapor da durur; ikisini karşılaştırabilirsiniz.</li>
      <li>İlk açılışta birkaç <b>örnek araştırma</b> hazır gelir; birini çalıştırarak programı tanıyabilir, sonra silebilirsiniz.</li>
    </ul>
  </section>

  <section id="rapor">
    <h2><span class="no">9</span>Raporlar</h2>
    <p class="alt"><b class="d">Raporlar</b> menüsünde her çalıştırmanın raporu listelenir; en yenisi en üstte.</p>
    <figure>{IMG:3c_raporlar:Raporlar listesi}<figcaption>Araştırma raporları ve takip dosyaları iki ayrı sekmede.</figcaption></figure>
    <figure>{IMG:3_rapor:Rapor sayfası}<figcaption>Rapor sayfası: dosya, düğmeler, sayılar ve grafikler.</figcaption></figure>
    <h3>Düğmeler</h3>
    <ul>
      <li><b class="d">İndir</b>: tek .md dosyası. Yapay zekâ aracınıza dosya olarak yükleyebilir ya da Obsidian gibi bir not uygulamasına atabilirsiniz.</li>
      <li><b class="d">Tümünü kopyala</b>: dosyanın tamamı panoya alınır; yapay zekâ aracınızın sohbet kutusuna Ctrl+V ile yapıştırırsınız.</li>
      <li><b class="d">Word</b>: aynı içeriğin başlıklı, içindekiler tablolu Word hâli. <b class="d">Okuma görünümü</b>: tarayıcıda grafikli, rahat okunan özet.</li>
      <li><b class="d">Görüntüle</b>: dosyanın içeriğini panelde okursunuz. <b class="d">Yeniden çalıştır</b>: aynı araştırmayı bugün tekrar çalıştırır. <b class="d">Klasör</b>: dosyaların klasörünü açar.</li>
      <li>Dosya adının yanındaki <b>“~N bin token”</b> yaklaşık boyuttur: yapay zekâ aracınıza vereceğiniz metnin ne kadar yer tutacağını gösterir.</li>
    </ul>
    <h3>Sekmeler ve sayılar</h3>
    <figure>{IMG:3b_konular:Konular sekmesi}<figcaption>Konular sekmesi: rapora giren her konu, kaynağı, açılış tarihi, yorum sayısı ve kaynağında açma bağlantısı.</figcaption></figure>
    <ul>
      <li><b>Genel bakış:</b> <i>Bulunan aday</i> = sitelerin aramasından gelen konular; altında kaçının filtre dışında kaldığı (kelime geçmiyor, yorum az, tarih dışı, hariç kelime, kaldırılmış). <i>Rapora giren konu</i>, <i>toplanan yorum</i> (tekrar, silinmiş ve bot mesajları ayıklandıktan sonra), kaynak sayısı ve süre. Grafikler: kelimelerinizin kaç yorumda geçtiği, en çok yorum alan konular, konuların aylara göre dağılımı, yorumların aldığı oylar.</li>
      <li><b>Konular:</b> rapordaki konuların listesi; sağdaki simgeyle konuyu sitesinde açarsınız.</li>
      <li><b>Tek dosya:</b> .md dosyasının içeriği.</li>
      <li><b>Kaynaklar:</b> her kaynaktan kaç aday bulunduğu, kaç konunun rapora girdiği, yorum sayısı, süre ve erişilemeyen kaynak varsa nedeni.</li>
    </ul>
    <h3>Raporun içinde ne var?</h3>
    <ul>
      <li><b>Özet:</b> aranan kelimeler, kaynaklar, filtreler, kaç konunun hangi nedenle elendiği (ör. “konuyla ilgisiz: 17 · yorum sayısı az: 3 konu”), kaç tekrarın ayıklandığı.</li>
      <li><b>Öne Çıkanlar:</b> en çok oy alan 10 yorum ve en çok tartışılan 5 konu.</li>
      <li><b>İçindekiler:</b> K-01, K-02… diye numaralı konu listesi.</li>
      <li><b>Her konu:</b> başlık, kaynak, adres, tarih, açılış mesajı ve <b>tüm yorumlar</b>; kimin kime cevap verdiği girintiyle ve alıntılarla korunur; oy/beğeni sayısı. Reddit'in tek seferde göstermediği derin cevap dalları için “+N cevap daha var” notu düşülür.</li>
      <li><b>Paylaşılan Bağlantılar:</b> yorumlarda önerilen YouTube kanalları, siteler ve hesaplar; kaç farklı kişinin paylaştığı, hangi konularda ve hangi cümleyle. YouTube video bağlantıları kanalına bağlanır. “Hangi kanalı izleyeyim?” türü araştırmalarda en değerli bölüm budur (en çok paylaşılan 60 bağlantı).</li>
    </ul>
  </section>

  <section id="yz">
    <h2><span class="no">10</span>Raporu yapay zekâ aracına vermek</h2>
    <p class="alt">Program bilerek bir yapay zekâ servisine bağlı değildir: veri toplar, düzenler, tek dosyaya koyar. Yorumların anlamını ve tonunu çıkarmayı kendi aracınız yapar.</p>
    <ol>
      <li>Rapor sayfasında <b class="d">Tümünü kopyala</b> deyip aracın sohbet kutusuna yapıştırın ya da <b class="d">İndir</b> ile dosyayı yükleyin.</li>
      <li>Ardından ne istediğinizi açıkça yazın. Örnekler:</li>
    </ol>
    <pre>Bu dosyada Türkçe forum ve Reddit konuları ile tüm yorumları var.
1) Teknik analiz öğrenmek için en çok önerilen kitap, YouTube kanalı ve kursları,
   kaç farklı kişinin önerdiğine göre sırala; her biri için önerenlerin gerekçesini bir cümleyle yaz.
2) "Teknik analiz işe yaramaz" diyenlerin ana argümanlarını ve karşı argümanları özetle.
3) Konu numaralarını (K-01 gibi) kaynak olarak göster.</pre>
    <pre>Yorumları duygu tonuna göre üç gruba ayır (olumlu / olumsuz / kararsız) ve her grubun
en sık tekrarlanan 5 düşüncesini örnek cümleyle ver. Alay ya da ironi içeren yorumları ayrıca işaretle.</pre>
    <ul>
      <li>Dosya aracınızın sınırından büyükse: Ayarlar'daki “Bölüm boyutu” kadar parçalara bölünmüş hâli <code>parcalar</code> klasöründedir; parçaları sırayla verin.</li>
      <li>Token harcamasını azaltmak için: kısa ve isabetli ifadeler, konuyla ilgili az sayıda kaynak, “En az yorum” 3–5, kaynak başına 30 konu. Elenen konular zaten rapora girmez.</li>
    </ul>
  </section>

  <section id="takip">
    <h2><span class="no">11</span>Takip: yalnızca yeni konu ve yorumlar</h2>
    <p class="alt">Araştırma bir kerelik fotoğraftır; takip sürekli izlemedir. Sol menüde <b class="d">Takipler</b> → <b class="d">Yeni takip</b>.</p>
    <figure>{IMG:4_takip:Takipler}<figcaption>Her takip kartında kelimeler, kaynaklar ve son tarama zamanı görünür.</figcaption></figure>
    <ul>
      <li>Kelimeleri ve kaynakları araştırmadaki gibi seçin. Takipte kelimeler başlıkta, konu metninde ya da yorumda aranır: bir konunun başlığı uymasa da içine kelimeniz geçen yeni bir yorum gelirse o yorum alınır.</li>
      <li><b>İlk tarama</b> bir başlangıç noktası koyar (12 saat, 1 gün, 3 gün, 1 hafta ya da özel); daha eskisi alınmaz.</li>
      <li>Sonraki her tarama yalnızca <b>bir önceki taramadan bu yana</b> açılan konuları ve gelen yorumları ayrı bir dosyaya yazar; aynı içerik iki kez gelmez. Arada ne kadar zaman geçerse geçsin bir şey kaçmaz.</li>
      <li><b>En az yorum</b>: 0 = yeni konu hemen girer; 5 = konu 5 yoruma ulaşınca girer. Yoruma ulaşmayı bekleyen konu 30 gün, dosyaya girmiş konu yeni yorumlar için 60 gün izlenir.</li>
      <li><b>Tek konuyu izlemek:</b> kaynak olarak bir forum konusunun adresini verirseniz takip o konuya gelen yeni yorumları yazar. Kelime olarak <code>*</code> yazarsanız tüm yeni yorumlar, kelime yazarsanız yalnız kelimenin geçtiği yorumlar alınır.</li>
      <li>Takibin adını değiştirirseniz kaldığı nokta yeni ada taşınır; baştan başlamaz. Pasif yaptığınız takip “duraklatıldı” olarak görünür ve taranmaz.</li>
      <li><b class="d">Şimdi tara</b> ile istediğiniz an tararsınız; <b class="d">Hepsini şimdi tara</b> tüm takipleri. Yeni bir şey yoksa dosya oluşmaz.</li>
      <li>Takip dosyaları: <b>Raporlar → Takip dosyaları</b> sekmesi ve <code>Sonuçlar\Takip\&lt;takip adı&gt;\</code>.</li>
    </ul>
  </section>

  <section id="otomatik">
    <h2><span class="no">12</span>Otomatik takip: siz programı açmadan</h2>
    <p class="alt">Sol menüde <b class="d">Otomatik takip</b>. Sıklığı seçip <b class="d">Otomatik takibi aç</b>'a basın.</p>
    <figure>{IMG:5_otomatik:Otomatik takip}<figcaption>1, 3, 6, 12 saatte bir ya da günde bir.</figcaption></figure>
    <ul>
      <li>Windows Görev Zamanlayıcı'ya küçük bir görev eklenir; aktif takipler arka planda taranır (Windows 11'de ve Windows 10'un Ekim 2018 güncellemesi (1809) ve sonrasında pencere açılmadan; daha eski Windows 10'da program bunu fark eder ve tarama sürerken küçük bir pencere görünür). Paneli ya da programı kapatmanız bunu etkilemez.</li>
      <li>Bilgisayar açık ve Windows oturumunuz açıkken çalışır; ekranın kilitli olması sorun değil. Bilgisayar kapalıyken kaçan tarama, açılınca yapılır; aradaki hiçbir konu kaybolmaz.</li>
      <li>İlk tarama bir sonraki tam saatte yapılır. <b class="d">Şimdi bir kez dene</b> ile hemen deneyip sonucu görebilirsiniz. <b class="d">Kapat</b> görevi kaldırır; takipleriniz silinmez.</li>
      <li>Durum kartında sıklık, sonraki ve son tarama zamanı ve hangi takiplerin tarandığı yazar.</li>
    </ul>
  </section>

  <section id="ayarlar">
    <h2><span class="no">13</span>Ayarlar</h2>
    <p class="alt">Tüm araştırma ve takipler için geçerli ayarlar.</p>
    <figure>{IMG:7_ayarlar:Ayarlar}<figcaption>Kayıt yeri, gizlilik, büyük raporlar, yedek ve klasörler.</figcaption></figure>
    <ul>
      <li><b>Sonuçlar klasörü:</b> raporların kaydedileceği yer. “Sonuçlar” programın yanındaki klasördür; başka bir yer için tam yol yazın (ör. <code>D:\Araştırmalar</code>).</li>
      <li><b>Kullanıcı adlarını gizle:</b> açıkken raporda kullanıcı adları yerine “Kullanıcı 1, 2…” yazılır; kimin kime cevap verdiği yine anlaşılır. Kapatırsanız gerçek kullanıcı adları yazılır.</li>
      <li><b>Bölüm boyutu:</b> rapor bu kadar karakteri aşarsa <code>parcalar</code> klasörüne bölümlere ayrılmış hâli de yazılır (varsayılan 300.000 karakter).</li>
      <li><b class="d">Önceki ayarlara dön</b>: her kayıttan önce ayarların bir önceki hâli yedeklenir (tek kademe); yanlışlıkla silinen araştırma ya da takip, araya başka kayıt girmeden dönülürse geri gelir. Ayar dosyası bozulursa panel “Son çalışan ayarlara dön” düğmesini gösterir.</li>
      <li><b class="d">Program klasörü</b> ve <b class="d">Kayıt dosyaları</b> ilgili klasörü açar.</li>
    </ul>
  </section>

  <section id="klasor">
    <h2><span class="no">14</span>Klasörler ve dosyalar</h2>
    <pre>ArastirmaAraci\
├─ ArastirmaAraci.exe          programın kendisi
├─ _internal\                  programın parçası (dokunmayın)
├─ ayarlar.yaml                araştırma ve takipleriniz (panelden yönetilir; ilk açılışta oluşur)
├─ ayarlar.yedek.yaml          bir önceki hâli (Önceki ayarlara dön)
├─ BENİ OKU.txt · Kullanım Rehberi.html · Kullanım Rehberi.pdf
├─ Sonuçlar\                   RAPORLAR
│  ├─ &lt;araştırma adı&gt;\&lt;tarih_saat&gt;\
│  │   ├─ &lt;ad&gt;_&lt;tarih&gt;.md        yapay zekâ için tek dosya
│  │   ├─ &lt;ad&gt;_&lt;tarih&gt;.docx      Word
│  │   ├─ rapor.html               grafikli okuma görünümü
│  │   ├─ BENİ OKU.txt · ozet.json  dosyaların açıklaması · sayıların makinece okunur özeti
│  │   └─ parcalar\                dosya büyükse bölümlere ayrılmış hâli (&lt;ad&gt;_bolum01.md …)
│  └─ Takip\&lt;takip adı&gt;\         takip taramalarının dosyaları
├─ veri\
│  ├─ ham\&lt;araştırma adı&gt;\         her kaynağın son çalıştırmadaki ham verisi (NN_kaynak.json)
│  ├─ onbellek\                inen sayfalar (yeniden çalıştırma ve devam etme hızlı olsun diye)
│  ├─ takip\&lt;takip adı&gt;.json     her takibin kaldığı nokta
│  └─ kaynak_adlari.json       elle eklediğiniz bölümlerin adları (Kaynaklarım)
└─ kayitlar\calisma.log        çalışma günlüğü (sorun olursa bunu gönderin)</pre>
    <ul>
      <li><b>Asıl çıktı</b> <code>Sonuçlar</code> klasöründeki rapordur. <code>veri\ham</code> dosyaları yarıda kalan işi sürdürmek ve raporu yeniden üretmek içindir; her kaynak için bir dosya olur ve içinde yalnız o kaynaktan filtreyi geçen konular bulunur. Kaynakta konuyla ilgili konu azsa dosyası da az dolu olur.</li>
      <li><code>veri</code> klasörünü silerseniz hiçbir rapor kaybolmaz; ama önbellek, yarım işler, takiplerin kaldığı nokta (sonraki tarama yeni başlangıç noktası koyar) ve Kaynaklarım'daki bölüm adları da sıfırlanır.</li>
    </ul>
  </section>

  <section id="kaynaklar">
    <h2><span class="no">15</span>Hazır kaynaklar ({KAYNAK_SAYISI})</h2>
    <p class="alt">Formdaki kartların tam listesi. Global gruplar İngilizcedir. Listede olmayanlar “+ Listede olmayan kaynak ekle” ile eklenir.</p>
    <div class="tablo-kap">{KAYNAKLAR}</div>
  </section>

  <section id="sss">
    <h2><span class="no">16</span>Sık sorulan sorular</h2>
    <p class="alt">Test sırasında sorduğunuz her soru ve cevabı.</p>

    <details class="sss" open><summary>Reddit verisinin neredeyse tamamı arctic-shift servisinden geliyor; bu, programın amacı dışına çıkmak sayılmaz mı?</summary>
      <p>Hayır. Konuların <b>bulunması ve sıralaması</b> Reddit'in kendi herkese açık aramasından gelir: tek ifade aradığınızda sıra, Reddit'te aynı sıralamayla elle aradığınızdakiyle aynıdır (kelimesi yalnız konu metninde geçenler sona alınır); birden fazla ifade yazdığınızda hepsi tek birleşik aramada sorulur ve sıra o aramanınkidir. Arşivden tamamlanan konular Reddit'in sonuçlarından sonra gelir. Arctic Shift, Reddit'in herkese açık konu ve yorumlarının arşividir; içerik aynı Reddit içeriğidir. Reddit, giriş yapmadan yorum verisine erişimi kapattığı (403) için konuların içi ve yorumlar bu arşivden alınır. Reddit'in kendi araması sınırlı sayıda sonuç verdiği için, liste yetmezse arşivin başlık aramasıyla tamamlanır.</p>
      <p>Arşiv yoğunken “Reddit arşivi şu an çok yoğun; … bekleyip tekrar deniyoruz” yazar; program bekleyip yeniden dener. Arşiv uzun süre cevap vermezse “Reddit arşivi şu an yanıt vermiyor; bulunanlarla devam ediliyor” uyarısı çıkar: o çalıştırmada bazı konular eksik kalmıştır, bir süre sonra yeniden çalıştırın. Çok yeni (son birkaç saatlik) yorumlar arşive gecikmeli düşebilir.</p></details>

    <details class="sss" open><summary>Uzun cümle/soru kalıbıyla arayınca elle aramada çıkan sonuçlar gelmiyor. “teknik analiz” yazıp her şeyi mi çekmeliyim?</summary>
      <p>İkisinin ortası en iyisi: tek uzun cümle yerine 3–6 kısa ifade. Program uzun cümleden soru ve niyet kelimelerini (nasıl, hangi, önerisi, izlemeliyiz…) ayıklar ve asıl kelimelerin başlıkta geçmesini ister; “Teknik analiz için hangi kanalları izlemeliyiz” cümlesi r/Yatirim'de 30 konu getirdi. Elle aramada çıkıp programda çıkmayanların iki sebebi olur: (1) başlığında kelimeleriniz geçmeyen konular bilerek elenir (Reddit'in araması ilk sonuçlardan sonra ilgisiz konularla doldurur), (2) arşivin çöktüğü saatlerde liste eksik kalır. Ayrıntı ve örnek tablo <a href="#kelime">6. bölümde</a>.</p></details>

    <details class="sss" open><summary>Kısa ifade (“teknik analiz”) yazarsam alakasız konular da gelip yapay zekâda boşuna token harcamaz mıyım?</summary>
      <p>Kısa ifade “alakasız” konu getirmez: konunun başlığında “teknik” ve “analiz” birlikte geçmek zorundadır; geçmeyenler indirilmeden elenir (raporun Özet bölümünde kaçının hangi nedenle elendiği yazar). Getirdiği şey <b>geniş</b> konudur: teknik analizle ilgili her tartışma. Hedefi daraltmak için “teknik analiz kitap”, “teknik analiz kanal” gibi 2–3 kelimelik ifadeler, “En az yorum” 3–5, konuyla ilgili az sayıda kaynak ve kaynak başına 30 konu kullanın. Rapor sayfasındaki “~N bin token” göstergesi göndermeden önce boyutu gösterir.</p></details>

    <details class="sss" open><summary>Büyük-küçük harfe dikkat ediyor mu? Bağlamı nasıl algılıyor?</summary>
      <p>Büyük-küçük harf ve Türkçe harfler fark etmez (TEKNİK = teknik = teknik). Ekler tolere edilir (kanal → kanalları). Bağlam, <b>kelimelerin konu başlığında birlikte geçmesiyle</b> kurulur; Reddit ve Hacker News'te konu metninde aynı cümlede geçmesi de sayılır. Program anlam ya da duygu analizi yapmaz.</p></details>

    <details class="sss" open><summary>“Teknik analizle neden dalga geçiliyor”, “teknik analiz saçma mı” gibi duygusal bağlamı yakalayabiliyor mu? Sistem içinde “teknik analiz” geçen her şeyi körü körüne mi topluyor?</summary>
      <p>Bu tür konular toplanır: başlığında “teknik analiz” geçtiği için “Teknik analiz çöptür” (86 yorum), “Teknik analiz yalanı” (44 yorum), “Teknik Analiz yalan diyenler neye dayanıyo?” gibi konular raporlarda yer aldı. Program bunları <b>tonuna göre ayırmaz</b>; doğru konuları ve tüm yorumlarını eksiksiz, düzenli toplar. Konuların ve yorumların tonunu (alay, şüphe, öneri) ayırmak yapay zekâ adımının işidir; <a href="#yz">10. bölümde</a> bunun için hazır örnek istek var. Böyle bir konuyu özellikle istiyorsanız kelimesini de ekleyin: “teknik analiz yalan”, “teknik analiz saçma”.</p></details>

    <details class="sss" open><summary>“Teknik analiz kanal önerisi” yazınca 4 sonuç geldi, biri alakasızdı. Manuel aramadaki konular görünmedi.</summary>
      <p>O testteki günlükte arşiv servisi defalarca “şu an yanıt vermiyor” demiş; o saatte liste eksik kaldı. Ayrıca r/borsavefon gibi fon odaklı topluluklarda teknik analiz konusu azdır. Aynı aramayı arşiv sakinken ve “teknik analiz kanal”, “teknik analiz youtube” gibi ifadelerle tekrar çalıştırın; r/Yatirim, DonanımHaber · Finans Forumları (tümü) ve Technopat · Para ve Yatırım kartlarını ekleyin.</p></details>

    <details class="sss" open><summary>Ham veri dosyaları (veri\ham\…\00_r_Yatirim.json) neden az dolu? TEST-2'de neden tek dosya vardı?</summary>
      <p>Her kaynak için bir dosya olur ve içinde <b>yalnız o kaynaktan filtreyi geçen</b> konular bulunur. r/Finans, r/ekonomi gibi topluluklarda teknik analiz konusu az olduğu için dosyaları da az doludur; bu verinin gerçeğidir. Tek kaynak seçilmişse ya da yalnız bir kaynaktan konu geldiyse tek dosya görürsünüz. Ham dosyalar yarıda kalan işi sürdürmek içindir; asıl çıktı <code>Sonuçlar</code> klasöründeki rapordur. Daha dolu sonuç için konuya uygun kaynakları seçin (bu sürümde Türkçe finans ve eğitim için yeni kartlar var).</p></details>

    <details class="sss" open><summary>DonanımHaber'de “Finans Forumları” gibi ana kategori adresi “bölüm sayfası gibi görünmüyor” hatası veriyordu.</summary>
      <p>Düzeltildi. Kategori adresi verilince altındaki tüm bölümler (Finans Forumları için 18 bölüm) tek kaynakta taranır. Ayrıca hazır kart olarak eklendi: <b>DonanımHaber · Finans Forumları (tümü)</b>. Kategori adresi yalnız araştırmada kullanılır; takip için alt bölümün adresini verin.</p></details>

    <details class="sss" open><summary>Elle eklediğim forum bölümü seçim alanına otomatik eklenebilir mi? Her seferinde adresleri uzun uzun yazmam mı gerekecek?</summary>
      <p>Hayır, yazmanız gerekmez. Bir kez eklediğiniz bölüm ya da topluluk, formda en üstte <b>“Kaynaklarım”</b> grubunda kart olarak çıkar; adı ilk taramada bölümün sayfasından okunur. Ayrıca her araştırma kaydedilir: amacınıza göre ad verip (“TA eğitim kaynakları”) Araştırmalar sayfasından tek tıkla yeniden çalıştırırsınız, <b class="d">Düzenle</b> ile kelimeleri değiştirirsiniz.</p></details>

    <details class="sss" open><summary>Bir konunun adresini (ör. Türk Telekom dilekçe konusu) verirsem o konuyu çeker mi?</summary>
      <p>Evet, bu sürümde <b>yalnız o konuyu</b> çeker: konu adresini “Başka forum bölümü ya da konusu” alanına (ya da Genel bakış'taki Hızlı başlat kutusuna) yapıştırın. Konu tüm sayfalarıyla (en çok 500 sayfa) ve tüm yorumlarıyla alınır; konu sayısı, en az yorum ve tarih filtreleri uygulanmaz, kelime yazmanız da gerekmez. Bölümün geri kalanı taranmaz; süre konunun uzunluğuna bağlıdır (ör. Türk Telekom dilekçe konusu: 238 sayfa, 4.612 yorum, yaklaşık 27 dakika; günlükte her 10 sayfada ilerleme yazar). Aynı konuyu takibe de ekleyebilirsiniz: o konuya gelen yeni yorumlar ayrı dosyaya yazılır. DonanımHaber'deki haber yorumu konuları (adresi haber sitesine yönlenenler) de alınır.</p></details>

    <details class="sss" open><summary>Techolay gibi XenForo forumlarının bölümlerini eklemek mümkün mü?</summary>
      <p>Evet. Tarayıcıda bölümü açıp adresi yapıştırmanız yeterli (ör. <code>https://techolay.net/sosyal/bolum/egitim.184/</code>). Techolay'in misafire araması kapalı olduğu için program konu listesini tarar; başlık kelimeleri alanına “öneri, tavsiye, hangi” gibi kelimeler eklemek daha çok sonuç verir. Bu sürümde Techolay için yeni kartlar da var (Eğitim, ÖSYM Sınavları, Kariyer, Ekran Kartı, Güvenlik, Banka ve Kredi, Emlak).</p></details>

    <details class="sss" open><summary>Program neyi nasıl yapıyor? Normal aramayla örtüşüyor mu?</summary>
      <p><a href="#mantik">4. bölümde</a> adım adım anlatıldı. Kısaca: arama sitenin kendi aramasıdır (Reddit'te Reddit'in araması); tek ifadeyle aradığınızda ilk sonuçlar elle aradığınızla örtüşür, birden fazla ifadede birleşik aramanın sırası geçerlidir. Fark, programın başlığında kelimeleriniz geçmeyen konuları elemesi ve kalanların <b>tüm yorumlarını</b> tek dosyada toplamasıdır.</p></details>

    <details class="sss" open><summary>Araştırma çok uzun sürüyor; durdurabilir miyim? Elektrik kesilirse ne olur?</summary>
      <p>Etkinlik sayfasında <b class="d">Durdur</b>: toplananlarla rapor yazılır. Elektrik kesilirse ya da program kapanırsa toplananlar kaybolmaz; 24 saat içinde <b class="d">Devam et</b> ile kaldığı yerden sürer. Ayrıntı <a href="#calisma">7. bölümde</a>.</p></details>

    <details class="sss" open><summary>Bilgisayarım kapalıyken otomatik takip ne olur?</summary>
      <p>Kaçan tarama bilgisayar açılınca yapılır ve son taramadan bu yana gelen her şey alınır; aradaki konular kaybolmaz.</p></details>

    <details class="sss" open><summary>Program internete benim adıma bir şey gönderiyor mu? Hesabım gerekiyor mu?</summary>
      <p>Hayır. Yalnız herkese açık sayfalar okunur, hiçbir siteye giriş yapılmaz, hiçbir şey paylaşılmaz. Raporlar yalnızca sizin bilgisayarınızda durur.</p></details>
  </section>

  <section id="gunluk">
    <h2><span class="no">17</span>Günlükte görebileceğiniz mesajlar</h2>
    <p class="alt">Etkinlik sayfasında ve <code>kayitlar\calisma.log</code> dosyasında.</p>
    <div class="tablo-kap"><table class="tablo"><thead><tr><th>Mesaj</th><th>Anlamı</th><th>Ne yapmalı</th></tr></thead><tbody>
      <tr><td>… şu an çok yoğun; N sn bekleyip tekrar deniyoruz · … sunucusunda geçici bir sorun var</td><td>Site ya da arşiv o an yoğun ya da kısa süreli arızalı.</td><td>Hiçbir şey; program bekleyip yeniden dener.</td></tr>
      <tr><td>Reddit arşivi şu an yanıt vermiyor; bulunanlarla devam ediliyor</td><td>Arşiv birkaç denemede cevap vermedi; o ifade için liste eksik kalabilir.</td><td>Bir süre sonra araştırmayı yeniden çalıştırın.</td></tr>
      <tr><td>N konu bulundu (elenen: M konuyla ilgisiz, …) → K konu çekilecek</td><td>Sitenin aramasından gelen N konudan bazıları elendi; parantezde nedenleri yazar: konuyla ilgisiz (başlıkta kelimeleriniz yok), yorum sayısı az, tarih aralığı dışında, hariç kelime içeriyor, kaldırılmış ve yorumsuz.</td><td>Normal. Çok “ilgisiz” varsa ifadeleri kısaltın; çok “yorum sayısı az” varsa En az yorum'u düşürün.</td></tr>
      <tr><td>… erişilemedi</td><td>Kaynak bu çalıştırmada okunamadı (adres hatalı, site kapalı, internet yok). Nedeni yanında yazar.</td><td>Adresi kontrol edin ya da sonra tekrar deneyin. Diğer kaynaklar etkilenmez.</td></tr>
      <tr><td>… bir forum bölümü sayfası gibi görünmüyor</td><td>Yapıştırılan adres bölüm değil (ana sayfa, profil, arama sayfası…).</td><td>Forumda konuların listelendiği bölümü açıp onun adresini yapıştırın.</td></tr>
      <tr><td>… bu sayfaya erişime izin vermedi</td><td>Site sayfayı yalnız giriş yapanlara gösteriyor ya da otomatik erişimi kısıtlıyor.</td><td>Herkese açık başka bir bölüm seçin.</td></tr>
      <tr><td>… sayfası bulunamadı</td><td>Konu ya da bölüm silinmiş, taşınmış ya da adres yanlış yazılmış.</td><td>Adresi tarayıcıda açıp kontrol edin.</td></tr>
      <tr><td>… sitesine bağlanılamadı; internet bağlantınızı kontrol edin</td><td>İnternet yok.</td><td>Bağlantıyı kontrol edip yeniden çalıştırın; yarım kalan araştırma kaldığı yerden sürer.</td></tr>
      <tr><td>robots.txt bu adrese izin vermiyor</td><td>Site, bu bölümün otomatik okunmasını yasaklıyor.</td><td>Program kurala uyar; başka bir bölüm seçin.</td></tr>
      <tr><td>konu alınamadı, atlandı</td><td>Tek bir konu açılamadı (silinmiş, taşınmış).</td><td>Hiçbir şey; diğer konular sürer.</td></tr>
      <tr><td>önceki çalıştırmada alınan N konu yeniden indirilmeyecek</td><td>Yarıda kalan araştırma kaldığı yerden sürüyor.</td><td>Hiçbir şey.</td></tr>
      <tr><td>verilen adres bir konu; yalnız bu konu alınacak (tüm sayfaları)</td><td>Bölüm yerine tek konu adresi verdiniz.</td><td>Hiçbir şey; istediğiniz buysa doğru.</td></tr>
      <tr><td>uzun konu, N/M sayfa okundu</td><td>Çok sayfalı konunun ilerlemesi (her 10 sayfada bir).</td><td>Hiçbir şey; program çalışıyor.</td></tr>
      <tr><td>konu çok uzun, ilk M sayfa alındı</td><td>Konu sayfa sınırından uzun (bölüm taramasında 50, tek konuda 500 sayfa).</td><td>Konunun tamamı gerekiyorsa adresini tek başına verin.</td></tr>
      <tr><td>forum içi arama kullanılamıyor (…); bölüm listesi taranacak · forum aramasında sonuç yok; bölüm listesi taranacak</td><td>Forum misafire aramayı kapatmış ya da aramasında sonuç yok; program konu listesini sayfa sayfa tarar.</td><td>Hiçbir şey; biraz daha uzun sürer.</td></tr>
      <tr><td>Reddit araması şu an yanıt vermiyor; arşivle devam ediliyor</td><td>Reddit'in araması o an cevap vermedi; konular arşivin başlık aramasıyla bulunur.</td><td>Hiçbir şey; sıra elle aramadan farklı olabilir.</td></tr>
      <tr><td>aynı konunun tekrarı; yorumu çok olan tutuldu</td><td>Aynı konu iki kez paylaşılmış; yorumu çok olan alındı, kopya konu sayısına sayılmadı.</td><td>Hiçbir şey.</td></tr>
      <tr><td>durduruldu; henüz konu alınmamıştı</td><td>Hiç konu alınmadan Durdur'a basıldı; rapor yazılmadı.</td><td>Araştırmayı yeniden çalıştırın.</td></tr>
      <tr><td>son taramadan bu yana yeni içerik yok; dosya yazılmadı (takip)</td><td>Son taramadan bu yana yeni konu ya da yorum gelmedi.</td><td>Hiçbir şey.</td></tr>
      <tr><td>takibi şu anda başka bir pencerede ya da otomatik görevde çalışıyor; bu tarama atlandı</td><td>Aynı takibi otomatik takip o an tarıyordu.</td><td>Hiçbir şey; sonuç o taramanın dosyasındadır.</td></tr>
    </tbody></table></div>
  </section>

  <section id="sinir">
    <h2><span class="no">18</span>Bilinen sınırlar</h2>
    <ul>
      <li>Forumlarda yalnız <b>başlık</b> aranır: kelimeniz yalnız konunun içinde geçiyorsa o konu bulunmaz.</li>
      <li>Reddit'te birden fazla ifade tek birleşik aramada sorulur; kelimesi yalnız konu metninde geçen bazı konular kaçabilir. Arşivin yoğun olduğu saatlerde liste eksik kalabilir.</li>
      <li>Ek toleransı kabadır: hariç tutulan “altın” kelimesi “altında” geçen konuyu da eler.</li>
      <li>DonanımHaber'de “*” (tümü) aramasında sabit (sayfanın üstüne iğnelenmiş) konular da gelir. Bölüm taramasında bir konudan en çok 50 sayfa (~1.000 mesaj) okunur; daha uzun bir konunun tamamı için adresini tek başına verin (500 sayfaya kadar).</li>
      <li>DonanımHaber ve Techolay'de bölümün en yeni 30 liste sayfası (DonanımHaber'de ~1.800 konu) taranır; daha eski bir konu bu aralığın dışındaysa gelmez (tek konu adresiyle yine alınır).</li>
      <li>Reddit'te çok derin cevap dallarının bir kısmı tek seferde gelmeyebilir; raporda “+N cevap daha var” diye belirtilir.</li>
      <li>Panelin süre tahmini çoğunlukla gerçek süreden uzundur.</li>
      <li>Program anlam ya da duygu analizi yapmaz; bu, raporu verdiğiniz yapay zekâ aracının işidir.</li>
    </ul>
  </section>

  <section id="sorun">
    <h2><span class="no">19</span>Sorun olursa</h2>
    <ul>
      <li><b>Ayarlar</b> sayfasındaki <b class="d">Kayıt dosyaları</b> düğmesi bir klasör açar; içindeki <code>calisma.log</code> dosyasında ne olduğu ayrıntılı yazar.</li>
      <li>Bir kaydı yanlışlıkla sildiyseniz: <b>Ayarlar</b> › <b class="d">Önceki ayarlara dön</b>.</li>
      <li>Panel açılmadıysa ya da “Program kapalı” yazıyorsa <code>ArastirmaAraci.exe</code>'ye yeniden çift tıklayın.</li>
      <li>Tarayıcı paneli açmadıysa adres çubuğuna <code>http://127.0.0.1:8765</code> yazın (o adres doluysa program sırayla 8766, 8767… adreslerini kullanır).</li>
      <li>Antivirüs exe'yi engellerse “izin ver / güvenilir” olarak işaretleyin; paket Microsoft Defender ile taranmıştır.</li>
    </ul>
  </section>
  <footer>Forum ve Reddit Araştırma Aracı<br>Not: programda birkaç küçük sürpriz saklı 😉 Bulduklarınız Genel bakış'taki 🥚 sayacında birikir.</footer>
</div>
</body>
</html>
"""


def main() -> None:
    tablo, sayi = kaynaklar()
    metin = SAYFA.replace("{KAYNAKLAR}", tablo).replace("{KAYNAK_SAYISI}", str(sayi)).replace("{SURUM}", SURUM)
    metin = re.sub(r"\{IMG:([^:}]+):([^}]+)\}", lambda m: img(m.group(1), m.group(2)), metin)
    HEDEF.write_text(metin, encoding="utf-8")
    print(f"{HEDEF} ({HEDEF.stat().st_size / 1e6:.1f} MB, {sayi} kaynak)")
    tarayici = next((c for c in CHROME if Path(c).exists()), None) or shutil.which("chrome")
    if not tarayici:
        print("Chrome/Edge bulunamadı; PDF yazılmadı.")
        return
    subprocess.run([tarayici, "--headless=new", "--disable-gpu", "--no-pdf-header-footer", "--virtual-time-budget=8000",
                    f"--print-to-pdf={PDF}", HEDEF.resolve().as_uri()], check=True, capture_output=True, timeout=180)
    print(f"{PDF} ({PDF.stat().st_size / 1e6:.1f} MB)")


if __name__ == "__main__":
    main()
