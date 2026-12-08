---
name: hafiza
description: Ajanın günlük, haftalık ve aylık hafıza kayıtları. Günlük kayıt kayıpsızdır (oturumlar, saatler, kullanıcının sözleri aynen, transkript yolu); haftalık günlükleri, aylık haftalıkları anlamca birleştirir. Kullanıcı "/hafiza", "dün ne yaptık", "geçen hafta ne yaptık", "bu ay ne yaptık", "hangi gün konuşmuştuk", "hafıza durumu", "günlüğü yaz", "haftalığı üret", "terfi önerileri" dediğinde ya da geçmiş bir işin ne zaman ve neden yapıldığı sorulduğunda kullan.
---

# hafiza

Üç katmanlı ajan hafızası. Kayıtlar `~/.claude/hafiza/kayitlar/` altındadır:

| Katman | Dosya | Nasıl doğar | Değişir mi |
|---|---|---|---|
| Günlük | `gunluk/YYYY-AA-GG.md` | Gece 03:00, dünün transkriptlerinden | Hayır. Bir kez yazılır. |
| Haftalık | `haftalik/YYYY-Www.md` | Pazartesi gecesi, geçen haftanın günlüklerinden | Yalnız `--force` ile yeniden üretilir |
| Aylık | `aylik/YYYY-AA.md` | Ayın ilk tam haftasından sonra, geçen ayın haftalıklarından | Yalnız `--force` ile yeniden üretilir |

## Okuma sırası

Geçmişle ilgili bir soru gelince yukarıdan aşağı in:

1. Aylık özet: hangi hafta.
2. Haftalık özet: hangi gün. "Gün gün" bölümü ve konu başlıkları dayandığı günlüğe bağlantı verir.
3. Günlük kayıt: hangi oturum. Kullanıcının o gün söyledikleri burada aynen durur.
4. Transkript: tam metin. Günlükteki her oturum transkript yolunu taşır.

Bir iddiayı yalnız haftalık ya da aylık özete dayandırma: özet türetilmiştir. Karar ya da alıntı gerekiyorsa günlüğe, oradan transkripte in.

## Komutlar

Hepsi `~/.claude/skills/hafiza/hafiza.sh <komut>` ile (cron'un dar PATH'ini o düzeltir):

- `status`: kayıt sayıları ve uyarılar (eksik günlük, üretilmemiş haftalık, son hata).
- `harvest --date YYYY-AA-GG`: bir günün oturumlarını listeler, hiçbir şey yazmaz.
- `daily [--date YYYY-AA-GG]`: tarih verilmezse son 7 günün eksiklerini yazar. Var olan günlüğe dokunmaz; `--force` eskisini `.onceki-*` adıyla saklayıp yeniden yazar.
- `weekly [--week YYYY-Www]`, `monthly [--month YYYY-AA]`: varsayılan geçen hafta ve geçen ay.
- `verify`: yazılmış her günlüğü transkriptlerden yeniden hasat eder; oturum ve söz sayısı tutmazsa söyler.
- `all`: gece işi. Eksik günlükler, vadesi gelen haftalık ve aylık.

## Kurallar

- Günlükleri elle düzenleme. Bir günlük yanlışsa `daily --date ... --force` ile yeniden üret; eskisi yanında saklanır.
- Haftalık ve aylık dosyaları elle düzenleme; kaynağından yeniden üret.
- Haftalıktaki "terfi önerileri" öneridir. Bir dersi kurala, skill'e, hook'a ya da teste terfi ettirmek kullanıcının kararıdır; öneriyi göster, kendin uygulama.
- Kayıtlar yereldir: kişisel ve müşteri bilgisi içerebilir. Hiçbir dış servise, herkese açık depoya ya da sunuma kopyalama.

## Nasıl çalışır

- Hasat deterministiktir: `~/.claude/projects/` altında kullanıcının ana dizinine ait bütün projelerin transkriptlerini okur, günü İstanbul saatine göre keser. Kullanıcının sözü `promptSource` alanı dolu ve `system` olmayan, `isMeta` ve `isSidechain` taşımayan kayıttır; görev bildirimleri ve ajan mesajları söz sayılmaz.
- Kayıpsızlığı model değil betik sağlar: oturum listesi, saatler, transkript yolu ve sözler betikten yazılır; model (`claude -p`, araçsız, MCP'siz, `~/.claude/hafiza/calisma` dizininde ve `HAFIZA_JOB=1` ile) yalnız özet alanlarını doldurur. Yazmadan önce dosyadaki oturum ve söz sayısı hasatla karşılaştırılır; tutmazsa dosya yazılmaz.
- Haftalık ve aylık, modelin gösterdiği her kaynağı denetler: var olmayan bir güne ya da haftaya dayanan satır yazılmaz.
- SessionStart hook'u (`hafiza.sh hook`) her oturuma son haftalığın "Gün gün" bölümünü ve son günlüğün özetini ekler. Dünün günlüğü yoksa, gece işi hata verdiyse ya da vadesi geçmiş bir özet varsa bunu kullanıcıya da gösterir. Hook hiçbir durumda oturumu durdurmaz.

## Ortam değişkenleri

`HAFIZA_HOME` (kayıt kökü), `HAFIZA_MODEL_DAILY` (varsayılan `sonnet`), `HAFIZA_MODEL_ROLLUP` (varsayılan `opus`), `HAFIZA_TZ` (varsayılan `Europe/Istanbul`), `HAFIZA_TRANSCRIPT_PREFIX` (hangi proje dizinleri okunur; varsayılan ana dizinin kodlanmış adı), `HAFIZA_FAKE_MODEL=1` (test: model çağrılmaz).

Günlük kayıt: `~/.claude/hafiza/log/hafiza.log`. Durum: `~/.claude/hafiza/durum.json`.
