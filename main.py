import os, json, time, hmac, hashlib, asyncio, urllib.request, urllib.error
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
  input{width:100%;box-sizing:border-box;margin:6px 0;padding:10px;border-radius:8px;
        border:1px solid #2a2f4a;background:#0f1220;color:#e8ecff}
  button{width:100%;margin:6px 0;padding:10px;border-radius:8px;border:0;
         background:#4c6fff;color:#fff;font-weight:600}
</style>
</head>
<body>
<div class="card">
  <h1>🌍 PanGeos — MVP</h1>
  <p id="status">Загрузка…</p>
  <p id="user"></p>
  <p id="account"></p>
  <div id="reg" style="display:none">
    <p>Регистрация: введите email для получения кода</p>
    <input id="email" type="email" placeholder="you@example.com">
    <button id="send">Получить код</button>
    <input id="code" placeholder="6-значный код" style="display:none">
    <button id="verify" style="display:none">Подтвердить и создать аккаунт</button>
    <p id="regmsg"></p>
  </div>
</div>
<script>
  const tg = window.Telegram && window.Telegram.WebApp;
  const status = document.getElementById('status');
  const user = document.getElementById('user');
  const account = document.getElementById('account');
  const reg = document.getElementById('reg');
  const emailInput = document.getElementById('email');
  const codeInput = document.getElementById('code');
  const sendBtn = document.getElementById('send');
  const verifyBtn = document.getElementById('verify');
  const regmsg = document.getElementById('regmsg');
  const post = (url, body) => fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},
                                        body:JSON.stringify(body)}).then(r=>r.json());
  if (tg && tg.initData) {
    tg.ready(); tg.expand();
    status.textContent = 'Проверяем подпись Telegram…';
    post('/api/auth',{initData:tg.initData}).then(d=>{
      if(!d.ok){ status.innerHTML='<span class="bad">❌ Подпись не прошла: '+(d.detail||'')+'</span>'; return; }
      status.innerHTML='<span class="ok">✅ Подпись Telegram проверена сервером</span>';
      const u=d.user||{}; user.textContent='Привет, '+(u.first_name||'')+'! id='+(u.id||'');
      return post('/api/me',{initData:tg.initData});
    }).then(m=>{
      if(!m) return;
      if(m.ok && m.registered){
        account.innerHTML='<span class="ok">✅ Аккаунт: баланс '+m.balance+', ЕНС '+m.ens_balance+'</span>';
      } else if(m.ok){ reg.style.display=''; }
      else { account.innerHTML='<span class="bad">❌ '+(m.detail||'')+'</span>'; }
    }).catch(e=>{ status.innerHTML='<span class="bad">❌ Ошибка запроса: '+e+'</span>'; });
    sendBtn.onclick = async ()=>{
      regmsg.textContent='Отправляем код…';
      const r = await post('/api/register/send',{initData:tg.initData,email:emailInput.value});
      if(r.ok){ codeInput.style.display=''; verifyBtn.style.display='';
                regmsg.textContent='Код отправлен на почту. Введите его ниже.'; }
      else regmsg.innerHTML='<span class="bad">❌ '+(r.detail||'')+'</span>';
    };
    verifyBtn.onclick = async ()=>{
      regmsg.textContent='Проверяем код…';
      const r = await post('/api/register/verify',{initData:tg.initData,email:emailInput.value,code:codeInput.value});
      if(r.ok){ reg.style.display='none';
                account.innerHTML='<span class="ok">🎉 Аккаунт создан! Баланс '+r.balance+', ЕНС '+r.ens_balance+'</span>'; }
      else regmsg.innerHTML='<span class="bad">❌ '+(r.detail||'')+'</span>';
    };
  } else {
    status.textContent='⚠️ Открыто вне Telegram (браузер). Для проверки это нормально.';
  }
</script>
</body>
</html>"""

print("APP IMPORT OK; PORT =", os.getenv("PORT"))

class AuthIn(BaseModel):
    initData: str
class RegSend(BaseModel):
    initData: str
    email: str
class RegVerify(BaseModel):
    initData: str
    email: str
    code: str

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

def _supabase_post(path, payload):
    base = (os.getenv("SUPABASE_URL") or "").rstrip("/")
    key = os.getenv("SUPABASE_ANON_KEY") or ""
    req = urllib.request.Request(base + path, data=json.dumps(payload).encode(),
        headers={"apikey": key, "Authorization": "Bearer " + key,
                 "Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        try: body = json.loads(e.read().decode())
        except Exception: body = {}
        return e.code, body
    except Exception as e:
        return 0, {"error": str(e)}

def _dsn():
    url = os.getenv("DATABASE_URL") or ""
    return url.replace("postgresql+asyncpg://", "postgresql://")

@app.post("/api/auth")
def api_auth(payload: AuthIn):
    user, err = _get_user_or_err(payload.initData)
    if err: return {"ok": False, "detail": err}
    return {"ok": True, "user": user}

@app.post("/api/me")
async def api_me(payload: AuthIn):
    user, err = _get_user_or_err(payload.initData)
    if err: return {"ok": False, "detail": err}
    tg_id = (user or {}).get("id")
    try:
        conn = await asyncpg.connect(dsn=_dsn(), ssl="require", statement_cache_size=0)
        try:
            row = await conn.fetchrow(
                "select balance, ens_balance, registration_complete, nickname "
                "from users where telegram_id=$1", tg_id)
        finally:
            await conn.close()
    except Exception as e:
        return {"ok": False, "detail": str(e)}
    if row is None: return {"ok": True, "registered": False}
    return {"ok": True, "registered": True, "balance": float(row["balance"]),
            "ens_balance": float(row["ens_balance"]),
            "registration_complete": row["registration_complete"], "nickname": row["nickname"]}

@app.post("/api/register/send")
async def register_send(payload: RegSend):
    user, err = _get_user_or_err(payload.initData)
    if err: return {"ok": False, "detail": err}
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        return {"ok": False, "detail": "bad email"}
    status, body = await asyncio.to_thread(_supabase_post, "/auth/v1/otp",
                                           {"email": email, "create_user": True})
    if status not in (200, 201):
        return {"ok": False, "detail": body.get("msg") or body.get("error") or str(status)}
    return {"ok": True}

@app.post("/api/register/verify")
async def register_verify(payload: RegVerify):
    user, err = _get_user_or_err(payload.initData)
    if err: return {"ok": False, "detail": err}
    tg_id = (user or {}).get("id")
    first_name = (user or {}).get("first_name") or ""
    email = payload.email.strip().lower()
    code = payload.code.strip()
    status, body = await asyncio.to_thread(_supabase_post, "/auth/v1/verify",
                                           {"type": "email", "email": email, "token": code})
    if status != 200:
        return {"ok": False, "detail": body.get("msg") or body.get("error") or "code invalid"}
    try:
        conn = await asyncpg.connect(dsn=_dsn(), ssl="require", statement_cache_size=0)
        try:
            async with conn.transaction():
                row = await conn.fetchrow(
                    "select id, balance, ens_balance from users where telegram_id=$1", tg_id)
                if row is None:
                    row = await conn.fetchrow(
                        "insert into users (telegram_id, email, email_verified, nickname, "
                        "balance, ens_balance, registration_complete) "
                        "values ($1,$2,true,$3,7000,0,true) "
                        "returning id, balance, ens_balance", tg_id, email, first_name)
                    await conn.execute(
                        "insert into events (user_id, event_type, payload, idempotency_key) "
                        "values ($1,'registration',$2::jsonb,$3)",
                        row["id"], json.dumps({"amount": 7000, "email": email}),
                        "registration:%s" % tg_id)
            return {"ok": True, "registered": True, "balance": float(row["balance"]),
                    "ens_balance": float(row["ens_balance"])}
        finally:
            await conn.close()
    except asyncpg.UniqueViolationError:
        return {"ok": True, "registered": True, "balance": 7000.0, "ens_balance": 0.0}
    except Exception as e:
        return {"ok": False, "detail": str(e)}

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
            "supabase_url_set": bool(os.getenv("SUPABASE_URL")),
            "supabase_anon_set": bool(os.getenv("SUPABASE_ANON_KEY")),
            "port": os.getenv("PORT")}

@app.get("/health/db")
async def health_db():
    try:
        conn = await asyncpg.connect(dsn=_dsn(), ssl="require", statement_cache_size=0)
        try:
            value = await conn.fetchval("SELECT 1")
        finally:
            await conn.close()
        return {"database": "ok", "select_1": value}
    except Exception as e:
        return {"database": "error", "detail": str(e)}
