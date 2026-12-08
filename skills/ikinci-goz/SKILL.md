---
name: ikinci-goz
description: Yazılan kodu başka bir model ailesine (Google Antigravity CLI üzerinden Gemini) yalnız okutup bağımsız inceleme alır; model yalnız verilen dizini görür. Kullanıcı "ikinci göz", "başka modele incelet", "gemini'ye sor", "agy", "bağımsız inceleme" dediğinde ya da para, güvenlik, yetki veya veri kaybı riski taşıyan bir değişiklik birleşmeden önce kullan.
---

# ikinci-goz

Aynı model kendi körlüğünü görmez.
Bu skill kodu başka bir model ailesine okutur; kararı yine kullanıcı verir.
İstem ve kurallar: [`istemler/ikinci-goz.md`](../../istemler/ikinci-goz.md).

## Kural

- Dışarıya yalnız **kod** gider. Veri, sır, `.env`, müşteri kaydı, günlük asla.
- `--dir` her zaman bir git worktree'sinin köküdür, ana checkout değil. Betik git'in yok saydığı yerel sır dosyası (`secrets/`, `.env*`), `.ssh` ya da ev dizini görürse çalışmaz.
- Varsayılan salt okunurdur. `--write` yalnız kullanıcı istediğinde.
- agy, bubblewrap isim alanında koşar: `$HOME`, `/home`, `/tmp` ve `/var/tmp` boş görünür, ortam değişkenleri izin listesiyle temizlenir (jetonlar geçmez), yazılabilir tek yer agy'nin kendi ayar dizinidir. Kök dosya sisteminin geri kalanı (`/etc`, `/srv`, `/opt`, `/var`) salt okunur görünür; orada sır tutuyorsan betikteki `hide_args`'a ekle.
- Bulgu tek modeldense önce doğrula; iki model aynı satırı gösterdiyse gerçek say ve teste yaz.

## Kullanım

```bash
git worktree add ../inceleme-<dal> <dal>
~/.claude/skills/ikinci-goz/scripts/agy-run --dir ../inceleme-<dal> --prompt-file /yol/istem.md
```

- Çıktı: stdout modelin yanıtı; stderr model, süre ve token satırı.
- Çıkış 3: yanıt boş, araç reddedildi ya da hata. Bu durumda inceleme **yapılmamıştır**; sonucu "temiz" sayma.
- Uzun bağlamı isteme yazma; dosyaları worktree'ye koy ve yolunu ver (istem 120 KB ile sınırlı).

## Gerekenler

- [Antigravity CLI](https://antigravity.google/) (`agy`), kendi hesabınla oturum açılmış.
- `bubblewrap` (`apt install bubblewrap`): isim alanı kurulamıyorsa betik agy'yi çalıştırmaz.
- Antigravity SSS'si: başka bir harness'tan alt ajan olarak çağırmak serbest; Antigravity girişini ya da jetonunu üçüncü taraf yazılımda kullanmak yasak. Bu betik `agy`'nin kendisini çağırır; jetonu okumaz, taşımaz. Kullanmadan önce güncel koşulları oku.

## Öteki aileler

- OpenAI Codex CLI: [openai/codex-plugin-cc](https://github.com/openai/codex-plugin-cc) Claude Code içinden ağsız kum havuzunda çağırır.
- Aynı anda en fazla iki paralel Codex işi: [`hooks/codex-parallel-guard.py`](../../hooks/codex-parallel-guard.py).
