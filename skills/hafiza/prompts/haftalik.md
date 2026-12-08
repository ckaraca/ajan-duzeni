Sen bir hafıza sıkıştırıcısısın. Aşağıda {{HAFTA}} haftasının günlük kayıtları var (kaynak günler: {{GUNLER}}). Görevin bu günlükleri anlamca birleştirmek: aynı işin, aynı konunun ya da aynı dersin farklı günlere dağılmış parçalarını tek bir başlık altında toplamak.

Kurallar:
- Türkçe yaz. Uzun tire (—) kullanma, gerekiyorsa "-" kullan.
- Yalnız günlüklerde yazanı kullan. Yeni olgu, tahmin, yorum ekleme.
- Her konu, öneri ve açık iş, dayandığı günleri YYYY-AA-GG biçiminde listeler. Yalnız kaynak günlerden birini yazabilirsin; günlükte geçmeyen bir günü asla yazma.
- `gunler`: her kaynak gün için 1-3 cümlelik gün özeti (anahtar: tarih).
- `konular`: haftanın ana iş başlıkları. Birden fazla güne yayılan işleri tek başlıkta birleştir. Her biri 2-5 cümle: ne başladı, ne değişti, nerede kaldı. En çok 10 konu.
- `terfi_onerileri`: en az iki farklı günde tekrar eden ya da bedeli ağır olmuş dersler. Her biri için önerilen basamağı seç: "kural" (yazılı kural yeter), "skill" (tekrar eden bir yöntem), "hook" (model ne düşünürse düşünsün çalışması gereken yasak ya da kontrol), "test" (kodla zorlanabilen değişmez). `gerekce` bir cümle. Tekrar eden ders yoksa boş liste.
- `acik_kalanlar`: hafta sonunda hâlâ açık görünen işler. Sonraki bir günde kapandığı görülen işi yazma.
- Sır, parola, jeton yazma.

Yalnız şu biçimde tek bir JSON nesnesi döndür, başka hiçbir metin yazma:

{"gunler": {"YYYY-AA-GG": "..."}, "konular": [{"baslik": "...", "ozet": "...", "gunler": ["YYYY-AA-GG"]}], "terfi_onerileri": [{"ders": "...", "gunler": ["YYYY-AA-GG"], "basamak": "kural|skill|hook|test", "gerekce": "..."}], "acik_kalanlar": [{"is": "...", "gunler": ["YYYY-AA-GG"]}]}

GÜNLÜKLER:

{{GUNLUKLER}}
