// Healthcheck члена rs0 (роль mongo, S9). Виконується mongosh кожні 5 с, ідемпотентний.
//   1. rs0 ще не ініціалізовано: перший член MONGO_RS_MEMBERS робить rs.initiate лише з собою,
//      решта чекають, поки primary їх додасть (здорові, щоб не блокувати up).
//   2. Цей член PRIMARY і MONGO_RS_AUTO != 0: додає по одному члену MONGO_RS_MEMBERS, якого немає в конфігурації
//      (rs.add за раз приймає лише одного нового голосуючого), потім arbiter MONGO_ARBITER_ADDR (rs.addArb).
//      Недоступний член не додається (reconfig падає на перевірці кворуму), спроба повториться.
//   3. Здоровий, якщо стан PRIMARY, SECONDARY, STARTUP2 (initial sync) або ще не доданий.
// Адреси членів: HOST_ADDR:MONGO_PORT з .env (contracts/mongo.md), ніколи не ім'я контейнера.
const me = process.env.ME;
const members = (process.env.MONGO_RS_MEMBERS || '').split(',').map(s => s.trim()).filter(Boolean);
const arbiter = (process.env.MONGO_ARBITER_ADDR || '').trim();
const auto = process.env.MONGO_RS_AUTO !== '0';

let st;
try {
  st = rs.status();
} catch (e) {
  if (e.codeName === 'NotYetInitialized') {
    if (me === members[0]) {
      rs.initiate({ _id: 'rs0', members: [{ _id: 0, host: me }] });
      print('rs.initiate ' + me);
    }
    quit(0);
  }
  if (e.codeName === 'InvalidReplicaSetConfig') quit(0);   // видалений з rs0 (tools/mongo_rs.sh remove)
  throw e;
}

const hello = db.hello();
if (auto && hello.isWritablePrimary) {
  const have = new Set(rs.conf().members.map(m => m.host));
  const missing = members.filter(h => !have.has(h));
  try {
    if (missing.length) {
      rs.add({ host: missing[0] });
      print('rs.add ' + missing[0]);
    } else if (arbiter && !have.has(arbiter)) {
      // з arbiter неявний default write concern змінюється, MongoDB вимагає задати його явно
      db.adminCommand({ setDefaultRWConcern: 1, defaultWriteConcern: { w: 'majority' } });
      rs.addArb(arbiter);
      print('rs.addArb ' + arbiter);
    }
  } catch (e) {
    print('reconfig: ' + e.message);   // член ще не піднявся або інший reconfig триває
  }
}

const state = st.members.find(m => m.self);
if (!state || !['PRIMARY', 'SECONDARY', 'STARTUP2', 'RECOVERING'].includes(state.stateStr)) {
  print('state ' + (state && state.stateStr));
  quit(1);
}
