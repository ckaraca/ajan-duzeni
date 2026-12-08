# İkinci göz başka bir aileden gelir

Aynı model kendi körlüğünü görmez.
Kodu yazan model inceleyince, yazarken kaçırdığını incelerken de kaçırır.
İkinci göz başka bir model ailesinden gelir ve kararı insan verir.

## Düzen

| Rol | Ne yapar |
|---|---|
| Yazan | Kodu yazar, testleri koşar, iki raporu birleştirir |
| İkinci göz (başka aile) | Yalnız kodu okur, bulgu yazar, hiçbir şeyi değiştirmez |
| İnsan | Hangi bulgunun düzeltileceğine ve birleştirmeye karar verir |

Bulguların ağırlığı:

- **İki model aynı satırı gösterdi:** gerçek sayılır, teste yazılır.
- **Tek model gösterdi:** önce doğrula. Hatayı tetikleyen girdiyi bul ya da bulgunun yanlış olduğunu kodla göster.
- **Hiçbiri göstermedi:** temiz demek değildir. Neye bakıldığını yaz (bkz. [kapsam-once.md](kapsam-once.md)).

Güvenlik taramasında sıra tersine döner: ucuz model dosya dosya bulur, güçlü model eler.

## Kural

- Dışarıdaki modele yalnız **kod** gider: dal farkı ve okuması gereken dosyalar. Veri, sır, `.env`, müşteri kaydı, günlük asla.
- İnceleyen model yalnız o dizini görür ve yazamaz. Ağsız bir kum havuzu ya da salt okunur bağlama kullan.
- Başarıyı çıkış koduna değil cevabın kendisine bak: boş cevap ya da reddedilen bir araç, inceleme yapılmamış demektir.

## Araçlar (Aralık 2026)

Model adları her ay değişir; roller kalır.

- **Codex CLI** (OpenAI): Claude Code içinden [openai/codex-plugin-cc](https://github.com/openai/codex-plugin-cc) ile ya da `codex exec` ile, ağsız kum havuzunda.
- **agy** (Google Antigravity CLI): yalnız tek dizini gören bir isim alanında, [`skills/ikinci-goz`](../skills/ikinci-goz/) içindeki `agy-run` ile. Antigravity SSS'sine göre başka bir harness'tan alt ajan olarak çağırmak serbest; Antigravity girişini ya da jetonunu üçüncü taraf yazılımda kullanmak yasak. Kullanmadan önce güncel koşulları oku.
- **deepsec** + ucuz bir model: dosya dosya tarama; bulguyu güçlü bir model eler.

Aynı anda kaç iş koştuğunu bir hook sınırlar: [`hooks/codex-parallel-guard.py`](../hooks/codex-parallel-guard.py).

## İnceleme istemi

```text
Bu dalı incele. Yalnız okursun; hiçbir dosyayı değiştirme, hiçbir komutu ağa çıkarak koşma.

Değişiklik: <dal farkının yolu ya da commit aralığı>
Okuman gereken dosyalar: <yollar>
Bu değişikliğin amacı: <bir cümle>
Kuralları taşıyan belge: <CLAUDE.md, AGENTS.md ya da kural dosyası>

Aradığın şey doğruluk hatası: yanlış hareket eden para, kiracı ya da yetki sınırının aşılması,
kaybolan veri, sessizce yutulan hata, yarış durumu, kuralı çiğneyen yeni kod.
Biçim ve zevk yorumu yazma.

Her bulgu için:
- dosya:satır
- hata nedir (bir cümle)
- onu tetikleyen somut girdi ya da durum
- önem: kritik / önemli / küçük
- emin değilsen "doğrulanmalı" yaz; uydurma

Raporun ilk satırı: "<N> dosyanın <M>'si okundu." Okumadığın dosyaları say.
Bulgu yoksa "bulgu yok" yaz ve neye baktığını listele.
```
