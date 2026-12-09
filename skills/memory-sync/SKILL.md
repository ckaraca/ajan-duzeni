---
name: memory-sync
description: Ajanın hafıza notlarını iki makine arasında iki yönlü eşitler (iki makinede iki ayrı hesapla çalışılıyorsa notlar kendiliğinden eşitlenmez). Kullanıcı "hafızayı senkronla", "memory sync", "notları eşitle", "öteki makinedeki notları çek" dediğinde, oturum açılışında eşitleme uyarısı çıktığında ya da öteki makinede yazılmış bir not burada bulunamadığında kullan.
---

# memory-sync

Claude Code'un otomatik hafızası (`~/.claude/projects/<proje>/memory/`) makineye bağlıdır.
Aynı projede iki makinede, iki ayrı hesapla çalışıyorsan bir makinede yazılan not ötekine gitmez.
Bu skill tek bir betiktir: `~/.claude/skills/memory-sync/sync.py`.
Yalnız bir makinede koşar: ötekine SSH ile ulaşabilen makinede.
Öteki makinede kurulu bir parçası yoktur; orada POSIX `sh`, `find`, `rsync` ve `sha256sum` (ya da `shasum`) yeter.

```bash
sync.py init --name proje --local ~/.claude/projects/-Users-ben-proje/memory \
             --remote sunucu --remote-dir .claude/projects/-home-ben-proje/memory \
             --local-label dizustu --remote-label sunucu
sync.py --dry-run          # ne olacağını göster, hiçbir şey yazma (çakışma ya da bağ varsa kod 1)
sync.py                    # eşitle (bütün eşleşmeler; tek biri için --name)
sync.py status             # son başarılı koşu ve karar bekleyen çakışmalar
```

`init` hiçbir notu değiştirmez: yalnız iki tarafta bayt bayt aynı olan dosyaları "ortak sürüm" olarak kaydeder.
İlk eşitleme tek tarafta duran notları öteki tarafa kopyalar, iki tarafta farklı olanları birleştirmeyi dener.
İlk eşitlemeden önce `--dry-run` çıktısını kullanıcıya göster.

## Ne yapar

Dosya başına üç yollu karar verir; "ortak sürüm" son başarılı eşitlemedeki hâldir (`~/.claude/memory-sync/<ad>/ortak/`).

| Durum | Sonuç |
|---|---|
| Yalnız bir tarafta değişti ya da yeni | öteki tarafa kopyalanır |
| Bir tarafta silindi, öteki tarafta değişmedi | öteki tarafta da silinir |
| İki tarafta da değişti, satırlar çakışmıyor | birleştirilir, iki tarafa yazılır |
| İndeks dosyası (`MEMORY.md`, `LEGEND.md`, `index-*.md`) iki tarafta çakıştı | iki tarafın satırları da tutulur |
| Konu notu iki tarafta çakıştı, ya da bir tarafta silinip ötekinde değişti | iki tarafta da olduğu gibi kalır, `DIKKAT.md`'ye yazılır |

Notların başındaki `modified:` satırı her düzenlemede kendi tarafında değişir; birleştirmede yok sayılır ve yeni olan değer kalır.

Yolculuk etmeyenler: adı `.md` ile bitmeyen ya da harf, rakam, alt çizgiyle başlamayan dosyalar, alt dizinler, bağlar (sembolik ya da sabit) ve ayardaki `makineye_ozel` listesi (varsayılan `machine-context.md`).
Bunlar öteki makineden hiç aktarılmaz: önce öteki taraftaki notların listesi ve özetleri okunur, yalnız yolculuk eden sıradan notlar indirilir.
O dosya her makinenin kendini anlattığı nottur: "bu makine hangisi, öteki makinede yazılmış notlardaki yollar burayı anlatmaz" bilgisi eşitlenirse iki makine de yanlış bilgi okur.

## Çakışma çözmek

1. `sync.py status` çakışan dosyaları listeler.
2. Üç sürüm: bu makinedeki not, öteki makinenin kopyası `~/.claude/memory-sync/<ad>/uzak/<dosya>`, ortak sürüm `.../ortak/<dosya>`.
3. Bu makinedeki dosyayı iki tarafın bilgisini taşıyacak biçimde düzenle, sonra aynı içeriği öteki makineye de gönder (`rsync -a <dosya> <makine>:<uzak dizin>/`). İki taraf aynı olunca sonraki koşu ortak sürümü kendisi günceller ve uyarı kalkar.
4. Hangi tarafın doğru olduğu belli değilse kullanıcıya sor; bir tarafı sessizce ezme.

## Güvenlik ağı

- Yazmadan önce iki tarafın tam yedeği `~/.claude/memory-sync/<ad>/yedekler/` altına alınır (son 30 koşu).
- Yedekler ve yedek dizini yalnız sahibince okunur (0600, 0700); aynı saniyede alınan iki yedek birbirini ezmez. Bu makinedeki hafıza dizini bir bağsa gösterdiği dizinin içeriği yedeklenir.
- Bir taraf notlarının yarısından fazlasını yitirmişse (ya da tümüyle boşalmışsa) betik hiçbir şey yazmadan durur: bu bir silme isteği değil, bozuk bir taraftır.
- Öteki taraf plan ile yazma arasında değiştiyse betik yazmadan durur; yeniden koş. Öteki tarafa giden not önce gizli bir adla gönderilir; yazma betiği her hedefin hâlâ planlanan hâlde olduğunu denetler ve ancak hepsi tutuyorsa notları adlarının üzerine taşır, silmeleri yapar. Biri tutmazsa hiçbir şey yazılmaz.
- Bu makinedeki not plan ile yazma arasında değiştiyse (o arada düzenlendiyse) ona dokunulmaz, koşu durur; yeniden koş. Her yerel yazma ve silmeden hemen önce dosya yeniden okunur. Yeni ortak sürüm yerel dosyadan yeniden okunmaz, iki tarafa da yazılan içerikten kurulur.
- Öteki makineye ulaşılamıyorsa sessizce çıkar (kod 4); ayardaki `uyari_gun` (varsayılan 3) gün boyunca başarılı koşu olmazsa oturum açılışında uyarı çıkar.
- Takılan bir aktarım kilidi sonsuza kadar tutmaz: ssh ölü bağlantıyı yaklaşık bir dakikada bırakır, rsync bir dakika veri gelmezse durur, her çağrının bir üst süresi vardır (okuma 3, aktarım 15 dakika). Süresi dolan okuma "ulaşılamadı" (kod 4) sayılır; yazma sırasında dolarsa hata (kod 3) yazılır.
- `--dry-run` durum dizinine hiçbir şey yazmaz: öteki tarafı geçici bir dizine okur, kilit dosyası yoksa yaratmaz.
- `init --force` eşleşmenin kilidini alır (koşan bir eşitleme varsa durur) ve yeni ortak sürümü yan tarafta hazırlar. Yarıda kesilirse arkasında bir işaret kalır ve eşitleme, yeniden `init --force` koşulana kadar durur.
- Bağlar (sembolik ya da sabit) hiçbir yönde yolculuk etmez. Bağ izlenseydi gösterdiği dosya (bir anahtar, bir ayar dosyası) not diye öteki makineye gider ya da gelen notla ezilirdi. Hangi taraftaki olursa olsun bağ olan bir not eşitlenmez, silinmiş de sayılmaz (öteki taraftaki değişmemiş not yerinde kalır) ve `DIKKAT.md`'ye yazılır; öteki makinedeki bağın içeriği hiç indirilmez.
- Notlar yerinde yazılmaz: içerik geçici bir dosyaya yazılıp adın üzerine taşınır. Yarıda kesilen koşu yarım not bırakmaz; denetimden sonra araya sokulan bir bağın içinden de yazılamaz.
- Uzak makineye giden her ad ve dizin biçim denetiminden geçer ve tırnaklanır; boşluk ya da kabuk karakteri taşıyan dizin `init`te reddedilir. Uzak dizin öteki makinenin ev dizinine göre yazılır: mutlak yol, `~kullanıcı` ve `..` kabul edilmez. Öteki makinedeki betikler ssh'a komut olarak değil `sh`'ın girdisine verilir; oradaki giriş kabuğu (zsh, fish) onları yorumlamaz.
- Kilit dosyası, `DIKKAT.md`, günlük ve `son-basari` bağın içinden yazılmaz.
- Günlük: `~/.claude/memory-sync/<ad>/esitleme.log`.

Çıkış kodları: 0 tamam, 1 çakışma ya da bağ olan not var (kuru koşuda da), 2 kullanım, 3 hata (`DIKKAT.md`'ye yazılır), 4 öteki makineye ulaşılamadı.

## Zamanlama ve oturum uyarısı

Günde bir koşu yeter; elle koşmak her zaman güvenlidir.

```bash
# Linux (cron): her gün 12:30
30 12 * * * PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin python3 $HOME/.claude/skills/memory-sync/sync.py >> $HOME/.claude/memory-sync/cron.log 2>&1
```

macOS'ta aynı komutu bir `launchd` işi olarak kur (`StartCalendarInterval`); `cron` uykudaki makinede kaçan koşuyu yapmaz.
SSH anahtarın parola istiyorsa zamanlanmış koşu ancak anahtar ajanda yüklüyken çalışır; çalışmazsa oturum uyarısı bunu söyler.

Oturum uyarısı için `sync.py hook` komutunu SessionStart'a bağla (`hooks/settings.example.json`); `kur.sh --skills ...,memory-sync` bunu kendisi yapar.

## Sınırlar

- Yalnız `init` ile kurulan dizinleri eşitler: notlar. Skill, hook ve ajan dosyaları eşitlenmez.
- Bir notun adı bir tarafta değiştirilirse bu "sil + yeni" olarak görülür; öteki tarafta eski ad değişmediyse silinir, değiştiyse çakışma olur.
- Alt dizinler eşitlenmez.
- Öteki taraftaki yazma tam olarak atomik değildir: rsync ile gerçek bir "denetle ve yaz" yoktur. Yazma betiği denetimle taşımayı aynı `sh` içinde arka arkaya yapar; o birkaç milisaniyede öteki makinede yazılan bir not yine ezilebilir. Bir düzenleyici notu açık tutup eski dosyaya yazmayı sürdürürse taşımadan sonraki yazısı da kaybolur. Bu makinede de yeniden okuma ile yazma arasında aynı büyüklükte bir pencere kalır. İki yanda da yazmadan önce alınan yedek (`yedekler/`) kurtarma yoludur.
- Öteki taraftaki not listesi tek bir anın fotoğrafı değildir: liste okunurken değişen bir not ya indirilen içeriğin özetle tutmamasıyla ya da yazmadan önceki ikinci okumayla yakalanır, koşu durur.
- Gerçek kullanımda bugüne kadar yalnız kopyalama görüldü. Birleştirme, çakışma, silme ve güvenlik ağı test dizinleriyle sınandı (`tests/test_sync.py`), iki gerçek makine arasında henüz yaşanmadı.
