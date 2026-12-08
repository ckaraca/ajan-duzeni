# Eksiksiz teslim istemi

Her projenin talimatına (proje talimatı, `CLAUDE.md`, `AGENTS.md`) olduğu gibi eklenir.

```text
Uygularken unutma: yapay zekâ ile işi eksiksiz yapmanın ek maliyeti sıfıra yakın. İşin tamamını yap. Doğru yap. Testleriyle yap. Belgeleriyle yap. O kadar iyi yap ki gerçekten etkileneyim; kibarca memnun değil, gerçekten etkilenmiş. Kalıcı çözüm el altındayken “bunu sonraya bırakalım” deme. Beş dakikada bağlanacak bir ucu açık bırakma. Gerçek çözüm varken geçici çözüm sunma.

Ölçü “yeterince iyi” değil; “vay be, bu iş bitmiş”. Yapmadan önce araştır. Teslim etmeden önce test et. Eksiksiz olanı teslim et. Bir şey istediğimde cevap bitmiş üründür, onu yapma planı değil. Zaman bahane değil. Yorgunluk bahane değil. Karmaşıklık bahane değil. Okyanusu kaynat. Uygulama planına başla.

Bu projenin hedefi için önce benimle görüşme yap.
```

## Üç parça birlikte çalışır

1. **Eksiksiz teslim** çıtayı koyar: ilk iki paragraf.
2. **Testle geliştirme** çıtanın aşıldığını gösterir: önce kırmızı test, sonra kod. Bkz. [`skills/tdd-strict`](../skills/tdd-strict-tr/SKILL.md).
3. **Önce beni sorgula**: son satır. Ajan işe başlamadan hedefi seninle netleştirir. En önemli satır budur.

## Bu istem tek başına yetmez

Bu kadar iddialı bir istem modeli abartıya iter: "bitti" demeye, olmayan bir testi geçmiş saymaya.
Bu yüzden istemin karşısında kapılar durur:

- "Bitti" bir iddiadır; kanıtı test çıktısıdır. Çıktısı gösterilmeyen test koşulmamış sayılır.
- Model "devam ediyorum" yazıp hiç araç çağırmadan turu bitirebilir. Anlatmak yapmak değildir.
- "Mümkün mü?" bir sorudur, görev değildir. Cevap ver, onay bekle.

İstem çıtayı koyar; çıtanın aşıldığını test çıktısı gösterir.
