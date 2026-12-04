"""Araştırma filtreleri (hariç kelime, en az yorum, tarih aralığı) ve sıralama — tüm kaynaklar için aynı.

Filtreler, konunun yorumları çekilmeden önce aday listesi üzerinde çalışır; elenen konu için siteye istek atılmaz.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

from rapidfuzz import fuzz

from .ayarlar import Arastirma
from .isle import kelime_deseni
from .model import Aday, tum_yorumlar

NEDEN = {"haric": "hariç kelime içeriyor", "min_yorum": "yorum sayısı az", "tarih": "tarih aralığı dışında",
         "alaka": "konuyla ilgisiz", "kaldirilmis": "kaldırılmış ve yorumsuz"}

# Reddit ve HN araması ilk alakalı sonuçlardan sonra listeyi gevşek eşleşmelerle doldurur; bu kaynaklarda
# aranan kelimeler başlıkta ya da konu metninde aranır (forumlarda bu kontrol baslik_puani ile zaten yapılıyor).
ALAKA_KAYNAKLARI = {"reddit", "hackernews"}
# Alaka kontrolünde sayılmayan soru/dolgu kelimeleri ("teknik analiz nasıl öğrenilir" → teknik, analiz, öğrenilir)
DOLGU = {"nasil", "ne", "neden", "nedir", "mi", "mu", "mı", "mü", "hangi", "hangisi", "icin", "ile", "ve", "veya",
         "bir", "en", "gibi", "da", "de", "ki", "bu", "su", "o", "cok", "daha", "var", "yok", "olan", "olarak",
         "how", "to", "the", "a", "an", "of", "in", "on", "for", "and", "or", "is", "are", "what", "which", "best",
         "with", "do", "does", "i", "my", "should"}
# Niyet/fiil kelimeleri ('önerisi', 'tavsiye', 'izlemeliyiz', 'öğrenebilirim', 'öğrenmek'): kullanıcı cümleyle arar,
# başlıklarda bu kelimeler nadiren geçer. "Teknik analiz için hangi kanalları izlemeliyiz" 133 konunun hepsini
# eliyordu. En az 2 asıl kelime kalıyorsa bunlar konuyu elemez, yalnız sıralamada (baslik_puani) öne alır.
NIYET_KOK = ("oner", "tavsiy", "izle", "takip", "yardim")
ONERI_KOK = ("oner", "tavsiy")
_FIIL = re.compile(r"\w{3,}(?:m[ae]l[i]\w*|[ae]bil\w*|[iu]yor\w*)|\w{4,}m[ae]k")


class TarihDisi(RuntimeError):
    """Konu açılınca gerçek tarihi aralığın dışında çıktı (listede tarih yalnızca tahmin edilebiliyordu)."""


def tarih_disi(ts: int, ar: Arastirma) -> bool:
    return bool(ts) and bool((ar.tarih_bas and ts < ar.tarih_bas) or (ar.tarih_son and ts > ar.tarih_son))


def kaldirilmis_bos(metin: str, yorum: int) -> bool:
    """Moderatörün kaldırdığı ya da yazarın sildiği, hiç yorumu olmayan Reddit paylaşımı: içinde okunacak bir şey
    yok. Aynı kişi başlığı tekrar tekrar paylaşınca r/Yatirim'de 50 konunun 3'ü bunlardı ('[removed]', 0 yorum)."""
    return (metin or "").strip() in ("[removed]", "[deleted]", "[ Removed by Reddit ]") and yorum == 0


def elenme_nedeni(a: Aday, ar: Arastirma, haric_deseni=None) -> str | None:
    if a.kaynak == "reddit" and kaldirilmis_bos(a.metin, a.yorum):
        return "kaldirilmis"
    if haric_deseni and haric_deseni.search(f"{a.baslik}\n{a.metin}"):
        return "haric"
    if ar.min_yorum and 0 <= a.yorum < ar.min_yorum:
        return "min_yorum"
    if tarih_disi(a.tarih, ar):
        return "tarih"
    # Başlık bilinmiyorsa (arşiv o an yanıt vermedi, başlık yerine id duruyor) konu elenmez
    if a.kaynak in ALAKA_KAYNAKLARI and a.baslik != a.id and not alakali(a.baslik, a.metin, ar.sorgular):
        return "alaka"
    return None


def uygula(adaylar: list[Aday], ar: Arastirma) -> tuple[list[Aday], Counter]:
    desen = kelime_deseni(ar.haric)
    kalan, elenen = [], Counter()
    for a in adaylar:
        neden = elenme_nedeni(a, ar, desen)
        if neden:
            elenen[neden] += 1
        else:
            kalan.append(a)
    return kalan, elenen


def sirala(adaylar: list, siralama: str) -> list:
    """Aday ya da Konu listesini araştırmanın sıralama seçimine göre dizer."""
    if siralama == "yorum":
        return sorted(adaylar, key=lambda a: (-_yorum(a), a.sira))
    if siralama == "tarih":
        return sorted(adaylar, key=lambda a: (-a.tarih, a.sira))
    return sorted(adaylar, key=lambda a: a.sira)


def _yorum(a) -> int:
    # Konu: raporda "Yorum: N" diye görünen, temizlikten sonra kalan sayı. yorum_sayisi arşivin konuyu kaydettiği
    # andan kalabilir (Reddit'te 88 görünüp 151 çıkan konu) → sıra çıktıdaki sayıyla çelişirdi.
    return a.yorum if isinstance(a, Aday) else sum(1 for _ in tum_yorumlar(a.yorumlar))


def birlestir(listeler: list[list[Aday]]) -> list[Aday]:
    """Birden fazla sorgunun sonuçlarını sırayla iç içe geçirerek birleştirir, aynı konuyu bir kez tutar.
    Her sorgunun 1. sonucu, sonra her sorgunun 2. sonucu… — böylece hiçbir sorgu diğerini bastırmaz."""
    gorulen: dict[str, Aday] = {}
    en_uzun = max((len(x) for x in listeler), default=0)
    for i in range(en_uzun):
        for liste in listeler:
            if i < len(liste) and liste[i].id not in gorulen:
                gorulen[liste[i].id] = liste[i]
    sonuc = list(gorulen.values())
    for i, a in enumerate(sonuc):
        a.sira = i
    return sonuc


def sadelestir(s: str) -> str:
    """Türkçe karakterleri ve büyük/küçük harfi eşitler: 'Önerisi' → 'onerisi'."""
    s = s.replace("ı", "i").replace("İ", "i").replace("I", "i").lower()
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def tokenler(s: str) -> list[str]:
    """Sadeleştirilmiş kelimeler. Bitişik harf + sayı ('8gb', '144hz', 'rtx4060') ayrıca parçalarıyla, ayrı yazılmış
    olanlar ('rtx 4060') ayrıca bitişik hâliyle de verilir: '8 GB VRAM' araması '8GB VRAM' başlığını kaçırıyordu."""
    ham = re.findall(r"\w+", sadelestir(s))
    out = []
    for i, t in enumerate(ham):
        out.append(t)
        parca = re.findall(r"\d+|[^\W\d]+", t)
        if len(parca) == 2:
            out += parca
        if i + 1 < len(ham) and (t.isdigit() != ham[i + 1].isdigit()) and (t + ham[i + 1]).isalnum() \
                and len(t + ham[i + 1]) <= 12:
            out.append(t + ham[i + 1])
    return out


# Türkçe çekim ekleri (sadeleştirilmiş): uzundan kısaya. Gövde iki tarafta da aynı kurala göre çıkarılır:
# 'kanalları' ↔ 'kanal', 'sistemleri' ↔ 'sistemi', 'talebi' ↔ 'talep', 'laptoplarda' ↔ 'laptop'
_EKLER = ("larindan", "lerinden", "larinda", "lerinde", "larini", "lerini", "larina", "lerine", "lariyla", "leriyle",
          "lardan", "lerden", "larda", "lerde", "lari", "leri", "lar", "ler", "sindan", "sinden", "sinda", "sinde",
          "sini", "sina", "sine", "siyla", "siyle", "nin", "nun", "dan", "den", "tan", "ten", "yla", "yle", "si", "su",
          "yi", "yu", "ya", "ye", "da", "de", "ta", "te", "in", "un", "i", "u", "a", "e")
_YUMUSAK = {"b": "p", "c": "c", "d": "t", "g": "k"}


def govde(kelime: str) -> str:
    """Kaba Türkçe gövde: çekim ekleri soyulur, yumuşamış son ünsüz sertleşir ('talebi' → 'talep',
    'kartları' → 'kart'). Gövde 3 harften kısa kalacaksa ek soyulmaz. Kısaltma ve sayılara dokunulmaz."""
    if isinstance(kelime, Kisaltma) or not kelime.isalpha():
        return kelime
    g, son_ek = kelime, ""
    for _ in range(2):
        for ek in _EKLER:
            if g.endswith(ek) and len(g) - len(ek) >= 3:
                g, son_ek = g[: -len(ek)], ek
                break
        else:
            break
    # Yumuşama yalnız i/u ile başlayan ek soyulduysa geri alınır ('talebi' → 'talep'); 'araba' → 'arab' 'Arap' olmasın
    if son_ek[:1] in ("i", "u") and son_ek and g[-1] in _YUMUSAK and g[-2] in "aeiou":
        g = g[:-1] + _YUMUSAK[g[-1]]
    return g


def _ek_gecerli(kalan: str) -> bool:
    """Kısa kelimeden sonra gelen kısım bir Türkçe ek olabilir mi: 'elma' + 'lı', 'altın' + 'ı' olur, 'elma' + 's'
    (elmas) olmaz."""
    # Türkçe ek o/ö ya da r, p, b, f, h, v, j, z ile başlamaz: 'kart' + 'on' (karton) ek değildir
    return not kalan or (kalan[0] in "aeiulsyndtcmkg" and (len(kalan) > 1 or kalan in "aeiumn"))


def _kok(kelime: str) -> str:
    """Kaba Türkçe kök: ekleri tolere etmek için uzun kelimenin sonu kırpılır ('önerisi' → 'oner')."""
    return kelime if len(kelime) <= 5 else kelime[: max(4, len(kelime) - 3)]


# Kısa kelimeye (fon, arz, etf, gpu) yalnızca bilinen ekler eklenebilir: 'fonlar', 'arza', 'etflerde', 'gpus'
# eşleşir; 'fonksiyon', 'ramazan' eşleşmez
_KISA_EK = r"(?:s|es|l[ae]r\w{0,4}|l[iu]\w{0,3}|[iu]\w{0,4}|[ae]\w{0,2}|[dt][ae]\w{0,2}|y\w{0,3}|n\w{0,3})?"


class Kisaltma(str):
    """Sorguda BÜYÜK harfle yazılmış kısa kelime (AI, GPU, ETF). Türkçede kısaltmaya ek kesme işaretiyle gelir
    ('AI'ın' → 'ai' + 'in'); bitişik Türkçe ek aranırsa İngilizce metinde 'ain't', 'aileron' de eşleşirdi."""


def _kelime_var(kelime: str, tokenler: list[str]) -> bool:
    if any(c.isdigit() for c in kelime):
        return kelime in tokenler       # model/sayı birebir: '4060' araması '4090'ı, '100' '1000'i almasın
    if len(kelime) <= 3:
        desen = re.compile(re.escape(kelime) + (r"(?:s|es)?" if isinstance(kelime, Kisaltma) else _KISA_EK))
        return any(desen.fullmatch(t) for t in tokenler)
    if kelime.startswith(ONERI_KOK):
        # 'laptop önerisi' ↔ 'Laptop tavsiyesi': istek kelimeleri birbirinin yerine geçer ('hangi' sayılmaz:
        # "…sorunu hangi program ile çözülür" bir öneri konusu değil)
        return any(t.startswith(ONERI_KOK) for t in tokenler)
    k = _kok(kelime)
    g = govde(kelime)
    # Ters yön: sorgu ünlü ekli, başlık eksiz olabilir ('krizi' ↔ 'kriz'); 'altın' ↔ 'altı' eşleşmesin diye yalnız
    # ünlüyle biten sorgu kelimesinde ve en çok 2 harf farkla
    ters = kelime[-1] in "aeiou"
    return any((t.startswith(k) and (len(kelime) > 5 or _ek_gecerli(t[len(k):])))
               or (ters and len(t) >= 4 and len(kelime) - len(t) <= 2 and kelime.startswith(t))
               or (len(g) >= 4 and govde(t) == g)
               for t in tokenler)


def arama_disi_temizle(sorgu: str) -> str:
    """Arama sözdizimini atar: '-oyun' ve 'NOT oyun' (hariç tutulan kelime), 'title:' gibi önekler."""
    s = re.sub(r"(?:^|\s)-\S+", " ", sorgu)
    s = re.sub(r"\bNOT\s+\S+", " ", s)
    return re.sub(r"\b\w+:", " ", s)


def anlamli_kelimeler(sorgu: str) -> list[str]:
    """Sorgunun aranacak kelimeleri: soru/dolgu kelimeleri ('nasıl', 'için'), '-hariç' parçaları, 'OR/AND' ve
    'title:' gibi önekler atılır. Geriye kelime kalmazsa sorgunun kendi kelimeleri aranır."""
    s = arama_disi_temizle(sorgu)
    kisa = {sadelestir(w) for w in re.findall(r"\w+", s) if w.isupper() and w.isascii() and 2 <= len(w) <= 3}
    tum = [Kisaltma(k) if k in kisa else k for k in re.findall(r"\w+", sadelestir(s))]
    # '8GB' yazılan sorgu '8 GB' başlığını da bulsun: bitişik sayı + birim parçalarıyla aranır
    ayrik = []
    for k in tum:
        m = re.fullmatch(r"(\d+)([a-z]{1,4})", k)
        ayrik += [m.group(1), m.group(2)] if m else [k]
    tum = ayrik
    return [k for k in tum if k not in DOLGU] or tum


def niyet_mi(kelime: str) -> bool:
    """Sadeleştirilmiş kelime arananın kendisi değil, ne istendiğini mi anlatıyor ('önerisi', 'izlemeliyiz')."""
    return kelime.startswith(NIYET_KOK) or bool(_FIIL.fullmatch(kelime))


def zorunlu(kelimeler: list[str]) -> list[str]:
    """Konunun ilgili sayılması için aranan kelimeler: niyet/fiil kelimeleri, geriye en az 2 kelime kalıyorsa düşer
    ('teknik analiz kitap önerisi' → teknik, analiz, kitap; 'laptop önerisi' olduğu gibi kalır)."""
    asil = list(dict.fromkeys(k for k in kelimeler if not niyet_mi(k)))
    return asil if len(asil) >= 2 else kelimeler


def _yeterli(kelimeler: list[str], tokenler: list[str]) -> bool:
    """Başlık eşleşmesi: 2 ya da daha az asıl kelimede hepsi, 3–4'te biri, 5 ve üstünde ikisi eksik olabilir
    ('öğrenilir' ↔ 'öğrenebilirim' gibi ek farkları için). 'Teknik ve temel analiz hoca önerisi YouTube' 5 asıl
    kelimeyle başlığın neredeyse cümlenin kendisi olmasını istiyordu: r/Yatirim'de 113 adaydan 2 konu kalıyordu."""
    kelimeler = zorunlu(kelimeler)
    n = sum(1 for k in kelimeler if _kelime_var(k, tokenler))
    m = len(kelimeler)
    return bool(kelimeler) and n >= (m if m <= 2 else m - 1 if m <= 4 else m - 2)


def baslik_puani(baslik: str, sorgular: list[str], ek_kelimeler: list[str] | None = None) -> int:
    """Forum başlığının araştırmayla ilgisi. 0 = ilgisiz. Bir sorgunun TÜM kelimeleri başlıkta geçiyorsa güçlü
    eşleşme; yalnızca ek kelimelerden (forum_kelimeleri) biri geçiyorsa zayıf eşleşme. '*' sorgusu her başlığı alır."""
    tokenler_ = tokenler(baslik)
    puan = 0
    for s in sorgular:
        if s.strip() == "*":
            puan = max(puan, 100)
            continue
        kelimeler = anlamli_kelimeler(s)
        if _yeterli(kelimeler, tokenler_):
            puan = max(puan, 200 + sum(1 for k in kelimeler if _kelime_var(k, tokenler_)))
    if not puan and ek_kelimeler:
        n = sum(1 for k in ek_kelimeler if _yeterli(anlamli_kelimeler(k), tokenler_))
        if n:
            puan = 50 + n
    if puan:      # aynı güçteki eşleşmeler arasında sorguya en çok benzeyen öne
        puan = puan * 100 + int(max(fuzz.token_set_ratio(sadelestir(s), " ".join(tokenler_)) for s in sorgular))
    return puan


def alakali(baslik: str, metin: str, sorgular: list[str]) -> bool:
    """Konu sorgulardan biriyle ilgili mi. Dolgu kelimeleri sayılmaz. Başlıkta: anlamlı kelime 2 ya da daha azsa
    hepsi, 3–4'te biri, 5 ve üstünde ikisi eksik geçebilir ('öğrenilir' ↔ 'öğrenebilirim' gibi ek farkları için). Konu
    metninde: hepsi birbirine yakın geçmeli (uzun metinde kelimelerin dağınık geçmesi konunun o konuda olduğunu
    göstermez)."""
    bt = tokenler(baslik)
    mt = tokenler(metin)
    for s in sorgular:
        if s.strip() == "*":
            return True
        kelimeler = anlamli_kelimeler(s)
        # Sorguda hariç tutulan kelime ('-oyun', 'NOT oyun') başlıkta geçiyorsa konu bu sorguya uymaz
        disari = re.findall(r"(?:^|\s)-(\w+)|\bNOT\s+(\w+)", s)
        if any(_kelime_var(sadelestir(a or b), bt) for a, b in disari):
            continue
        if not kelimeler or _yeterli(kelimeler, bt):
            return True
        if mt and _yakin(zorunlu(kelimeler), mt):
            return True
    return False


def baslikta(baslik: str, sorgular: list[str]) -> bool:
    """Sorgulardan biri başlıkta geçiyor mu (alaka sıralamasında başlık eşleşmeleri öne alınır)."""
    bt = tokenler(baslik)
    return any(s.strip() == "*" or _yeterli(anlamli_kelimeler(s), bt) for s in sorgular)


def _yakin(kelimeler: list[str], tokenler: list[str]) -> bool:
    """Kelimelerin hepsi metinde kısa bir pencere içinde (yaklaşık aynı cümlede) geçiyor mu."""
    pencere = max(8, 3 * len(kelimeler))
    if not all(_kelime_var(k, tokenler) for k in kelimeler):
        return False
    return any(all(_kelime_var(k, tokenler[i:i + pencere]) for k in kelimeler)
               for i in range(max(1, len(tokenler) - pencere + 1)))


def metin_eslesir(metin: str, sorgular: list[str]) -> bool:
    """Takip: bir yorumun metninde sorgulardan birinin TÜM kelimeleri geçiyor mu (Türkçe eklere toleranslı).
    '*' yorumlar için anlamsızdır (her yorumu alırdı); yok sayılır."""
    tk = tokenler(metin)
    for s in sorgular:
        kelimeler = zorunlu(anlamli_kelimeler(s)) if s.strip() != "*" else []
        if kelimeler and all(_kelime_var(k, tk) for k in kelimeler):
            return True
    return False


def ozet(elenen: Counter) -> str:
    return ", ".join(f"{n} {NEDEN[k]}" for k, n in elenen.items() if n)
