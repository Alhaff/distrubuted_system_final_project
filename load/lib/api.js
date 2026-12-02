// Booking API у форматі FORMAT=json|proto (E2). Тіла hold і pay кодуються відповідно, відповідь
// запитується тим самим форматом через Accept. Помилки, які генерує сам nginx (401, 429, 503), завжди JSON.
import http from 'k6/http';
import { encodeHoldRequest, encodePayRequest, decodeHoldResponse, decodePayResponse } from './proto.js';

export const FORMAT = (__ENV.FORMAT || 'json') === 'proto' ? 'proto' : 'json';
const PROTO = 'application/x-protobuf';

function encode(kind, body) {
  if (FORMAT === 'json') return JSON.stringify(body);
  return kind === 'hold' ? encodeHoldRequest(body) : encodePayRequest(body);
}

// POST з Idempotency-Key; повтор лише при обриві або 503, з тим самим ключем і тілом
export function postIdem(url, kind, body, { key, headers = {}, tag = kind, tags = {}, attempts = 3 } = {}) {
  const params = {
    headers: {
      'Content-Type': FORMAT === 'proto' ? PROTO : 'application/json',
      Accept: FORMAT === 'proto' ? PROTO : 'application/json',
      'Idempotency-Key': key,
      ...headers,
    },
    tags: { name: tag, format: FORMAT, ...tags },
  };
  if (FORMAT === 'proto') params.responseType = 'binary';
  const payload = encode(kind, body);
  let res;
  for (let i = 0; i < attempts; i++) {
    res = http.post(url, payload, params);
    if (res.status !== 0 && res.status !== 503) break;
  }
  return res;
}

// Тіло успішної відповідді (201/200) як об'єкт незалежно від формату
export function decode(kind, res) {
  const proto = (res.headers['Content-Type'] || '').startsWith(PROTO);
  if (!proto) {
    const text = typeof res.body === 'string' ? res.body : String.fromCharCode(...new Uint8Array(res.body));
    return JSON.parse(text);
  }
  return kind === 'hold' ? decodeHoldResponse(res.body) : decodePayResponse(res.body);
}
