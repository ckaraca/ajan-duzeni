# ajan-duzeni

Yapay zekâ ajanıyla çalışmanın basit kısmı üç fiildir: anlat, kontrol et, onayla.
Zor kısmı, bu üçünü doğru kuran düzendir.

- Kural teste yazılır.
- Yasak hook'a yazılır.
- Karar insanda kalır.
- İkinci göz başka bir model ailesinden gelir.

Model her ay değişiyor.
Kalıcı olan, modelin çevresine kurulan düzen.

Bu depo "Dışarıda Bir Gün" sunumunun (TÜBİTAK BİDB Yapay Zekâ Eğitimi, 8 Aralık 2026) skill, hook, istem ve şablonlarını toplar.
Hepsi [Claude Code](https://docs.claude.com/en/docs/claude-code/overview) için yazıldı; istemler ve şablonlar her ajanla çalışır.
Aynı projede Codex de çalışıyorsa: [sablonlar/iki-ajan.md](sablonlar/iki-ajan.md).

## İçindekiler

| Sunumdaki saat | Konu | Depoda |
|---|---|---|
| Sabahtan önce | Yöntemi değil, sonucu anlatın | [istemler/hedef-istemi.md](istemler/hedef-istemi.md) |
| Sabahtan önce | Eksiksiz teslim istemi | [istemler/eksiksiz-teslim.md](istemler/eksiksiz-teslim.md), [skills/tdd-strict-tr](skills/tdd-strict-tr/SKILL.md), [skills/tdd-strict](skills/tdd-strict/SKILL.md) |
| 10:30 | Ajan hatırlamaz; dosyalar hatırlar | [skills/hafiza](skills/hafiza/SKILL.md), [sablonlar/kural-dosyasi.md](sablonlar/kural-dosyasi.md), [hooks/](hooks/) |
| 11:30 | İkinci göz başka bir aileden gelir | [istemler/ikinci-goz.md](istemler/ikinci-goz.md), [skills/ikinci-goz](skills/ikinci-goz/SKILL.md), [hooks/codex-parallel-guard.py](hooks/codex-parallel-guard.py) |
| 13:30 | Kural belgede, otorite kodda, kalkan testte | [sablonlar/kalkan-testi.md](sablonlar/kalkan-testi.md) |
| 14:00 | Sınırı talimat değil, altyapı çizer | [hooks/heavy-job-warn.py](hooks/heavy-job-warn.py) |
| 15:00 | Sırrın adı ajanda, değeri operatörde | [hooks/secret-guard.py](hooks/secret-guard.py) |
| 16:00 | Kapsam bulgudan önce gelir | [istemler/kapsam-once.md](istemler/kapsam-once.md) |
| 03:00 | Gece kimse bakmıyor; kayıt bakıyor | [skills/hafiza](skills/hafiza/SKILL.md) |
| Günün dökümü | Bağlam sohbetle değil, dosyayla taşınır | [skills/hafiza](skills/hafiza/SKILL.md), [skills/find-session](skills/find-session/SKILL.md) |
| Yarın sabah | Bir kurumda nereden başlanır | [sablonlar/kural-dosyasi.md](sablonlar/kural-dosyasi.md) |
| Sunumdan sonra | İki makine, tek hafıza | [skills/memory-sync](skills/memory-sync/SKILL.md) |
| Sunumdan sonra | Kurulum tek komut, tekrar koşulabilir | [kur.sh](kur.sh) |
| Sunumdan sonra | İki ajan, tek kaynak; hook'un ayar dizesi de sınanır | [sablonlar/iki-ajan.md](sablonlar/iki-ajan.md), [hooks/secret-guard.py](hooks/secret-guard.py) |

## Hafıza: günlük, haftalık, aylık

Ajan hatırlamaz; dosyalar hatırlar.
Tek bir büyük hafıza dosyası her oturuma yüklenir, büyüdükçe kesilir ve kimin ne zaman ne dediğini kaybeder.
[`skills/hafiza`](skills/hafiza/SKILL.md) bunun yerine üç katman tutar:

```text
aylık    YYYY-AA.md     haftalıklardan, anlamca birleştirilmiş     ┐
haftalık YYYY-Www.md    günlüklerden; "gün gün" özeti korunur      ├─ türetilir, yeniden üretilebilir
günlük   YYYY-AA-GG.md  kayıpsız: oturumlar, saatler, sözler aynen ┘  bir kez yazılır, değişmez
transkript              tam metin; her günlük yolunu taşır
```

- **Günlük kayıpsızdır.** Oturum listesi, saatler, kullanıcının sözleri ve transkript yolu modelden değil betikten yazılır. Model yalnız özet alanlarını doldurur. Dosyadaki oturum ve söz sayısı yazmadan önce transkriptlerle karşılaştırılır; tutmazsa dosya yazılmaz.
- **Haftalık ve aylık türetilmiştir.** Model günlükleri anlamca birleştirir; gösterdiği her kaynak denetlenir, var olmayan bir güne dayanan satır yazılmaz.
- **Tekrar eden ders kurala terfi eder.** Haftalık özet, birden çok günde tekrar eden dersleri "terfi önerisi" olarak listeler: kurala, skill'e, hook'a ya da teste. Kararı insan verir.
- **Sessiz düşmez.** Gece işi bir bağımlılık bulamazsa ya da bir özet gecikirse, bir sonraki oturumun başında kullanıcıya söylenir. (Bu düzenin yerini aldığı eski gece işi, `cron`'un dar `PATH`'i yüzünden iki ay boyunca sessizce hiç çalışmadı.)
- **Kayıtlar yereldir.** Kişisel ve müşteri bilgisi içerebilir; hiçbir dış servise gitmez.

Günlük ve haftalık katman gerçek transkriptlerle denendi.
Aylık katman yalnız sentetik verilerle sınandı; ilk gerçek aylık özet Ocak 2027 başında üretilir.

### Birden çok iş, birden çok makine

Tek makinede tek iş yapıyorsan bu bölümü atla: ayar dosyası yoksa hiçbir şey değişmez.

- **Defter.** Birkaç ayrı işin yürüdüğü makinede kayıtlar deftere ayrılır; defter bir dizin öneki listesidir. A işinin günlüğüne B işinin oturumu girmez, oturum başındaki özet de yalnız kendi defterinin dizinlerinde açılan oturuma verilir.
- **Ana makine ve uydular.** İki makinede çalışıyorsan aynı haftaya iki ayrı, birbirinden habersiz özet düşer. Bunun yerine her makine yalnız kendi günlüğünü yazar; SSH ile ötekine ulaşabilen "ana" makine uyduların günlüklerini çeker, haftalığı ve aylığı tek başına üretir ve uydulara gönderir.
- **Kaynak `gün@makine`.** Birleşik özetteki her satır hangi makinenin hangi günlüğüne dayandığını gösterir; listede olmayan çifte dayanan satır yazılmaz.
- **Geç gelen günlük beklenmez.** Uydu kapalıyken yazılmış haftalık, günlük sonradan gelince kendiliğinden yeniden üretilir; eskisi yanında kalır.
- **Gelen dosyaya güvenilmez.** Adı, türü ve başlığı tutmayan dosya alınmaz, var olan kopyanın üzerine yazılmaz; ulaşılamayan uydu ana makinenin kendi kaydını durdurmaz.

Ayar ve yerleşim: [skills/hafiza/SKILL.md](skills/hafiza/SKILL.md#birden-çok-iş-birden-çok-makine).

Sınandığı kadarı: defter, roller, taşıma ve yeniden üretim iki sahte makineyle (sahte `ssh`, gerçek `rsync`) macOS ve Linux'ta test edildi.
Gerçek kullanımda bir dizüstü bir sunucunun dokuz günlüğünü çekti ve bir haftayı iki makinenin on dört günlüğünden gerçek modelle birleştirdi.
Uyduya gönderme, geç gelen günlükle kendiliğinden yeniden üretim ve aylık katman gerçek iki makine arasında henüz yaşanmadı.

## Hafıza iki makinede: memory-sync

Kural tarafı (ajanın not defteri, `~/.claude/projects/<proje>/memory/`) makineye bağlıdır.
Aynı projede bir dizüstünde ve bir sunucuda, iki ayrı hesapla çalışıyorsan bir makinede öğrenilen ders ötekine gitmez.
[`skills/memory-sync`](skills/memory-sync/SKILL.md) iki dizini dosya başına üç yollu karşılaştırmayla eşitler:

- Tek tarafta değişen not öteki tarafa gider; iki tarafta da değişen not satır satır birleştirilir.
- Birleşmeyen not **iki tarafta da olduğu gibi kalır** ve bir sonraki oturumun başında söylenir. Betik bir tarafı seçmez.
- Yazmadan önce iki tarafın yedeği alınır; notlarının çoğunu yitirmiş bir taraf "silme isteği" sayılmaz, eşitleme durur.
- Her makinenin kendini anlatan notu (`machine-context.md`) yolculuk etmez.

Betik yalnız bir makinede koşar ve ötekine SSH ile gider; notlar hiçbir dış servise uğramaz.
Gerçek kullanımda bugüne kadar yalnız kopyalama görüldü; birleştirme, çakışma, silme ve güvenlik ağı test dizinleriyle sınandı.

```bash
./kur.sh --skills hafiza,tdd-strict-tr,find-session,memory-sync
~/.claude/skills/memory-sync/sync.py init --name proje \
    --local ~/.claude/projects/-Users-ben-proje/memory \
    --remote sunucu --remote-dir .claude/projects/-home-ben-proje/memory \
    --local-label dizustu --remote-label sunucu
~/.claude/skills/memory-sync/sync.py --dry-run
```

## Kurulum

```bash
git clone https://github.com/ckaraca/ajan-duzeni
cd ajan-duzeni
./kur.sh --dry-run   # ne yapacağını söyler, hiçbir şey yazmaz
./kur.sh
```

[`kur.sh`](kur.sh) tekrar koşulabilir; ikinci koşu hiçbir şeyi değiştirmez.
Üç söz verir:

- **Sende farklı duran dosyaya dokunmaz.** Aynı adlı bir skill ya da hook'un kendi sürümün varsa farkı söyler ve o skill'in hiçbir dosyasına dokunmadan geçer (yarısı senin yarısı deponun bir skill bırakmaz). `--overwrite` üzerine yazar; eskisi yanında `.onceki-*` adıyla, yalnız senin okuyabileceğin biçimde kalır. Hedef bir bağsa bağın içinden yazılmaz: bağ "farklı" sayılır, `--overwrite` bağın kendisini saklar ve yerine dosyayı koyar. Dosyalar geçici bir adla yazılıp yerine taşınır; yarıda kesilen kurulum yarım dosya bırakmaz. İçeriği aynı ama çalıştırma izni düşmüş bir betiğin izni geri verilir.
- **`settings.json` dosyana yalnız ekler.** Var olan hook'ların, izinlerin ve ayarların yerinde kalır; bir hook zaten bağlıysa ikinci kez eklenmez. Değişiklikten önce yedeği alınır. Dosya okunamıyorsa ya da beklenen biçimde değilse hiçbir şey yazılmadan durur; kurulum sırasında başkası değiştirdiyse onun değişikliğini ezmez, durur. Aynı anda iki `kur.sh` koşmaz (`~/.claude/.kur-kilit`).
- **Gece işini bir kez kurar.** Linux'ta `crontab` satırı, macOS'ta `launchd` işi (`com.ajan-duzeni.hafiza`). İkisi de `claude` ve `python3`'ün kurulum anındaki yerini `PATH`'e yazar. Kaydı sonradan elle değiştirdiysen (saat, `HAFIZA_*` değişkenleri) ikinci koşu ona dokunmaz, farkı söyler. `crontab -l` "crontab yok" dışında bir nedenle okunamıyorsa öteki işlerini silmemek için hiçbir şey yazmaz; aynı satır birden çok kez duruyorsa teke indirir. macOS'ta yeni iş yüklenemezse eski kayıt geri yazılır ve yeniden yüklenir.

| Seçenek | Ne yapar |
|---|---|
| `--skills all` ya da liste | Hangi skill'ler kurulur. Varsayılan: `hafiza`, `tdd-strict-tr`, `find-session`. `ikinci-goz` Antigravity CLI ve bubblewrap ister; `memory-sync` kurulduktan sonra `init` ister. |
| `--hooks all`, `none` ya da liste | Hangi hook'lar kopyalanır ve bağlanır: `hafiza`, `memory-sync`, `codex-parallel-guard`, `heavy-job-warn`, `secret-guard`, `memory-index-guard`. Varsayılan hepsi; skill'i kurulmayan ya da sende farklı bir sürümü duran hook bağlanmaz. |
| `--no-schedule` | Gece işini kurmaz. |
| `--time SS:DD` | Gece işinin saati. Varsayılan `03:00`. |
| `--overwrite` | Farklı duran dosyanın ve elle değiştirilmiş gece işi kaydının üzerine yazar, eskisini saklar. |

Hook'ların ortam değişkenleri her hook'un başında ve [`hooks/settings.example.json`](hooks/settings.example.json) içindeki `env` bloğunda yazılıdır; `kur.sh` bu bloğu kendiliğinden yazmaz.
`heavy-job-warn.py`, `HEAVY_WARN_HOSTS` boşken susar; uyarmasını istediğin makinenin adını ver.

macOS'ta gece işi `cron` ile değil `launchd` ile kurulur: kapağı kapalı bir dizüstünde `cron` kaçan koşuyu yapmaz, `launchd` makine uyanınca yapar.

### Geçmiş günler

Kayıtlar ilk koşunun gününden başlar (`~/.claude/hafiza/baslangic`).
Geçmiş günleri de yazmak istersen, transkriptler duruyorsa, o dosyaya daha eski bir tarih yaz ve günlükleri üret:

```bash
mkdir -p ~/.claude/hafiza && echo 2026-12-01 > ~/.claude/hafiza/baslangic
~/.claude/skills/hafiza/hafiza.sh daily --catchup 14
```

### Elle kurulum

`kur.sh`'ın yaptığı adımlar:

```bash
git clone https://github.com/ckaraca/ajan-duzeni
cd ajan-duzeni

# skill'ler
mkdir -p ~/.claude/skills ~/.claude/hooks
cp -r skills/hafiza skills/tdd-strict-tr skills/find-session ~/.claude/skills/
cp -r skills/ikinci-goz ~/.claude/skills/   # isteğe bağlı: Antigravity CLI ve bubblewrap ister

# hook'lar
cp hooks/*.py hooks/*.sh ~/.claude/hooks/
```

Sonra [`hooks/settings.example.json`](hooks/settings.example.json) içindeki blokları `~/.claude/settings.json` dosyana **ekle**; var olan hook'larının üzerine yazma.
Ortam değişkenleri her hook'un başında yazılıdır.
`heavy-job-warn.py`, `HEAVY_WARN_HOSTS` boşken susar; uyarmasını istediğin makinenin adını ver.

Gece işi (her gece 03:00; `claude` çoğu kurulumda `~/.local/bin` altındadır, cron'un `PATH`'inde değildir):

```bash
mkdir -p ~/.claude/hafiza/log
( crontab -l 2>/dev/null; echo "0 3 * * * PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin $HOME/.claude/skills/hafiza/hafiza.sh all >> $HOME/.claude/hafiza/log/cron.log 2>&1" ) | crontab -
~/.claude/skills/hafiza/hafiza.sh status
```

macOS'ta `crontab` satırı yerine `~/Library/LaunchAgents/` altına bir `launchd` işi yaz; `./kur.sh --dry-run` hangi dosyayı yazacağını söyler.

Gerekenler: Python 3.9+, Bash, `jq` (hafıza indeksi hook'u), Node 22+ (find-session testleri ve kalkan örneği), `claude` CLI (hafıza özetleri), `rsync`, `ssh` ve `git` (memory-sync; öteki makinede yalnız `sh`, `find`, `rsync` ve `sha256sum` ya da `shasum`).
`ikinci-goz` ayrıca Antigravity CLI ve `bubblewrap` ister.

## Testler

```bash
python3 -m unittest discover -s skills/hafiza/tests
python3 -m unittest discover -s hooks/tests
python3 -m unittest discover -s kurulum/tests
python3 -m unittest discover -s skills/memory-sync/tests
python3 -m unittest discover -s sablonlar/iki-ajan/tests
node skills/find-session/scripts/__tests__/index.js
node --test sablonlar/kalkan-testi/kalkan.test.mjs
```

Testler model çağırmaz ve ağa çıkmaz.

## Ne nereden geldi

- **Her gün kullanılan, genelleştirilen:** `codex-parallel-guard.py`, `heavy-job-warn.py` (asıl sürümü tek bir makine adına ve bir projenin test sunucusu betiğine bağlı), `memory-index-guard.sh`, `find-session`, `ikinci-goz/agy-run`. Projeye özgü adlar ve yollar çıkarıldı, ayarlar ortam değişkenine taşındı.
- **Bu düzenle birlikte yazılan:** `hafiza` (Aralık 2026); `memory-sync`, `kur.sh` ve `hafiza`'nın defter ve çok makine desteği (sunumdan sonra, geliştirme bir sunucudan dizüstüne taşınırken).
- **Bu depo için yazılan:** `secret-guard.py`. Asıl koruma bir projenin sır ekleme skill'ine bağlı ve o projenin kabuk ayrıştırıcısını kullanıyor; buradaki sürüm bağımsız ve daha dar. `tdd-strict`, `tdd-strict-tr` ve kalkan testi örneği.

Hook'lar bir kum havuzu değildir.
Kararlı bir ajan bir dosyayı başka yoldan okuyabilir; hook izin kipi, CI kapısı ve insan onayıyla birlikte bir katmandır.

## Başka yerde duranlar

- [openai/codex-plugin-cc](https://github.com/openai/codex-plugin-cc): Codex'i Claude Code içinden ikinci göz olarak çağırmak.
- [anthropics/claude-plugins-official](https://github.com/anthropics/claude-plugins-official): resmî Claude Code eklentileri.
- Semgrep ve gitleaks: deterministik kapılar; her PR'da, tamamen kurum içinde çalışır.

## Lisans

MIT. Bkz. [LICENSE](LICENSE).
