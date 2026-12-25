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

BUILD = "26.12-12"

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
        body, html { width: 100%; height: 100vh; background-color: #000; color: white;
            overflow: hidden; position: fixed; top: 0; left: 0; overscroll-behavior: none; touch-action: none; }
        #app-container { width: 100%; height: 100%; position: relative; background: #000; overflow: hidden; contain: strict; }
        .screen { position: absolute; top: 0; left: 0; width: 100%; height: 100%; display: none; flex-direction: column; align-items: center; justify-content: center; }
        .screen.active { display: flex; }
        .global-build { position: fixed; right: 10px; bottom: calc(12px + env(safe-area-inset-bottom, 0px)); z-index: 99998;
            font-size: 11px; color: #c9c9c9; background: rgba(0,0,0,.62); border: 1px solid rgba(255,255,255,.14);
            padding: 4px 9px; border-radius: 999px; pointer-events: none; letter-spacing: .05em; }

        /* Системный индикатор страниц: ОДИН серый цвет для пилюли, точек и активной капсулы.
           Текущая страница отличается только жирностью (шириной), не цветом. */
        :root { --ind: 255,255,255; }
        .dots { display: flex; gap: 7px; justify-content: center; align-items: center;
            padding: 8px 13px; border-radius: 999px;
            background: linear-gradient(180deg, rgba(var(--ind),.14), rgba(var(--ind),.06)), rgba(18,18,18,.55);
            border: 1px solid rgba(var(--ind),.30);
            backdrop-filter: blur(8px) saturate(1.05); -webkit-backdrop-filter: blur(8px) saturate(1.05);
            box-shadow: 0 4px 18px rgba(0,0,0,.35), inset 0 0 12px rgba(var(--ind),.06); }
        .dot { width: 7px; height: 7px; border-radius: 999px; background: rgba(var(--ind),.45);
            transition: width .28s cubic-bezier(.22,.61,.36,1), background .28s, box-shadow .28s; }
        .dot.active { width: 22px; background: rgba(var(--ind),.45); box-shadow: 0 0 10px rgba(var(--ind),.35); }
        .dots-clickable .dot { cursor: pointer; touch-action: manipulation; }
        .dots-clickable .dot:not(.active):hover { background: rgba(var(--ind),.7); }

        #splash-screen { z-index: 100; background: #000; }
        video { width: 100%; height: 100%; object-fit: cover; }

        #promo-slider { z-index: 90; position: relative; width: 100%; height: 100%; touch-action: pan-x; overflow: hidden; }
        #promo-track { position: absolute; inset: 0; will-change: transform; }
        .slide { position: absolute; top: 0; width: 100%; height: 100%; overflow: hidden; box-shadow: -18px 0 44px rgba(0,0,0,.6); }
        .slide img { width: 100%; height: 100%; object-fit: cover; display: block; pointer-events: none; }
        .slide-fallback { background: radial-gradient(circle at 50% 35%, #10240c 0%, #000 75%); }
        .slide-fallback::after { content: attr(data-num); position: absolute; top: 50%; left: 50%; transform: translate(-50%,-50%); font-size: 96px; color: #ffc94d; opacity: .8; }
        .promo-dots { position: absolute; bottom: env(safe-area-inset-bottom, 0px); left: 0; width: 100%; display: flex; justify-content: center; z-index: 5; pointer-events: none; }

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
        button:disabled { background: #555; color: #999; }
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
        @keyframes coinFall { 0% { transform: translateY(0) rotate(0deg); opacity: 0; } 8% { opacity: 1; } 100% { transform: translateY(125vh) rotate(720deg); opacity: .9; } }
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

        /* Разделы: шапка, лента страниц, точки-переходы */
        .section { justify-content: flex-start; background: radial-gradient(circle at 50% 0%, #101c0c 0%, #0a0a0a 60%); }
        .sec-head { width: 100%; display: flex; align-items: center; gap: 12px;
            padding: calc(14px + env(safe-area-inset-top, 0px)) 16px 10px; }
        .back-btn { width: auto; padding: 9px 14px; background: rgba(255,255,255,.06); border: 1px solid rgba(255,255,255,.14);
            color: #e6e6e6; font-size: 13px; border-radius: 999px; display: flex; align-items: center; gap: 6px; }
        .sec-title { font-size: 20px; color: #ffc94d; letter-spacing: .02em; flex: 1; }
        .page-counter { font-size: 12px; color: #8a8a8a; font-variant-numeric: tabular-nums;
            padding: 5px 10px; border: 1px solid rgba(255,255,255,.12); border-radius: 999px; background: rgba(0,0,0,.4); }
        .sec-wrap { position: relative; width: 100%; flex: 1; min-height: 0; overflow: hidden; touch-action: pan-y; }
        .track { position: absolute; inset: 0; will-change: transform; }
        .page { position: absolute; top: 0; width: 100%; height: 100%; }
        .page-scroll { height: 100%; overflow-y: auto; padding: 6px 16px 16px;
            scrollbar-width: thin; scrollbar-color: #ffc94d rgba(255,255,255,.06); }
        .page-scroll::-webkit-scrollbar { width: 6px; }
        .page-scroll::-webkit-scrollbar-track { background: rgba(255,255,255,.06); }
        .page-scroll::-webkit-scrollbar-thumb { background: linear-gradient(180deg, #ffc94d, #7ed957); border-radius: 3px; }
        .page-scroll::-webkit-scrollbar-thumb:hover { background: #ffe9a8; }
        .sec-dots { display: flex; justify-content: center; padding: 10px 0 calc(max(0px, 12px - 4vh) + env(safe-area-inset-bottom, 0px)); }

        .card { background: rgba(17,17,17,.86); border: 1px solid rgba(255,255,255,.1); border-radius: 18px;
            padding: 18px; margin-bottom: 12px; box-shadow: 0 10px 34px rgba(0,0,0,.45); }
        .card-head { display: flex; align-items: center; gap: 10px; }
        .hue-dot { width: 12px; height: 12px; border-radius: 50%; flex: 0 0 auto; box-shadow: 0 0 10px currentColor; }
        .asset-name { font-size: 18px; color: #fff; flex: 1; }
        .ticker { font-size: 12px; color: #8a8a8a; letter-spacing: .18em; }
        .price-row { display: flex; align-items: baseline; gap: 12px; margin: 14px 0 4px; }
        .price { font-size: 38px; color: #fff; font-variant-numeric: tabular-nums; }
        .price-cur { font-size: 13px; color: #8a8a8a; }
        .chg { font-size: 14px; padding: 4px 10px; border-radius: 999px; font-variant-numeric: tabular-nums; }
        .chg.up { color: #7ed957; background: rgba(126,217,87,.1); border: 1px solid rgba(126,217,87,.4); }
        .chg.down { color: #ff6b6b; background: rgba(255,107,107,.1); border: 1px solid rgba(255,107,107,.4); }
        .spark { width: 100%; height: 76px; display: block; margin: 8px 0 4px; }
        .stats { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; margin: 12px 0; }
        .stat { background: rgba(255,255,255,.04); border: 1px solid rgba(255,255,255,.08); border-radius: 12px; padding: 10px 8px; text-align: center; }
        .stat-l { font-size: 10px; color: #8a8a8a; letter-spacing: .12em; text-transform: uppercase; }
        .stat-v { font-size: 14px; color: #e6e6e6; margin-top: 4px; font-variant-numeric: tabular-nums; }
        .desc { font-size: 13px; color: #a8a8a8; line-height: 1.55; }
        .actions { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin-top: 14px; }
        .buy-btn { background: linear-gradient(135deg, #7ed957, #4CAF50); color: #08130a; }
        .sell-btn { background: rgba(255,107,107,.12); border: 1px solid rgba(255,107,107,.45); color: #ff6b6b; }
        .pos-line { display: flex; justify-content: space-between; font-size: 14px; color: #cfcfcf; padding: 7px 0; border-bottom: 1px solid rgba(255,255,255,.06); }
        .pos-line b { color: #fff; font-variant-numeric: tabular-nums; }
        .pl-up { color: #7ed957; } .pl-down { color: #ff6b6b; }
        .alloc-row { display: flex; align-items: center; gap: 8px; margin: 8px 0; }
        .alloc-label { width: 44px; font-size: 12px; color: #cfcfcf; letter-spacing: .08em; }
        .alloc-bar { flex: 1; height: 8px; border-radius: 4px; background: rgba(255,255,255,.07); overflow: hidden; }
        .alloc-fill { height: 100%; border-radius: 4px; transition: width .5s cubic-bezier(.22,.61,.36,1); }
        .alloc-pct { width: 44px; text-align: right; font-size: 12px; color: #8a8a8a; font-variant-numeric: tabular-nums; }
        .empty { text-align: center; color: #8a8a8a; font-size: 14px; padding: 26px 10px; line-height: 1.6; }
        .news-tag { display: inline-block; font-size: 11px; letter-spacing: .16em; text-transform: uppercase; padding: 5px 12px; border-radius: 999px; border: 1px solid currentColor; }
        .news-meta { font-size: 12px; color: #8a8a8a; margin: 10px 0 6px; }
        .news-title { font-size: 21px; color: #fff; line-height: 1.35; margin-bottom: 10px; }
        .news-body { font-size: 14px; color: #bdbdbd; line-height: 1.65; margin-bottom: 10px; }
        .impact { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 12px; }
        .impact-chip { display: flex; align-items: center; gap: 6px; font-size: 12px; color: #cfcfcf;
            padding: 5px 10px; border-radius: 999px; background: rgba(255,255,255,.05); border: 1px solid rgba(255,255,255,.1); }

        #game-screen { z-index: 60; background: radial-gradient(circle at 50% 20%, #101c0c 0%, #0a0a0a 70%); }
        #main-art { position: absolute; inset: 0; background-size: cover; background-position: center; pointer-events: none; }
        .hub-card { position: relative; text-align: center; padding: 26px 40px; border: 1px solid rgba(255,201,77,.35); border-radius: 20px; background: rgba(10,10,10,.72); box-shadow: 0 0 40px rgba(255,201,77,.12); animation: riseIn .55s cubic-bezier(.2,.7,.2,1) both; }
        .hub-label { color: #8a8a8a; font-size: 12px; letter-spacing: .3em; text-transform: uppercase; }
        .hub-sum { font-size: 48px; color: #ffc94d; margin: 6px 0 2px; font-variant-numeric: tabular-nums; }
        .hub-sub { color: #cfcfcf; font-size: 14px; }
        .nav-grid { position: relative; display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; width: 100%; max-width: 430px; margin-top: 22px; padding: 0 16px; }
        .nav-btn { padding: 16px 6px; background: rgba(255,255,255,.045); border: 1px solid rgba(255,255,255,.12); border-radius: 16px;
            display: flex; flex-direction: column; align-items: center; gap: 8px; color: #e6e6e6; }
        .nav-btn:active { transform: scale(.96); background: rgba(255,255,255,.08); }
        .nav-ico { width: 26px; height: 26px; }
        .nav-l { font-size: 14px; }
        .nav-s { font-size: 11px; color: #8a8a8a; }

        #toast { position: fixed; left: 50%; transform: translate(-50%, 20px); bottom: calc(64px + env(safe-area-inset-bottom, 0px));
            z-index: 99997; display: flex; align-items: center; gap: 12px; max-width: 92vw;
            padding: 12px 16px; border-radius: 14px; background: rgba(17,17,17,.94); border: 1px solid rgba(255,255,255,.16);
            box-shadow: 0 12px 40px rgba(0,0,0,.6); opacity: 0; pointer-events: none; transition: opacity .25s, transform .25s; }
        #toast.show { opacity: 1; transform: translate(-50%, 0); pointer-events: auto; }
        #toast-msg { font-size: 14px; color: #e6e6e6; }
        #toast.ok { border-color: rgba(126,217,87,.5); } #toast.ok #toast-msg { color: #7ed957; }
        #toast.bad { border-color: rgba(255,85,85,.5); } #toast.bad #toast-msg { color: #ff5555; }
        #toast.warn { border-color: rgba(255,152,0,.5); } #toast.warn #toast-msg { color: #ff9800; }
        #toast-undo { width: auto; padding: 7px 12px; font-size: 13px; background: rgba(138,180,255,.14); border: 1px solid rgba(138,180,255,.5); color: #8ab4ff; border-radius: 999px; }

        @keyframes riseIn { from { opacity: 0; transform: translateY(14px); } to { opacity: 1; transform: none; } }
        @media (prefers-reduced-motion: reduce) { .w-aurora, .reg-inner, .welcome-card, .hub-card { animation: none; } }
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
        <div class="promo-dots"><div class="dots" id="promo-dots-inner"></div></div>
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
            <div class="w-chips"><span class="chip">4 промо × 1500</span><span class="chip chip-gold">+1000 за вход</span></div>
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
        <div class="nav-grid">
            <button class="nav-btn" onclick="openSection('market')">
                <svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="#7ed957" stroke-width="1.6"><path d="M3 17l5-6 4 3 6-8"/><path d="M15 6h4v4"/><path d="M3 21h18"/></svg>
                <span class="nav-l">Рынок</span><span class="nav-s" id="nav-market-s">6 активов</span>
            </button>
            <button class="nav-btn" onclick="openSection('portfolio')">
                <svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="#ffc94d" stroke-width="1.6"><rect x="3" y="7" width="18" height="13" rx="2"/><path d="M8 7V5a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><path d="M3 12h18"/></svg>
                <span class="nav-l">Портфель</span><span class="nav-s" id="nav-pf-s">0 позиций</span>
            </button>
            <button class="nav-btn" onclick="openSection('news')">
                <svg class="nav-ico" viewBox="0 0 24 24" fill="none" stroke="#8ab4ff" stroke-width="1.6"><path d="M4 5h13v14H6a2 2 0 0 1-2-2V5z"/><path d="M17 8h3v9a2 2 0 0 1-2 2"/><path d="M7 9h7M7 12h7M7 15h5"/></svg>
                <span class="nav-l">Новости</span><span class="nav-s">4 выпуска</span>
            </button>
        </div>
    </div>

    <div id="market-screen" class="screen section">
        <div class="sec-head">
            <button class="back-btn" onclick="nextScreen('game-screen')">‹ Меню</button>
            <div class="sec-title">Рынок</div>
            <div class="page-counter" id="mk-counter">1 / 6</div>
        </div>
        <div class="sec-wrap" id="mk-wrap"><div class="track" id="mk-track"></div></div>
        <div class="sec-dots"><div class="dots dots-clickable" id="mk-dots"></div></div>
    </div>

    <div id="portfolio-screen" class="screen section">
        <div class="sec-head">
            <button class="back-btn" onclick="nextScreen('game-screen')">‹ Меню</button>
            <div class="sec-title">Портфель</div>
            <div class="page-counter" id="pf-counter">1 / 1</div>
        </div>
        <div class="sec-wrap" id="pf-wrap"><div class="track" id="pf-track"></div></div>
        <div class="sec-dots"><div class="dots dots-clickable" id="pf-dots"></div></div>
    </div>

    <div id="news-screen" class="screen section">
        <div class="sec-head">
            <button class="back-btn" onclick="nextScreen('game-screen')">‹ Меню</button>
            <div class="sec-title">Новости</div>
            <div class="page-counter" id="nw-counter">1 / 4</div>
        </div>
        <div class="sec-wrap" id="nw-wrap"><div class="track" id="nw-track"></div></div>
        <div class="sec-dots"><div class="dots dots-clickable" id="nw-dots"></div></div>
    </div>
</div>
<div class="global-build">сборка 26.12 · 12</div>
<div id="toast" role="status" aria-live="polite"><span id="toast-msg"></span><button id="toast-undo" onclick="undoLast()" style="display:none">Отменить</button></div>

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
    function openSection(name) {
        if (name === 'portfolio') renderPortfolio();
        nextScreen(name + '-screen');
    }

    let splashDone = false;
    function leaveSplash() { if (splashDone) return; splashDone = true; nextScreen('promo-slider'); }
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

    /* Движок ленты: палец 1:1, автозавершение 80%, магнит к краям, переход по точкам.
       axis 'xy' добавляет вертикальный скролл внутри страницы (блокировка оси). */
    function createSwipeTrack(opts) {
        const container = opts.container, track = opts.track;
        const slides = Array.prototype.slice.call(track.children);
        const TH_LIVE = opts.threshold || 0.8, TH_MAGNET = opts.magnet || 0.5, FLICK = opts.flick || -0.45;
        let index = 0, offset = 0, base = 0, startX = 0, startY = 0, W = container.clientWidth;
        let mode = 'idle', lock = null, lastX = 0, lastT = 0, velocity = 0;
        function layout() { slides.forEach((s, i) => { s.style.left = ((i - index) * 100) + '%'; }); }
        function paint(anim) {
            track.style.transition = anim ? 'transform .3s cubic-bezier(.22,.61,.36,1)' : 'none';
            track.style.transform = 'translate3d(' + (-offset) + 'px,0,0)';
        }
        function setOffset(v, anim) { offset = Math.max(0, Math.min(W, v)); paint(anim); }
        function settle(fn) {
            let settled = false;
            function fin() { if (settled) return; settled = true; clearTimeout(fb); track.removeEventListener('transitionend', fin); fn(); }
            const fb = setTimeout(fin, 380);
            track.addEventListener('transitionend', fin);
        }
        function commit() {
            if (mode === 'anim') return;
            mode = 'anim'; setOffset(W, true);
            settle(() => {
                index++; offset = 0;
                if (index >= slides.length) { mode = 'idle'; if (opts.onEnd) opts.onEnd(); return; }
                layout(); paint(false); mode = 'idle'; if (opts.onChange) opts.onChange(index);
            });
        }
        function snapHome() { if (mode === 'anim') return; mode = 'anim'; setOffset(0, true); settle(() => { mode = 'idle'; }); }
        function release() {
            if (mode !== 'drag') return;
            if (offset >= W * TH_MAGNET || velocity <= FLICK) commit(); else snapHome();
        }
        container.addEventListener('touchstart', e => {
            if (mode !== 'idle' || e.touches.length > 1) return;
            W = container.clientWidth; mode = 'drag'; lock = null;
            startX = e.touches[0].clientX; startY = e.touches[0].clientY;
            base = offset; lastX = startX; lastT = performance.now(); velocity = 0;
            track.style.transition = 'none';
        }, { passive: true });
        container.addEventListener('touchmove', e => {
            if (mode !== 'drag') return;
            const x = e.touches[0].clientX, y = e.touches[0].clientY;
            const dx = startX - x, dy = startY - y;
            if (!lock) {
                if (Math.abs(dx) < 6 && Math.abs(dy) < 6) return;
                lock = (opts.axis === 'xy' && Math.abs(dy) > Math.abs(dx)) ? 'v' : 'h';
                if (lock === 'v') { mode = 'idle'; return; }
            }
            if (lock === 'v') return;
            e.preventDefault();
            const t = performance.now(), dt = t - lastT;
            if (dt > 0) velocity = velocity * 0.7 + ((x - lastX) / dt) * 0.3;
            lastX = x; lastT = t;
            setOffset(base + dx, false);
            if (offset >= W * TH_LIVE) commit();
        }, { passive: false });
        container.addEventListener('touchend', release, { passive: true });
        container.addEventListener('touchcancel', release, { passive: true });
        window.addEventListener('resize', () => { W = container.clientWidth; offset = Math.min(offset, W); layout(); paint(false); });
        layout(); paint(false);
        return {
            get index() { return index; },
            goTo(t) {
                if (mode !== 'idle' || t === index || t < 0 || t >= slides.length) return;
                mode = 'anim';
                const delta = (t - index) * W;
                track.style.transition = 'transform .32s cubic-bezier(.22,.61,.36,1)';
                track.style.transform = 'translate3d(' + (-delta) + 'px,0,0)';
                settle(() => { index = t; offset = 0; layout(); paint(false); mode = 'idle'; if (opts.onChange) opts.onChange(index); });
            },
            reset() { index = 0; offset = 0; layout(); paint(false); if (opts.onChange) opts.onChange(0); }
        };
    }

    /* Системный индикатор страниц */
    function makeDots(host, count, onPick) {
        host.innerHTML = '';
        const els = [];
        for (let i = 0; i < count; i++) {
            const d = document.createElement('span');
            d.className = 'dot' + (i === 0 ? ' active' : '');
            d.setAttribute('role', 'button');
            d.setAttribute('aria-label', 'Страница ' + (i + 1));
            if (onPick) d.addEventListener('click', () => onPick(i));
            host.appendChild(d); els.push(d);
        }
        return { set(i) { els.forEach((e, k) => e.classList.toggle('active', k === i)); } };
    }

    const promoDots = makeDots(document.getElementById('promo-dots-inner'), 4, null);
    const promo = createSwipeTrack({
        container: document.getElementById('promo-slider'),
        track: document.getElementById('promo-track'),
        threshold: 0.8, magnet: 0.5, axis: 'x',
        onChange: i => promoDots.set(i),
        onEnd: () => nextScreen('final-banner')
    });

    /* Данные и состояние экономики */
    const ASSETS = [
        { id: 'geo', name: 'Геотермия', ticker: 'GEO', hue: '#7ed957', open: 1240, price: 1240, vol: '18,2 млн', cap: '4,1 млрд', ens: '3,2%', desc: 'Базовая энергия континентальных плит. Самый ликвидный актив континента.' },
        { id: 'he3', name: 'Гелий-3', ticker: 'HE3', hue: '#ffc94d', open: 3480, price: 3480, vol: '6,4 млн', cap: '9,8 млрд', ens: '5,7%', desc: 'Лунный изотоп для термоядерных контуров. Дефицитен, чувствителен к новостям добычи.' },
        { id: 'hyd', name: 'Водород', ticker: 'HYD', hue: '#8ab4ff', open: 860, price: 860, vol: '22,7 млн', cap: '2,3 млрд', ens: '2,4%', desc: 'Топливо транспортных коридоров. Дешёв в производстве, волатилен в спросе.' },
        { id: 'lit', name: 'Литий', ticker: 'LIT', hue: '#ff6b6b', open: 1520, price: 1520, vol: '11,9 млн', cap: '3,6 млрд', ens: '3,9%', desc: 'Накопители и сети хранения. Цикличен: пики спроса совпадают с запусками майнеров.' },
        { id: 'ura', name: 'Уран', ticker: 'URA', hue: '#c77dff', open: 2210, price: 2210, vol: '4,8 млн', cap: '7,2 млрд', ens: '4,6%', desc: 'Тяжёлая генерация. Регуляторные решения двигают цену сильнее рынка.' },
        { id: 'rze', name: 'Редкоземы', ticker: 'RZE', hue: '#4dd0e1', open: 990, price: 990, vol: '9,1 млн', cap: '1,9 млрд', ens: '2,8%', desc: 'Магниты и электроника. Долгий горизонт, низкая корреляция с энергетикой.' }
    ];
    ASSETS.forEach((a, i) => {
        a.hist = [];
        let p = a.open * (0.94 + (i % 3) * 0.02);
        let seed = 1234 + i * 777;
        for (let k = 0; k < 24; k++) {
            seed = (seed * 1664525 + 1013904223) % 4294967296;
            p = p * (1 + ((seed / 4294967296) - 0.48) * 0.02);
            a.hist.push(p);
        }
        a.hist[23] = a.price;
    });
    const NEWS = [
        { tag: 'Энергия', hue: '#7ed957', time: '2 часа назад', src: 'PanGeos Wire', title: 'Геотермальные контуры вышли на проектную мощность', body: ['Сеть плиточных станций закрыла квартал с профицитом 4,1%. Операторы снижают тарифы для промышленных майнеров.', 'Аналитики ждут притока капитала в GEO: доходность контуров обгоняет инфляцию монеты второй месяц подряд.'], impact: ['geo', 'lit'] },
        { tag: 'Рынки', hue: '#ffc94d', time: '5 часов назад', src: 'PanGeos Wire', title: 'Гелий-3 дорожает на фоне дефицита лунных поставок', body: ['Задержка двух транспортных окон сократила предложение изотопа на 6%. Контракты хеджируются заранее.', 'HE3 остаётся самым доходным активом недели, но регулятор предупреждает о перегреве.'], impact: ['he3'] },
        { tag: 'Регуляции', hue: '#c77dff', time: 'вчера', src: 'Совет континента', title: 'Совет ограничил выбросы тяжёлой генерации', body: ['Новые квоты касаются урановых контуров старше третьего поколения. Переходный период — 90 дней.', 'URA реагирует снижением: операторы закладывают стоимость модернизации в себестоимость.'], impact: ['ura', 'geo'] },
        { tag: 'Технологии', hue: '#4dd0e1', time: '2 дня назад', src: 'PanGeos Lab', title: 'Редкоземные магниты подешевели в производстве', body: ['Новый метод синтеза снижает себестоимость магнитов на 12%. Ожидается рост предложения RZE.', 'Долгосрочные контракты уже пересматриваются в пользу покупателей.'], impact: ['rze', 'hyd'] }
    ];

    let S = { balance: 7000, holdings: {} };
    try { const saved = JSON.parse(localStorage.getItem('pangeos_state_v1')); if (saved && typeof saved.balance === 'number') S = saved; } catch (e) {}
    function save() { try { localStorage.setItem('pangeos_state_v1', JSON.stringify(S)); } catch (e) {} }
    let undoSnapshot = null, toastTimer = null;

    const fmt = n => Number(Math.round(n)).toLocaleString('ru-RU');
    const asset = id => ASSETS.find(a => a.id === id);
    const chgPct = a => (a.price / a.open - 1) * 100;

    function sparkSVG(a) {
        const h = a.hist, min = Math.min.apply(null, h), max = Math.max.apply(null, h), span = (max - min) || 1;
        let pts = '', area = '';
        h.forEach((p, i) => {
            const x = (i / (h.length - 1)) * 100, y = 32 - ((p - min) / span) * 28;
            pts += x.toFixed(2) + ',' + y.toFixed(2) + ' ';
            area += (i === 0 ? 'M' : 'L') + x.toFixed(2) + ' ' + y.toFixed(2) + ' ';
        });
        area += 'L100 36 L0 36 Z';
        const lastY = 32 - ((h[h.length - 1] - min) / span) * 28;
        return '<svg class="spark" viewBox="0 0 100 36" preserveAspectRatio="none" aria-hidden="true">' +
            '<path d="' + area + '" fill="' + a.hue + '" opacity="0.13"></path>' +
            '<polyline points="' + pts.trim() + '" fill="none" stroke="' + a.hue + '" stroke-width="1.6" stroke-linejoin="round"></polyline>' +
            '<circle cx="100" cy="' + lastY.toFixed(2) + '" r="2.2" fill="' + a.hue + '"></circle></svg>';
    }

    function marketPage(a) {
        const c = chgPct(a), up = c >= 0;
        return '<div class="page"><div class="page-scroll"><div class="card">' +
            '<div class="card-head"><span class="hue-dot" style="background:' + a.hue + ';color:' + a.hue + '"></span>' +
            '<span class="asset-name">' + a.name + '</span><span class="ticker">' + a.ticker + '</span></div>' +
            '<div class="price-row"><span class="price" data-price="' + a.id + '">' + fmt(a.price) + '</span><span class="price-cur">монет</span>' +
            '<span class="chg ' + (up ? 'up' : 'down') + '" data-chg="' + a.id + '">' + (up ? '+' : '') + c.toFixed(1) + '%</span></div>' +
            '<span data-spark="' + a.id + '">' + sparkSVG(a) + '</span>' +
            '<div class="stats"><div class="stat"><div class="stat-l">объём</div><div class="stat-v">' + a.vol + '</div></div>' +
            '<div class="stat"><div class="stat-l">капит.</div><div class="stat-v">' + a.cap + '</div></div>' +
            '<div class="stat"><div class="stat-l">ENS</div><div class="stat-v">' + a.ens + '</div></div></div>' +
            '<div class="desc">' + a.desc + '</div>' +
            '<div class="actions"><button class="buy-btn" data-buy="' + a.id + '" onclick="buyAsset(\\'' + a.id + '\\')">Купить 1</button>' +
            '<button class="sell-btn" onclick="sellAsset(\\'' + a.id + '\\')">Продать 1</button></div>' +
            '</div></div></div>';
    }

    const mkTrack = document.getElementById('mk-track');
    mkTrack.innerHTML = ASSETS.map(marketPage).join('');
    const mkDots = makeDots(document.getElementById('mk-dots'), ASSETS.length, i => mkEngine.goTo(i));
    const mkEngine = createSwipeTrack({
        container: document.getElementById('mk-wrap'), track: mkTrack, axis: 'xy',
        onChange: i => { mkDots.set(i); document.getElementById('mk-counter').textContent = (i + 1) + ' / ' + ASSETS.length; }
    });

    const nwTrack = document.getElementById('nw-track');
    nwTrack.innerHTML = NEWS.map(n =>
        '<div class="page"><div class="page-scroll"><div class="card">' +
        '<span class="news-tag" style="color:' + n.hue + '">' + n.tag + '</span>' +
        '<div class="news-meta">' + n.src + ' · ' + n.time + '</div>' +
        '<div class="news-title">' + n.title + '</div>' +
        n.body.map(p => '<div class="news-body">' + p + '</div>').join('') +
        '<div class="impact">' + n.impact.map(id => { const a = asset(id); return '<span class="impact-chip"><span class="hue-dot" style="width:8px;height:8px;background:' + a.hue + ';color:' + a.hue + '"></span>' + a.ticker + '</span>'; }).join('') + '</div>' +
        '</div></div></div>').join('');
    const nwDots = makeDots(document.getElementById('nw-dots'), NEWS.length, i => nwEngine.goTo(i));
    const nwEngine = createSwipeTrack({
        container: document.getElementById('nw-wrap'), track: nwTrack, axis: 'xy',
        onChange: i => { nwDots.set(i); document.getElementById('nw-counter').textContent = (i + 1) + ' / ' + NEWS.length; }
    });

    let pfEngine = null, pfDots = null;
    function portfolioPages() {
        const ids = Object.keys(S.holdings);
        let total = 0, tpl = 0;
        ids.forEach(id => { const h = S.holdings[id], a = asset(id); total += h.qty * a.price; tpl += (a.price - h.avg) * h.qty; });
        let overview = '<div class="page"><div class="page-scroll"><div class="card">' +
            '<div class="card-head"><span class="asset-name">Обзор портфеля</span></div>' +
            '<div class="price-row"><span class="price" data-total="1">' + fmt(total) + '</span><span class="price-cur">монет</span>' +
            '<span class="chg ' + (tpl >= 0 ? 'up' : 'down') + '" data-tpl="1">' + (tpl >= 0 ? '+' : '') + fmt(tpl) + '</span></div>' +
            '<div class="pos-line"><span>Свободные монеты</span><b data-free="1">' + fmt(S.balance) + '</b></div>' +
            '<div class="pos-line"><span>Позиций</span><b>' + ids.length + '</b></div>';
        if (ids.length === 0) {
            overview += '<div class="empty">Пока пусто.<br>Купите первый актив на Рынке — он появится здесь отдельной страницей.</div>' +
                '<button class="buy-btn" onclick="openSection(\\'market\\')">Перейти на Рынок</button>';
        } else {
            overview += '<div style="margin-top:14px">' + ids.map(id => {
                const a = asset(id), h = S.holdings[id], val = h.qty * a.price, pct = total > 0 ? (val / total * 100) : 0;
                return '<div class="alloc-row"><span class="alloc-label">' + a.ticker + '</span>' +
                    '<span class="alloc-bar"><span class="alloc-fill" data-alloc="' + id + '" style="width:' + pct.toFixed(1) + '%;background:' + a.hue + '"></span></span>' +
                    '<span class="alloc-pct" data-allocpct="' + id + '">' + pct.toFixed(0) + '%</span></div>';
            }).join('') + '</div>';
        }
        overview += '</div></div></div>';
        const pages = ids.map(id => {
            const a = asset(id), h = S.holdings[id], val = h.qty * a.price, pl = (a.price - h.avg) * h.qty;
            return '<div class="page"><div class="page-scroll"><div class="card">' +
                '<div class="card-head"><span class="hue-dot" style="background:' + a.hue + ';color:' + a.hue + '"></span>' +
                '<span class="asset-name">' + a.name + '</span><span class="ticker">' + a.ticker + '</span></div>' +
                '<div class="price-row"><span class="price" data-val="' + id + '">' + fmt(val) + '</span><span class="price-cur">монет</span>' +
                '<span class="chg ' + (pl >= 0 ? 'up' : 'down') + '" data-pl="' + id + '">' + (pl >= 0 ? '+' : '') + fmt(pl) + '</span></div>' +
                '<span data-spark="' + id + '">' + sparkSVG(a) + '</span>' +
                '<div class="pos-line"><span>Количество</span><b>' + h.qty + '</b></div>' +
                '<div class="pos-line"><span>Средняя цена</span><b>' + fmt(h.avg) + '</b></div>' +
                '<div class="pos-line"><span>Текущая цена</span><b data-price="' + id + '">' + fmt(a.price) + '</b></div>' +
                '<div class="actions"><button class="buy-btn" data-buy="' + id + '" onclick="buyAsset(\\'' + id + '\\')">Докупить 1</button>' +
                '<button class="sell-btn" onclick="sellAsset(\\'' + id + '\\')">Продать 1</button></div>' +
                '</div></div></div>';
        });
        return [overview].concat(pages);
    }
    function renderPortfolio() {
        const old = document.getElementById('pf-wrap');
        const wrap = document.createElement('div');
        wrap.className = old.className; wrap.id = 'pf-wrap';
        old.parentNode.replaceChild(wrap, old);
        const pages = portfolioPages();
        wrap.innerHTML = '<div class="track" id="pf-track">' + pages.join('') + '</div>';
        const count = pages.length;
        pfDots = makeDots(document.getElementById('pf-dots'), count, i => pfEngine.goTo(i));
        document.getElementById('pf-counter').textContent = '1 / ' + count;
        pfEngine = createSwipeTrack({
            container: wrap, track: document.getElementById('pf-track'), axis: 'xy',
            onChange: i => { pfDots.set(i); document.getElementById('pf-counter').textContent = (i + 1) + ' / ' + count; }
        });
    }

    function toast(text, kind, withUndo) {
        const t = document.getElementById('toast');
        t.className = 'show ' + (kind || '');
        document.getElementById('toast-msg').textContent = text;
        document.getElementById('toast-undo').style.display = withUndo ? 'block' : 'none';
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => { t.className = ''; }, 3200);
    }
    function snapshot() { undoSnapshot = JSON.parse(JSON.stringify(S)); }
    function undoLast() {
        if (!undoSnapshot) return;
        S = undoSnapshot; undoSnapshot = null; save();
        refreshAll(); toast('Действие отменено', '', false);
    }
    function buyAsset(id) {
        const a = asset(id), price = Math.round(a.price);
        if (S.balance < price) { toast('Недостаточно монет: нужно ' + fmt(price), 'bad', false); return; }
        snapshot();
        S.balance -= price;
        const h = S.holdings[id] || { qty: 0, avg: 0 };
        h.avg = (h.avg * h.qty + price) / (h.qty + 1); h.qty += 1;
        S.holdings[id] = h; save(); refreshAll();
        toast('Куплено 1 ' + a.ticker + ' за ' + fmt(price), 'ok', true);
    }
    function sellAsset(id) {
        const h = S.holdings[id];
        if (!h || h.qty < 1) { toast('Нет позиции ' + asset(id).ticker + ' для продажи', 'warn', false); return; }
        snapshot();
        const a = asset(id), price = Math.round(a.price);
        S.balance += price; h.qty -= 1;
        if (h.qty === 0) delete S.holdings[id]; else S.holdings[id] = h;
        save(); refreshAll();
        toast('Продано 1 ' + a.ticker + ' за ' + fmt(price), 'ok', true);
    }
    function updateLiveDOM() {
        ASSETS.forEach(a => {
            const c = chgPct(a), up = c >= 0;
            document.querySelectorAll('[data-price="' + a.id + '"]').forEach(el => { el.textContent = fmt(a.price); });
            document.querySelectorAll('[data-chg="' + a.id + '"]').forEach(el => {
                el.textContent = (up ? '+' : '') + c.toFixed(1) + '%';
                el.className = 'chg ' + (up ? 'up' : 'down');
            });
            document.querySelectorAll('[data-spark="' + a.id + '"]').forEach(el => { el.innerHTML = sparkSVG(a); });
            document.querySelectorAll('[data-buy="' + a.id + '"]').forEach(el => { el.disabled = S.balance < Math.round(a.price); });
            const h = S.holdings[a.id];
            if (h) {
                const val = h.qty * a.price, pl = (a.price - h.avg) * h.qty;
                document.querySelectorAll('[data-val="' + a.id + '"]').forEach(el => { el.textContent = fmt(val); });
                document.querySelectorAll('[data-pl="' + a.id + '"]').forEach(el => {
                    el.textContent = (pl >= 0 ? '+' : '') + fmt(pl);
                    el.className = 'chg ' + (pl >= 0 ? 'up' : 'down');
                });
            }
        });
        let total = 0, tpl = 0;
        Object.keys(S.holdings).forEach(id => { const h = S.holdings[id], a = asset(id); total += h.qty * a.price; tpl += (a.price - h.avg) * h.qty; });
        document.querySelectorAll('[data-total]').forEach(el => { el.textContent = fmt(total); });
        document.querySelectorAll('[data-tpl]').forEach(el => {
            el.textContent = (tpl >= 0 ? '+' : '') + fmt(tpl);
            el.className = 'chg ' + (tpl >= 0 ? 'up' : 'down');
        });
        document.querySelectorAll('[data-free]').forEach(el => { el.textContent = fmt(S.balance); });
        Object.keys(S.holdings).forEach(id => {
            const a = asset(id), h = S.holdings[id], pct = total > 0 ? (h.qty * a.price / total * 100) : 0;
            document.querySelectorAll('[data-alloc="' + id + '"]').forEach(el => { el.style.width = pct.toFixed(1) + '%'; });
            document.querySelectorAll('[data-allocpct="' + id + '"]').forEach(el => { el.textContent = pct.toFixed(0) + '%'; });
        });
    }
    function refreshAll() {
        document.getElementById('game-balance').textContent = fmt(S.balance);
        document.getElementById('nav-pf-s').textContent = Object.keys(S.holdings).length + ' позиций';
        renderPortfolio();
        updateLiveDOM();
    }
    setInterval(() => {
        ASSETS.forEach(a => {
            a.price = Math.max(50, a.price * (1 + (Math.random() - 0.5) * 0.006));
            a.hist.push(a.price); if (a.hist.length > 24) a.hist.shift();
        });
        updateLiveDOM();
    }, 5000);
    refreshAll();

    /* Регистрация */
    let userEmail = "", attemptsLeft = 3, resendTimer = null, resendLeft = 0;
    const emailInput = document.getElementById('email'), codeInput = document.getElementById('code');
    const sendBtn = document.getElementById('btn-send'), verifyBtn = document.getElementById('btn-verify'), resendBtn = document.getElementById('btn-resend');
    const emailStep = document.getElementById('email-step'), codeStep = document.getElementById('code-step');
    const attemptsLine = document.getElementById('attempts-line'), sentTo = document.getElementById('code-sent-to'), msg = document.getElementById('msg');
    codeInput.addEventListener('input', () => { codeInput.value = codeInput.value.replace(/[^0-9]/g, ''); });
    function setMsg(text, ok) { msg.textContent = text; msg.style.color = ok ? '#4CAF50' : '#ff5555'; }
    function updateAttempts() {
        attemptsLine.textContent = 'Осталось попыток: ' + attemptsLeft;
        attemptsLine.style.color = attemptsLeft <= 1 ? '#ff9800' : '#8a8a8a';
    }
    function startCooldown(sec) {
        clearInterval(resendTimer); resendLeft = sec; resendBtn.disabled = true;
        resendBtn.textContent = 'Новый код через ' + resendLeft + ' с';
        resendTimer = setInterval(() => {
            resendLeft--;
            if (resendLeft <= 0) { clearInterval(resendTimer); resendBtn.disabled = false; resendBtn.textContent = 'Отправить код повторно'; }
            else resendBtn.textContent = 'Новый код через ' + resendLeft + ' с';
        }, 1000);
    }
    async function sendCode(isResend) {
        const btn = isResend ? resendBtn : sendBtn;
        const emailVal = (isResend ? userEmail : emailInput.value).trim();
        if (!emailVal) { setMsg('Введите email', false); return; }
        btn.disabled = true;
        try {
            const res = await fetch('/api/register/send', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: emailVal }) });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Не удалось отправить код');
            userEmail = emailVal; attemptsLeft = data.attempts || 3; updateAttempts();
            verifyBtn.disabled = false; codeInput.value = '';
            emailStep.style.display = 'none'; codeStep.style.display = 'flex';
            sentTo.textContent = 'Код отправлен на ' + userEmail;
            setMsg(isResend ? 'Новый код отправлен' : 'Код отправлен. Проверьте почту', true);
            startCooldown(data.cooldown || 60); codeInput.focus();
        } catch (e) { setMsg(e.message, false); btn.disabled = isResend ? resendLeft > 0 : false; }
    }
    async function verifyCode() {
        const code = codeInput.value;
        if (code.length !== 6) { setMsg('Введите 6 цифр кода', false); return; }
        verifyBtn.disabled = true;
        try {
            const res = await fetch('/api/register/verify', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: userEmail, code: code }) });
            const data = await res.json();
            if (res.ok) { clearInterval(resendTimer); S.balance = data.balance; S.holdings = {}; save(); refreshAll(); showWelcome(data.balance); }
            else {
                attemptsLeft = (typeof data.attempts_left === 'number') ? data.attempts_left : attemptsLeft;
                updateAttempts(); setMsg(data.detail || 'Ошибка проверки кода', false); codeInput.value = '';
                if (data.blocked || data.expired) verifyBtn.disabled = true;
                else { verifyBtn.disabled = false; codeInput.focus(); }
            }
        } catch (e) { setMsg('Ошибка связи. Попробуйте ещё раз', false); verifyBtn.disabled = false; }
    }
    function changeEmail() {
        clearInterval(resendTimer); resendLeft = 0; resendBtn.disabled = false;
        resendBtn.textContent = 'Отправить код повторно';
        codeStep.style.display = 'none'; emailStep.style.display = 'flex';
        emailInput.value = userEmail; sendBtn.disabled = false; codeInput.value = ''; setMsg('', true);
    }

    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    let welcomeBalance = 7000, welcomeTimer = null, welcomeRaf = null, welcomeActive = false;
    const coinsBox = document.getElementById('w-coins'), welcomeSum = document.getElementById('welcome-sum'), progressFill = document.getElementById('w-progress-fill');
    function makeCoin(size, left, top, still, dur, delay) {
        const c = document.createElement('span');
        c.className = 'w-coin' + (still ? ' still' : '');
        c.style.width = size + 'px'; c.style.height = size + 'px'; c.style.left = left + '%';
        if (still) { c.style.top = top + '%'; c.style.transform = 'rotate(' + Math.round(Math.random() * 360) + 'deg)'; }
        else { c.style.animationDuration = dur + 's'; c.style.animationDelay = delay + 's'; }
        const im = document.createElement('img'); im.src = '/static/coin_icon.png'; im.alt = '';
        im.addEventListener('error', () => im.remove());
        c.appendChild(im); return c;
    }
    function spawnCoins() {
        coinsBox.innerHTML = '';
        if (reduceMotion) { for (let i = 0; i < 10; i++) coinsBox.appendChild(makeCoin(20 + Math.round(Math.random() * 24), 4 + Math.random() * 90, 8 + Math.random() * 78, true, 0, 0)); return; }
        for (let i = 0; i < 16; i++) coinsBox.appendChild(makeCoin(18 + Math.round(Math.random() * 26), 4 + Math.random() * 92, 0, false, 2.6 + Math.random() * 2.4, Math.random() * 1.6));
    }
    function countUp(target) {
        if (welcomeRaf) cancelAnimationFrame(welcomeRaf);
        if (reduceMotion) { welcomeSum.textContent = fmt(target); return; }
        const t0 = performance.now(), dur = 1300;
        function tick(now) {
            const p = Math.min(1, (now - t0) / dur), eased = 1 - Math.pow(1 - p, 3);
            welcomeSum.textContent = fmt(target * eased);
            if (p < 1) welcomeRaf = requestAnimationFrame(tick);
        }
        welcomeRaf = requestAnimationFrame(tick);
    }
    function leaveWelcome() {
        welcomeActive = false; clearTimeout(welcomeTimer);
        if (welcomeRaf) cancelAnimationFrame(welcomeRaf);
        coinsBox.innerHTML = ''; welcomeSum.textContent = fmt(welcomeBalance);
        nextScreen('game-screen');
    }
    function skipWelcome() { if (welcomeActive) leaveWelcome(); }
    function showWelcome(balance) {
        welcomeBalance = balance;
        document.getElementById('game-balance').textContent = fmt(balance);
        nextScreen('welcome-screen'); welcomeActive = true;
        spawnCoins(); countUp(balance);
        progressFill.style.transition = 'none'; progressFill.style.width = '0%';
        void progressFill.offsetWidth;
        progressFill.style.transition = 'width 5s linear'; progressFill.style.width = '100%';
        clearTimeout(welcomeTimer); welcomeTimer = setTimeout(leaveWelcome, 5000);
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
    if (tg && tg.isVerticalSwipesEnabled !== undefined) vs = tg.isVerticalSwipesEnabled ? 'ВКЛЮЧЕНЫ' : 'ОТКЛЮЧЕНЫ';
    var rows = [
      row('BUILD', '26.12-12'), row('url', location.href),
      row('platform', tg ? tg.platform : '?'), row('version', tg ? tg.version : '?'),
      row('isFullscreen', tg && tg.isFullscreen !== undefined ? tg.isFullscreen : 'нет свойства'),
      row('verticalSwipes', vs),
      row('viewportHeight', tg ? tg.viewportHeight : '?'), row('viewportStableHeight', tg ? tg.viewportStableHeight : '?'),
      row('window.innerHeight', window.innerHeight), row('document.height', document.documentElement.scrollHeight),
      row('safeAreaTop', cs.getPropertyValue('--tg-safe-area-inset-top') || '0'),
      row('contentSafeTop', cs.getPropertyValue('--tg-content-safe-area-inset-top') || '0')
    ];
    box.textContent = rows.join(String.fromCharCode(10));
  }
  var taps = 0, timer = null;
  document.addEventListener('touchend', function (e) {
    var t = e.changedTouches && e.changedTouches[0];
    if (!t) return;
    if (t.clientX < 70 && t.clientY < 70) {
      taps = taps + 1; clearTimeout(timer);
      timer = setTimeout(function () { taps = 0; }, 1500);
      if (taps >= 3) { taps = 0; render(); box.style.display = box.style.display === 'none' ? 'block' : 'none'; }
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
