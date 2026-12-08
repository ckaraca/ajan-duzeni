---
name: find-session
description: Geçmiş Claude Code oturumlarını içeriğinden arar ve devam etmek için gereken cd + resume komutunu verir. Worktree'de başlatıldığı için editörün oturum listesinde görünmeyen oturumları bulur. Kullanıcı "/find-session", "o session nerede", "session'ı bulamıyorum", "eski oturumu bul", "hangi worktree'deydi", "reload sonrası kayboldu", "şu konuyu konuştuğumuz oturum" dediğinde devreye girer.
---

# Find-session - kaybolan oturumu bul

## Önce sınırlar

Yalnız arar ve devam komutunu raporlar; oturumu kendisi resume etmez. Gerçek son `cwd` transkript metadatasından okunur. Canlı oturum uyarısının yokluğu, oturumun kapalı olduğunu kanıtlamaz. İç muhakemeyi dökmeden eşleşme alıntısını, dizini ve sonucu göster.

## Önkoşullar

Bash 4+, jq, GNU find/date/coreutils, grep, sed ve procps gerekir:

```bash
sudo apt-get install -y bash jq coreutils findutils grep sed procps curl ca-certificates
```

Arama yereldir; transkript kökü `CLAUDE_PROJECTS_DIR` (varsayılan `$HOME/.claude/projects`) ile ayarlanır. Sonradan devam etmek için Claude CLI kurulu ve oturum açılmış olmalıdır: `claude --version`. Yoksa resmi kurulum komutu `curl -fsSL https://claude.ai/install.sh | bash`; arama bunu otomatik çalıştırmaz. Script: [find-session.sh](find-session.sh).

## Tek içgörü

Oturum kaybolmuyor, **başka klasörde duruyor**. Claude Code transkripti
`cwd`'ye göre ayrı bir proje klasörüne yazar:

```
~/.claude/projects/<kodlanmış-proje>/                        <- ana dizin
~/.claude/projects/<kodlanmış-proje>--claude-worktrees-<ad>/ <- worktree
```

`/resume` ve editörün oturum listesi yalnız **bulunduğun dizinin** klasörünü
okur. Worktree'de yürüttüğün çok turlu iş oradan hiç görünmez. "Böyle bir
oturumumuz vardı, bulamıyorum" cümlesinin neredeyse tamamı budur - reload'ın,
çökmenin ya da silinmenin sonucu değil.

Bunun sonucu: **kayıp oturum aramayla bulunur, hatırlamayla değil.** Klasör
adı da işe yaramaz, çünkü kodlama kayıplıdır - `ornek.com` ile
`ornek-com` aynı tireye ezilir, geri çözülemez. Gerçek yol yalnızca
transkriptin **içindeki** `cwd` alanında durur, ve o alan oturum boyunca
değişebilir (ana dizinde başlayıp worktree'ye geçmek olağan). Doğru olan
**son** `cwd`'dir.

## Kullanım

```bash
~/.claude/skills/find-session/find-session.sh <terim> [terim...] [seçenekler]
```

Terimler **VE**'lenir: hepsi aynı oturumda geçmeli, aynı mesajda olması şart
değil. Türkçe `i/ı/İ/I` ailesi otomatik denk sayılır (grep ve jq'nun Unicode
katlaması İngilizce'dir, tek gerçek boşluk budur).

| Seçenek | Ne yapar |
|---|---|
| `--days N` | Kaç gün geriye (varsayılan 30) |
| `--context N` | Oturum başına alıntı sayısı (varsayılan 3) |
| `--limit N` | En çok N oturum (varsayılan 10) |
| `--roots P` | Yalnız bu önekli proje klasörleri |
| `--deep` | Asistan cevaplarında da ara |
| `--all` | Alt ajan transkriptlerini de tara |

1. [ ] İki ayırt edici terimle ara; her terim uygun mesaj korpusunda bulunmalı.
2. [ ] Sonuç yoksa 1. adıma dön: `--days` büyüt, sonra `--deep`, alt ajan aranıyorsa `--all` kullan.
3. [ ] Son `cwd` ve oturum etkinliğini doğrula. Dizin yoksa veya belirsizse 1. adıma dön; kodlanmış klasör adından yol uydurma.
4. [ ] Alıntı, dizin ve devam komutunu raporla. Ayrıştırma hatasında sonuçların eksik olduğunu ve dosya yolunu belirt; hatayı giderip 1. adımdan tekrar ara. Çıkış 4 eksik sonuç, çıkış 0 tamamlanmış aramadır.

## Neden yalnız insan sözlerinde arar

Varsayılan filtre `dream/harvest.sh` ile aynı:

```
type=="user" && isMeta!=true && isSidechain!=true && promptSource!=null
```

"kurumsal eposta" ifadesi araç çıktılarında, dosya içeriklerinde ve diff'lerde
binlerce kez geçer. Aradığın oturum o cümleyi **senin kurduğun** oturumdur.
Bu filtre olmadan sonuç listesi her seferinde gürültüye döner - skill'in tek
başarısızlık modu budur. `--deep` bu filtreyi asistan metinlerini de alacak şekilde gevşetir; `--all` sidechain dışlamasını ayrıca kaldırır; alt ajan kullanıcı kaydında `promptSource` olmasa da meta olmayan metni alır. Araç sonucu metinleri insan sözü sayılmaz.

Alıntılar eşleşmenin **etrafından** kesilir, mesajın başından değil:
yapıştırılmış 5000 karakterlik bir PRD'nin ilk satırı neden eşleştiğini
söylemez.

## Çıktıyı okuma

```
━━━ fc4fd6d3-ed95-443a-9076-366aafc2a3f3
  dizin     .../.claude/worktrees/email-tenant-order
  dal       feat/email-tenant-order
  etkinlik  23.08 23:16 → 05.09 23:20 · 44 söz · 15 eşleşme
  not       worktree oturumu - ana dizinin listesinde GÖRÜNMEZ
  devam     cd '...' && claude --resume fc4fd6d3-...
```

Sıralama **son etkinliğe** göredir, eşleşme sayısına göre değil: "az önce
üzerinde çalıştığımız oturum" sorusunun cevabı hemen hemen her zaman en
üsttedir. `söz` sayısı gerçek bir işaret - 2 sözlük oturumlar genelde tek
seferlik prompt koşumlarıdır, aradığın çok turlu iş değildir.

## Kapılar

**`durum UYARI: bu oturum ŞU AN CANLI` çıkarsa ikinci kopya AÇMA.** Aynı
worktree'de iki oturum çalışırsa karşı taraf `git add -A` ile senin işini
yutar. Önce `ps -o pid,lstart,args -p <pid>` ile kimin koştuğuna bak.

**Worktree oturumunu ana dizinden resume etme.** `devam` satırındaki `cd`
tesadüf değil: oturumun bütün yolları o worktree'ye bakar, ve ana checkout
paylaşımlıdır - orada dal değiştirmek başka oturumların altını oyar.

**Editörde kalmak istiyorsan** worktree'yi klasör olarak aç; oturum listede
çıkar. Terminalden `cd` + `--resume` daha hızlıdır.

## Sistemdeki yeri

| Araç | Sorusu |
|---|---|
| `find-session` (bu skill) | "O oturum neredeydi?" - tek oturumu bulur, devam komutunu verir |
| `dream` | "Dün ne öğrendim?" - son 24 saatin tamamını hafızaya karşı okur |
| `memory-curation` | "İndeks şişti" - MEMORY.md'yi LEGEND.md'ye ayıklar |

İkisi de aynı transkript korpusunu okur; `dream` zaman penceresiyle, bu skill
içerikle keser.

İlgili hafıza: `gotcha-worktree-sessions-hidden-from-resume`,
`gotcha-two-sessions-one-worktree`, `gotcha-shared-workingdir-branch-switch`.

[Üç değerlendirme senaryosu](evals/prompts.md) ve [arama regresyon testleri](scripts/__tests__/find-session.test.mjs) sonuçların sınırlarını doğrular.
