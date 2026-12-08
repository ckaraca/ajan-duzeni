// KALKAN: cüzdan bakiyesine yalnız otorite yazar.
//
// Davranışı değil kodun biçimini denetler: kaynak dosyaları okur, otoriteyi atlayıp
// bakiyeyi kendisi değiştiren her yazıcıyı bulur ve kırılır. Bu yüzden henüz yazılmamış
// kodu da korur: yarın eklenen bir dosya da bu taramaya girer.
//
// Koşmak için: node --test sablonlar/kalkan-testi/kalkan.test.mjs
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { globSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.dirname(fileURLToPath(import.meta.url));
const OTORITE = 'src/cuzdan/harca.mjs';

// Bilinen istisnalar testin içinde, gerekçesiyle yazılır. Yeni istisna eklemek görünür bir karardır:
// kod incelemesinde bu satır görünür.
const ISTISNALAR = new Map([
  // ['src/cuzdan/iade.mjs', 'iade bakiyeyi geri yazar; otoritenin ikizi returnSpend, 2026-03 kararı'],
]);

// Bakiyeyi değiştiren bir yazımın izleri. Pozitif liste: "güvenli" varsayılan yok.
const YAZICI = [
  /UPDATE\s+cuzdan\b/i,
  /INSERT\s+INTO\s+cuzdan\b/i,
  /DELETE\s+FROM\s+cuzdan\b/i,
  /\.update\(\s*cuzdan\s*\)/,
];

const kaynaklar = globSync('src/**/*.{js,mjs,ts,tsx}', { cwd: ROOT }).map((f) => f.split(path.sep).join('/'));
const yaziyor = (dosya) => YAZICI.some((re) => re.test(readFileSync(path.join(ROOT, dosya), 'utf8')));

test('tarama boş değil (yanlış dizini taramak sessiz bir yeşildir)', () => {
  assert.ok(kaynaklar.includes(OTORITE), `otorite bulunamadı: ${OTORITE}`);
  assert.ok(kaynaklar.length > 1);
});

test('cüzdana yalnız otorite yazar', () => {
  const ihlal = kaynaklar.filter((f) => f !== OTORITE && !ISTISNALAR.has(f) && yaziyor(f));
  assert.deepEqual(ihlal, [], `otoriteyi atlayan yazıcı: ${ihlal.join(', ')}. ${OTORITE} içindeki harca() kullanılmalı.`);
});

test('istisna listesi bayatlamaz', () => {
  for (const [dosya, gerekce] of ISTISNALAR) {
    assert.ok(kaynaklar.includes(dosya), `istisna dosyası artık yok, satırı sil: ${dosya}`);
    assert.ok(yaziyor(dosya), `istisna artık yazmıyor, satırı sil: ${dosya} (${gerekce})`);
  }
});
