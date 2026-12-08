# Kapsam bulgudan önce gelir

Bir taramanın 28 kritik ve yüksek bulgusunun 16'sı daha önce hiç taranmamış dosyalardaydı.
459 dosya hiçbir raporda yoktu, çünkü hiçbir rapor kapsamını yazmıyordu.

Sessizlik temiz demek değildir.
"Bulamadı", "bakamadı" ve "bakmadı" ayrı durumlardır.

## Kural

Her tarama ve inceleme raporu şu satırla başlar:

```text
<T> dosyanın <M>'si analiz edildi. Analiz edilmeyenler: <liste ya da dosya yolu>.
```

Paydası olmayan sayı kabul edilmez.
"12 bulgu" bir şey söylemez; "1.900 dosyanın 1.441'inde 12 bulgu, 459 dosyaya bakılmadı" söyler.

## Hangi katman neyi yakalar

| Katman | Yakaladığı | Yakalayamadığı |
|---|---|---|
| Kalkan testleri | Kendi kuralımızın ihlali | Kuralı yazılmamış hata |
| Semgrep | Bilinen açık kalıbı | İş mantığı hatası |
| gitleaks | Depoya giren sır | Sohbete sızan sır |
| PR botları | Değişiklikteki hata | Dokunulmamış eski kod |
| Model taraması | Aylardır duran açık | Yeni gireni anında |

Deterministik araç her PR'da kapıdır; model taraması belli aralıkla koşan denetimdir.

## Maliyet dersi

Dar tarama, tarama pahalıyken doğru karardı.
Tarama 35 kat ucuzladığında karar yeniden sorulmadı ve kör nokta birikti.
Model fiyatına bağlı her kararın yanına, hangi fiyatla verildiğini yaz.

## Eski bulgu kapısı

Deterministik araç yalnız değişikliğin eklediği yeni bulguda kırılır.
İlk taramadaki eski bulgular ayrı bir listede kapanır; 168 kırmızıyla başlayan bir kapıyı kimse açık tutmaz.

## Tarama istemine eklenecek satır

```text
Raporun ilk satırı: "<T> dosyanın <M>'si analiz edildi." Analiz edemediğin her dosyayı nedeniyle listele
(boyut, ikili dosya, zaman aşımı, kapsam dışı). Bulgu yoksa "bulgu yok" yaz, "temiz" yazma.
```
