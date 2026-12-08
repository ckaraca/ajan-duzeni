# Kural belgede, otorite kodda, kalkan testte

| Yer | Ne taşır |
|---|---|
| Belge | "Cüzdandan para yalnız tek bir yerden çıkar." Ajan da insan da unutur. |
| Kod | Kararı veren tek fonksiyon. Başka yerde aynı karar yazılmaz. |
| Test | Kaynak kodu okur; otoriteyi atlayan her yazıcıyı bulur ve kırılır. |

Kalkan testi davranışı değil kodun **biçimini** denetler.
Bu yüzden henüz yazılmamış kodu da korur: yarın eklenen bir dosya da taramaya girer.
Linter sözdizimini bilir; kalkan alan kuralını bilir: kim para yazabilir, kim kimlik okuyabilir.

## Çalışan örnek

[`kalkan-testi/`](kalkan-testi/) içinde bir otorite (`src/cuzdan/harca.mjs`), onu doğru kullanan bir dosya
ve kalkan (`kalkan.test.mjs`) var. Bağımlılık yok:

```bash
node --test sablonlar/kalkan-testi/kalkan.test.mjs
```

Denemek için `src/` altına `UPDATE cuzdan ...` yazan bir dosya ekle; kalkan dosyanın adını vererek kırılır.

## Kalkan örnekleri

- Yapay zekâ aracı kiracı sınırı: kaynak kimliği alıp firma değeriyle sınırlamayan araç.
- Kimlik satırı sızıntısı: kullanıcı tablosunu sütun seçmeden okuyup istemciye veren yol.
- Para yazıcıları: bakiyeyi otoriteyi atlayarak değiştiren her dosya.
- Transaction içinde dış çağrı: veritabanı işlemi açıkken ağa çıkan kod.
- Durum sözlüğü eşliği: koddaki dizi, şema anlık görüntüsü ve veritabanında kurulu kısıt aynı mı.

## Sınırları

- **Bilinen istisnalar testin içinde, gerekçesiyle yazılır.** Yeni istisna eklemek görünür bir karardır. İstisna listesi de bayatlamamalı: artık yazmayan istisna testten silinir.
- **Hedefli test koşusu tarama testini kaçırır.** Yalnız değişen dosyanın testini koşan bir akış, kalkanı hiç çalıştırmaz. Tarama testleri her PR'da tam koşar.
- **Sınıflandırıcının varsayılanı "güvenli" ise sistem açık kalır.** Tanımadığı biçimi geçiren tarama, ilk yeni biçimde kördür. Pozitif liste yaz: neye izin verildiğini say, gerisini reddet.
- **Yanlış dizini taramak sessiz bir yeşildir.** Kalkan önce taradığı kümenin boş olmadığını ve otoritenin içinde olduğunu doğrular.
- **Kalkanın kendisi de delik taşır.** Düzenli ifade her yazım biçimini yakalamaz; kalkan ikinci göz ve kod incelemesinin yerine geçmez.
