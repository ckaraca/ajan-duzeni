#!/usr/bin/env python3
"""PreToolUse hook: sırrın DEĞERİ ajanın eline geçmesin.

Ajan dosya okur, komut çalıştırır ve gördüğü her şey konuşma kaydına girer. Bir
sır bir kez araç çıktısına düştüyse artık transkriptte, günlükte ve belki bir
sağlayıcının sunucusundadır. Doğru akış: ajan tek satırlık komutu verir,
operatör kendi terminalinde koşar, ajan sonucu değeri görmeden doğrular.

Doğduğu olay: bir ajan parolayı okumak için sır dosyasını kabuğa yükledi
(`source .env`); özel karakterli parola kabukta yorumlandı ve ekrana basıldı.
İkinci olay: ajan rastgele bir anahtar üretip sır dosyasına yazmak istedi.

Reddedilenler (sır yolu = SECRET_GUARD_DIRS altındaki her dosya, alt dizinler dahil, ya da .env*;
.enc, .example, .sample, .template hariç):
- Edit/Write ile sır yoluna yazmak; kaynak dosyaya düz metin özel anahtar yazmak
- Codex: aynısı apply_patch ile (yama başlıklarındaki yollar ve eklenen satırlar); liste biçimli komut
- `source` / `.` ile sır dosyası yüklemek
- sır dosyasını ekrana basan okuyucular (cat, head, grep, sed, ...), çıktı
  /dev/null'a ya da değeri göstermeyen bir tüketiciye (wc, sha256sum, cmp)
  gitmiyorsa
- `sops -d` çıktısını ekrana basmak (cmp/sha256sum'a borulamak serbest)
- echo/printf ile SECRET/TOKEN/PASSWORD/API_KEY adlı bir değişkeni basmak
- sır yoluna yönlendirme ya da tee ile yazmak
- aynı komutta anahtar üretip (openssl rand, pwgen, /dev/urandom) sır yoluna dokunmak
- düz metin sır yolunu `git add` etmek
- sır yolunu `$(...)`, ters tırnak, eval ya da `bash -c` içinde kullanmak (denetlenemez biçim)

Bu bir kum havuzu DEĞİLDİR: kararlı bir ajan dosyayı başka yoldan okuyabilir.
İzin kipi, gitleaks ve "sızan sır önce iptal edilir" kuralıyla birlikte bir
katmandır. Bozuk ya da beklenmeyen girdide hiçbir karar vermez (exit 0).

Ayar: SECRET_GUARD_DIRS (virgülle dizin adları, varsayılan "secrets").
"""
import json
import os
import posixpath
import re
import shlex
import sys

SECRET_VAR = re.compile(r"\$\{?[A-Za-z0-9_]*(SECRET|TOKEN|PASSWORD|PASSWD|API_?KEY|PRIVATE_KEY|CREDENTIAL)[A-Za-z0-9_]*",
                        re.IGNORECASE)
PRIVATE_KEY = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----")
ENV_FILE = re.compile(r"(?:^|/)\.env(?:\.[A-Za-z0-9_-]+)?$", re.IGNORECASE)
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
PATCH_START = re.compile(r"\*\*\*\s*begin patch", re.IGNORECASE)
SAFE_SUFFIX = (".enc", ".example", ".sample", ".template", ".dist")
READERS = {"cat", "less", "more", "head", "tail", "bat", "batcat", "xxd", "od", "hexdump", "strings", "nl",
           "tac", "base64", "grep", "egrep", "fgrep", "rg", "awk", "gawk", "sed", "cut", "sort", "uniq",
           "jq", "yq", "column", "paste", "diff", "view"}
QUIET_FLAGS = {"-q", "--quiet", "-c", "--count", "-l", "--files-with-matches", "-L", "--files-without-match"}
SAFE_CONSUMERS = {"wc", "sha256sum", "sha1sum", "md5sum", "b2sum", "cmp", "true"}
GENERATORS = re.compile(r"\bopenssl\s+rand\b|\bpwgen\b|/dev/u?random|\bgpg\s+--gen-random\b")
PREFIXES = {"sudo", "command", "builtin", "exec", "nohup", "time"}


def secret_dirs():
    return [d.strip().strip("/") for d in os.environ.get("SECRET_GUARD_DIRS", "secrets").split(",") if d.strip()]


def is_secret_path(path):
    if not isinstance(path, str) or not path:
        return False
    p = path.replace("\\", "/").strip("'\"")
    if not p.strip("/."):
        return False
    p = posixpath.normpath(p)  # secrets//x, secrets/./x, x/../secrets/y
    if p.lower().endswith(SAFE_SUFFIX):
        return False
    if ENV_FILE.search(p):
        return True
    # sır dizininin altındaki her dosya, alt dizinler dahil; büyük-küçük harf duyarsız dosya sistemleri için IGNORECASE
    return any(re.search(rf"(?:^|/){re.escape(d)}/[^\s]+$", p, re.IGNORECASE) for d in secret_dirs())


def mentions_secret(text):
    """Metinde sır yolu geçiyor mu. Kabuk tırnak ve kaçışları birleştirir (sec"rets"/x, sec\\rets/x, '.e'nv);
    ham bölmenin yanında shlex belirteçleri de denetlenir, iç içe düzeyler için bir kez daha."""
    words = re.split(r"[\s'\"=<>|;&()`$]+", text)
    # sigorta: kabuk açılımını yeniden kurmuyoruz; tırnak, kaçış, boş açılım ($@ $* ${...} $'), glob ([s]) silinmiş
    # bir varyant da denetlenir. shlex'in ayrıştıramadığı metin (ör. "# '" yorumu) böylece açıkta kalmaz.
    flat = re.sub(r"\$(?:[@*]|\{[^}]*\}|(?=['\"]))", "", text)
    flat = re.sub(r"\[(\w)[^\]]*\]", r"\1", re.sub(r"['\"\\]", "", flat))
    words += re.split(r"[\s=<>|;&()`$]+", flat)
    for _ in range(2):
        try:
            text = " ".join(shlex.split(text))
        except ValueError:
            break
        words += re.split(r"[\s=<>|;&()`$]+", text)
    return any(is_secret_path(w) for w in words)


def split_top(command):
    """Komutu tırnak dışındaki ; & && || ve satır sonundan boru hatlarına, her hattı | ile aşamalara böler."""
    pipelines, stages, cur, quote, i = [], [], [], None, 0
    while i < len(command):
        ch = command[i]
        nxt = command[i + 1:i + 2]
        if quote:
            cur.append(ch)
            if ch == "\\" and quote == '"' and nxt:
                cur.append(nxt)
                i += 1
            elif ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
            cur.append(ch)
        elif ch == "&" and ((cur and cur[-1] in "<>") or nxt == ">"):
            cur.append(ch)  # yönlendirme (2>&1, &>), ayırıcı değil
        elif ch == "|" and nxt != "|":
            stages.append("".join(cur))
            cur = []
        elif ch in ";&\n" or (ch == "|" and nxt == "|"):
            stages.append("".join(cur))
            pipelines.append(stages)
            stages, cur = [], []
            if nxt == ch and ch in "&|":
                i += 1  # && ya da ||
        else:
            cur.append(ch)
        i += 1
    stages.append("".join(cur))
    pipelines.append(stages)
    return [[s.strip() for s in p if s.strip()] for p in pipelines if any(s.strip() for s in p)]


def parse_stage(stage):
    """(komut adı, argümanlar, stdout hedefleri, tüm yazma hedefleri)."""
    try:
        toks = shlex.split(stage)
    except ValueError:
        toks = stage.split()
    while toks and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", toks[0]) or toks[0] in PREFIXES):
        toks.pop(0)
    if toks and toks[0] == "env":
        toks.pop(0)
        while toks and "=" in toks[0] and not toks[0].startswith("-"):
            toks.pop(0)
    args, stdout, writes, i = [], [], [], 0
    while i < len(toks):
        t = toks[i]
        m = re.match(r"^(\d*|&)(>>?)(.*)$", t)
        if m and not t.startswith(">&") and not re.match(r"^\d*>&\d", t):
            fd, target = m.group(1), m.group(3)
            if not target and i + 1 < len(toks):
                target = toks[i + 1]
                i += 1
            writes.append(target)
            if fd in ("", "1", "&"):
                stdout.append(target)
        elif re.match(r"^\d*<", t):
            if t in ("<", "0<") and i + 1 < len(toks):
                args.append(toks[i + 1])
                i += 1
            else:
                args.append(re.sub(r"^\d*<", "", t))
        else:
            args.append(t)
        i += 1
    name = os.path.basename(args[0]) if args else ""
    return name, args[1:], stdout, writes


def opaque_parts(command):
    """$(...), ters tırnak, eval ve sh -c içerikleri. `$(cat <<EOF ...)` (commit mesajı gibi metin) hariç."""
    parts = re.findall(r"\$\(([^()]*)\)", command) + re.findall(r"`([^`]*)`", command)
    parts = [p for p in parts if not re.match(r"\s*cat\s+<<", p)]
    parts += re.findall(r"\beval\s+(.+)", command)
    parts += re.findall(r"\b(?:ba|z|da|k)?sh\s+(?:-\w+\s+)*-[A-Za-z]*c[A-Za-z]*\s+(.+)", command)
    return parts


def judge(command):
    if not isinstance(command, str) or not command.strip():
        return None
    if any(mentions_secret(p) for p in opaque_parts(command)):
        return ("sır yolu denetlenemeyen bir kabuk biçiminde ($(...), ters tırnak, eval ya da sh -c). "
                "Düz bir komut kullan: stat <yol>, test -s <yol>, sha256sum <yol>.")
    if mentions_secret(command) and GENERATORS.search(command):
        return ("anahtar üretmek ve sır yoluna dokunmak aynı komutta. Üretilen değer transkripte girer. "
                "Komutu kullanıcıya ver, kullanıcı kendi terminalinde koşsun; sen yalnız dosyanın varlığını doğrula.")
    for stages in split_top(command):
        for idx, stage in enumerate(stages):
            name, args, stdout, writes = parse_stage(stage)
            # kabuk sarmalayıcısı (bash -c, -lc, -co pipefail, -Oc, konumsal parametreler): hangi argümanın betik
            # olduğunu taklit etmeye çalışmadan, herhangi bir argümanda sır yolu varsa denetlenemez biçimdir
            if (name in SHELLS and any(re.fullmatch(r"[-+][A-Za-z]*c[A-Za-z]*", a) for a in args)
                    and any(mentions_secret(a) for a in args)):
                return ("sır yolu denetlenemeyen bir kabuk biçiminde (sh -c ve argümanları). "
                        "Düz bir komut kullan: stat <yol>, test -s <yol>, sha256sum <yol>.")
            paths = [a for a in args if not a.startswith("-")]
            nxt = parse_stage(stages[idx + 1])[0] if idx + 1 < len(stages) else None
            hidden = bool(stdout) and all(t == "/dev/null" for t in stdout)
            safe_out = hidden or nxt in SAFE_CONSUMERS
            if name in ("source", ".") and any(is_secret_path(p) for p in paths):
                return ("sır dosyasını kabuğa yükleme: özel karakterli bir değer yorumlanıp ekrana basılabilir. "
                        "Değeri gereken komutu kullanıcı koşsun.")
            if any(is_secret_path(w) for w in writes) or (name == "tee" and any(is_secret_path(p) for p in paths)):
                return "sır dosyasını ajan yazmaz; değeri kullanıcı kendi terminalinde girer."
            if name in ("echo", "printf") and any(SECRET_VAR.search(a) for a in args) and not safe_out:
                return "sır taşıyan bir değişkeni ekrana basma; boş olup olmadığını `test -n \"$AD\"` ile sına."
            if name in READERS and any(is_secret_path(p) for p in paths) and not safe_out:
                if name in ("grep", "egrep", "fgrep", "rg", "diff") and QUIET_FLAGS & set(args):
                    continue
                if name == "cut" and "-d=" in args and "-f1" in args:
                    continue
                return ("sır dosyasının içeriğini ekrana basma. Varlık için stat ya da test -s, "
                        "eşitlik için sha256sum ya da cmp -s kullan; anahtar adları için cut -d= -f1.")
            if name == "sops" and ("-d" in args or "--decrypt" in args) and not safe_out:
                return ("çözülmüş sırrı ekrana basma. Karşılaştırma için: "
                        "sops -d <dosya>.enc | cmp -s - <düz dosya> && echo aynı")
            if name == "git" and args[:1] == ["add"] and any(is_secret_path(p) for p in args[1:]):
                return "düz metin sır dosyası git'e eklenmez; yalnız şifreli .enc kopyası eklenir."
    return None


def _argv(value):
    argv = [str(v) for v in value]
    while argv and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", argv[0]) or argv[0] in PREFIXES | {"env"}):
        argv.pop(0)  # env X=1, sudo, exec ...: asıl komuta in
    return argv


def as_text(value):
    """Codex listeyle de gönderebilir: ["apply_patch", "<yama>"] ya da düz argv."""
    if isinstance(value, list):
        argv = _argv(value)
        if argv and argv[0] == "apply_patch":
            return "\n".join(argv[1:])
        return shlex.join(argv)
    return value if isinstance(value, str) else None


def patch_files(patch):
    """Codex yamasındaki (yol, eklenen satırlar) çiftleri. Başlık bas/son boşluk, büyük-küçük harf ve CR'ye
    toleranslı okunur: '***' ile başlayan ve 'file'/'move' içeren her satır başlıktır, ':' sonrası yoldur."""
    files, cur = [], None
    for line in patch.replace("\r", "\n").split("\n"):
        s = line.strip()
        if s.startswith("***") and re.search(r"file|move", s, re.IGNORECASE):
            cur = [s.split(":", 1)[1].strip() if ":" in s else s, []]
            files.append(cur)
        elif cur and line.startswith("+"):
            cur[1].append(line[1:])
    return [(p, "\n".join(added)) for p, added in files]


def judge_write(path, content):
    if is_secret_path(path):
        return "sır dosyasına ajan yazmaz; değeri kullanıcı kendi terminalinde girer."
    if (isinstance(content, str) and PRIVATE_KEY.search(content)
            and not re.search(r"(?:^|/)(?:tests?|__tests__|fixtures|testdata)/", str(path))):
        return "düz metin özel anahtar kaynak ya da yapılandırma dosyasına yazılmaz."
    return None


def judge_patch(patch):
    return next(filter(None, (judge_write(p, added) for p, added in patch_files(patch or ""))), None)


def main():
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(event, dict) or not isinstance(event.get("tool_input"), dict):
        return 0
    tool, inp = event.get("tool_name"), event["tool_input"]
    reason = None
    if tool in ("Edit", "Write", "MultiEdit"):
        reason = judge_write(inp.get("file_path") or "", inp.get("content") or inp.get("new_string") or "")
    elif tool == "apply_patch":
        patch = next((as_text(inp[k]) for k in ("command", "patch", "input") if as_text(inp.get(k))), "")
        reason = judge_patch(patch)
    elif tool == "Bash":
        command = as_text(inp.get("command"))  # liste biçimi shlex.join ile dizgi olur, tek yoldan denetlenir
        # kabuktan çağrılan apply_patch (heredoc ya da argüman): yama da denetlenir
        reason = (judge_patch(command) if command and PATCH_START.search(command) else None) or judge(command)
    if not reason:
        return 0
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": "secret-guard: " + reason,
        }
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
