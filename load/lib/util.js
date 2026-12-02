// Спільні функції k6-сценаріїв (без мережі): uuid, вибірки, гарячі рейси, дата.

// uuid v4 для Idempotency-Key (без зовнішніх jslib, k6 працює офлайн)
export function uuidv4() {
  const h = '0123456789abcdef';
  let s = '';
  for (let i = 0; i < 36; i++) {
    if (i === 8 || i === 13 || i === 18 || i === 23) s += '-';
    else if (i === 14) s += '4';
    else if (i === 19) s += h[(Math.random() * 4) | 8];
    else s += h[(Math.random() * 16) | 0];
  }
  return s;
}

export function pick(arr) {
  return arr[Math.floor(Math.random() * arr.length)];
}

// k випадкових різних елементів
export function sample(arr, k) {
  const a = arr.slice();
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a.slice(0, k);
}

export function hotTrips() {
  return (__ENV.HOT_TRIPS || '129,229,329,429,529').split(',').map((x) => parseInt(x, 10));
}

// Дата рейсу в каталозі за київським часом, departure в UTC (STATUS.md, S3)
export function kyivDate(departureIso, offsetH) {
  return new Date(Date.parse(departureIso) + offsetH * 3600e3).toISOString().slice(0, 10);
}
