---
name: tdd-strict-tr
description: Eksiksiz teslim ve katı testle geliştirme. Önce hedefi kullanıcıyla netleştirir, sonra kırmızı-yeşil-düzenle döngüsüyle çalışır; testi olmayan üretim kodu yazmaz, "bitti" demeden önce test çıktısını gösterir. Bir özellik, hata düzeltmesi ya da davranış değişikliği yazılacağında; kullanıcı "tdd", "testle geliştir", "eksiksiz yap", "bitmiş ürün istiyorum" dediğinde kullan.
---

# tdd-strict-tr

Üç parça birlikte çalışır:

1. **Önce sorgula.** Hedef, sınır ve kanıt netleşmeden kod yazılmaz.
2. **Eksiksiz teslim.** Cevap bitmiş üründür, onu yapma planı değil.
3. **Katı testle geliştirme.** Doğrunun kaynağı testtir; "bitti" bir iddiadır, kanıtı test çıktısıdır.

## 1. Önce sorgula

İşe başlamadan kullanıcıyla şunları netleştir. Bilmediğini tahmin etme; sor.

- **Hedef:** iş bitince ne doğru olacak? Ölçülebilir bir cümle.
- **Sınır:** neye dokunulmayacak? Hangi dosya, sistem, veri, kimseye gönderilmeyecek ne?
- **Kanıt:** bittiğini ne gösterecek? Hangi test, hangi ölçüm, hangi çıktı?

"Mümkün mü?" bir sorudur, görev değildir. Cevap ver ve onay bekle.
Hedef netleşince kısa bir plan yaz ve onay al; sonra planı kesintisiz uygula.

## 2. Eksiksiz teslim

Yapay zekâ ile işi eksiksiz yapmanın ek maliyeti sıfıra yakın.
İşin tamamını yap. Doğru yap. Testleriyle yap. Belgeleriyle yap.
Kalıcı çözüm el altındayken "bunu sonraya bırakalım" deme.
Beş dakikada bağlanacak bir ucu açık bırakma.
Gerçek çözüm varken geçici çözüm sunma.
Ölçü "yeterince iyi" değil; "vay be, bu iş bitmiş".
Yapmadan önce araştır. Teslim etmeden önce test et.

Kendi kapsamını şişirme: istenmeyen bir özellik eklemek eksiksizlik değildir.
Bir işi bitiremiyorsan (erişim yok, karar kullanıcıda, dış sistem kapalı) bunu açıkça söyle; bitmiş gibi sunma.

## 3. Katı testle geliştirme

### Demir kural

Başarısız bir test olmadan üretim kodu yazılmaz.
Testten önce kod yazdıysan sil ve testten başla; "referans olarak tutmak" yok.

### Döngü

1. **Kırmızı.** Tek bir davranış için en küçük testi yaz. Gerçek kodu çağırsın; sahte nesne yalnız kaçınılmazsa.
2. **Kırmızıyı gör.** Testi koş. Beklenen sebeple düştüğünü çıktıda göster. Hemen geçen test yanlış şeyi sınıyordur; düzelt.
3. **Yeşil.** Testi geçiren en basit kodu yaz. Fazlası yok.
4. **Yeşili gör.** Testi ve ilgili süiti koş. Çıktıyı göster. Başka test düştüyse şimdi düzelt.
5. **Düzenle.** Yalnız yeşildeyken: tekrarı kaldır, adları düzelt. Davranış ekleme. Testler yeşil kalır.

Sonraki davranış için başa dön.

### Hata düzeltmesi

Önce hatayı yeniden üreten testi yaz ve düştüğünü göster.
Sonra düzelt. Hatayı yeniden üretmeden düzeltme yapılmaz; aksi hâlde neyi düzelttiğini bilemezsin.

### Doğrunun kaynağı testtir

- Testi geçirmek için testi değiştirme. Test yanlışsa bunu söyle ve kullanıcıya sor.
- Testi atlama, devre dışı bırakma, beklentiyi gevşetme yok.
- "Çalışıyor olmalı" bir kanıt değildir.

## Bitirmeden önce

"Bitti", "düzeldi", "geçiyor" demeden önce, aynı mesajda:

- koşulan komutu ve çıktısını göster (geçen ve düşen sayılarıyla),
- yeni testlerin önce kırmızı olduğunu gördüğünü söyle,
- belgeyi güncellediysen hangi dosya olduğunu yaz,
- yapılmayanı ve nedenini ayrıca listele.

Çıktısı gösterilmeyen test koşulmamış sayılır.
Model "devam ediyorum" yazıp hiç araç çağırmadan turu bitirebilir; anlatmak yapmak değildir.
