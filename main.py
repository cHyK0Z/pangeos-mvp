import os
import json
import time
import hmac
import hashlib
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import parse_qsl

import asyncpg
import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_ANON_KEY")
BOT_TOKEN = os.getenv("BOT_TOKEN")
DATABASE_URL = os.getenv("DATABASE_URL")

if DATABASE_URL and "postgresql+asyncpg://" in DATABASE_URL:
    DATABASE_URL = DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")

app = FastAPI(title="PanGeos MVP")

# Подключение статики
app.mount("/static", StaticFiles(directory="static"), name="static")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["https://pangeos-mvp.onrender.com"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

AUTH_MAX_AGE_SECONDS = 600


def _check_init_data(init_data: str, bot_token: str):
    data = dict(parse_qsl(init_data, keep_blank_values=True))
    received_hash = data.pop("hash", None)
    if not received_hash:
        return None, "no hash"
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    computed = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(computed, received_hash):
        return None, "bad signature"
    try:
        auth_date = int(data.get("auth_date", "0"))
    except ValueError:
        return None, "bad auth_date"
    age = time.time() - auth_date
    if age < -60:
        return None, "auth_date in future"
    if age > AUTH_MAX_AGE_SECONDS:
        return None, f"expired: {int(age)} sec"
    return json.loads(data.get("user", "null")), None


def _get_user_or_err(init_data: str):
    if not BOT_TOKEN:
        return None, "BOT_TOKEN not set"
    return _check_init_data(init_data, BOT_TOKEN)


@app.post("/api/auth")
async def api_auth(request: Request):
    body = await request.json()
    user, err = _get_user_or_err(body.get("initData", ""))
    if err:
        return {"ok": False, "detail": err}
    return {"ok": True, "user": user}


@app.post("/api/me")
async def api_me(request: Request):
    body = await request.json()
    user, err = _get_user_or_err(body.get("initData", ""))
    if err:
        return {"ok": False, "detail": err}
    tg_id = (user or {}).get("id")
    if not tg_id:
        return {"ok": False, "detail": "no telegram id"}
    try:
        conn = await asyncpg.connect(dsn=DATABASE_URL, ssl="require", statement_cache_size=0)
        row = await conn.fetchrow(
            "SELECT balance, ens_balance, registration_complete, nickname FROM users WHERE telegram_id=$1", tg_id
        )
        await conn.close()
        if row is None:
            return {"ok": True, "registered": False}
        return {
            "ok": True,
            "registered": True,
            "balance": float(row["balance"]),
            "ens_balance": float(row["ens_balance"]),
            "registration_complete": row["registration_complete"],
            "nickname": row["nickname"],
        }
    except Exception as e:
        return {"ok": False, "detail": str(e)}


@app.post("/api/register/send")
async def register_send(request: Request):
    body = await request.json()
    user, err = _get_user_or_err(body.get("initData", ""))
    if err:
        return {"ok": False, "detail": err}
    email = body.get("email", "").strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        return {"ok": False, "detail": "bad email"}
    
    url = f"{SUPABASE_URL}/auth/v1/otp"
    headers = {
        "apikey": SUPABASE_ANON_KEY,
        "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
        "Content-Type": "application/json",
    }
    payload = {"email": email, "create_user": True}
    
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=payload, headers=headers)
    
    if resp.status_code not in (200, 201):
        detail = resp.json().get("msg") or resp.json().get("error_description") or "send failed"
        return {"ok": False, "detail": detail}
    return {"ok": True}


@app.post("/api/register/verify")
async def register_verify(request: Request):
    body = await request.json()
    user, err = _get_user_or_err(body.get("initData", ""))
    if err:
        return {"ok": False, "detail": err}
    
    tg_id = (user or {}).get("id")
    first_name = (user or {}).get("first_name", "")
    email = body.get("email", "").strip().lower()
    code = body.get("code", "").strip()
    
    if not tg_id or not email or not code:
        return {"ok": False, "detail": "missing fields"}

    url = f"{SUPABASE_URL}/auth/v1/verify"
    headers = {
        "apikey": SUPABASE_ANON_KEY,
        "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
        "Content-Type": "application/json",
    }
    
    verified_data = None
    for vtype in ["signup", "email", "magiclink"]:
        payload = {"type": vtype, "email": email, "token": code}
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, json=payload, headers=headers)
        
        if resp.status_code == 200:
            data = resp.json()
            if data.get("access_token"):
                verified_data = data
                break
    
    if not verified_data:
        return {"ok": False, "detail": "invalid code"}

    try:
        conn = await asyncpg.connect(dsn=DATABASE_URL, ssl="require", statement_cache_size=0)
        async with conn.transaction():
            existing = await conn.fetchrow("SELECT id FROM users WHERE telegram_id=$1", tg_id)
            if existing is None:
                taken = await conn.fetchrow("SELECT id FROM users WHERE email=$1", email)
                if taken:
                    await conn.close()
                    return {"ok": False, "detail": "email already registered"}
                
                row = await conn.fetchrow(
                    """INSERT INTO users (telegram_id, email, email_verified, nickname, 
                       balance, ens_balance, registration_complete) 
                       VALUES ($1,$2,true,$3,7000,0,true) 
                       RETURNING id, balance, ens_balance""",
                    tg_id, email, first_name
                )
                await conn.execute(
                    """INSERT INTO events (user_id, event_type, entity_id, amount, metadata, idempotency_key)
                       VALUES ($1,'registration',null,$2,$3::jsonb,$4)""",
                    row["id"], Decimal("7000"), json.dumps({"email": email}), f"registration:{tg_id}"
                )
                result = {"ok": True, "balance": float(row["balance"]), "ens_balance": float(row["ens_balance"])}
            else:
                row = await conn.fetchrow(
                    "SELECT balance, ens_balance FROM users WHERE telegram_id=$1", tg_id
                )
                result = {"ok": True, "balance": float(row["balance"]), "ens_balance": float(row["ens_balance"])}
        await conn.close()
        return result
    except asyncpg.UniqueViolationError as e:
        if "users_email_unique" in str(e):
            return {"ok": False, "detail": "email already registered"}
        return {"ok": True, "balance": 7000.0, "ens_balance": 0.0}
    except Exception as e:
        return {"ok": False, "detail": str(e)}


@app.get("/", response_class=HTMLResponse)
async def root():
    html = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <title>PanGeos</title>
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
        
        body { 
            background: #000; color: #fff; font-family: system-ui, sans-serif; 
            overflow: hidden; width: 100vw; position: relative;
            /* Высота задаётся через JS для точного попадания в видимую область TMA */
        }
        
        .screen { 
            position: absolute; top: 0; left: 0; width: 100%; height: 100%; 
            display: none; align-items: center; justify-content: center;
        }
        .screen.active { display: flex; }
        
        /* Splash */
        #splash video { width: 100%; height: 100%; object-fit: cover; }
        
        /* Promo Slides - ИСПРАВЛЕНИЕ ПОЗИЦИОНИРОВАНИЯ В TMA */
        .slide { 
            width: 100%; height: 100%; position: relative; 
            display: flex; align-items: center; justify-content: center;
            background-color: #000;
        }
        
        /* Картинка через img вместо background-image для стабильности в TMA */
        .slide-img {
            max-width: 100%; max-height: 100%; 
            object-fit: contain; 
            display: block;
        }
        
        /* Зона тапа: НЕВИДИМАЯ, привязана к картинке */
        .tap-zone { 
            position: absolute; 
            bottom: 5%; right: 5%; 
            width: 20%; height: 15%; z-index: 20; cursor: pointer;
        }
        
        /* Reg Form */
        #reg-form { 
            width: 90%; max-width: 360px; padding: 24px; 
            background: rgba(20,20,20,0.95); border-radius: 16px; 
            border: 1px solid #333; text-align: center;
            z-index: 30;
        }
        input { 
            width: 100%; padding: 12px; margin-bottom: 12px; 
            background: #1a1a1a; border: 1px solid #444; border-radius: 8px; 
            color: #fff; font-size: 16px; outline: none;
        }
        button { 
            width: 100%; padding: 12px; background: #00FF66; color: #000; 
            border: none; border-radius: 8px; font-size: 16px; font-weight: 700; cursor: pointer;
        }
        button:disabled { background: #333; color: #666; }
        .err { color: #ff4444; font-size: 14px; margin-top: 8px; min-height: 20px; }
        
        .fade-in { animation: fadeIn 0.4s ease forwards; }
        @keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }
    </style>
</head>
<body>
    <!-- 1. Splash -->
    <div id="splash" class="screen active">
        <video autoplay muted playsinline><source src="/static/splash_logo.webm" type="video/webm"></video>
    </div>

    <!-- 2. Promos (Картинки через img для корректного отображения в TMA) -->
    <div id="promos" class="screen">
        <div class="slide fade-in"><img class="slide-img" src="/static/promo_01.webp"><div class="tap-zone" onclick="nextSlide()"></div></div>
        <div class="slide fade-in" style="display:none;"><img class="slide-img" src="/static/promo_02.webp"><div class="tap-zone" onclick="nextSlide()"></div></div>
        <div class="slide fade-in" style="display:none;"><img class="slide-img" src="/static/promo_03.webp"><div class="tap-zone" onclick="nextSlide()"></div></div>
        <div class="slide fade-in" style="display:none;"><img class="slide-img" src="/static/promo_04.webp"><div class="tap-zone" onclick="showReg()"></div></div>
    </div>

    <!-- 3. Registration -->
    <div id="reg" class="screen">
        <div id="reg-form" class="fade-in">
            <h2 style="margin-bottom:16px;font-size:20px;">Добро пожаловать</h2>
            <input type="email" id="email" placeholder="Email">
            <input type="text" id="code" placeholder="Код" maxlength="6" style="display:none;">
            <button id="btn" onclick="handle()">Получить код</button>
            <div class="err" id="err"></div>
        </div>
    </div>

<script>
    const tg = window.Telegram.WebApp; 
    
    // Устанавливаем точную высоту viewport от Telegram API
    function setViewportHeight() {
        document.body.style.height = tg.viewportHeight + 'px';
        document.querySelectorAll('.screen').forEach(s => s.style.height = tg.viewportHeight + 'px');
    }
    
    tg.expand();
    setViewportHeight();
    
    // Обновляем высоту при изменении размера окна (клавиатура, поворот)
    tg.onEvent('viewportChanged', setViewportHeight);
    window.addEventListener('resize', setViewportHeight);

    let cur = 0;
    const slides = document.querySelectorAll('.slide');
    
    setTimeout(() => {
        document.getElementById('splash').classList.remove('active');
        document.getElementById('promos').classList.add('active');
    }, 4000);

    function nextSlide() {
        if (cur < slides.length - 1) {
            slides[cur].style.display = 'none';
            cur++;
            slides[cur].style.display = 'flex'; // Важно: flex для центрирования img
            slides[cur].classList.remove('fade-in'); void slides[cur].offsetWidth; slides[cur].classList.add('fade-in');
        }
    }

    function showReg() {
        document.getElementById('promos').classList.remove('active');
        document.getElementById('reg').classList.add('active');
    }

    let startX = 0;
    document.addEventListener('touchstart', e => startX = e.changedTouches[0].screenX);
    document.addEventListener('touchend', e => {
        if (startX - e.changedTouches[0].screenX > 50 && document.getElementById('promos').classList.contains('active')) {
            if (cur < slides.length - 1) nextSlide(); else showReg();
        }
    });

    let step = 'email';
    async function handle() {
        const btn = document.getElementById('btn');
        const err = document.getElementById('err');
        const emInp = document.getElementById('email');
        const cdInp = document.getElementById('code');
        err.textContent = ''; btn.disabled = true;

        if (step === 'email') {
            const em = emInp.value.trim();
            if (!em.includes('@')) { err.textContent = 'Введите email'; btn.disabled = false; return; }
            try {
                const r = await fetch('/api/register/send', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({initData:tg.initData, email:em}) });
                const d = await r.json();
                if (r.ok) { step='code'; emInp.style.display='none'; cdInp.style.display='block'; cdInp.focus(); btn.textContent='Войти'; }
                else err.textContent = d.detail || 'Ошибка';
            } catch(e) { err.textContent = 'Сеть'; }
        } else {
            const cd = cdInp.value.trim();
            const em = emInp.value.trim();
            if (cd.length < 4) { err.textContent = 'Введите код'; btn.disabled = false; return; }
            try {
                const r = await fetch('/api/register/verify', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({initData:tg.initData, email:em, code:cd}) });
                const d = await r.json();
                if (r.ok && d.balance !== undefined) { 
                    alert('Успех! Баланс: '+d.balance); 
                    tg.close(); 
                }
                else err.textContent = d.detail || 'Неверный код';
            } catch(e) { err.textContent = 'Сеть'; }
        }
        btn.disabled = false;
    }
</script>
</body>
</html>
    """
    return HTMLResponse(content=html)


@app.get("/health")
async def health():
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
