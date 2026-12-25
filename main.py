import os
import re
import time
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import httpx

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_ANON_KEY = os.environ["SUPABASE_ANON_KEY"]

BUILD = "26.12-8"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CODE_RE = re.compile(r"^\d{6}$")
OTP_TTL = 900
RESEND_COOLDOWN = 60
MAX_ATTEMPTS = 3

REG_STATE = {}

class SendRequest(BaseModel):
    email: str

class VerifyRequest(BaseModel):
    email: str
    code: str

def auth_headers(token: str | None = None):
    return {
        "apikey": SUPABASE_ANON_KEY,
        "Authorization": f"Bearer {token or SUPABASE_ANON_KEY}",
        "Content-Type": "application/json",
    }

async def supabase_post(endpoint: str, data: dict):
    url = f"{SUPABASE_URL}/auth/v1/{endpoint}"
    async with httpx.AsyncClient(timeout=20) as client:
        resp = await client.post(url, json=data, headers=auth_headers())
    try:
        body = resp.json()
    except Exception:
        body = {}
    return resp.status_code, body

@app.get("/health")
async def health():
    return {"status": "ok"}

@app.get("/version")
async def version():
    return {"build": BUILD, "status": "ok"}

@app.post("/api/register/send")
async def send_code(req: SendRequest):
    email = req.email.lower().strip()
    if not EMAIL_RE.match(email):
        raise HTTPException(400, "Некорректный email")
    now = time.time()
    st = REG_STATE.get(email)
    if st and now - st["sent_at"] < RESEND_COOLDOWN:
        wait = int(RESEND_COOLDOWN - (now - st["sent_at"])) + 1
        raise HTTPException(429, f"Повторная отправка возможна через {wait} с")
    status, data = await supabase_post("otp", {"email": email, "create_user": True})
    if status != 200:
        msg = data.get("msg") or data.get("error_description") or data.get("message") or "Не удалось отправить код"
        raise HTTPException(400, msg)
    REG_STATE[email] = {"sent_at": now, "attempts": 0}
    return {"status": "ok", "cooldown": RESEND_COOLDOWN, "expires_in": OTP_TTL, "attempts": MAX_ATTEMPTS}

@app.post("/api/register/verify")
async def verify_code(req: VerifyRequest):
    email = req.email.lower().strip()
    code = req.code.strip()
    if not CODE_RE.match(code):
        return JSONResponse(status_code=400, content={"detail": "Код — это 6 цифр из письма", "attempts_left": MAX_ATTEMPTS, "blocked": False, "expired": False})
    st = REG_STATE.get(email)
    if not st:
        return JSONResponse(status_code=400, content={"detail": "Сначала запросите код", "attempts_left": 0, "blocked": True, "expired": False})
    if time.time() - st["sent_at"] > OTP_TTL:
        return JSONResponse(status_code=400, content={"detail": "Код устарел. Запросите новый", "attempts_left": MAX_ATTEMPTS - st["attempts"], "blocked": False, "expired": True})
    if st["attempts"] >= MAX_ATTEMPTS:
        return JSONResponse(status_code=400, content={"detail": "Попытки исчерпаны. Запросите новый код", "attempts_left": 0, "blocked": True, "expired": False})

    status, data = await supabase_post("verify", {"email": email, "token": code, "type": "email"})
    if status != 200 or "access_token" not in data:
        st["attempts"] += 1
        left = MAX_ATTEMPTS - st["attempts"]
        raw = data.get("msg") or data.get("error_description") or data.get("message") or ""
        if "expired" in raw.lower():
            return JSONResponse(status_code=400, content={"detail": "Код устарел. Запросите новый", "attempts_left": left, "blocked": False, "expired": True})
        if left <= 0:
            return JSONResponse(status_code=400, content={"detail": "Попытки исчерпаны. Запросите новый код. Причина: " + (raw or "неизвестна"), "attempts_left": 0, "blocked": True, "expired": False})
        return JSONResponse(status_code=400, content={"detail": f"Неверный код. Осталось попыток: {left}. Причина: " + (raw or "неизвестна"), "attempts_left": left, "blocked": False, "expired": False})

    token = data["access_token"]
    async with httpx.AsyncClient(timeout=20) as client:
        u = await client.get(f"{SUPABASE_URL}/auth/v1/user", headers=auth_headers(token))
    user = u.json() if u.status_code == 200 else {}
    REG_STATE.pop(email, None)
    return {
        "status": "ok",
        "user_id": user.get("id"),
        "email": user.get("email", email),
        "email_confirmed": bool(user.get("email_confirmed_at")),
        "balance": 7000,
    }

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
    <title>PanGeos</title>
    <link rel="preconnect" href="https://fonts.googleapis.com">
    <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300&display=swap" rel="stylesheet">
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; -webkit-tap-highlight-color: transparent; user-select: none;
            font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-weight: 300; }
        body, html {
            width: 100%; height: 100vh; background-color: #000; color: white;
            overflow: hidden; position: fixed; top: 0; left: 0; overscroll-behavior: none; touch-action: none;
        }
        #app-container { width: 100%; height: 100%; position: relative; background: #000; overflow: hidden; contain: strict; }
        .screen { position: absolute; top: 0; left: 0; width: 100%; height: 100%; display: none; flex-direction: column; align-items: center; justify-content: center; }
        .screen.active { display: flex; }
        .global-build { position: fixed; right: 10px; bottom: calc(12px + env(safe-area-inset-bottom, 0px)); z-index: 99998;
            font-size: 11px; color: #c9c9c9; background: rgba(0,0,0,.62); border: 1px solid rgba(255,255,255,.14);
            padding: 4px 9px; border-radius: 999px; pointer-events: none; letter-spacing: .05em; }
        #splash-screen { z-index: 100; background: #000; }
        video { width: 100%; height: 100%; object-fit: cover; }

        /* Лента слайдов: палец 1:1, магнит к краям, шов никогда не застаёт вполэкрана */
        #promo-slider { z-index: 90; position: relative; width: 100%; height: 100%; touch-action: pan-x; overflow: hidden; }
        #promo-track { position: absolute; inset: 0; will-change: transform; }
        .slide { position: absolute; top: 0; width: 100%; height: 100%; overflow: hidden; box-shadow: -18px 0 44px rgba(0,0,0,.6); }
        .slide img { width: 100%; height: 100%; object-fit: cover; display: block; pointer-events: none; }
        .slide-fallback { background: radial-gradient(circle at 50% 35%, #10240c 0%, #000 75%); }
        .slide-fallback::after { content: attr(data-num); position: absolute; top: 50%; left: 50%; transform: translate(-50%,-50%); font-size: 96px; color: #ffc94d; opacity: .8; }
        .promo-dots { position: absolute; bottom: calc(5% + env(safe-area-inset-bottom, 0px)); left: 0; width: 100%; display: flex; justify-content: center; gap: 8px; z-index: 5; pointer-events: none; }
        .dot { width: 8px; height: 8px; border-radius: 50%; background: rgba(255,255,255,.25); transition: background .3s, transform .3s; }
        .dot.active { background: #ffc94d; transform: scale(1.3); }

        #final-banner { z-index: 80; background: radial-gradient(circle at 50% 28%, #14260f 0%, #050505 70%); cursor: pointer; }
        .banner-eyebrow { color: #7ed957; letter-spacing: .35em; font-size: 11px; text-transform: uppercase; margin-bottom: 14px; }
        .banner-title { font-size: 56px; color: #ffc94d; text-shadow: 0 0 32px rgba(255,201,77,.4); letter-spacing: .01em; }
        .banner-sub { color: #cfcfcf; font-size: 15px; margin-top: 10px; text-align: center; padding: 0 32px; }
        .banner-bonus { margin-top: 26px; padding: 8px 18px; border: 1px solid rgba(126,217,87,.5); border-radius: 999px; color: #7ed957; font-size: 14px; background: rgba(126,217,87,.08); }
        .banner-btn { margin-top: 22px; width: auto; padding: 16px 34px; background: linear-gradient(135deg, #ffc94d, #ff9d2e); color: #1a1206; font-size: 17px; border-radius: 14px; box-shadow: 0 8px 28px rgba(255,157,46,.35); letter-spacing: .02em; }
        .banner-btn:active { transform: scale(.97); }

        #reg-form { z-index: 70; background: #111; padding: 24px 20px calc(24px + env(safe-area-inset-bottom, 0px));
            justify-content: flex-start; overflow-y: auto; scrollbar-width: thin; scrollbar-color: #ffc94d rgba(255,255,255,.06); }
        #reg-form::-webkit-scrollbar { width: 6px; }
        #reg-form::-webkit-scrollbar-track { background: rgba(255,255,255,.06); }
        #reg-form::-webkit-scrollbar-thumb { background: linear-gradient(180deg, #ffc94d, #7ed957); border-radius: 3px; }
        #reg-form::-webkit-scrollbar-thumb:hover { background: #ffe9a8; }
        .reg-inner { width: 100%; margin: auto 0; display: flex; flex-direction: column; align-items: center; animation: riseIn .55s cubic-bezier(.2,.7,.2,1) both; }
        input { width: 100%; padding: 15px; margin: 10px 0; background: #222; border: 1px solid #444; color: white; border-radius: 8px; font-size: 16px; touch-action: manipulation; transition: border-color .2s, box-shadow .2s; }
        input:focus { outline: none; border-color: #ffc94d; box-shadow: 0 0 0 3px rgba(255,201,77,.15); }
        button { width: 100%; padding: 15px; background: #4CAF50; color: white; border: none; border-radius: 8px; font-size: 16px; cursor: pointer; touch-action: manipulation; letter-spacing: .02em; transition: transform .12s; }
        button:active { transform: scale(.98); }
        button:focus-visible { outline: 2px solid #7ed957; outline-offset: 2px; }
        button:disabled { background: #555; }
        .error-msg { color: #ff5555; margin-top: 10px; text-align: center; min-height: 18px; font-size: 14px; }
        .reg-step { width: 100%; display: flex; flex-direction: column; align-items: center; }
        .hint { color: #8a8a8a; font-size: 13px; margin-top: 10px; text-align: center; line-height: 1.5; }
        .attempts { color: #8a8a8a; font-size: 14px; margin-top: 4px; }
        .btn-secondary { background: #2b2b2b; color: #e0e0e0; border: 1px solid #444; margin-top: 10px; }
        .btn-secondary:disabled { background: #1d1d1d; color: #777; }
        .link-btn { margin-top: 14px; color: #8ab4ff; font-size: 14px; padding: 8px 12px; cursor: pointer; touch-action: manipulation; }

        #welcome-screen { z-index: 65; background: radial-gradient(circle at 50% 30%, #14260f 0%, #000 72%); cursor: pointer; overflow: hidden; }
        #welcome-art { position: absolute; inset: 0; background-size: cover; background-position: center; pointer-events: none; }
        .w-aurora { position: absolute; width: 70vmax; height: 70vmax; border-radius: 50%; filter: blur(60px); opacity: .35; pointer-events: none; }
        .w-aurora.a1 { background: radial-gradient(circle, rgba(126,217,87,.5), transparent 60%); top: -30vmax; left: -20vmax; animation: drift1 9s ease-in-out infinite alternate; }
        .w-aurora.a2 { background: radial-gradient(circle, rgba(255,157,46,.4), transparent 60%); bottom: -35vmax; right: -25vmax; animation: drift2 11s ease-in-out infinite alternate; }
        @keyframes drift1 { from { transform: translate(0,0) scale(1); } to { transform: translate(8vmax,6vmax) scale(1.15); } }
        @keyframes drift2 { from { transform: translate(0,0) scale(1.1); } to { transform: translate(-7vmax,-5vmax) scale(.95); } }
        .w-coins { position: absolute; inset: 0; pointer-events: none; overflow: hidden; z-index: 1; }
        .w-coin { position: absolute; top: -12%; border-radius: 50%;
            background: radial-gradient(circle at 35% 30%, #ffe9a8, #ffc94d 55%, #b8791a 92%);
            box-shadow: 0 0 14px rgba(255,201,77,.55), inset 0 0 0 2px rgba(120,70,10,.5), inset 0 -4px 8px rgba(120,70,10,.35);
            animation: coinFall linear forwards; }
        .w-coin img { width: 100%; height: 100%; object-fit: contain; display: block; border-radius: 50%; }
        .w-coin.still { animation: none; opacity: .9; }
        @keyframes coinFall {
            0% { transform: translateY(0) rotate(0deg); opacity: 0; }
            8% { opacity: 1; }
            100% { transform: translateY(125vh) rotate(720deg); opacity: .9; }
        }
        .welcome-card { position: relative; text-align: center; padding: 24px; z-index: 2; animation: riseIn .55s cubic-bezier(.2,.7,.2,1) both; }
        .w-eyebrow { color: #7ed957; letter-spacing: .3em; font-size: 11px; text-transform: uppercase; }
        .w-sum { font-size: 76px; margin: 14px 0 4px; background: linear-gradient(180deg, #ffe9a8, #ffc94d 45%, #ff9d2e); -webkit-background-clip: text; background-clip: text; color: transparent; text-shadow: 0 0 44px rgba(255,201,77,.35); font-variant-numeric: tabular-nums; }
        .w-sub { color: #e6e6e6; font-size: 16px; }
        .w-chips { display: flex; gap: 10px; justify-content: center; margin-top: 22px; flex-wrap: wrap; }
        .chip { padding: 7px 14px; border-radius: 999px; font-size: 13px; border: 1px solid rgba(126,217,87,.45); color: #7ed957; background: rgba(126,217,87,.08); }
        .chip-gold { border-color: rgba(255,201,77,.5); color: #ffc94d; background: rgba(255,201,77,.08); }
        .w-progress { width: 180px; height: 3px; margin: 26px auto 0; background: rgba(255,255,255,.12); border-radius: 2px; overflow: hidden; }
        .w-progress-fill { height: 100%; width: 0%; background: linear-gradient(90deg, #7ed957, #ffc94d); }
        .w-hint { margin-top: 12px; color: #666; font-size: 12px; }

        #game-screen { z-index: 60; background: radial-gradient(circle at 50% 20%, #101c0c 0%, #0a0a0a 70%); }
        #main-art { position: absolute; inset: 0; background-size: cover; background-position: center; pointer-events: none; }
        .hub-card { position: relative; text-align: center; padding: 34px 46px; border: 1px solid rgba(255,201,77,.35); border-radius: 20px; background: rgba(10,10,10,.72); box-shadow: 0 0 40px rgba(255,201,77,.12); animation: riseIn .55s cubic-bezier(.2,.7,.2,1) both; }
        .hub-label { color: #8a8a8a; font-size: 12px; letter-spacing: .3em; text-transform: uppercase; }
        .hub-sum { font-size: 56px; color: #ffc94d; margin: 8px 0 2px; font-variant-numeric: tabular-nums; }
        .hub-sub { color: #cfcfcf; font-size: 14px; }
        .hub-note { position: relative; margin-top: 26px; color: #666; font-size: 12px; text-align: center; padding: 0 30px; }

        @keyframes riseIn { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: none; } }
        @media (prefers-reduced-motion: reduce) {
            .w-aurora, .reg-inner, .welcome-card, .hub-card { animation: none; }
        }
    </style>
</head>
<body>
<div id="app-container">
    <div id="splash-screen" class="screen active">
        <video id="splash-video" autoplay muted playsinline><source src="/static/splash_logo.webm" type="video/webm"></video>
    </div>
    <div id="promo-slider" class="screen">
        <div id="promo-track">
            <div class="slide"><img src="/static/promo_01.webp" alt=""></div>
            <div class="slide"><img src="/static/promo_02.webp" alt=""></div>
            <div class="slide"><img src="/static/promo_03.webp" alt=""></div>
            <div class="slide"><img src="/static/promo_04.webp" alt=""></div>
        </div>
        <div class="promo-dots" id="promo-dots"><span class="dot active"></span><span class="dot"></span><span class="dot"></span><span class="dot"></span></div>
    </div>
    <div id="final-banner" class="screen" onclick="nextScreen('reg-form')">
        <div class="banner-eyebrow">экономический симулятор</div>
        <h1 class="banner-title">PanGeos</h1>
        <div class="banner-sub">Ваш стартовый капитал уже ждёт внутри</div>
        <div class="banner-bonus">+1000 монет за вход</div>
        <button class="banner-btn" onclick="nextScreen('reg-form')">Вот нежданчик... вступаю!</button>
    </div>
    <div id="reg-form" class="screen">
        <div class="reg-inner">
            <h2>Регистрация</h2>
            <div id="email-step" class="reg-step">
                <input type="email" id="email" placeholder="Email" autocomplete="email">
                <button id="btn-send" onclick="sendCode(false)">Получить код</button>
                <div class="hint">На email придёт одноразовый код из 6 цифр</div>
            </div>
            <div id="code-step" class="reg-step" style="display:none">
                <div class="hint" id="code-sent-to"></div>
                <input type="text" id="code" placeholder="Код из письма" maxlength="6" inputmode="numeric" autocomplete="one-time-code">
                <div class="attempts" id="attempts-line">Осталось попыток: 3</div>
                <button id="btn-verify" onclick="verifyCode()">Подтвердить код</button>
                <button id="btn-resend" class="btn-secondary" onclick="sendCode(true)" disabled>Отправить код повторно</button>
                <div class="link-btn" onclick="changeEmail()">Изменить email</div>
                <div class="hint">Email можно исправить до подтверждения кода.<br>После регистрации он закрепляется за аккаунтом навсегда.</div>
                <div class="hint">Код действует 15 минут</div>
            </div>
            <div id="msg" class="error-msg"></div>
        </div>
    </div>
    <div id="welcome-screen" class="screen" onclick="skipWelcome()">
        <div id="welcome-art"></div>
        <div class="w-aurora a1"></div>
        <div class="w-aurora a2"></div>
        <div class="w-coins" id="w-coins"></div>
        <div class="welcome-card">
            <div class="w-eyebrow">добро пожаловать в PanGeos</div>
            <div class="w-sum" id="welcome-sum">0</div>
            <div class="w-sub">монет зачислено на ваш баланс</div>
            <div class="w-chips">
                <span class="chip">4 промо × 1500</span>
                <span class="chip chip-gold">+1000 за вход</span>
            </div>
            <div class="w-progress"><div class="w-progress-fill" id="w-progress-fill"></div></div>
            <div class="w-hint">нажмите, чтобы продолжить</div>
        </div>
    </div>
    <div id="game-screen" class="screen">
        <div id="main-art"></div>
        <div class="hub-card">
            <div class="hub-label">ваш баланс</div>
            <div class="hub-sum" id="game-balance">7 000</div>
            <div class="hub-sub">монет</div>
        </div>
        <div class="hub-note">Главная страница: разделы подключаются следующим шагом</div>
    </div>
</div>
<div class="global-build">сборка 26.12 · 8</div>

<script>
    const tg = window.Telegram.WebApp;
    tg.ready();
    if (tg.requestFullscreen) tg.requestFullscreen(); else tg.expand();
    tg.setHeaderColor('#000000'); tg.setBackgroundColor('#000000');
    if (tg.disableVerticalSwipes) { tg.disableVerticalSwipes(); }

    function nextScreen(id) {
        document.querySelectorAll('.screen').forEach(el => el.classList.remove('active'));
        document.getElementById(id).classList.add('active');
    }

    let splashDone = false;
    function leaveSplash() {
        if (splashDone) return;
        splashDone = true;
        nextScreen('promo-slider');
    }
    const splashVideo = document.getElementById('splash-video');
    splashVideo.addEventListener('ended', leaveSplash);
    splashVideo.addEventListener('error', leaveSplash);
    document.getElementById('splash-screen').addEventListener('click', leaveSplash);
    setTimeout(leaveSplash, 4000);

    document.querySelectorAll('#promo-track .slide img').forEach((img, i) => {
        img.addEventListener('error', () => {
            img.style.display = 'none';
            img.parentElement.classList.add('slide-fallback');
            img.parentElement.setAttribute('data-num', '0' + (i + 1));
        });
    });

    /* Переиспользуемый движок ленты.
       Палец 1:1; живое автозавершение на 80%; магнит к краям при отпускании:
       >=50% или быстрый флик влево -> шов доезжает до левого края и слайд уходит;
       <50% -> шов встаёт ровно по правому краю. В покое полосок не остаётся.
       Тот же движок будет применён к ярлыкам активов в Рынке и Портфеле. */
    function createSwipeTrack(opts) {
        const container = opts.container;
        const track = opts.track;
        const slides = Array.prototype.slice.call(track.children);
        const TH_LIVE = opts.threshold || 0.8;
        const TH_MAGNET = opts.magnet || 0.5;
        const FLICK = opts.flick || -0.45;
        let index = 0, offset = 0, base = 0, startX = 0, W = container.clientWidth;
        let mode = 'idle';
        let lastX = 0, lastT = 0, velocity = 0;

        function layout() {
            slides.forEach((s, i) => { s.style.left = ((i - index) * 100) + '%'; });
        }
        function paint(anim) {
            track.style.transition = anim ? 'transform .3s cubic-bezier(.22,.61,.36,1)' : 'none';
            track.style.transform = 'translate3d(' + (-offset) + 'px,0,0)';
        }
        function setOffset(v, anim) {
            offset = Math.max(0, Math.min(W, v));
            paint(anim);
        }
        function settle(fn) {
            let settled = false;
            function fin() {
                if (settled) return;
                settled = true;
                clearTimeout(fb);
                track.removeEventListener('transitionend', fin);
                fn();
            }
            const fb = setTimeout(fin, 380);
            track.addEventListener('transitionend', fin);
        }
        function commit() {
            if (mode === 'anim') return;
            mode = 'anim';
            setOffset(W, true);
            settle(() => {
                index++;
                offset = 0;
                if (index >= slides.length) {
                    mode = 'idle';
                    if (opts.onEnd) opts.onEnd();
                    return;
                }
                layout();
                paint(false);
                mode = 'idle';
                if (opts.onChange) opts.onChange(index);
            });
        }
        function snapHome() {
            if (mode === 'anim') return;
            mode = 'anim';
            setOffset(0, true);
            settle(() => { mode = 'idle'; });
        }
        function release() {
            if (mode !== 'drag') return;
            if (offset >= W * TH_MAGNET || velocity <= FLICK) commit();
            else snapHome();
        }

        container.addEventListener('touchstart', e => {
            if (mode !== 'idle' || e.touches.length > 1) return;
            W = container.clientWidth;
            mode = 'drag';
            startX = e.touches[0].clientX;
            base = offset;
            lastX = startX;
            lastT = performance.now();
            velocity = 0;
            track.style.transition = 'none';
        }, { passive: true });
        container.addEventListener('touchmove', e => {
            if (mode !== 'drag') return;
            e.preventDefault();
            const x = e.touches[0].clientX;
            const t = performance.now();
            const dt = t - lastT;
            if (dt > 0) {
                const inst = (x - lastX) / dt;
                velocity = velocity * 0.7 + inst * 0.3;
            }
            lastX = x;
            lastT = t;
            setOffset(base + (startX - x), false);
            if (offset >= W * TH_LIVE) commit();
        }, { passive: false });
        container.addEventListener('touchend', release, { passive: true });
        container.addEventListener('touchcancel', release, { passive: true });
        window.addEventListener('resize', () => {
            W = container.clientWidth;
            offset = Math.min(offset, W);
            layout();
            paint(false);
        });

        layout();
        paint(false);
        return {
            get index() { return index; },
            get offset() { return offset; },
            reset() { index = 0; offset = 0; layout(); paint(false); if (opts.onChange) opts.onChange(0); }
        };
    }

    const dots = document.querySelectorAll('#promo-dots .dot');
    function updateDots(i) {
        dots.forEach((d, k) => d.classList.toggle('active', k === i));
    }
    const promo = createSwipeTrack({
        container: document.getElementById('promo-slider'),
        track: document.getElementById('promo-track'),
        threshold: 0.8,
        magnet: 0.5,
        onChange: updateDots,
        onEnd: () => nextScreen('final-banner')
    });

    let userEmail = "";
    let attemptsLeft = 3;
    let resendTimer = null;
    let resendLeft = 0;

    const emailInput = document.getElementById('email');
    const codeInput = document.getElementById('code');
    const sendBtn = document.getElementById('btn-send');
    const verifyBtn = document.getElementById('btn-verify');
    const resendBtn = document.getElementById('btn-resend');
    const emailStep = document.getElementById('email-step');
    const codeStep = document.getElementById('code-step');
    const attemptsLine = document.getElementById('attempts-line');
    const sentTo = document.getElementById('code-sent-to');
    const msg = document.getElementById('msg');

    codeInput.addEventListener('input', () => {
        codeInput.value = codeInput.value.replace(/[^0-9]/g, '');
    });

    function setMsg(text, ok) {
        msg.textContent = text;
        msg.style.color = ok ? '#4CAF50' : '#ff5555';
    }
    function updateAttempts() {
        attemptsLine.textContent = 'Осталось попыток: ' + attemptsLeft;
        attemptsLine.style.color = attemptsLeft <= 1 ? '#ff9800' : '#8a8a8a';
    }
    function startCooldown(sec) {
        clearInterval(resendTimer);
        resendLeft = sec;
        resendBtn.disabled = true;
        resendBtn.textContent = 'Новый код через ' + resendLeft + ' с';
        resendTimer = setInterval(() => {
            resendLeft--;
            if (resendLeft <= 0) {
                clearInterval(resendTimer);
                resendBtn.disabled = false;
                resendBtn.textContent = 'Отправить код повторно';
            } else {
                resendBtn.textContent = 'Новый код через ' + resendLeft + ' с';
            }
        }, 1000);
    }

    async function sendCode(isResend) {
        const btn = isResend ? resendBtn : sendBtn;
        const emailVal = (isResend ? userEmail : emailInput.value).trim();
        if (!emailVal) { setMsg('Введите email', false); return; }
        btn.disabled = true;
        try {
            const res = await fetch('/api/register/send', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({email: emailVal})
            });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Не удалось отправить код');
            userEmail = emailVal;
            attemptsLeft = data.attempts || 3;
            updateAttempts();
            verifyBtn.disabled = false;
            codeInput.value = '';
            emailStep.style.display = 'none';
            codeStep.style.display = 'flex';
            sentTo.textContent = 'Код отправлен на ' + userEmail;
            setMsg(isResend ? 'Новый код отправлен' : 'Код отправлен. Проверьте почту', true);
            startCooldown(data.cooldown || 60);
            codeInput.focus();
        } catch (e) {
            setMsg(e.message, false);
            btn.disabled = isResend ? resendLeft > 0 : false;
        }
    }

    async function verifyCode() {
        const code = codeInput.value;
        if (code.length !== 6) { setMsg('Введите 6 цифр кода', false); return; }
        verifyBtn.disabled = true;
        try {
            const res = await fetch('/api/register/verify', {
                method: 'POST', headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({email: userEmail, code: code})
            });
            const data = await res.json();
            if (res.ok) {
                clearInterval(resendTimer);
                showWelcome(data.balance);
            } else {
                attemptsLeft = (typeof data.attempts_left === 'number') ? data.attempts_left : attemptsLeft;
                updateAttempts();
                setMsg(data.detail || 'Ошибка проверки кода', false);
                codeInput.value = '';
                if (data.blocked || data.expired) {
                    verifyBtn.disabled = true;
                } else {
                    verifyBtn.disabled = false;
                    codeInput.focus();
                }
            }
        } catch (e) {
            setMsg('Ошибка связи. Попробуйте ещё раз', false);
            verifyBtn.disabled = false;
        }
    }

    function changeEmail() {
        clearInterval(resendTimer);
        resendLeft = 0;
        resendBtn.disabled = false;
        resendBtn.textContent = 'Отправить код повторно';
        codeStep.style.display = 'none';
        emailStep.style.display = 'flex';
        emailInput.value = userEmail;
        sendBtn.disabled = false;
        codeInput.value = '';
        setMsg('', true);
    }

    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    let welcomeBalance = 7000;
    let welcomeTimer = null;
    let welcomeRaf = null;
    let welcomeActive = false;
    const coinsBox = document.getElementById('w-coins');
    const welcomeSum = document.getElementById('welcome-sum');
    const progressFill = document.getElementById('w-progress-fill');

    function makeCoin(size, left, top, still, dur, delay) {
        const c = document.createElement('span');
        c.className = 'w-coin' + (still ? ' still' : '');
        c.style.width = size + 'px';
        c.style.height = size + 'px';
        c.style.left = left + '%';
        if (still) {
            c.style.top = top + '%';
            c.style.transform = 'rotate(' + Math.round(Math.random() * 360) + 'deg)';
        } else {
            c.style.animationDuration = dur + 's';
            c.style.animationDelay = delay + 's';
        }
        const im = document.createElement('img');
        im.src = '/static/coin_icon.png';
        im.alt = '';
        im.addEventListener('error', () => im.remove());
        c.appendChild(im);
        return c;
    }
    function spawnCoins() {
        coinsBox.innerHTML = '';
        if (reduceMotion) {
            for (let i = 0; i < 10; i++) {
                coinsBox.appendChild(makeCoin(20 + Math.round(Math.random() * 24), 4 + Math.random() * 90, 8 + Math.random() * 78, true, 0, 0));
            }
            return;
        }
        for (let i = 0; i < 16; i++) {
            coinsBox.appendChild(makeCoin(18 + Math.round(Math.random() * 26), 4 + Math.random() * 92, 0, false, 2.6 + Math.random() * 2.4, Math.random() * 1.6));
        }
    }
    function countUp(target) {
        if (welcomeRaf) cancelAnimationFrame(welcomeRaf);
        if (reduceMotion) { welcomeSum.textContent = Number(target).toLocaleString('ru-RU'); return; }
        const t0 = performance.now();
        const dur = 1300;
        function tick(now) {
            const p = Math.min(1, (now - t0) / dur);
            const eased = 1 - Math.pow(1 - p, 3);
            welcomeSum.textContent = Math.round(target * eased).toLocaleString('ru-RU');
            if (p < 1) welcomeRaf = requestAnimationFrame(tick);
        }
        welcomeRaf = requestAnimationFrame(tick);
    }
    function leaveWelcome() {
        welcomeActive = false;
        clearTimeout(welcomeTimer);
        if (welcomeRaf) cancelAnimationFrame(welcomeRaf);
        coinsBox.innerHTML = '';
        welcomeSum.textContent = Number(welcomeBalance).toLocaleString('ru-RU');
        nextScreen('game-screen');
    }
    function skipWelcome() {
        if (!welcomeActive) return;
        leaveWelcome();
    }
    function showWelcome(balance) {
        welcomeBalance = balance;
        document.getElementById('game-balance').textContent = Number(balance).toLocaleString('ru-RU');
        nextScreen('welcome-screen');
        welcomeActive = true;
        spawnCoins();
        countUp(balance);
        progressFill.style.transition = 'none';
        progressFill.style.width = '0%';
        void progressFill.offsetWidth;
        progressFill.style.transition = 'width 5s linear';
        progressFill.style.width = '100%';
        clearTimeout(welcomeTimer);
        welcomeTimer = setTimeout(leaveWelcome, 5000);
    }
</script>

<script>
/* ВРЕМЕННАЯ ДИАГНОСТИКА. Тройной тап в левом верхнем углу. */
(function () {
  var tg = window.Telegram && window.Telegram.WebApp;
  var box = document.createElement('div');
  box.style.cssText = 'position:fixed;left:8px;top:8px;z-index:99999;max-width:92vw;background:rgba(0,0,0,0.88);color:#7CFC00;font:300 12px/1.6 Inter, sans-serif;padding:10px 12px;border:1px solid #7CFC00;border-radius:8px;display:none;white-space:pre-wrap;pointer-events:none;';
  document.body.appendChild(box);
  function row(name, val) { return name + ': ' + val; }
  function render() {
    var cs = getComputedStyle(document.documentElement);
    var vs = 'нет свойства';
    if (tg && tg.isVerticalSwipesEnabled !== undefined) {
      vs = tg.isVerticalSwipesEnabled ? 'ВКЛЮЧЕНЫ' : 'ОТКЛЮЧЕНЫ';
    }
    var rows = [
      row('BUILD', '26.12-8'),
      row('url', location.href),
      row('platform', tg ? tg.platform : '?'),
      row('version', tg ? tg.version : '?'),
      row('isFullscreen', tg && tg.isFullscreen !== undefined ? tg.isFullscreen : 'нет свойства'),
      row('verticalSwipes', vs),
      row('viewportHeight', tg ? tg.viewportHeight : '?'),
      row('viewportStableHeight', tg ? tg.viewportStableHeight : '?'),
      row('window.innerHeight', window.innerHeight),
      row('document.height', document.documentElement.scrollHeight),
      row('safeAreaTop', cs.getPropertyValue('--tg-safe-area-inset-top') || '0'),
      row('contentSafeTop', cs.getPropertyValue('--tg-content-safe-area-inset-top') || '0')
    ];
    box.textContent = rows.join(String.fromCharCode(10));
  }
  var taps = 0, timer = null;
  document.addEventListener('touchend', function (e) {
    var t = e.changedTouches && e.changedTouches[0];
    if (!t) { return; }
    if (t.clientX < 70 && t.clientY < 70) {
      taps = taps + 1;
      clearTimeout(timer);
      timer = setTimeout(function () { taps = 0; }, 1500);
      if (taps >= 3) {
        taps = 0;
        render();
        box.style.display = box.style.display === 'none' ? 'block' : 'none';
      }
    }
  }, { passive: true });
  if (tg) {
    tg.onEvent('viewportChanged', render);
    try { tg.onEvent('fullscreenChanged', render); } catch (e) {}
    try { tg.onEvent('fullscreenFailed', render); } catch (e) {}
  }
})();
</script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
async def root():
    return HTMLResponse(
        content=HTML_TEMPLATE,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )
