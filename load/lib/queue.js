// Черга допуску (Admission): join, опитування status до допуску, токен для X-Admission-Token.
// ADMISSION=off: токен не потрібен (nginx з ADMISSION=off не перевіряє auth_request).
import http from 'k6/http';
import { sleep } from 'k6';

export const ADMISSION_ON = (__ENV.ADMISSION || 'on') !== 'off';

// Блокує VU до допуску або maxWaitS. Повертає {token, expiresAt} або null (таймаут чи помилка).
// onResponse(res) дає сценарію порахувати 429 / 5xx; headers: додаткові (X-Forwarded-For, S10).
export function acquireToken(base, saleId, userId, { maxWaitS = 60, onResponse = () => {}, headers = {} } = {}) {
  const tags = { name: 'queue_join' };
  let res = http.post(`${base}/api/queue/join`, JSON.stringify({ sale_id: saleId, user_id: userId }),
    { headers: { 'Content-Type': 'application/json', ...headers }, tags });
  onResponse(res);
  const deadline = Date.now() + maxWaitS * 1000;
  for (;;) {
    if (res.status !== 200) return null;
    const st = res.json();
    if (st.admitted) return { token: st.token, expiresAt: st.token_expires_at_ms };
    if (Date.now() > deadline) return null;
    sleep(Math.max(0.2, st.poll_after_s || 1));
    res = http.get(`${base}/api/queue/status?sale_id=${encodeURIComponent(saleId)}&user_id=${userId}`,
      { headers, tags: { name: 'queue_status' } });
    onResponse(res);
  }
}

// Сесія користувача у VU: токен беремо один раз і перевикористовуємо, поки до кінця TTL більше marginMs
export class Session {
  constructor(base, saleId, userId, opts = {}) {
    Object.assign(this, { base, saleId, userId, opts, token: null, expiresAt: 0 });
  }

  // заголовки для booking-запитів; null, якщо допуск не отримано
  headers(marginMs = 30000) {
    if (!ADMISSION_ON) return {};
    if (!this.token || this.expiresAt - Date.now() < marginMs) {
      const t = acquireToken(this.base, this.saleId, this.userId, this.opts);
      if (!t) return null;
      this.token = t.token;
      this.expiresAt = t.expiresAt;
    }
    return { 'X-Admission-Token': this.token };
  }

  // після 401 від nginx: токен недійсний, наступний headers() стане в чергу знову
  drop() {
    this.token = null;
  }
}
