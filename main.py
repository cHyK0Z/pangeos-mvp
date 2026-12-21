import os, json, time, hmac, hashlib
from urllib.parse import parse_qsl
import asyncpg
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

load_dotenv()
app = FastAPI(title="TG MiniApp Backend")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

AUTH_MAX_AGE_SECONDS = 600

PAGE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PanGeos MVP</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  body{margin:0;font-family:system-ui,sans-serif;background:#0f1220;color:#e8ecff;
       display:flex;min-height:100vh;align-items:center;justify-content:center}
  .card{background:#171b2e;padding:24px;border-radius:16px;max-width:420px;width:90%;
        box-shadow:0 8px 30px rgba(0,0,0,.4)}
  h1{margin:0 0 8px;font-size:22px}
  p{margin:6px 0;color:#aab3d6}
  .ok{color:#7CFC9A}.bad{color:#ff8080}
</style>
</head>
<body>
<div class="card">
  <h1>🌍 PanGeos — MVP</h1>
  <p id="status">Загрузка…</p>
  <p id="user"></p>
  <p id="account"></p>
</div>
<script>
  const tg = window.Telegram && window.Telegram.WebApp;
  const status = document.getElementById('status');
  const user = document.getElementById('user');
  const account = document.getElementById('account');
  if (tg && tg.initData) {
    tg.ready(); tg.expand();
    status.textContent = 'Проверяем подпись Telegram…';
    fetch('/api/auth', {method:'POST', headers:{'Content-Type':'application/json'},
                        body: JSON.stringify({initData: tg.initData})})
      .then(r => r.json())
      .then(d => {
        if (!d.ok) { status.innerHTML = '<span class="bad">❌ Подпись не прошла: '+(d.detail||'')+'</span>'; return; }
        status.innerHTML = '<span class="ok">✅ Подпись Telegram проверена сервером</span>';
        const u = d.user || {};
        user.textContent = 'Привет, ' + (u.first_name||'') + '! id=' + (u.id||'');
        return fetch('/api/me', {method:'POST', headers:{'Content-Type':'application/json'},
                                 body: JSON.stringify({initData: tg.initData})}).then(r=>r.json());
      })
      .then(m => {
        if (!m) return;
        if (m.ok && m.registered) {
          account.innerHTML = '<span class="ok">✅ Аккаунт в базе: баланс ' + m.balance + ', ЕНС ' + m.ens_balance + '</span>';
        } else if (m.ok) {
          account.textContent = 'ℹ️ Аккаунт ещё не создан (регистрация не завершена). Это нормально на данном этапе.';
        } else {
          account.innerHTML = '<span class="bad">❌ ' + (m.detail||'ошибка') + '</span>';
        }
      })
      .catch(e => { status.innerHTML = '<span class="bad">❌ Ошибка запроса: ' + e + '</span>'; });
  } else {
    status.textContent = '⚠️ Открыто вне Telegram (браузер). Для проверки это нормально.';
  }
</script>
</body>
</html>"""

print("APP IMPORT OK; PORT =", os.getenv("PORT"))

class AuthIn(BaseModel):
    initData: str

def _check_init_data(init_data: str, bot_token: str):
    data = dict(parse_qsl(init_data, keep_blank_values=True))
    received = data.pop("hash", None)
    if not received:
        return None, "no hash"
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    computed = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed, received):
        return None, "bad signature"
    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError:
        return None, "bad auth_date"
    age = time.time() - auth_date
    if age < -60:
        return None, "auth_date in future"
    if age > AUTH_MAX_AGE_SECONDS:
        return None, "expired: %d sec (max %d)" % (int(age), AUTH_MAX_AGE_SECONDS)
    return json.loads(data.get("user", "null")), None

def _get_user_or_err(init_data):
    token = os.getenv("BOT_TOKEN")
    if not token:
        return None, "BOT_TOKEN not set"
    return _check_init_data(init_data, token)

@app.post("/api/auth")
def api_auth(payload: AuthIn):
    user, err = _get_user_or_err(payload.initData)
    if err:
        return {"ok": False, "detail": err}
    return {"ok": True, "user": user}

@app.post("/api/me")
async def api_me(payload: AuthIn):
    user, err = _get_user_or_err(payload.initData)
    if err:
        return {"ok": False, "detail": err}
    tg_id = (user or {}).get("id")
    url = os.getenv("DATABASE_URL")
    if not url:
        return {"ok": False, "detail": "DATABASE_URL not set"}
    dsn = url.replace("postgresql+asyncpg://", "postgresql://")
    try:
        conn = await asyncpg.connect(dsn=dsn, ssl="require", statement_cache_size=0)
        try:
            row = await conn.fetchrow(
                "select balance, ens_balance, registration_complete, nickname "
                "from users where telegram_id=$1", tg_id)
        finally:
            await conn.close()
    except Exception as e:
        return {"ok": False, "detail": str(e)}
    if row is None:
        return {"ok": True, "registered": False}
    return {"ok": True, "registered": True,
            "balance": float(row["balance"]), "ens_balance": float(row["ens_balance"]),
            "registration_complete": row["registration_complete"], "nickname": row["nickname"]}

@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE

@app.get("/health")
def health():
    return {"status": "ok"}

@app.get("/health/env")
def health_env():
    return {"database_url_set": bool(os.getenv("DATABASE_URL")),
            "bot_token_set": bool(os.getenv("BOT_TOKEN")),
            "port": os.getenv("PORT")}

@app.get("/health/db")
async def health_db():
    url = os.getenv("DATABASE_URL")
    if not url:
        return {"database": "error", "detail": "DATABASE_URL not set"}
    dsn = url.replace("postgresql+asyncpg://", "postgresql://")
    try:
        conn = await asyncpg.connect(dsn=dsn, ssl="require", statement_cache_size=0)
        try:
            value = await conn.fetchval("SELECT 1")
        finally:
            await conn.close()
        return {"database": "ok", "select_1": value}
    except Exception as e:
        return {"database": "error", "detail": str(e)}
