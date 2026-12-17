# İki ajan, tek düzen: Claude Code ve Codex

Aynı projede iki ajan çalışıyorsa iki ayrı kural dosyası, iki ayrı skill dizini ve iki ayrı hook ayarı olur.
Elle tutulan kopya kaynaktan sapar.
Sapma da kimsenin bakmadığı yerde olur: ikinci ajan eski kurallarla çalışır, hook'u hiç çalışmaz, kimse fark etmez.

Bu şablon bir gerçek olaydan çıktı.
Bir projede elle kopyalanan `AGENTS.md` on gün içinde kaynaktan saptı: eski sunucu adresi, eksik kurallar.
İkinci ajanın sır koruma hook'u dokuz oturum boyunca hiç çalışmadı.
Hook'un JSON testleri yeşildi, çünkü yalnız hook betiği sınanıyordu.
Ayar dosyasındaki komut dizesi hiç sınanmadı; ikinci ajanın ortamında o dize çözülmüyordu.

## Tek kaynak

| ne | kaynak | Claude Code | Codex |
|---|---|---|---|
| kurallar | `CLAUDE.md` | doğrudan | `.codex/config.toml`: `project_doc_fallback_filenames = ["CLAUDE.md"]` ([config.toml](iki-ajan/config.toml)) |
| skill'ler | `.claude/skills/` | doğrudan | `.agents/skills/`, [ajan-ayna.py](iki-ajan/ajan-ayna.py) üretir |
| hook'lar | aynı betikler | `settings.json` | `hooks.json` ([örnek](iki-ajan/hooks.json)) |

- Kökte `AGENTS.md` bırakma. Varsa Codex `CLAUDE.md` yerine onu okur.
- Codex talimat dosyalarını toplam 32 KiB'tan (`project_doc_max_bytes`) sonra keser ve sessizce devam eder.
  Kural dosyası büyüdükçe ayrıntıyı başka bir belgeye taşı.
- Bu üç koşulu da `ajan-ayna.py --check` denetler. Pre-commit'e bağla.
- Kural metni bir ajanın adını anacaksa ikisini birlikte ansın ("Claude/Codex").
  Skill kopyası bayt-bayt aynı kalabilmek için buna bağlı.
- Windows'ta sembolik bağ yerine kopya kullanılır, çünkü git orada bağları çoğu kurulumda düz dosya yapar.

## Codex'te hook'lar: dört tuzak

1. **Proje dizini değişkeni yok.** Claude Code hook'a `$CLAUDE_PROJECT_DIR` verir, Codex vermez.
   `"$CLAUDE_PROJECT_DIR/scripts/hook.py"` Codex'te `/scripts/hook.py` olur.
   Python dosyayı bulamayınca çıkış 2 döner ve Codex bunu "engelle" diye okur.
   Proje hook'unu git kökünden çağır: `"$(git rev-parse --show-toplevel)/scripts/hook.py"`.
   Kullanıcı düzeyindeki hook'larda `$HOME` iki ajanda da vardır.
2. **Güven verilmeyen hook çalışmaz.** Codex proje ve kullanıcı hook'larını yalnız güven verildiyse çalıştırır.
   Güven `/hooks` ile verilir ve `~/.codex/config.toml` `[hooks.state]` içinde dosyanın mutlak yolu ve içerik özetiyle tutulur.
   Bu yüzden her klon ve her worktree ayrı güven ister. `hooks.json` değişince güven düşer.
   Güven kaydı olmayan hook hata vermez, hiç çalışmaz.
3. **Düzenleme aracının adı `apply_patch`.** Matcher'daki `Write`/`Edit` takma ad olarak bu aracı seçer, ama hook'a
   giden `tool_name` `apply_patch` olur. Girdi `{"command": "<yama metni>"}` biçimindedir; `file_path` yoktur.
   Yollar yama başlıklarındadır (`*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:`).
   Codex bu başlıkları boşluk ve harf farkına toleranslı okur; hook en az onun kadar toleranslı okumalı.
   [secret-guard.py](../hooks/secret-guard.py) bunu yapar.
4. **Çıkış kodları.** İki ajanda da yalnız çıkış 2 (stderr'de sebeple) ya da JSON `deny` aracı durdurur.
   Çıkış 1, zaman aşımı ve bozuk JSON aracı durdurmaz. Hook çökerse koruma kapalı demektir.

Kabuk aracı iki ajanda da `Bash` adıyla ve `{"command": ...}` girdisiyle gelir.

## Kalkan: ayar dosyasındaki dize de sınanır

Hook'u yalnız JSON ile sınamak yetmez.
Ayar dosyasındaki komut dizesini de ajanın gerçekten verdiği ortamda çalıştır.
[`hooks/tests/test_hooks.py`](../hooks/tests/test_hooks.py) `AyarKomutlari` bunu `settings.example.json` ve
[iki-ajan/hooks.json](iki-ajan/hooks.json) için yapar.
Ortamdan iki grup değişken çıkarılır:

- **Proje değişkeni:** `CLAUDE_PROJECT_DIR` Codex'te yoktur.
- **`GIT_*`:** Test pre-commit içinde koşarken git `GIT_DIR` koyar. Bu durumda `git rev-parse --show-toplevel` kökü
  değil o anki dizini döndürür. Ajan oturumunda bu değişken yoktur, test de onu taklit etmelidir.

## Yine de

Hook bir kum havuzu değildir.
İkinci ajan başka bir sağlayıcıya gider: kural dosyasındaki her şey (sunucu adı, müşteri adı) o sağlayıcıya da gider.
Hangi bilginin hangi ajana girebileceği bir sözleşme kararıdır; insanda kalır.
