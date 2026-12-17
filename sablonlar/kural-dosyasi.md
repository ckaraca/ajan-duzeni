# Kural dosyası şablonu

Biriminizin "bunu asla yapma" listesi.
Her kural bir olaydan doğar ve bir tarih taşır; tarihi olmayan kural tartışılamaz, ne zaman kalkacağı da bilinmez.

Bu dosya `CLAUDE.md`, `AGENTS.md` ya da kendi araçlarınızın okuduğu talimat dosyasıdır.
Ajan da insan da onu okur; ikisi de unutur.
Bu yüzden önemli kural dosyada kalmaz, merdivende yukarı çıkar.

## Merdiven

| Basamak | Ne taşır | Ne zaman |
|---|---|---|
| Not | Okunur; baskı altında atlanır | İlk gün, her kural buradan başlar |
| Skill | Yöntem; ihtiyaç anında yüklenir | Birkaç adımlı, yargı isteyen iş |
| Hook | Yasak; modelin ne düşündüğüne bakmadan çalışır | Kör ve kesin bir kapı yeter |
| Test | Unutulamaz; kural çiğnenince CI kırılır | Kural koda dökülebiliyor |

Basamak yükseldikçe kural modelin iyi niyetinden bağımsızlaşır.
Her kuralı hook yapma: hook kör bir kapıdır, yargı isteyen iş skill'de kalır.

## Her kural dört şey taşır

1. **Kararı veren tek fonksiyon (otorite).** Başka yerde aynı karar yazılmaz.
2. **Kuralı doğuran olay ve tarihi.**
3. **Onu koruyan test (kalkan).** Bkz. [kalkan-testi.md](kalkan-testi.md).
4. **Ayrıntının durduğu belge.**

## Şablon

```markdown
## ASLA

- **<Yasak, tek cümle, ölçülebilir>.** <Neden: olay, tarih, sonucu>.
  Otorite: `<dosya:fonksiyon>`. Kalkan: `<test dosyası>`. Belge: `<docs/...>`.

## HER ZAMAN

- **<Yapılacak, tek cümle>.** <Neden>. Otorite: `<...>`. Kalkan: `<...>`.
```

## Örnek

```markdown
## ASLA

- **Durum sütununun izin verilen değerlerini veritabanı kısıtına elle yazma.**
  Kısıt bir migration dosyasında yedi değerde dondu; kod sekizinci değeri ekledi, ORM kısıtı görmediği için
  migration üretmedi, her yazım reddedildi ve hata yalnız günlüğe düştü. Yeniden deneme kuyruğu ömrü
  boyunca hiçbir şeyi yeniden denemedi (bir tahsilat muhasebeye yansımayınca fark edildi).
  Otorite: sözlük koddaki tek bir diziden hem sütun tipine hem kısıta türetilir.
  Kalkan: koddaki dizi, şema anlık görüntüsü ve veritabanında kurulu kısıt karşılaştırılır.
  Başarısız kuyruk yazımı sessiz günlük değil, alarmdır.
```

## Otoritesi insan olan kural

Bazı kuralların kararını bir fonksiyon değil bir insan verir: "sunucuda yazılı onaysız değişiklik yapılmaz" gibi.
Yargı hook'a inmez; kural skill basamağında kalır.
Otorite yine tek yerde durur, ama bu kez bir kişi ve bir kanıt yeridir.
Kalkan test edilebilen kısmı korur: kayıt eksiksiz mi?

```markdown
- **<Yasak, tek cümle>.** <Neden: olay, tarih>.
  Otorite: <kim onaylar> (<onay kanıtının yeri: e-posta, kayıt numarası>).
  Skill: `<yöntemi taşıyan skill>`. Kalkan: <değişiklik kaydında onay referansı yoksa commit reddedilir>.
```

## Tekrar eden ders kurala terfi eder

Hafıza kayıtlarının haftalık özeti ([`skills/hafiza`](../skills/hafiza/SKILL.md)) birden çok günde tekrar eden
dersleri "terfi önerisi" olarak listeler: kurala, skill'e, hook'a ya da teste.
Terfi önerisi bir öneridir; kararı insan verir.

## Başlarken

1. Biriminizin son bir yılda yaşadığı olayları yazın. Kurallar zaten var, yalnız yazılmamış.
2. Ajan önce salt okunur çalışsın. Yazma yetkisi kanıttan sonra gelir.
3. Her değişiklikte aynı soruları soran tek bir inceleme adımı kurun.
4. Neye bakıldığını yazın; bakılmayanı da.
