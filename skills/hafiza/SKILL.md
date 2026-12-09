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
- `verify`: yazılmış her günlüğü transkriptlerden yeniden hasat eder; oturum ve söz sayısı tutmazsa söyler. Başka makineden gelen kopyada yalnız başlığı denetler.
- `all`: gece işi. Eksik günlükler, vadesi gelen haftalık ve aylık; ana makinede ayrıca uydulardan çekme ve uydulara gönderme.
- `pull`, `push`: yalnız ana makinede; gece işinin çekme ve gönderme adımını tek başına koşar.

Birden çok defter varsa komut hepsinde sırayla koşar; `hafiza.sh --defter <ad> <komut>` tek deftere indirir.

## Kurallar

- Günlükleri elle düzenleme. Bir günlük yanlışsa `daily --date ... --force` ile yeniden üret; eskisi yanında saklanır.
- Haftalık ve aylık dosyaları elle düzenleme; kaynağından yeniden üret.
- Haftalıktaki "terfi önerileri" öneridir. Bir dersi kurala, skill'e, hook'a ya da teste terfi ettirmek kullanıcının kararıdır; öneriyi göster, kendin uygulama.
- Kayıtlar yereldir: kişisel ve müşteri bilgisi içerebilir. Hiçbir dış servise, herkese açık depoya ya da sunuma kopyalama.

## Birden çok iş, birden çok makine

`~/.claude/hafiza/ayar.json` yoksa bu bölüm geçerli değildir: tek kayıt ağacı, bu makinenin bütün projeleri.

**Defter** kayıtları işe göre ayırır. Bir defter bir dizin öneki listesidir; günlüğüne yalnız o dizinlerde açılmış oturumlar girer ve oturum hook'u yalnız o dizinlerde açılan oturuma o defterin özetini verir. Başka işin oturumu hiçbir özet almaz. Önekler örtüşemez: bir oturum tek deftere düşer, hiçbir deftere düşmeyen oturum kaydedilmez. Önek bir dizin sınırı değil, yolun başıdır: `~/is` hem `~/is/proje`'yi hem `~/is-arsiv`'i kapsar (Claude Code proje dizini adında `/` ile `-` ayırt edilemez). Kardeş dizini dışarıda tutmak için öneki daha uzun yaz.

**Roller** defter başınadır:

| Rol | Gece işi |
|---|---|
| `tek` (varsayılan) | Günlük, haftalık, aylık; kimseyle konuşmaz. |
| `uydu` | Yalnız kendi günlüğünü yazar. Haftalık ve aylık ana makineden gelir. |
| `ana` | Kendi günlükleri, uyduların günlüklerini çekme, birleşik haftalık ve aylık, sonra özetleri ve kendi günlüklerini uydulara gönderme. |

Ana makine, ötekine SSH ile ulaşabilen makinedir (dizüstü sunucuya bağlanır, tersi olmaz). Uyduda yalnız `{"makine": "...", "rol": "uydu"}` yazan bir ayar ve bu skill durur.

```json
{ "makine": "dizustu",
  "defterler": {
    "is": { "onekler": ["~/is"], "dizin": ".", "rol": "ana",
            "uydular": [ { "ad": "sunucu", "ssh": "sunucu", "yol": ".claude/hafiza" } ] },
    "ozel": { "onekler": ["~/ozel", "~/Belgeler/yazi"] } } }
```

- `dizin`: defterin kökü. `"."` var olan `~/.claude/hafiza/kayitlar` ağacını bu deftere verir (en çok bir defter); yazılmazsa `defterler/<ad>/` olur.
- `yol`: uydudaki defter kökü (içinde `kayitlar/` olan dizin), uydunun ana dizinine göre.
- Defter tanımlamadan da iki makine kurulur: `{"makine": "...", "rol": "ana", "uydular": [...]}`.

Yerleşim (ana makinede; uyduda aynısı, `uzak/` altında ana makinenin günlükleri durur):

```text
kayitlar/
  gunluk/YYYY-AA-GG.md                bu makinenin günlüğü
  uzak/<makine>/gunluk/YYYY-AA-GG.md  öteki makinenin günlüğü, salt okunur kopya
  haftalik/  aylik/                   birleşik özetler
```

- Birleşik haftalıkta kaynak `gün@makine` biçimindedir; "Gün gün" satırı o günün her makinedeki günlüğüne bağlantı verir. Uzak günlükteki transkript yolu o makinededir, burada açılmaz.
- Geç gelen günlük: haftalık, yazıldığı andaki kaynaklarının özetini başlığında taşır. Sonradan bir günlük gelirse ya da uydu bir günü yeniden üretirse gece işi son beş haftanın haftalığını kendiliğinden yeniden üretir (eskisi `.onceki-*` olarak kalır); daha eskisini `status` söyler, sen `weekly --week ... --force` koşarsın.
- Gelen kopyanın üzerine yazılmaz. Adı `YYYY-AA-GG.md` olmayan, bağ olan, hafiza günlük başlığı taşımayan ya da başlığı dosya adını ve makineyi tutmayan dosya alınmaz. Başka saat dilimiyle kesilmiş gün birleştirilmez.
- Alınmayan dosya sessiz kalmaz: sağlam günlükler alınır, çekme işi hata verir ve oturum başında hangi dosyanın neden alınmadığı söylenir. Sınırı (5 MB) aşan dosyanın içeriği hiç aktarılmaz.
- Gönderim önce uyduda gizli bir hazırlık dizinine iner, sonra tek komutla yerine taşınır; yarıda kesilen gönderim uydudaki kaydı yerinden etmez. Birden çok uydu varsa her uydu ötekilerin günlüklerini de alır.
- Ulaşılamayan uydu ana makinenin kendi günlüğünü ve özetini durdurmaz; üç gün günlük gelmezse oturum başında söylenir. Çekme ve gönderme ayrı izlenir, birinin başarısı ötekinin hatasını örtmez. Uyduda vadesi gelen özet iki gün gelmezse orada söylenir.
- Defterin kayıtları o defterin uydularına gider: günlükler kullanıcının sözlerini aynen taşır. Bir işi başka makineye göndermek istemiyorsan onu ayrı deftere koy ve o deftere uydu yazma.
- Uydu güvendiğin bir makine olmalı. Uydunun günlüğü özet modeline veri olarak girer ve özet sonraki oturumların bağlamına eklenir; istem modele günlükteki talimatlara uymamasını söyler ve model araçsız koşar, ama ele geçmiş bir uydu özetin metnini etkileyebilir.
- İki makinenin gece işini aynı dakikaya koyma: uydu önce yazsın (örneğin uydu 03:00, ana 03:30).

## Nasıl çalışır

- Hasat deterministiktir: `~/.claude/projects/` altında kullanıcının ana dizinine ait bütün projelerin (defter tanımlıysa yalnız defterin öneklerindeki projelerin) transkriptlerini okur, günü İstanbul saatine göre keser. Kullanıcının sözü `promptSource` alanı dolu ve `system` olmayan, `isMeta` ve `isSidechain` taşımayan kayıttır; görev bildirimleri ve ajan mesajları söz sayılmaz.
- Kayıpsızlığı model değil betik sağlar: oturum listesi, saatler, transkript yolu ve sözler betikten yazılır; model (`claude -p`, araçsız, MCP'siz, `~/.claude/hafiza/calisma` dizininde ve `HAFIZA_JOB=1` ile) yalnız özet alanlarını doldurur. Yazmadan önce dosyadaki oturum ve söz sayısı hasatla karşılaştırılır; tutmazsa dosya yazılmaz.
- Haftalık ve aylık, modelin gösterdiği her kaynağı denetler: var olmayan bir güne ya da haftaya dayanan satır yazılmaz. Model hiçbir satırda geçerli kaynak gösteremediyse özet hiç yazılmaz ve iş hata verir.
- SessionStart hook'u (`hafiza.sh hook`) her oturuma son haftalığın "Gün gün" bölümünü ve son günlüğün özetini ekler. Dünün günlüğü yoksa, gece işi hata verdiyse ya da vadesi geçmiş bir özet varsa bunu kullanıcıya da gösterir. Hook hiçbir durumda oturumu durdurmaz.

## Ortam değişkenleri

`HAFIZA_HOME` (kayıt kökü), `HAFIZA_MODEL_DAILY` (varsayılan `sonnet`), `HAFIZA_MODEL_ROLLUP` (varsayılan `opus`), `HAFIZA_TZ` (varsayılan `Europe/Istanbul`), `HAFIZA_TRANSCRIPT_PREFIX` (hangi proje dizinleri okunur; varsayılan ana dizinin kodlanmış adı; defter tanımlıysa yok sayılır), `HAFIZA_SSH` (varsayılan `ssh`), `HAFIZA_FAKE_MODEL=1` ve `HAFIZA_NOW` (test: model çağrılmaz, saat sabitlenir).

Günlük kayıt: `~/.claude/hafiza/log/hafiza.log`. Durum: `~/.claude/hafiza/durum.json`.
