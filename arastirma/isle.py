"""Toplanan ham veriyi rapora hazırlar: temizlik, tekrar eleme, sıralama, maskeleme, istatistik."""
from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from rapidfuzz import fuzz

from .bicim import kisalt
from .model import Konu, Yorum, konu_from, tum_yorumlar

SILINMIS = {"[deleted]", "[removed]", "[silindi]", ""}
BOTLAR = {"automoderator", "visualmod", "remindmebot", "savevideo", "repostsleuthbot"}
BOT_IMZA = re.compile(r"i am a bot|this action was performed automatically|ben bir botum", re.I)
BOT_TETIK = re.compile(r"^\s*!?\s*remind\s*me\b.{0,80}$", re.I | re.S)   # "!RemindMe 2 weeks" gibi tek satırlık çağrılar
EPOSTA = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
TELEFON = re.compile(r"(?<!\d)(?:\+?90[\s-]?)?0?5\d{2}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}(?!\d)")
TR_KUCUK = str.maketrans("Iİ", "ıi")
RAKAM = re.compile(r"\d+")
XML_DISI = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f￾￿\ud800-\udfff]")
ADRES = re.compile(r"((?:https?://|www\.)[^\s<>\"'()\[\]]+)")
REDDIT_PROFIL = re.compile(r"(reddit\.com/(?:u|user)/)[\w-]+", re.I)


# Kısa kelimeye (fon, arz, etf) eklenebilecek Türkçe ekler; ham metin için (büyük harf ve ı/ü dahil)
KISA_EK = r"(?i:s|es|l[ae]r\w{0,4}|l[iuıüİ]\w{0,3}|[iuıüİ]\w{0,4}|[ae]\w{0,2}|[dt][ae]\w{0,2}|y\w{0,3}|n\w{0,3})?"


def kucuk(s: str) -> str:
    return s.translate(TR_KUCUK).lower()


def kelime_deseni(kelimeler: list[str]) -> re.Pattern | None:
    """Türkçe büyük/küçük harf duyarsız, kelime başından eşleşen ve eki de kapsayan desen."""
    if not kelimeler:
        return None
    # i/ı/I/İ birbirine denk: İngilizce "BITCOIN" de, Türkçe "IŞIK" da, büyük I ile yazılan "Intel" de yakalanır
    harf = {"i": "[iıIİ]", "ı": "[iıIİ]", "ş": "[şŞ]", "ğ": "[ğĞ]", "ü": "[üÜ]", "ö": "[öÖ]", "ç": "[çÇ]"}
    parcalar = []
    for k in sorted(set(kelimeler), key=len, reverse=True):
        p = "".join(harf.get(c, f"[{re.escape(c)}{re.escape(c.upper())}]" if c.isalpha() else re.escape(c))
                    for c in kucuk(k))
        k = k.strip()
        if len(k) <= 3 and k.isalnum():
            # Kısa kelimeye her ek eklenirse 'fon' → 'fonksiyon', 'AI' → 'air' de eşleşir (filtre.py ile aynı kural):
            # BÜYÜK harfli kısaltmaya yalnız çoğul eki, diğerlerine bilinen Türkçe ekler
            ek = r"(?:[sS]|[eE][sS])?" if k.isupper() and k.isascii() else KISA_EK
            p += ek + r"(?!\w)"
        else:
            p += r"\w*"
        parcalar.append(p)
    return re.compile(r"(?<![\w])(?:" + "|".join(parcalar) + ")")


@dataclass
class Istatistik:
    konu: int = 0
    yorum: int = 0
    tekrar_konu: int = 0
    tekrar_yorum: int = 0
    silinen: int = 0
    bot: int = 0
    eksik_yorum: int = 0
    kaynak: dict = field(default_factory=dict)       # ad → {konu, yorum, durum, sorgu}


class Maskeleyici:
    def __init__(self, acik: bool):
        self.acik = acik
        self.tablo: dict[str, str] = {}
        self.orijinal: set[str] = set()

    def ad(self, isim: str) -> str:
        if not isim:
            return ""
        if not self.acik or isim in SILINMIS:
            return isim
        anahtar = kucuk(isim)
        self.orijinal.add(isim)
        if anahtar not in self.tablo:
            self.tablo[anahtar] = f"Kullanıcı {len(self.tablo) + 1}"
        return self.tablo[anahtar]

    def metin(self, s: str) -> str:
        s = re.sub(r"⟦@(.+?)⟧", lambda m: "@" + self.ad(m.group(1)), s)
        # Linklerin içi maskelenmez: youtube.com/@Kanal bir kişi anması değil, paylaşılan kanalın adresidir (ve
        # telefon deseni video kimliğini bozardı). Yalnız Reddit profil linkindeki kullanıcı adı gizlenir.
        parcalar = ADRES.split(s)
        for i in range(0, len(parcalar), 2):
            parcalar[i] = self._duz_metin(parcalar[i])
        if self.acik:
            for i in range(1, len(parcalar), 2):
                parcalar[i] = REDDIT_PROFIL.sub(r"\1gizli", parcalar[i])
        return "".join(parcalar)

    def _duz_metin(self, s: str) -> str:
        s = EPOSTA.sub(lambda m: m.group(0)[0] + "***@***", s)
        s = TELEFON.sub("05** *** ** **", s)
        if self.acik and self.orijinal:
            # Elle yazılmış "@Ad Soyad" anmaları: bilinen adlar, uzundan kısaya
            if not hasattr(self, "_anma_re") or self._anma_n != len(self.orijinal):
                adlar = sorted(self.orijinal, key=len, reverse=True)
                self._anma_re = re.compile(r"@(" + "|".join(re.escape(a) for a in adlar) + r")(?![\w])", re.I)
                # '@'siz yazılmış ad ("eesz1 haklı", "AhtiYabgu'ya"): yalnız rakam/alt çizgi içeren ya da ortasında
                # büyük harf olanlar — 'borsa' gibi adlar sıradan kelime olabilir, onları maskelemek metni bozar
                ozel = [a for a in adlar if len(a) >= 4 and re.search(r"[^\W\d_]", a)
                        and re.search(r"[\d_]|[a-zçğıöşü][A-ZÇĞİÖŞÜ]", a)]
                self._cip_re = (re.compile(r"(?<![\w@/])(" + "|".join(re.escape(a) for a in ozel) + r")(?![\w])", re.I)
                                if ozel else None)
                self._anma_n = len(self.orijinal)
            s = self._anma_re.sub(lambda m: "@" + self.ad(m.group(1)), s)
            if self._cip_re:
                s = self._cip_re.sub(lambda m: self.ad(m.group(1)), s)
        if self.acik:
            # Kalan tüm @ad ve u/ad anmaları (verideki kişi olmasa da) maskelenir; e-posta zaten yıldızlı
            s = re.sub(r"(?:(?<![\w])@|\bu/)(?!Kullanıcı \d)(\w[\w.-]+)",
                       lambda m: "@" + self.ad(m.group(1).rstrip(".")), s)
        return s


def _xml_temizle(nesne) -> None:
    """Word belgesinin (XML) kabul etmediği kontrol karakterlerini ve eşsiz surrogate'leri metinlerden atar. Sitede
    görünmeyen tek bir '\\x0b' raporun tamamını düşürüyordu."""
    for alan in ("baslik", "metin", "yazar"):
        if isinstance(getattr(nesne, alan, None), str):
            setattr(nesne, alan, XML_DISI.sub("", getattr(nesne, alan)))
    for a in getattr(nesne, "alintilar", []):
        _xml_temizle(a)
    for y in getattr(nesne, "yorumlar", None) or getattr(nesne, "cocuklar", None) or []:
        _xml_temizle(y)


def _norm(s: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", kucuk(s)).split())


def bot_mu(y: Yorum) -> bool:
    return bool(kucuk(y.yazar) in BOTLAR or kucuk(y.yazar).endswith("bot") or BOT_IMZA.search(y.metin or "")
                or BOT_TETIK.match(y.metin or ""))


def _temizle_yorumlar(yorumlar: list[Yorum], ist: Istatistik, gorulen: set[str]) -> list[Yorum]:
    sonuc = []
    for y in yorumlar:
        y.cocuklar = _temizle_yorumlar(y.cocuklar, ist, gorulen)
        if bot_mu(y):
            ist.bot += 1
            sonuc.extend(y.cocuklar)
            continue
        if (y.metin or "").strip() in SILINMIS:
            ist.silinen += 1
            if y.cocuklar:   # cevapları kaybolmasın: yer tutucu bırak
                y.metin, y.yazar = "_(silinmiş yorum)_", "—"
                sonuc.append(y)
            continue
        anahtar = _norm(y.metin)
        if len(anahtar) > 25 and anahtar in gorulen:      # aynı metnin ikinci kopyası
            ist.tekrar_yorum += 1
            sonuc.extend(y.cocuklar)
            continue
        gorulen.add(anahtar)
        sonuc.append(y)
    return sonuc


def _sirala(yorumlar: list[Yorum]) -> None:
    yorumlar.sort(key=lambda y: (-y.puan, y.tarih))
    for y in yorumlar:
        _sirala(y.cocuklar)


def yukle(veri_klasoru: Path) -> tuple[list[Konu], list[dict]]:
    konular, kaynaklar = [], []
    for f in sorted(veri_klasoru.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        kaynaklar.append(d)
        konular += [konu_from(k) for k in d["konular"]]
    return konular, kaynaklar


def kopya_konu(k: Konu, s: Konu, esik: int = 90) -> bool:
    """Konu tekrarı: aynı kaynak + çok benzer başlık + çok benzer ilk mesaj (HN'de aynı haberin iki kez
    paylaşılması gibi). İlk mesajı çok kısa ya da boş olan konular ve başlıktaki sayıları farklı olanlar
    ('Daily Thread 01 Ekim' / '02 Ekim') ayrı konudur: boş metinlerin benzerliği %100 çıkar, yorumları düşerdi."""
    km = _norm(k.metin)[:500]
    return (k.kaynak_ad == s.kaynak_ad and len(km) >= 40 and RAKAM.findall(k.baslik) == RAKAM.findall(s.baslik)
            and fuzz.ratio(_norm(k.baslik), _norm(s.baslik)) >= esik
            and fuzz.ratio(km, _norm(s.metin)[:500]) >= esik)


def isle(konular: list[Konu], kaynaklar: list[dict], ay, ar) -> dict:
    """ay: Ayarlar, ar: Arastirma (döngüsel içe aktarma olmasın diye tip yazılmadı)."""
    from .filtre import sirala as arastirma_sirasi
    ist = Istatistik()
    mask = Maskeleyici(ay.kullanici_maskele)
    esik = ay.benzer_baslik_esigi
    vurgu = ar.vurgu_kelimeleri
    sira = {d["kaynak"]["ad"]: d.get("sira", i) for i, d in enumerate(kaynaklar)}

    def kopya(k: Konu, s: Konu) -> bool:
        return kopya_konu(k, s, esik)

    for k in konular:
        _xml_temizle(k)

    secilen: list[Konu] = []
    for k in sorted(konular, key=lambda k: -k.yorum_sayisi):
        tekrar = any(
            (k.kaynak == s.kaynak and k.id == s.id and urlparse(k.url).netloc == urlparse(s.url).netloc) or kopya(k, s)
            for s in secilen)
        if tekrar:
            ist.tekrar_konu += 1
        else:
            secilen.append(k)

    # 2) Yorum temizliği + sıralama + maskeleme
    for k in secilen:
        k.anahtar_kelimeler = vurgu
        k.yorumlar = _temizle_yorumlar(k.yorumlar, ist, {_norm(k.metin)})
        _sirala(k.yorumlar)
        ist.eksik_yorum += k.eksik_yorum + sum(y.eksik_cevap for _, y in tum_yorumlar(k.yorumlar))

    # Kaynak sırası korunur; kaynağın içinde araştırmanın sıralama seçimi (alaka / yorum / tarih) geçerlidir
    secilen = arastirma_sirasi(secilen, ar.siralama)
    secilen.sort(key=lambda k: sira.get(k.kaynak_ad, 99))
    for k in secilen:                     # önce tüm isimler numaralansın (aynı kişi = aynı numara)
        k.yazar = mask.ad(k.yazar)
        for a in k.alintilar:
            a.yazar = mask.ad(a.yazar)
        for _, y in tum_yorumlar(k.yorumlar):
            if y.yazar != "—":
                y.yazar = mask.ad(y.yazar)
            for a in y.alintilar:
                a.yazar = mask.ad(a.yazar)
    for k in secilen:
        k.baslik = mask.metin(k.baslik)      # başlıkta da 'u/Ad', e-posta, telefon geçebilir
        k.metin = mask.metin(k.metin)
        for a in k.alintilar:
            a.metin = mask.metin(a.metin)
        for _, y in tum_yorumlar(k.yorumlar):
            y.metin = mask.metin(y.metin)
            for a in y.alintilar:
                a.metin = mask.metin(a.metin)


    # 3) İstatistik
    for d in kaynaklar:
        ad = d["kaynak"]["ad"]
        ks = [k for k in secilen if k.kaynak_ad == ad]
        ist.kaynak[ad] = {
            "konu": len(ks), "yorum": sum(sum(1 for _ in tum_yorumlar(k.yorumlar)) for k in ks),
            # Durdurulan araştırmada yarım kalan kaynak da toplanmış sayılır; raporda ayrıca not düşülür
            "durum": "tamam" if d.get("durum") == "yarim" else d.get("durum"), "yarim": d.get("durum") == "yarim",
            "sorgu": d["kaynak"].get("sorgu"), "tur": d["kaynak"]["tur"],
            "sure_sn": d.get("sure_sn"), "hata": d.get("hata"), "veri_yolu": d.get("veri_yolu"),
            "bulunan": d.get("bulunan", 0), "elenen": d.get("elenen") or {}, "atlanan": d.get("atlanan", 0),
            "adres": d["kaynak"].get("adres", ""),
        }
    ist.kaynak = dict(sorted(ist.kaynak.items(), key=lambda x: sira.get(x[0], 99)))
    ist.konu = len(secilen)
    ist.yorum = sum(v["yorum"] for v in ist.kaynak.values())

    # 4) Öne çıkanlar
    tum = [(k, y) for k in secilen for _, y in tum_yorumlar(k.yorumlar) if y.yazar != "—"]
    en_iyi_yorum, konu_basina = [], Counter()
    for k, y in sorted(tum, key=lambda x: (-x[1].puan, -len(x[1].metin))):
        if konu_basina[id(k)] < 2 and len(y.metin) >= 40:   # çeşitlilik: konu başına en fazla 2
            en_iyi_yorum.append((k, y))
            konu_basina[id(k)] += 1
        if len(en_iyi_yorum) == 10:
            break
    en_tartisilan = sorted(secilen, key=lambda k: -sum(1 for _ in tum_yorumlar(k.yorumlar)))[:5]

    no = {id(k): i for i, k in enumerate(secilen, 1)}     # raporlardaki K-01, K-02 … numaraları
    return {"konular": secilen, "ist": ist, "en_iyi_yorum": en_iyi_yorum, "baglantilar": baglantilar(secilen, no),
            "en_tartisilan": en_tartisilan, "maskeli": mask.acik,
            "sayfa": sum(d.get("sayfa", 0) for d in kaynaklar), "vitrin": vitrin(secilen, 3),
            "arastirma": ar, "sinir": ar.konu_sayisi}


TESEKKUR = re.compile(r"teşekkür|sağ ?ol|thank", re.I)
URL_RE = re.compile(r"(?:https?://|www\.)\S+")


def vitrin(konular: list[Konu], n: int = 3) -> list[tuple[Konu, Yorum]]:
    """Kapak/vitrin için: en çok beğenilen, konuyla ilgili (≥2 anahtar kelime), linkten ibaret olmayan,
    teşekkür olmayan yorumlar; konu başına en fazla 1."""
    adaylar = []
    for k in konular:
        d = kelime_deseni(k.anahtar_kelimeler)
        for _, y in tum_yorumlar(k.yorumlar):
            if (d and len(URL_RE.sub("", y.metin).strip()) >= 90 and len(d.findall(y.metin)) >= 2
                    and not TESEKKUR.search(y.metin) and y.yazar != "—"):
                adaylar.append((k, y))
    sonuc, gorulen = [], set()
    for k, y in sorted(adaylar, key=lambda x: (-x[1].puan, -len(x[1].metin))):
        if id(k) not in gorulen:
            sonuc.append((k, y))
            gorulen.add(id(k))
        if len(sonuc) == n:
            break
    return sonuc


LINK_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'\]\[]+", re.I)
# Kendi içeriğini gösteren adresler (görsel, ek dosya, oturum açma) bağlantı listesine girmez
GORSEL = re.compile(r"(^|\.)(imgur\.com|redd\.it|redditmedia\.com|gyazo\.com|prnt\.sc|tenor\.com|giphy\.com)$"
                    r"|\.(png|jpe?g|gif|webp|mp4)$", re.I)
CEVIRME = re.compile(r"^(google\.[a-z.]+/(sorry|search|url)|l\.facebook\.com|"
                     r"out\.reddit\.com|translate\.goog|webcache\.)")   # yönlendirme/arama adresleri: kaynak değil
SOSYAL = {"t.me": "Telegram", "telegram.me": "Telegram", "x.com": "X (Twitter)", "twitter.com": "X (Twitter)",
          "instagram.com": "Instagram", "tiktok.com": "TikTok", "tradingview.com": "TradingView",
          "github.com": "GitHub", "udemy.com": "Udemy", "kick.com": "Kick", "twitch.tv": "Twitch"}
SOSYAL_DIS = {"share", "intent", "home", "i", "status", "search", "p", "reel", "explore", "chart", "ideas",
              "symbols", "markets", "watch", "s", "joinchat", "course", "topics"}


def _link_anahtari(url: str) -> tuple[str, str, str] | None:
    """(anahtar, görünen ad, tıklanacak adres). Aynı kanala/hesaba giden farklı linkler tek anahtarda birleşir."""
    url = url.rstrip(".,;:!?»”’)*_~")
    if not url.lower().startswith("http"):
        url = "https://" + url
    p = urlparse(url)
    host = p.netloc.lower().split("@")[-1].split(":")[0].removeprefix("www.").removeprefix("m.")
    if not host or "." not in host or GORSEL.search(host) or GORSEL.search(p.path):
        return None
    parca = [x for x in p.path.split("/") if x]
    if host in ("youtube.com", "youtu.be", "music.youtube.com"):
        if parca and parca[0].startswith("@"):
            ad = parca[0]
            return f"yt:{ad.lower()}", f"YouTube kanalı · {ad}", f"https://www.youtube.com/{ad}"
        if len(parca) >= 2 and parca[0] in ("c", "user", "channel"):
            return f"yt:{parca[1].lower()}", f"YouTube kanalı · {parca[1]}", f"https://www.youtube.com/{parca[0]}/{parca[1]}"
        vid = parca[0] if host == "youtu.be" and parca else parse_qs(p.query).get("v", [""])[0] or \
            (parca[1] if len(parca) >= 2 and parca[0] in ("shorts", "live", "embed") else "")
        if vid:
            return f"ytv:{vid}", "YouTube videosu", f"https://www.youtube.com/watch?v={vid}"
        if parse_qs(p.query).get("list"):
            pl = parse_qs(p.query)["list"][0]
            return f"ytl:{pl}", "YouTube oynatma listesi", f"https://www.youtube.com/playlist?list={pl}"
        return None
    if host in SOSYAL and parca and parca[0].lower() not in SOSYAL_DIS:
        hesap = parca[1] if host == "tradingview.com" and parca[0] == "u" and len(parca) > 1 else parca[0]
        if host == "github.com" and len(parca) > 1:
            hesap = f"{parca[0]}/{parca[1]}"
        if hesap.lower() not in SOSYAL_DIS:
            return f"{SOSYAL[host]}:{hesap.lower()}", f"{SOSYAL[host]} · {hesap}", f"https://{host}/{p.path.strip('/')}"
    if CEVIRME.search(host + p.path):
        return None
    yol = "/".join(parca)
    # Sıradan siteler alan adında birleşir (soru "hangi site önerildi"); gösterilen adres ilk paylaşılan sayfa
    return host, host, f"https://{host}/{yol}" if yol else f"https://{host}"


def _link_cumlesi(metin: str, ham: str) -> str:
    """Linkin geçtiği cümle (öneren kişinin gerekçesi). Satır yalnız linkse bir önceki dolu satır alınır."""
    satirlar = [s.strip() for s in metin.splitlines()]
    for i, s in enumerate(satirlar):
        if ham in s:
            cumle = LINK_RE.sub("🔗", s)
            if len(LINK_RE.sub("", s).strip(" -–—:*>•()[]")) < 15:
                onceki = next((x for x in reversed(satirlar[:i]) if len(LINK_RE.sub("", x).strip()) >= 15), "")
                cumle = (LINK_RE.sub("🔗", onceki) + " " + cumle).strip()
            yalin = cumle.replace("🔗", "").strip(" -–—:*>•()[]")
            return kisalt(" ".join(cumle.split()), 220) if len(yalin) >= 15 else ""
    return ""


def baglantilar(konular: list[Konu], no: dict[int, int]) -> list[dict]:
    """Konu metinleri ve yorumlarda paylaşılan dış bağlantılar: kaç farklı kişi, kaç kez, hangi konularda,
    hangi cümleyle. Forumun kendi sayfaları ve görseller sayılmaz. En çok kişinin paylaştığı başta."""
    say: dict[str, dict] = {}
    for k in konular:
        ev = urlparse(k.url).netloc.lower().removeprefix("www.")
        ic = {ev, "reddit.com", "old.reddit.com", "np.reddit.com"} if k.kaynak == "reddit" else {ev}
        mesajlar = [(k.yazar, k.metin)] + [(y.yazar, y.metin) for _, y in tum_yorumlar(k.yorumlar)]
        for yazar, metin in mesajlar:
            for ham in dict.fromkeys(LINK_RE.findall(metin or "")):
                a = _link_anahtari(ham)
                if not a or urlparse(a[2]).netloc.removeprefix("www.") in ic:
                    continue
                d = say.setdefault(a[0], {"ad": a[1], "url": a[2], "kisiler": set(), "kez": 0, "konu": [],
                                          "cumle": [], "videolar": []})
                d["kez"] += 1
                d["kisiler"].add(yazar if yazar and yazar != "—" else f"?{a[0]}{d['kez']}")
                if no.get(id(k)) not in d["konu"]:
                    d["konu"].append(no.get(id(k)))
                c = _link_cumlesi(metin, ham)
                yalin = lambda x: " ".join(x.replace("🔗", "").split())   # noqa: E731
                if c and yalin(c) not in map(yalin, d["cumle"]) and len(d["cumle"]) < 3:
                    d["cumle"].append(c)
    return _sirala_baglanti(list(say.values()))


def _sirala_baglanti(liste: list[dict]) -> list[dict]:
    for d in liste:
        d["kisi"] = len(d["kisiler"])
    return sorted(liste, key=lambda d: (-d["kisi"], -d["kez"], d["ad"]))


def kanallara_bagla(liste: list[dict], cozumle, en_cok: int = 100) -> list[dict]:
    """YouTube video linklerini kanalına bağlar: cozumle(video_adresi) → {"title", "author_name", "author_url"}
    ya da None. Aynı kanalın videoları ve kanal linkleri tek satırda birleşir (kişiler tekrar sayılmaz)."""
    kanallar = {d["url"].rstrip("/").lower(): d for d in liste if d["ad"].startswith("YouTube kanalı")}
    kalan = []
    sorulan = 0
    for d in liste:
        bilgi = None
        if d["ad"] == "YouTube videosu" and sorulan < en_cok:    # liste en çok paylaşılandan başlar
            sorulan += 1
            bilgi = cozumle(d["url"])
        if not bilgi or not bilgi.get("author_url"):
            kalan.append(d)
            continue
        baslik = kisalt(bilgi.get("title") or "", 90)
        k = kanallar.get(bilgi["author_url"].rstrip("/").lower())
        if k is None:
            k = {"ad": f"YouTube kanalı · {bilgi.get('author_name') or bilgi['author_url']}", "url": bilgi["author_url"],
                 "kisiler": set(), "kez": 0, "konu": [], "cumle": [], "videolar": []}
            kanallar[bilgi["author_url"].rstrip("/").lower()] = k
            kalan.append(k)
        elif bilgi.get("author_name") and "@" in k["ad"] and bilgi["author_name"] not in k["ad"]:
            k["ad"] += f" ({bilgi['author_name']})"
        k["kisiler"] |= d["kisiler"]
        k["kez"] += d["kez"]
        k["konu"] += [x for x in d["konu"] if x not in k["konu"]]
        k["cumle"] += [c for c in d["cumle"] if c not in k["cumle"]][:max(0, 4 - len(k["cumle"]))]
        if baslik and len(k["videolar"]) < 5:
            k["videolar"].append({"baslik": baslik, "url": d["url"]})
    return _sirala_baglanti(kalan)


def baglanti_sonuc(liste: list[dict]) -> list[dict]:
    """Rapora/JSON'a gidecek biçim (kişi kümeleri sayıya iner)."""
    return [{k: v for k, v in d.items() if k != "kisiler"} for d in _sirala_baglanti(liste)]


DURAK = set("""
acaba ama ancak artık aslında az bazı belki ben beni benim bana bende bir biraz birçok birkaç biri birisi
bu buna bunda bundan bunu bunun burada çok çünkü da daha de değil diye dolayı en fakat gibi göre hala hem
hep hepsi her herhangi hiç için ile ise işte kadar kendi ki kim mı mi mu mü mı nasıl ne neden nerede niye o
olan olarak oldu olduğu olsun olur on ona ondan onlar onu onun orada öyle pek sadece sanki sen siz şey şu
şimdi tabi tam tüm ve veya ya yani yine yok zaten var evet hayır abi hocam bence sizce olarak oluyor
olabilir olmaz olmak yapmak yaptım lazım iyi daha fazla aynı sonra önce şöyle böyle bile ayrıca mesela
değer gerek gerekiyor olması olursa olacak ederim teşekkür teşekkürler sağolun thanks oluyor yapar gelir geliyor almak alırım aldım istiyorum düşünüyorum bunlar şunu onlara eğer zaman başka
the a an and or but if of to in on at for with is are was were be been it this that these those i you he she
we they my your our their me him her them do does did not no yes so as by from up out just like get got have
has had can could would should will what which who when where why how all any some more most very really
than then there here also about into over only its it's i'm don't im dont youre you're one would much
don’t doesn't didn't isn't aren't wasn't can't won't i've i'd i'll you'll you've that's there's what's
let's he's she's they're we're it’s i’m can’t won’t didn’t doesn’t isn’t that’s
use used using good know see take think even after people because make made way well still going go
want need right back new first last day days time times year years lot something anything thing things
got get getting say said look looking work works working never always every many any other same sure
yeah yes no ok okay actually maybe probably pretty though since while through before being been also
just like really much more most less too own few both each why how where when what which who whom
come came give find feel try tried keep start started post posts comment comments reddit remindme
edit deleted removed don can will could should would might must shall
""".split())
KELIME = re.compile(r"[a-zA-ZçğıöşüÇĞİÖŞÜ]+(?:['’][a-zA-Z]+)?")


def sik_kelimeler(konular: list[Konu], n: int = 30) -> list[tuple[str, int]]:
    say: Counter = Counter()
    for k in konular:
        metinler = [k.baslik, k.metin] + [y.metin for _, y in tum_yorumlar(k.yorumlar)]
        for m in metinler:
            m = re.sub(r"https?://\S+", " ", m)
            for w in KELIME.findall(m):
                w = kucuk(w).replace("’", "'")
                if len(w) >= 3 and w not in DURAK and "'" not in w and not w.startswith("kullanıcı"):
                    say[w] += 1
    return say.most_common(n)
