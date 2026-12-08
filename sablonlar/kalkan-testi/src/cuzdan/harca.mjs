// OTORİTE: cüzdandan para yalnız buradan çıkar.
// Bakiyeyi düşüren her yol bu fonksiyonu çağırır; başka yerde aynı karar yazılmaz.
export async function harca(db, { sirketId, tutar, neden }) {
  if (!(tutar > 0)) throw new Error('tutar pozitif olmalı');
  return db.transaction(async (tx) => {
    const satir = await tx.query('SELECT bakiye FROM cuzdan WHERE sirket_id = $1 FOR UPDATE', [sirketId]);
    if (!satir || satir.bakiye < tutar) return { ok: false, neden: 'yetersiz_bakiye' };
    await tx.query('UPDATE cuzdan SET bakiye = bakiye - $1 WHERE sirket_id = $2', [tutar, sirketId]);
    await tx.query('INSERT INTO cuzdan_hareket (sirket_id, tutar, neden) VALUES ($1, $2, $3)', [sirketId, -tutar, neden]);
    return { ok: true };
  });
}
