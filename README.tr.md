# Forum ve Reddit Araştırma Aracı

Reddit, Hacker News ve forumlardan (XenForo altyapılı forumlar: Techolay, Technopat, ShiftDelete vb.; ayrıca DonanımHaber) araştırma
kelimelerine uyan konuları bulur, her konunun içine girip tüm yorumları toplar, tekrarları ve çöpü ayıklar, sonucu
**tek dosyada** birleştirir. Çift tıklayınca tarayıcıda yerel bir **kontrol paneli** açılır: araştırma/takip ekleme
(form), çalıştırma ve canlı akış, rapor grafikleri, otomatik takip. Panel ayarları `ayarlar.yaml`'a yazar.

Her çalıştırma `Sonuçlar/<araştırma adı>/<tarih_saat>/` altına yazılır (eskiler silinmez):

- `<ad>_<tarih>.md` düz metin; analiz aracına verilecek dosya. Büyükse `parcalar/` altında bölümlere de ayrılır.
- `<ad>_<tarih>.docx` Word; içindekiler, yorum ağacı, kalın anahtar kelimeler
- `rapor.html` tek dosyalık görsel rapor; grafikler, aranabilir konu listesi
- `BENİ OKU.txt` klasördeki dosyaların açıklaması (takip klasörlerinde de bulunur)

**Takip modu** ayrıca kaynakları sürekli izler: her tarama yalnızca bir öncekinden bu yana gelen yeni konu ve
yorumları `Sonuçlar/Takip/<takip adı>/<ad>_takip_<tarih_saat>.md` dosyasına yazar (bkz. [Takip modu](#takip-modu)).

## Kurulum (geliştirme, Windows)

```powershell
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

## Çalıştırma

```powershell
.venv\Scripts\python arastirma_araci.py                      # panel (tarayıcıda açılır)
.venv\Scripts\python arastirma_araci.py --menu               # eski metin menüsü
.venv\Scripts\python arastirma_araci.py --hepsi              # tüm aktif araştırmalar
.venv\Scripts\python arastirma_araci.py --arastirma "Laptop" # adına göre (kısmi eşleşme olur)
.venv\Scripts\python arastirma_araci.py --rapor-yenile "Laptop"   # ağa çıkmadan son veriden raporu yeniden üret
.venv\Scripts\python arastirma_araci.py --ayar baska.yaml --hepsi --sessiz
.venv\Scripts\python arastirma_araci.py --takip                # tüm aktif takipler (ad da verilebilir)
.venv\Scripts\python arastirma_araci.py --takip --sessiz       # Görev Zamanlayıcı'nın çalıştırdığı hâl
```

Çıkış kodları: `0` tamam · `1` beklenmeyen hata ya da hiçbir araştırma raporu yazılamadı (hiçbir kaynağa
ulaşılamayan araştırma boş rapor yazmaz) · `2` ayar hatası · `4` bazı kaynaklara erişilemedi (takip; o kaynağın
durumu ilerlemez, sonraki taramada aynı aralık yeniden denenir) · `130` kullanıcı durdurdu.

Ağ hataları: bağlantı hiç kurulamazsa `BaglantiHatasi` (kaynak "erişilemedi"; araştırma ortasında koparsa alınan
konular korunur; bir site hiç bağlanamayınca küçük bir yoklama sayfasıyla internet mi, site mi ayrılır, internet
yoksa sonraki kaynaklar 2 denemede bırakır), site 5 denemede de "meşgul" derse `MesgulHatasi` (yalnızca o istek/konu atlanır). `ayarlar.yaml`
UTF-8 değilse (eski Not Defteri "ANSI") cp1254 olarak okunur.

Windows paketi (Python gerektirmeyen `ArastirmaAraci.exe` + zip):

```powershell
.venv\Scripts\pip install pyinstaller
.venv\Scripts\python araclar\paketle.py      # → dist\ArastirmaAraci\ ve dist\ArastirmaAraci.zip
```

`ayarlar.yaml` pakette ayrı dosya olarak yoktur: örnek exe'nin içine gömülür, ilk açılışta yoksa oluşturulur. Böylece
yeni sürüm eski klasörün üstüne açılınca kullanıcının ayarı ezilmez. Rehber görselleri panelden 1440×860 alınıp
`belgeler/gorseller/` altına konur; `python araclar\rehber_yap.py` `Kullanım Rehberi.html`'i (görseller gömülü, hazır
kaynak tablosu `panel.html`'deki `HAZIR`'dan) ve Chrome/Edge'in başsız yazdırmasıyla aynı içeriğin `.pdf`'ini üretir.

### Durdur ve kaldığı yerden devam

Her konu indirildikçe `veri/ham/<araştırma>/NN_<kaynak>.json` (durum `"yarim"`) ve küçük bir `veri/ham/<araştırma>.durum`
yazılır. Panelde Durdur (`/api/durdur`) o anki konu bitince keser, toplananla rapor yazar. Yarım araştırma 24 saat
içinde ve ayarları değişmeden çalıştırılırsa alınan konular yeniden indirilmez; ayar değiştiyse baştan yapılır.
Panel bunu Araştırmalar'da "Yarıda kaldı" rozeti, "Devam et" ve "Toplananlarla rapor" ile gösterir.

### Kaynaklar

Formdaki hazır kartlar `panel.html`'deki `HAZIR` dizisidir. Elle eklenen bölüm/topluluk formda "Kaynaklarım" kartı
olur; bölümün adı ilk taramada sayfasından okunup `veri/kaynak_adlari.json`'a yazılır. DonanımHaber kategori adresi
(ör. `finans-forumlari--f2605`) araştırmada tüm alt bölümleri tek kaynakta tarar; takipte kabul edilmez.
Forum KONU adresi (DH `…--<id>`, XenForo `data-template="thread_view…"` sayfası) yalnız o konuyu alır: araştırmada tüm sayfaları
(`TEK_KONU_SAYFA` = 500) filtresiz, takipte o konunun yeni yorumları. Kelimesiz ve yalnız konu adresli kayıt `*` sayılır.

Ortam değişkeni, anahtar ya da hesap gerekmez; yalnızca herkese açık sayfalar okunur.

## Panel

`arastirma/panel.py` (standart kütüphane `ThreadingHTTPServer`, yalnızca `127.0.0.1:8765-8775`) + tek dosya
`panel.html` (harici kaynak yok, çevrimdışı çalışır). Açılınca tarayıcıyı açar ve konsoldan ayrılır (`FreeConsole`):
siyah pencere kapanır. Panel sekmesinden 3 dakika istek gelmezse ve iş sürmüyorsa kendini kapatır. İkinci çift tıklama
çalışan örneğe yönlendirir. Host/Origin denetlenir; dosya açma/indirme yalnızca sonuç klasörlerinin içindir. Ayar
kaydı önce geçici dosyaya yazılıp `ayarlar.yukle` ile doğrulanır, sonra yerine konur (önceki hâl
`ayarlar.yedek.yaml`). Her rapor klasörüne grafikler için `ozet.json` yazılır. Her sayfanın kendi tanıtım turu var
(`TURLAR`): sayfaya ilk gelişte bir kez kendiliğinden açılır, "?" bulunulan sayfanınkini açar; hedefi sayfada olmayan
adım atlanır. Görülenler `localStorage`'da (`tur` = genel bakış, `tur:<sayfa>`), `tur_oto=0` kendiliğinden açılmayı
kapatır; tarayıcı testlerinde `tur_oto=0` yazın, yoksa tur katmanı tıklamaları kapatır. Logoya art arda 5 tık ve
↑↑↓↓←→←→BA iki küçük sürpriz açar (veriye dokunmaz).

## Ayarlar: `ayarlar.yaml`

| Alan | Anlamı |
|---|---|
| `genel.cikti_klasoru` | Sonuç klasörü (göreli ise programın klasörüne göre) |
| `genel.kullanici_maskele` | `true`: kullanıcı adları "Kullanıcı 1, 2…" (anmalar, alıntılar dahil) |
| `genel.parca_karakter` | `.md` bölüm başına en fazla karakter |
| `genel.konu_sayfa_siniri` | Forum konusunda okunacak en fazla sayfa (varsayılan 50) |
| `arastirmalar[].sorgular` | Arama kelimeleri; her biri ayrı aranır, sonuçlar birleşir. `"*"` = forum bölümündeki tüm konular |
| `arastirmalar[].kaynaklar.reddit` / `.forumlar` / `.hackernews` | Subreddit adları / forum BÖLÜM adresleri / `true` |
| `konu_sayisi`, `haric`, `min_yorum`, `tarih`, `siralama` | Kaynak başına konu; hariç kelimeler; en az yorum; `son 6 ay` ya da `01.01.2025 - 30.06.2025`; `alaka`/`yorum`/`tarih` |
| `forum_kelimeleri`, `liste_sayfasi`, `vurgula` | Liste taramasında ek başlık kelimeleri; taranacak en fazla liste sayfası; çıktıda kalın yazılacak kelimeler |
| `ag.*` | İleri ayar: `reddit_bekleme_sn`, `arsiv_bekleme_sn`, `forum_bekleme_sn`, `hn_bekleme_sn`, `user_agent` |

Yanlış yazılmış ayar adı, sekme karakteri, bozuk tarih vb. satır numarasıyla Türkçe hata verir.

**DonanımHaber** site içi aramaya izin vermez: bölüm listesi taranır, konu başlıkta `sorgular` ya da
`forum_kelimeleri` geçiyorsa alınır. Konu açılış tarihi listede yoktur; konu numarasından tahmin edilir.

## Takip modu

`takipler[]` alanları araştırmalarla aynıdır (`sorgular`, `kaynaklar`, `haric`, `min_yorum`, `forum_kelimeleri`,
`liste_sayfasi`, varsayılan 200); ek olarak `baslangic` (ilk taramada ne kadar geriye bakılacağı, varsayılan
`son 1 gün`) ve `klasor` (çıktı klasörü).

- **Kayıt türleri:** *yeni konu* (kelime başlıkta/metinde, başlangıç noktasından sonra açılmış; tüm yorumlarıyla),
  *takipteki konuya yeni yorum* (daha önce dosyaya girmiş konu), *kelime geçen yorum* (başka konuda). `min_yorum`
  verilirse konu o sayıya ulaştığı taramada bir kez girer. En çok yorumlu kayıt üstte.
- **Durum:** `veri/takip/<takip adı>.json`, kaynak başına (imleç, görülen id'ler, konuların durumu). Yalnızca `.md`
  yazıldıktan sonra kaydedilir; hata veren kaynağın durumu ilerlemez. **Sıfırlamak için bu dosya silinir.**
- **Kilit:** `veri/takip/<takip adı>.kilit` işletim sistemi kilidi; aynı takip iki pencerede/görevde aynı anda
  çalışmaz. Süreç ölünce kilit düşer, dosyanın kalması normaldir.
- Reddit: Arctic Shift `posts/search` + `comments/search` (imleçten 6 sa örtüşmeyle, id ile eleme). Forum: liste
  son mesaja göre (XenForo alt bölümleri dahil), yeni mesajlar konunun son sayfasından geriye okunur.
- Hacker News: Algolia `search_by_date` (story / comment / `story_<id>` etiketleri, 30 dk örtüşme). Algolia yorum
  puanı vermez → HN yorumlarında puan yazılmaz, sıra kronolojiktir.
- Takip taraması önbellek kullanmaz.

**Otomatik çalışma:** panelde *Otomatik takip* (menüde `Z`) Görev Zamanlayıcı'ya `ArastirmaAraci Takip` görevini XML ile kurar
(`schtasks /create /xml`): 1/3/6/12/24 saatte bir, `StartWhenAvailable` (kaçırılan çalışma açılışta yapılır), yalnızca
oturum açıkken (`InteractiveToken`, yönetici izni gerekmez), pilde de çalışır, 2 saat süre sınırı. Eylem
`conhost.exe --headless "<exe>" --takip --sessiz` → pencere açılmaz (Windows 10 1809 / derleme 17763 öncesinde
doğrudan exe). Menü görevin başka klasördeki exe'yi gösterdiğini (klasör taşınmış) algılar. `D` görevi hemen
çalıştırır ve `--takip`'in `veri/otomatik_calisma.json`'a yazdığı izden (başladı/bitti/çıkış kodu) sonucu söyler;
90 sn içinde başlamazsa `veri/gorev_pencereli` işaretini koyup görevi pencereli yeniden kurar ve bir kez daha dener.

## Klasör yapısı

```
arastirma_araci.py     giriş: panel / menü + komut satırı, kayıt dosyası (kayitlar/calisma.log)
ayarlar.yaml           araştırmalar
arastirma/
  ayarlar.py           ayar okuma ve doğrulama
  calistir.py          araştırma hattı: aday bul → filtrele → sırala → konuları çek → rapor
  filtre.py            ortak filtreler, sıralama, sorgu birleştirme, başlık eşleştirme
  ag.py / robots.py    nazik HTTP istemcisi (önbellek süresi, bekleme, geri çekilme) / robots.txt eşleştirici
  panel.py / panel.html  yerel kontrol paneli (sunucu + tek sayfa arayüz)
  ozet.py              rapor klasörüne panel grafikleri için ozet.json
  reddit.py            Reddit araması + Arctic Shift arşivi
  hackernews.py        Hacker News (hn.algolia.com resmî arama servisi)
  xenforo.py           genel XenForo toplayıcısı (forum içi arama ya da bölüm listesi)
  donanimhaber.py      DonanımHaber toplayıcısı (bölüm listesi, tarih düzeltme, alıntı/anma ayrıştırma)
  isle.py              temizlik, tekrar eleme, maskeleme, istatistik
  bol.py               büyük .md'yi bölümlere ayırma
  cikti_md.py / cikti_docx.py / cikti_html.py, sablon_rapor.html
  takip.py / cikti_takip.py   takip modu: durum, kilit, kaynak taraması / takip .md çıktısı
  zamanlayici.py       Görev Zamanlayıcı kur/kaldır/durum (schtasks + XML)
  beni_oku.py          çıktı klasörlerine konan BENİ OKU.txt
  yollar.py            .exe ve geliştirme ortamında aynı çalışan dosya yolları
araclar/paketle.py     Windows paketi
araclar/rehber_yap.py  Kullanım Rehberi .html + .pdf üretimi (belgeler/gorseller/*.png gömülür)
araclar/ekran_goruntusu.py  rapor.html / Word ekran görüntüsü (geliştirme aracı)
belgeler/                pakete giren BENİ OKU.txt ve Kullanım Rehberi .html/.pdf (görseller gömülü)
veri/                  önbellek ve ham veri (depoya girmez)
Sonuçlar/, kayitlar/   çıktılar ve kayıtlar (depoya girmez)
```

## Tuzaklar

- Reddit girişsiz: `.json` uçları 403; `search.rss` IP başına ~1 istek/dakika → tüm sorgular tek aramada `(a) OR (b)` (subreddit başına 1 istek; sonuçlar yerelde sorgulara ayrılıp iç içe dizilir). Parantezli grup TÜM kelimeleri ister, düz arama çoğunu → `(halka arz katılım)` 0, `halka arz katılım` 16 sonuç: 3+ kelimeli sorguyu bir kelimesi eksik alt gruplara aç. Büyük subreddit'te birleşik liste sınıra dayanınca tek sorgu listeyi doldurur → payı az kalan sorgu tek başına aranır, konu ve yorumlar Arctic Shift'ten. Parantezli grup ek farkını bulmaz ('analizi' ↔ 'Analiz'), kalanı arşivin kısa ifade araması getirir; arşiv aralıklı 422/429 verip saniyeler sonra açılır → iki hatada bırakma, yalnız süre sınırı durdursun. Arşiv çok kelimeli `title=` aramasında tırnaksız 422 "Timeout" döner, yük altında 200 + `{"error": ...}` da dönebilir → tırnakla ara, bu cevapları önbelleğe yazma. Arşivin `num_comments`'i konunun arşive girdiği andan kalır (88 görünür, 151 çıkar) → raporda "yorum" sırasını toplanan yorum sayısıyla ver. Reddit (ve HN) araması ilk ~10 alakalı sonuçtan sonra listeyi kelimeyle ilgisiz konularla doldurur → adaylar `filtre.alakali` kapısından geçer (başlıkta esnek, konu metninde tüm kelimeler birbirine yakın). Kısa kelimeye Türkçe ek toleransı İngilizce metinde yanlış eşleşir ('AI' → ain't, air; 'fon' → fonksiyon) → yalnız bilinen ekler, BÜYÜK harfli kısaltmaya yalnız çoğul; aynı kural vurgu/hariç deseninde de.
- Her forumun robots.txt'si farklı (Techolay aramayı, Technopat `?order=`'ı, DonanımHaber Kariyer bölümünü yasaklıyor; tarayıcıda sayfa açılır) → yeni hazır kartı `toplayicilar(...)[0].adaylar` + `konu_cek` ile yokla, açılması yetmez; Python'un `robotparser`'ı yol ortasındaki `*`'ı desteklemez → `robots.py` kullan. Bot doğrulaması **200** koduyla da gelir ("Just a moment") → `ag.py` engel sayar, önbelleğe yazmaz. XenForo konu sayfasındaki "Benzer konular" da `.structItem` taşır → konu/bölüm ayrımını `<html data-template>`'ten yap (`thread_view` ve `thread_view_type_article/question…`; makale tipinde ilk mesaj `message--article`). Bozuk konuda site 200 + `data-template="error"` döner → konu sanma, atla.
- DonanımHaber listesi başka ayın aynı günündeki mesajı "Bugün; …" diye gösterir ve sabit konular (`Sabit Konu:` önekli) sıranın dışında en üsttedir → liste zamanına güvenme: `sira_duzelt` ile düzelt, yeniliğe mesajın kendi zamanıyla karar ver. Dev konuların bazı sayfaları sunucuda bozuk, herkese sonsuz zaman aşımı verir (site açıkken) → "bağlantı koptu" sanıp kaynağı bırakma: `ag.py` kopmada robots.txt'yi yoklar, site açıksa `SayfaYanitsiz` ile o sayfa sonda bir kez daha denenir (her turda tek istek: 2 × 30 sn beklemek kalıcı bozuk sayfaya +1 dk ekler) (soğuk sayfa ilk istekte 3 dk, ikincide 5 sn), yine açılmazsa yalnız o sayfa atlanır. ASP.NET oturum çerezi istekleri sunucuda sırayla kilitler → DH istemcisi çerez saklamaz.
- `.exe`: "Failed to load Python DLL …\_internal\python313.dll" = exe zip'in içinden ya da klasöründen ayrılarak çalıştırılmış → zip'i "Tümünü ayıkla" ile çıkar. Klasör yolu ~170 karakteri aşarsa DLL'ler yüklenemez ("Dosya adı veya uzantısı çok uzun") → program uyarır, kısa bir klasöre taşı.
- Kullanıcı anmaları (`a.username`, `[USER=…]`) alıntılar ayrılmadan **önce** işaretlenmeli → yoksa alıntı içindeki isimler maskelenmeden kalır. Yazarsız XenForo alıntısı başka siteden yapıştırılmış metindir → ayırma, metne kat (yoksa konu metni "Full Story:" kalır); `.js-unfurl` kartını silme, `data-url`'ini yaz (link kaybolur).
