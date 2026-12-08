import { harca } from '../cuzdan/harca.mjs';

// Doğru yol: sipariş cüzdana kendisi yazmaz, otoriteyi çağırır.
export async function siparisOde(db, siparis) {
  const sonuc = await harca(db, { sirketId: siparis.sirketId, tutar: siparis.tutar, neden: `siparis:${siparis.id}` });
  if (!sonuc.ok) return { durum: 'odeme_bekliyor', neden: sonuc.neden };
  return { durum: 'odendi' };
}
