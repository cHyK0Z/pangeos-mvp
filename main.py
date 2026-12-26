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

BUILD = "26.12-25"

PROMO_BONUS = 1500
PROMO_COUNT = 4
REG_BONUS = 1000
START_BALANCE = 7000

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

@app.get("/api/config")
async def config():
    return {
        "promo_bonus": PROMO_BONUS,
        "promo_count": PROMO_COUNT,
        "reg_bonus": REG_BONUS,
        "start_balance": START_BALANCE,
    }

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
        "balance": START_BALANCE,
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
    <link href="https://fonts.googleapis.com/css2?family=Inter+Tight:wght@300;600&display=swap" rel="stylesheet">
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; -webkit-tap-highlight-color: transparent; user-select: none;
            font-family: 'Inter Tight', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; font-weight: 300; }
        body, html { width: 100%; height: 100vh; background-color: #000; color: white;
            overflow: hidden; position: fixed; top: 0; left: 0; overscroll-behavior: none; touch-action: none; }
        #app-container { width: 100%; height: 100%; position: relative; background: #000; overflow: hidden; contain: strict; }
        .screen { position: absolute; top: 0; left: 0; width: 100%; height: 100%; display: none; flex-direction: column; align-items: center; justify-content: center; opacity: 1; }
        .screen.active { display: flex; }
        .global-build { position: fixed; right: 10px; bottom: calc(12px + env(safe-area-inset-bottom, 0px)); z-index: 99998;
            font-size: 11px; color: #c9c9c9; background: rgba(0,0,0,.62); border: 1px solid rgba(255,255,255,.14);
            padding: 4px 9px; border-radius: 999px; pointer-events: none; letter-spacing: .05em; }

        :root { --ind: 255,255,255;
            --pz-l: 26.2%; --pz-t: 85.3%; --pz-w: 47.6%; --pz-h: 7.31%;
            --bz-l: 18.2%; --bz-t: 58.4%; --bz-w: 64.4%; --bz-h: 8.8%; }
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

        .full-art { position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; display: block;
            pointer-events: none; transition: transform .12s ease; }
        .art-fallback { position: absolute; inset: 0; display: none; flex-direction: column; align-items: center; justify-content: center;
            gap: 14px; text-align: center; padding: 24px; background: radial-gradient(circle at 50% 30%, #14260f 0%, #000 72%); z-index: 3; }
        .art-fallback.show { display: flex; }
        .fb-title { font-size: 30px; color: #ffc94d; }
        .fb-sub { font-size: 13px; color: #8a8a8a; }
        .fb-btn { width: auto; padding: 14px 28px; background: linear-gradient(135deg, #ffc94d, #ff9d2e); color: #1a1206;
            border: none; border-radius: 14px; font-size: 16px; cursor: pointer; touch-action: manipulation; }

        #splash-screen { z-index: 100; background: #000; }
        video { width: 100%; height: 100%; object-fit: cover; }

        #promo-slider { z-index: 90; position: relative; width: 100%; height: 100%; touch-action: pan-x; overflow: hidden; }
        #promo-track { position: absolute; inset: 0; will-change: transform; }
        .slide { position: absolute; top: 0; width: 100%; height: 100%; overflow: hidden; box-shadow: -18px 0 44px rgba(0,0,0,.6); background: #000; }
        .slide img { width: 100%; height: 100%; object-fit: cover; display: block; pointer-events: none; }
        .slide-fallback { background: radial-gradient(circle at 50% 35%, #10240c 0%, #000 75%); }
        .slide-fallback::after { content: attr(data-num); position: absolute; top: 50%; left: 50%; transform: translate(-50%,-50%); font-size: 96px; color: #ffc94d; opacity: .8; }
        .promo-num-box { position: absolute; left: var(--pz-l); top: var(--pz-t); width: var(--pz-w); height: var(--pz-h);
            display: flex; align-items: center; justify-content: center; pointer-events: none; z-index: 4; overflow: visible; }
        .promo-num { font-family: 'Inter Tight', sans-serif; font-weight: 600; color: #0ef426; line-height: 1; font-variant-numeric: tabular-nums;
            letter-spacing: .02em; text-shadow: 0 0 18px rgba(14,244,38,.35); white-space: nowrap; display: block; }
        .promo-dots { position: absolute; bottom: env(safe-area-inset-bottom, 0px); left: 0; width: 100%; display: flex; justify-content: center;
            z-index: 5; pointer-events: none; transition: opacity .3s ease; }
        .tap-zone-reg { position: absolute; left: var(--bz-l); top: var(--bz-t); width: var(--bz-w); height: var(--bz-h);
            cursor: pointer; touch-action: manipulation; border-radius: 26px; z-index: 4; }
        .tap-zone-reg:focus-visible { outline: 2px solid #7ed957; outline-offset: 3px; }
        .slide:active .full-art { transform: scale(.995); }
        #cal-preview { position: absolute; left: var(--pz-l); top: var(--pz-t); width: var(--pz-w); height: var(--pz-h);
            border: 2px dashed #0ef426; border-radius: 6px; pointer-events: none; z-index: 6; display: none;
            box-shadow: 0 0 0 1px rgba(0,0,0,.6), 0 0 18px rgba(14,244,38,.35); }
        #cal-btn-preview { position: absolute; left: var(--bz-l); top: var(--bz-t); width: var(--bz-w); height: var(--bz-h);
            border: 2px dashed #ffc94d; border-radius: 26px; pointer-events: none; z-index: 6; display: none;
            box-shadow: 0 0 0 1px rgba(0,0,0,.6), 0 0 18px rgba(255,201,77,.35); }

        /* Регистрация: авторская сцена и форма */
        #reg-form { z-index: 70; background: #050605; justify-content: flex-start; overflow-y: auto;
            padding: calc(20px + env(safe-area-inset-top, 0px)) 18px calc(24px + env(safe-area-inset-bottom, 0px));
            scrollbar-width: thin; scrollbar-color: #ffc94d rgba(255,255,255,.06); }
        #reg-form::-webkit-scrollbar { width: 6px; }
        #reg-form::-webkit-scrollbar-track { background: rgba(255,255,255,.06); }
        #reg-form::-webkit-scrollbar-thumb { background: linear-gradient(180deg, #ffc94d, #7ed957); border-radius: 3px; }
        #reg-form::-webkit-scrollbar-thumb:hover { background: #ffe9a8; }
        .reg-aurora { position: absolute; width: 78vmax; height: 78vmax; border-radius: 50%; filter: blur(70px); opacity: .3; pointer-events: none; }
        .reg-aurora.a1 { background: radial-gradient(circle, rgba(126,217,87,.5), transparent 62%); top: -34vmax; left: -26vmax; animation: regDrift1 11s ease-in-out infinite alternate; }
        .reg-aurora.a2 { background: radial-gradient(circle, rgba(255,157,46,.42), transparent 62%); bottom: -38vmax; right: -28vmax; animation: regDrift2 13s ease-in-out infinite alternate; }
        @keyframes regDrift1 { from { transform: translate(0,0) scale(1); } to { transform: translate(7vmax,5vmax) scale(1.12); } }
        @keyframes regDrift2 { from { transform: translate(0,0) scale(1.08); } to { transform: translate(-6vmax,-4vmax) scale(.96); } }
        .reg-grid { position: absolute; inset: 0; pointer-events: none; opacity: .5;
            background: repeating-linear-gradient(0deg, rgba(255,255,255,.035) 0 1px, transparent 1px 44px),
                        repeating-linear-gradient(90deg, rgba(255,255,255,.035) 0 1px, transparent 1px 44px);
            mask-image: radial-gradient(circle at 50% 40%, #000 0%, transparent 78%);
            -webkit-mask-image: radial-gradient(circle at 50% 40%, #000 0%, transparent 78%); }
        .reg-shell { position: relative; z-index: 2; width: 100%; max-width: 430px; margin: auto 0; }
        .reg-card { background: linear-gradient(180deg, rgba(20,24,18,.92), rgba(10,12,9,.95));
            border: 1px solid rgba(255,201,77,.22); border-radius: 24px; padding: 26px 22px 22px;
            box-shadow: 0 24px 70px rgba(0,0,0,.6), inset 0 1px 0 rgba(255,255,255,.06);
            animation: riseIn .5s cubic-bezier(.2,.7,.2,1) both; }
        .reg-eyebrow { letter-spacing: .34em; font-size: 10px; color: #7ed957; text-transform: uppercase; }
        .reg-title { font-size: 30px; color: #fff; margin: 10px 0 6px; letter-spacing: .01em; }
        .reg-sub { color: #9a9a9a; font-size: 13px; line-height: 1.55; }
        .reg-steps { display: flex; gap: 6px; margin: 18px 0 20px; }
        .reg-stepbar { flex: 1; height: 3px; border-radius: 2px; background: rgba(255,255,255,.12); transition: background .4s; }
        .reg-stepbar.on { background: linear-gradient(90deg, #7ed957, #ffc94d); }
        .reg-pane { display: none; }
        .reg-pane.on { display: block; animation: paneIn .35s cubic-bezier(.2,.7,.2,1) both; }
        @keyframes paneIn { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }
        .field { position: relative; margin: 6px 0 14px; }
        .field .f-ico { position: absolute; left: 15px; top: 50%; transform: translateY(-50%); width: 20px; height: 20px; color: #8a8a8a; pointer-events: none; transition: color .2s; }
        .field input { width: 100%; padding: 16px 16px 16px 46px; background: rgba(255,255,255,.05);
            border: 1px solid rgba(255,255,255,.16); border-radius: 14px; color: #fff; font-size: 16px;
            touch-action: manipulation; transition: border-color .2s, box-shadow .2s, background .2s; }
        .field input:focus { outline: none; border-color: #ffc94d; box-shadow: 0 0 0 4px rgba(255,201,77,.14); background: rgba(255,201,77,.05); }
        .field input:focus ~ .f-ico, .field:focus-within .f-ico { color: #ffc94d; }
        .field.bad input { border-color: #ff5555; box-shadow: 0 0 0 4px rgba(255,85,85,.12); }
        .field.bad .f-ico { color: #ff5555; }
        .otp-row { display: flex; gap: 8px; margin: 8px 0 4px; }
        .otp-cell { flex: 1; min-width: 0; height: 56px; text-align: center; font-size: 24px; font-weight: 600; color: #0ef426;
            background: rgba(255,255,255,.05); border: 1px solid rgba(255,255,255,.16); border-radius: 12px;
            caret-color: #0ef426; touch-action: manipulation; transition: border-color .2s, box-shadow .2s, background .2s, transform .12s; }
        .otp-cell:focus { outline: none; border-color: #0ef426; box-shadow: 0 0 0 4px rgba(14,244,38,.14); }
        .otp-cell.filled { border-color: rgba(14,244,38,.5); background: rgba(14,244,38,.07); transform: translateY(-1px); }
        .otp-row.shake { animation: shake .42s cubic-bezier(.36,.07,.19,.97); }
        @keyframes shake { 10%,90% { transform: translateX(-2px); } 20%,80% { transform: translateX(4px); }
            30%,50%,70% { transform: translateX(-6px); } 40%,60% { transform: translateX(6px); } }
        .reg-meta { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin: 10px 0; font-size: 12px; color: #8a8a8a; }
        .pips { display: flex; gap: 6px; }
        .pip { width: 8px; height: 8px; border-radius: 50%; background: #0ef426; box-shadow: 0 0 8px rgba(14,244,38,.5); transition: background .3s, box-shadow .3s; }
        .pip.off { background: rgba(255,255,255,.15); box-shadow: none; }
        .btn-primary { width: 100%; padding: 16px; background: linear-gradient(135deg, #ffc94d, #ff9d2e); color: #1a1206;
            border: none; border-radius: 14px; font-size: 16px; font-weight: 600; cursor: pointer; touch-action: manipulation;
            box-shadow: 0 10px 30px rgba(255,157,46,.28); transition: transform .12s, box-shadow .2s, background .2s; letter-spacing: .02em; }
        .btn-primary:active { transform: scale(.98); }
        .btn-primary:disabled { background: rgba(255,255,255,.08); color: #777; box-shadow: none; }
        .btn-ghost { width: 100%; padding: 13px; margin-top: 10px; background: transparent; border: 1px solid rgba(255,255,255,.2);
            color: #cfcfcf; border-radius: 14px; font-size: 14px; cursor: pointer; touch-action: manipulation; transition: transform .12s, border-color .2s, color .2s; }
        .btn-ghost:active { transform: scale(.98); }
        .btn-ghost:disabled { color: #666; border-color: rgba(255,255,255,.1); }
        .spinner { width: 16px; height: 16px; border: 2px solid rgba(26,18,6,.25); border-top-color: #1a1206; border-radius: 50%;
            animation: spin .7s linear infinite; display: inline-block; vertical-align: -3px; margin-right: 8px; }
        .btn-ghost .spinner { border-color: rgba(255,255,255,.2); border-top-color: #cfcfcf; }
        @keyframes spin { to { transform: rotate(360deg); } }
        .link-btn { margin-top: 12px; color: #8ab4ff; font-size: 13px; padding: 6px 4px; cursor: pointer; touch-action: manipulation; text-align: center; }
        .reg-note { font-size: 12px; color: #7a7a7a; line-height: 1.55; margin-top: 14px; }
        .reg-msg { min-height: 20px; margin-top: 12px; font-size: 13px; line-height: 1.45; color: #8a8a8a; }
        .reg-msg.ok { color: #7ed957; }
        .reg-msg.bad { color: #ff5555; }
        .reg-msg.warn { color: #ff9800; }

        #welcome-screen { z-index: 65; background: #000; cursor: pointer; overflow: hidden; }
        .reg-num-box { position: absolute; left: 36.4%; top: 49.3%; width: 27.2%; height: 3.9%;
            display: flex; align-items: center; justify-content: center; pointer-events: none; z-index: 4; }
        #reg-num { font-family: 'Inter Tight', sans-serif; font-weight: 600; color: #0ef426; line-height: 1; font-variant-numeric: tabular-nums;
            letter-spacing: .02em; text-shadow: 0 0 18px rgba(14,244,38,.35); white-space: nowrap; }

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
        .temp-nav { position: absolute; left: 0; right: 0; bottom: calc(10px + env(safe-area-inset-bottom, 0px));
            display: flex; justify-content: center; align-items: center; gap: 8px; flex-wrap: wrap; z-index: 6; padding: 0 12px; }
        .temp-pill { width: auto; padding: 8px 13px; border-radius: 999px; background: rgba(18,18,18,.6);
            border: 1px solid rgba(255,255,255,.3); color: #cfcfcf; font-size: 12px; cursor: pointer; touch-action: manipulation;
            backdrop-filter: blur(8px); -webkit-backdrop-filter: blur(8px); }
        .temp-pill:active { transform: scale(.96); }
        .temp-pill.balance { color: #ffc94d; border-color: rgba(255,201,77,.45); cursor: default; font-variant-numeric: tabular-nums; }

        #cal-panel { position: fixed; left: 0; right: 0; bottom: 0; z-index: 99996; display: none;
            max-height: 64vh; overflow-y: auto;
            background: rgba(10,10,10,.96); border-top: 1px solid rgba(14,244,38,.4);
            padding: 14px 16px calc(14px + env(safe-area-inset-bottom, 0px));
            backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px);
            scrollbar-width: thin; scrollbar-color: #0ef426 rgba(255,255,255,.06); }
        #cal-panel::-webkit-scrollbar { width: 6px; }
        #cal-panel::-webkit-scrollbar-track { background: rgba(255,255,255,.06); }
        #cal-panel::-webkit-scrollbar-thumb { background: linear-gradient(180deg, #0ef426, #7ed957); border-radius: 3px; }
        #cal-panel::-webkit-scrollbar-thumb:hover { background: #b6ffc4; }
        #cal-panel.show { display: block; }
        .cal-title { font-size: 13px; color: #0ef426; letter-spacing: .12em; text-transform: uppercase; margin-bottom: 10px; }
        .cal-group-title { font-size: 11px; letter-spacing: .16em; text-transform: uppercase; color: #8a8a8a; margin: 14px 0 6px; }
        .cal-group-title.first { margin-top: 0; }
        .cal-row { display: flex; align-items: center; gap: 10px; margin: 6px 0; }
        .cal-l { width: 74px; font-size: 12px; color: #cfcfcf; }
        .cal-row input[type=range] { flex: 1; margin: 0; padding: 0; height: 22px; background: transparent; border: none; box-shadow: none;
            -webkit-appearance: none; appearance: none; touch-action: manipulation; }
        .cal-row input[type=range]::-webkit-slider-runnable-track { height: 4px; border-radius: 2px; background: rgba(255,255,255,.18); }
        .cal-row input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 18px; height: 18px; border-radius: 50%;
            background: #0ef426; margin-top: -7px; box-shadow: 0 0 10px rgba(14,244,38,.6); cursor: pointer; }
        .cal-row input[type=range]::-moz-range-track { height: 4px; border-radius: 2px; background: rgba(255,255,255,.18); }
        .cal-row input[type=range]::-moz-range-thumb { width: 18px; height: 18px; border: none; border-radius: 50%; background: #0ef426; cursor: pointer; }
        .cal-row.btn-zone input[type=range]::-webkit-slider-thumb { background: #ffc94d; box-shadow: 0 0 10px rgba(255,201,77,.6); }
        .cal-row.btn-zone input[type=range]::-moz-range-thumb { background: #ffc94d; }
        .cal-v { width: 52px; text-align: right; font-size: 12px; color: #0ef426; font-variant-numeric: tabular-nums; }
        .cal-row.btn-zone .cal-v { color: #ffc94d; }
        .cal-actions { display: flex; gap: 8px; margin-top: 12px; flex-wrap: wrap; }
        .cal-btn { width: auto; padding: 9px 14px; font-size: 13px; border-radius: 999px; background: rgba(255,255,255,.08);
            border: 1px solid rgba(255,255,255,.25); color: #e6e6e6; }
        .cal-btn.green { background: rgba(14,244,38,.14); border-color: rgba(14,244,38,.5); color: #0ef426; }
        #cal-out { width: 100%; margin-top: 10px; padding: 9px 10px; font-size: 12px; background: #161616; border: 1px solid rgba(255,255,255,.2);
            color: #0ef426; border-radius: 8px; font-variant-numeric: tabular-nums; }
        .cal-check { display: flex; align-items: center; gap: 8px; margin-top: 8px; font-size: 12px; color: #cfcfcf; }
        .cal-check input { width: auto; margin: 0; padding: 0; accent-color: #0ef426; }
        .cal-check.amber input { accent-color: #ffc94d; }
        .cal-hint { font-size: 11px; color: #666; line-height: 1.5; margin-top: 8px; }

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
        @media (prefers-reduced-motion: reduce) {
            .reg-card, .reg-pane, .reg-aurora, .full-art { animation: none; transition: none; }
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
            <div class="slide"><img src="/static/promo_01.webp" alt=""><div class="promo-num-box"><span class="promo-num">+1500</span></div></div>
            <div class="slide"><img src="/static/promo_02.webp" alt=""><div class="promo-num-box"><span class="promo-num">+1500</span></div></div>
            <div class="slide"><img src="/static/promo_03.webp" alt=""><div class="promo-num-box"><span class="promo-num">+1500</span></div></div>
            <div class="slide"><img src="/static/promo_04.webp" alt=""><div class="promo-num-box"><span class="promo-num">+1500</span></div></div>
            <div class="slide" id="banner-slide">
                <img class="full-art" src="/static/go_to_register.webp" alt=""
                     onerror="this.style.display='none';document.getElementById('fb-banner').classList.add('show');">
                <div class="tap-zone-reg" role="button" tabindex="0" aria-label="Вот нежданчик... захожу! — перейти к регистрации"
                     onclick="nextScreen('reg-form')"
                     onkeydown="if(event.key==='Enter'||event.key===' '){event.preventDefault();nextScreen('reg-form');}"></div>
                <div id="cal-btn-preview"></div>
                <div id="fb-banner" class="art-fallback">
                    <div class="fb-title">PanGeos</div>
                    <div class="fb-sub">go_to_register.webp не загружен</div>
                    <button class="fb-btn" onclick="nextScreen('reg-form')">Вот нежданчик... захожу!</button>
                </div>
            </div>
        </div>
        <div id="cal-preview"></div>
        <div class="promo-dots" id="promo-dots-wrap"><div class="dots" id="promo-dots-inner"></div></div>
    </div>

    <div id="reg-form" class="screen">
        <div class="reg-aurora a1"></div>
        <div class="reg-aurora a2"></div>
        <div class="reg-grid"></div>
        <div class="reg-shell">
            <div class="reg-card">
                <div class="reg-eyebrow">Вход в PANGEOS</div>
                <div class="reg-title">Регистрация</div>
                <div class="reg-sub">Одноразовый код придёт на почту. Пароль не нужен — вход по коду.</div>
                <div class="reg-steps"><span class="reg-stepbar on" id="bar-1"></span><span class="reg-stepbar" id="bar-2"></span></div>

                <div id="email-step" class="reg-pane on">
                    <div class="field" id="email-field">
                        <input type="email" id="email" placeholder="you@example.com" autocomplete="email" inputmode="email">
                        <svg class="f-ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/></svg>
                    </div>
                    <button id="btn-send" class="btn-primary" onclick="sendCode(false)">Получить код</button>
                    <div class="reg-note">На email придёт одноразовый код из 6 цифр. Он действует 15 минут.</div>
                </div>

                <div id="code-step" class="reg-pane">
                    <div class="reg-meta"><span id="code-sent-to"></span><span class="pips" id="pips"></span></div>
                    <div class="otp-row" id="otp-row">
                        <input class="otp-cell" inputmode="numeric" maxlength="1" autocomplete="one-time-code" aria-label="Цифра 1">
                        <input class="otp-cell" inputmode="numeric" maxlength="1" aria-label="Цифра 2">
                        <input class="otp-cell" inputmode="numeric" maxlength="1" aria-label="Цифра 3">
                        <input class="otp-cell" inputmode="numeric" maxlength="1" aria-label="Цифра 4">
                        <input class="otp-cell" inputmode="numeric" maxlength="1" aria-label="Цифра 5">
                        <input class="otp-cell" inputmode="numeric" maxlength="1" aria-label="Цифра 6">
                    </div>
                    <div class="reg-meta"><span id="attempts-line">Осталось попыток: 3</span><span>код действует 15 мин</span></div>
                    <button id="btn-verify" class="btn-primary" onclick="verifyCode()">Подтвердить код</button>
                    <button id="btn-resend" class="btn-ghost" onclick="sendCode(true)" disabled>Отправить код повторно</button>
                    <div class="link-btn" onclick="changeEmail()">Изменить email</div>
                    <div class="reg-note">Email можно исправить до подтверждения кода. После регистрации он закрепляется за аккаунтом навсегда.</div>
                </div>

                <div id="msg" class="reg-msg"></div>
            </div>
        </div>
    </div>

    <div id="welcome-screen" class="screen" onclick="skipWelcome()">
        <img class="full-art" src="/static/reg_complete.webp" alt=""
             onerror="this.style.display='none';document.getElementById('fb-welcome').classList.add('show');">
        <div class="reg-num-box"><span id="reg-num">7000</span></div>
        <div id="fb-welcome" class="art-fallback">
            <div class="fb-title">Регистрация завершена</div>
            <div class="fb-sub">reg_complete.webp не загружен</div>
        </div>
    </div>

    <div id="game-screen" class="screen">
        <img class="full-art" src="/static/main_menu.webp" alt=""
             onerror="this.style.display='none';document.getElementById('fb-main').classList.add('show');">
        <div id="fb-main" class="art-fallback">
            <div class="fb-title">PanGeos</div>
            <div class="fb-sub">main_menu.webp не загружен</div>
        </div>
        <div class="temp-nav">
            <span class="temp-pill balance" id="temp-balance">баланс 7 000</span>
            <button class="temp-pill" onclick="openSection('market')">Рынок</button>
            <button class="temp-pill" onclick="openSection('portfolio')">Портфель</button>
            <button class="temp-pill" onclick="openSection('news')">Новости</button>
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
<div class="global-build">сборка 26.12 · 25</div>
<div id="toast" role="status" aria-live="polite"><span id="toast-msg"></span><button id="toast-undo" onclick="undoLast()" style="display:none">Отменить</button></div>

<div id="cal-panel">
    <div class="cal-title">Калибровка зон</div>

    <div class="cal-group-title first">Пометка +1500</div>
    <div class="cal-row"><span class="cal-l">size %</span><input type="range" id="cal-s" min="40" max="300" step="1"><span class="cal-v" id="cal-sv"></span></div>
    <div class="cal-row"><span class="cal-l">spacing px</span><input type="range" id="cal-k" min="-6" max="6" step="0.5"><span class="cal-v" id="cal-kv"></span></div>
    <div class="cal-row"><span class="cal-l">left %</span><input type="range" id="cal-l" min="0" max="90" step="0.1"><span class="cal-v" id="cal-lv"></span></div>
    <div class="cal-row"><span class="cal-l">top %</span><input type="range" id="cal-t" min="0" max="95" step="0.1"><span class="cal-v" id="cal-tv"></span></div>
    <div class="cal-row"><span class="cal-l">width %</span><input type="range" id="cal-w" min="5" max="100" step="0.1"><span class="cal-v" id="cal-wv"></span></div>
    <div class="cal-row"><span class="cal-l">height %</span><input type="range" id="cal-h" min="1" max="30" step="0.1"><span class="cal-v" id="cal-hv"></span></div>
    <label class="cal-check"><input type="checkbox" id="cal-frame" checked> рамка пометки на промо-слайде</label>

    <div class="cal-group-title">Кнопка «Вот нежданчик... захожу!»</div>
    <div class="cal-row btn-zone"><span class="cal-l">left %</span><input type="range" id="cal-bl" min="0" max="90" step="0.1"><span class="cal-v" id="cal-blv"></span></div>
    <div class="cal-row btn-zone"><span class="cal-l">top %</span><input type="range" id="cal-bt" min="0" max="95" step="0.1"><span class="cal-v" id="cal-btv"></span></div>
    <div class="cal-row btn-zone"><span class="cal-l">width %</span><input type="range" id="cal-bw" min="5" max="100" step="0.1"><span class="cal-v" id="cal-bwv"></span></div>
    <div class="cal-row btn-zone"><span class="cal-l">height %</span><input type="range" id="cal-bh" min="1" max="30" step="0.1"><span class="cal-v" id="cal-bhv"></span></div>
    <label class="cal-check amber"><input type="checkbox" id="cal-btn-frame" checked> рамка кнопки (видна на финальном баннере)</label>

    <div class="cal-actions">
        <button class="cal-btn" onclick="calReset()">Сброс</button>
        <button class="cal-btn green" onclick="calCopy()">Скопировать конфиг</button>
        <button class="cal-btn" onclick="calClose()">Закрыть</button>
    </div>
    <input id="cal-out" readonly onclick="this.select()">
    <div class="cal-hint">Значения применяются сразу и сохраняются на устройстве. Скопируй конфиг и пришли его — он станет значением по умолчанию в коде.</div>
</div>

<script>
    const tg = window.Telegram.WebApp;
    tg.ready();
    if (tg.requestFullscreen) tg.requestFullscreen(); else tg.expand();
    tg.setHeaderColor('#000000'); tg.setBackgroundColor('#000000');
    if (tg.disableVerticalSwipes) { tg.disableVerticalSwipes(); }

    let fading = false;
    function nextScreen(id) {
        document.querySelectorAll('.screen').forEach(el => {
            el.classList.remove('active');
            el.style.opacity = '';
            el.style.transition = '';
        });
        document.getElementById(id).classList.add('active');
    }
    function fadeTo(id) {
        if (fading) return;
        const cur = document.querySelector('.screen.active');
        const nxt = document.getElementById(id);
        if (!cur || cur === nxt) { nextScreen(id); return; }
        fading = true;
        nxt.style.opacity = '0';
        nxt.classList.add('active');
        void nxt.offsetWidth;
        nxt.style.transition = 'opacity .5s ease';
        cur.style.transition = 'opacity .5s ease';
        nxt.style.opacity = '1';
        cur.style.opacity = '0';
        setTimeout(() => {
            cur.classList.remove('active');
            cur.style.opacity = ''; cur.style.transition = '';
            nxt.style.opacity = ''; nxt.style.transition = '';
            fading = false;
        }, 520);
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
        if (i >= 4) return;
        img.addEventListener('error', () => {
            img.style.display = 'none';
            img.parentElement.classList.add('slide-fallback');
            img.parentElement.setAttribute('data-num', '0' + (i + 1));
        });
    });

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
            if (index >= slides.length - 1) { snapHome(); return; }
            mode = 'anim'; setOffset(W, true);
            settle(() => {
                index++; offset = 0;
                layout(); paint(false); mode = 'idle';
                if (opts.onChange) opts.onChange(index);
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
        window.addEventListener('resize', () => { W = container.clientWidth; offset = Math.min(offset, W); layout(); paint(false); fitAllNumbers(); });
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

    const promoDotsWrap = document.getElementById('promo-dots-wrap');
    const promoDots = makeDots(document.getElementById('promo-dots-inner'), 4, null);
    const promo = createSwipeTrack({
        container: document.getElementById('promo-slider'),
        track: document.getElementById('promo-track'),
        threshold: 0.8, magnet: 0.5, axis: 'x',
        onChange: i => {
            promoDots.set(Math.min(i, 3));
            promoDotsWrap.style.opacity = i >= 4 ? '0' : '1';
        }
    });

    let promoBonus = 1500;
    const DEFAULT_ZONE = { l: 26.2, t: 85.3, w: 47.6, h: 7.31, s: 102, k: -2 };
    const DEFAULT_BTN_ZONE = { l: 18.2, t: 58.4, w: 64.4, h: 8.8 };
    let zone = Object.assign({}, DEFAULT_ZONE);
    let btnZone = Object.assign({}, DEFAULT_BTN_ZONE);
    try { const z = JSON.parse(localStorage.getItem('pangeos_promo_zone_v7')); if (z && typeof z.l === 'number') zone = Object.assign({}, DEFAULT_ZONE, z); } catch (e) {}
    try { const b = JSON.parse(localStorage.getItem('pangeos_btn_zone_v2')); if (b && typeof b.l === 'number') btnZone = Object.assign({}, DEFAULT_BTN_ZONE, b); } catch (e) {}
    function applyZone() {
        const r = document.documentElement.style;
        r.setProperty('--pz-l', zone.l + '%');
        r.setProperty('--pz-t', zone.t + '%');
        r.setProperty('--pz-w', zone.w + '%');
        r.setProperty('--pz-h', zone.h + '%');
    }
    function applyBtnZone() {
        const r = document.documentElement.style;
        r.setProperty('--bz-l', btnZone.l + '%');
        r.setProperty('--bz-t', btnZone.t + '%');
        r.setProperty('--bz-w', btnZone.w + '%');
        r.setProperty('--bz-h', btnZone.h + '%');
    }
    function promoBaseSize() {
        return Math.min(window.innerHeight * 0.040, window.innerWidth * 0.088);
    }
    function signedPx(v) {
        return (v >= 0 ? '+ ' : '- ') + Math.abs(v) + 'px';
    }
    function fitPromoNumbers() {
        const base = promoBaseSize();
        const maxByWidth = (window.innerWidth * 0.92) / 3.1;
        const k = (typeof zone.k === 'number' ? zone.k : -2);
        document.querySelectorAll('.promo-num-box').forEach(box => {
            const el = box.querySelector('.promo-num');
            if (!el) return;
            el.textContent = '+' + promoBonus;
            let size = base * ((zone.s || 102) / 100);
            if (size > maxByWidth) size = maxByWidth;
            el.style.fontSize = size.toFixed(1) + 'px';
            el.style.letterSpacing = 'calc(0.02em ' + signedPx(k) + ')';
            el.style.lineHeight = 'calc(1em ' + signedPx(k) + ')';
        });
    }
    function fitInto(box, el, text, fill) {
        el.textContent = text;
        const bw = box.clientWidth, bh = box.clientHeight;
        if (!bw || !bh) return;
        let size = bh * (fill || 0.82);
        el.style.fontSize = size + 'px';
        let guard = 0;
        while ((el.scrollWidth > bw * 0.98 || el.scrollHeight > bh * 0.98) && size > 8 && guard < 80) {
            size *= 0.94;
            el.style.fontSize = size + 'px';
            guard++;
        }
    }
    let welcomeBalance = 7000;
    const regNumBox = document.querySelector('.reg-num-box');
    const regNum = document.getElementById('reg-num');
    function fitRegNumber() { fitInto(regNumBox, regNum, String(Math.round(welcomeBalance)), 0.82); }
    function fitAllNumbers() { fitPromoNumbers(); fitRegNumber(); }
    applyZone();
    applyBtnZone();
    fitAllNumbers();
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(fitAllNumbers);
    fetch('/api/config').then(r => r.json()).then(c => {
        if (typeof c.promo_bonus === 'number') promoBonus = c.promo_bonus;
        if (typeof c.start_balance === 'number') welcomeBalance = c.start_balance;
        fitAllNumbers();
    }).catch(() => {});

    const calPanel = document.getElementById('cal-panel');
    const calPreview = document.getElementById('cal-preview');
    const calBtnPreview = document.getElementById('cal-btn-preview');
    const calOut = document.getElementById('cal-out');
    const calFrame = document.getElementById('cal-frame');
    const calBtnFrame = document.getElementById('cal-btn-frame');
    const promoInputs = { s: document.getElementById('cal-s'), k: document.getElementById('cal-k'), l: document.getElementById('cal-l'), t: document.getElementById('cal-t'), w: document.getElementById('cal-w'), h: document.getElementById('cal-h') };
    const promoVals = { s: document.getElementById('cal-sv'), k: document.getElementById('cal-kv'), l: document.getElementById('cal-lv'), t: document.getElementById('cal-tv'), w: document.getElementById('cal-wv'), h: document.getElementById('cal-hv') };
    const btnInputs = { l: document.getElementById('cal-bl'), t: document.getElementById('cal-bt'), w: document.getElementById('cal-bw'), h: document.getElementById('cal-bh') };
    const btnVals = { l: document.getElementById('cal-blv'), t: document.getElementById('cal-btv'), w: document.getElementById('cal-bwv'), h: document.getElementById('cal-bhv') };

    function calSync() {
        Object.keys(promoInputs).forEach(k => {
            promoInputs[k].value = zone[k];
            promoVals[k].textContent = (k === 's' ? Math.round(zone[k]) : zone[k].toFixed(1));
        });
        Object.keys(btnInputs).forEach(k => {
            btnInputs[k].value = btnZone[k];
            btnVals[k].textContent = btnZone[k].toFixed(1);
        });
        calOut.value = JSON.stringify({ promo: zone, button: btnZone });
        applyZone();
        applyBtnZone();
        fitPromoNumbers();
        try {
            localStorage.setItem('pangeos_promo_zone_v7', JSON.stringify(zone));
            localStorage.setItem('pangeos_btn_zone_v2', JSON.stringify(btnZone));
        } catch (e) {}
    }
    Object.keys(promoInputs).forEach(k => {
        promoInputs[k].addEventListener('input', () => { zone[k] = parseFloat(promoInputs[k].value); calSync(); });
    });
    Object.keys(btnInputs).forEach(k => {
        btnInputs[k].addEventListener('input', () => { btnZone[k] = parseFloat(btnInputs[k].value); calSync(); });
    });
    calFrame.addEventListener('change', () => {
        calPreview.style.display = calFrame.checked && calPanel.classList.contains('show') ? 'block' : 'none';
    });
    calBtnFrame.addEventListener('change', () => {
        calBtnPreview.style.display = calBtnFrame.checked && calPanel.classList.contains('show') ? 'block' : 'none';
    });
    function calOpen() {
        calPanel.classList.add('show');
        calPreview.style.display = calFrame.checked ? 'block' : 'none';
        calBtnPreview.style.display = calBtnFrame.checked ? 'block' : 'none';
        calSync();
    }
    function calClose() {
        calPanel.classList.remove('show');
        calPreview.style.display = 'none';
        calBtnPreview.style.display = 'none';
    }
    function calReset() {
        zone = Object.assign({}, DEFAULT_ZONE);
        btnZone = Object.assign({}, DEFAULT_BTN_ZONE);
        calSync();
    }
    function calCopy() {
        const txt = JSON.stringify({ promo: zone, button: btnZone });
        if (navigator.clipboard && navigator.clipboard.writeText) {
            navigator.clipboard.writeText(txt).then(() => toast('Конфиг скопирован', 'ok', false))
                .catch(() => { calOut.select(); toast('Выделите и скопируйте поле ниже', 'warn', false); });
        } else { calOut.select(); toast('Выделите и скопируйте поле ниже', 'warn', false); }
    }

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
        document.getElementById('temp-balance').textContent = 'баланс ' + fmt(S.balance);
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

    /* Регистрация: авторская форма, логика OTP сохранена */
    let userEmail = "", attemptsLeft = 3, resendTimer = null, resendLeft = 0;
    const emailInput = document.getElementById('email');
    const emailField = document.getElementById('email-field');
    const sendBtn = document.getElementById('btn-send'), verifyBtn = document.getElementById('btn-verify'), resendBtn = document.getElementById('btn-resend');
    const emailStep = document.getElementById('email-step'), codeStep = document.getElementById('code-step');
    const attemptsLine = document.getElementById('attempts-line'), sentTo = document.getElementById('code-sent-to'), msg = document.getElementById('msg');
    const pipsBox = document.getElementById('pips');
    const otpRow = document.getElementById('otp-row');
    const cells = Array.prototype.slice.call(document.querySelectorAll('.otp-cell'));

    function getCode() { return cells.map(c => c.value).join(''); }
    function clearCode() { cells.forEach(c => { c.value = ''; c.classList.remove('filled'); }); }
    function focusCode(i) { const c = cells[Math.max(0, Math.min(cells.length - 1, i))]; if (c) c.focus(); }
    function shakeCode() { otpRow.classList.remove('shake'); void otpRow.offsetWidth; otpRow.classList.add('shake'); }
    function setStep(n) {
        document.getElementById('bar-1').classList.toggle('on', n >= 1);
        document.getElementById('bar-2').classList.toggle('on', n >= 2);
    }
    function setMsg(text, kind) {
        msg.textContent = text;
        msg.className = 'reg-msg' + (kind ? ' ' + kind : '');
    }
    function renderPips() {
        pipsBox.innerHTML = '';
        for (let i = 0; i < 3; i++) {
            const s = document.createElement('span');
            s.className = 'pip' + (i < attemptsLeft ? '' : ' off');
            pipsBox.appendChild(s);
        }
    }
    function updateAttempts() {
        attemptsLine.textContent = 'Осталось попыток: ' + attemptsLeft;
        attemptsLine.style.color = attemptsLeft <= 1 ? '#ff9800' : '#8a8a8a';
        renderPips();
    }
    function setBusy(btn, busy, busyText, idleText) {
        if (busy) { btn.disabled = true; btn.innerHTML = '<span class="spinner"></span>' + busyText; }
        else { btn.disabled = false; btn.textContent = idleText; }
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

    cells.forEach((c, i) => {
        c.addEventListener('input', () => {
            c.value = c.value.replace(/[^0-9]/g, '').slice(0, 1);
            c.classList.toggle('filled', !!c.value);
            if (c.value && i < cells.length - 1) focusCode(i + 1);
            if (getCode().length === 6 && !verifyBtn.disabled) verifyCode();
        });
        c.addEventListener('keydown', e => {
            if (e.key === 'Backspace' && !c.value && i > 0) {
                e.preventDefault();
                cells[i - 1].value = ''; cells[i - 1].classList.remove('filled');
                focusCode(i - 1);
            }
            if (e.key === 'ArrowLeft') { e.preventDefault(); focusCode(i - 1); }
            if (e.key === 'ArrowRight') { e.preventDefault(); focusCode(i + 1); }
        });
        c.addEventListener('paste', e => {
            e.preventDefault();
            const txt = ((e.clipboardData || window.clipboardData).getData('text') || '').replace(/[^0-9]/g, '').slice(0, 6);
            clearCode();
            txt.split('').forEach((ch, k) => { cells[k].value = ch; cells[k].classList.add('filled'); });
            focusCode(Math.min(txt.length, 5));
            if (txt.length === 6 && !verifyBtn.disabled) verifyCode();
        });
    });
    emailInput.addEventListener('input', () => emailField.classList.remove('bad'));

    async function sendCode(isResend) {
        const btn = isResend ? resendBtn : sendBtn;
        const emailVal = (isResend ? userEmail : emailInput.value).trim();
        if (!emailVal) { setMsg('Введите email', 'bad'); emailField.classList.add('bad'); return; }
        if (!isResend && !/^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$/.test(emailVal)) {
            setMsg('Похоже, в адресе опечатка', 'bad'); emailField.classList.add('bad'); return;
        }
        setBusy(btn, true, 'Отправляем…', isResend ? 'Отправить код повторно' : 'Получить код');
        try {
            const res = await fetch('/api/register/send', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: emailVal }) });
            const data = await res.json();
            if (!res.ok) throw new Error(data.detail || 'Не удалось отправить код');
            userEmail = emailVal; attemptsLeft = data.attempts || 3; updateAttempts();
            verifyBtn.disabled = false; clearCode();
            emailStep.classList.remove('on'); codeStep.classList.add('on'); setStep(2);
            sentTo.textContent = 'Код отправлен на ' + userEmail;
            setMsg(isResend ? 'Новый код отправлен' : 'Код отправлен. Проверьте почту', 'ok');
            startCooldown(data.cooldown || 60);
            if (!isResend) setBusy(sendBtn, false, '', 'Получить код');
            focusCode(0);
        } catch (e) {
            setMsg(e.message, 'bad');
            if (isResend) { btn.disabled = resendLeft > 0; btn.textContent = resendLeft > 0 ? ('Новый код через ' + resendLeft + ' с') : 'Отправить код повторно'; }
            else setBusy(sendBtn, false, '', 'Получить код');
        }
    }

    async function verifyCode() {
        const code = getCode();
        if (code.length !== 6) { setMsg('Введите 6 цифр кода', 'bad'); shakeCode(); return; }
        setBusy(verifyBtn, true, 'Проверяем…', 'Подтвердить код');
        try {
            const res = await fetch('/api/register/verify', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: userEmail, code: code }) });
            const data = await res.json();
            if (res.ok) {
                clearInterval(resendTimer);
                S.balance = data.balance; S.holdings = {}; save(); refreshAll();
                showWelcome(data.balance);
            } else {
                attemptsLeft = (typeof data.attempts_left === 'number') ? data.attempts_left : attemptsLeft;
                updateAttempts();
                setMsg(data.detail || 'Ошибка проверки кода', data.blocked ? 'warn' : 'bad');
                shakeCode(); clearCode();
                if (data.blocked || data.expired) { verifyBtn.disabled = true; }
                else { setBusy(verifyBtn, false, '', 'Подтвердить код'); focusCode(0); }
            }
        } catch (e) {
            setMsg('Ошибка связи. Попробуйте ещё раз', 'bad');
            setBusy(verifyBtn, false, '', 'Подтвердить код');
        }
    }

    function changeEmail() {
        clearInterval(resendTimer); resendLeft = 0;
        resendBtn.disabled = false; resendBtn.textContent = 'Отправить код повторно';
        codeStep.classList.remove('on'); emailStep.classList.add('on'); setStep(1);
        emailInput.value = userEmail; sendBtn.disabled = false; sendBtn.textContent = 'Получить код';
        clearCode(); setMsg('', '');
        emailInput.focus();
    }
    setStep(1); renderPips();

    let welcomeTimer = null, welcomeActive = false;
    function showWelcome(balance) {
        welcomeBalance = balance;
        nextScreen('welcome-screen');
        welcomeActive = true;
        fitRegNumber();
        clearTimeout(welcomeTimer);
        welcomeTimer = setTimeout(() => { welcomeActive = false; fadeTo('game-screen'); }, 5000);
    }
    function skipWelcome() {
        if (!welcomeActive) return;
        welcomeActive = false;
        clearTimeout(welcomeTimer);
        fadeTo('game-screen');
    }
</script>

<script>
(function () {
  var tg = window.Telegram && window.Telegram.WebApp;
  var box = document.createElement('div');
  box.style.cssText = 'position:fixed;left:8px;top:8px;z-index:99999;max-width:92vw;background:rgba(0,0,0,0.88);color:#7CFC00;font:300 12px/1.6 "Inter Tight", sans-serif;padding:10px 12px;border:1px solid #7CFC00;border-radius:8px;display:none;white-space:pre-wrap;';
  document.body.appendChild(box);
  var txt = document.createElement('div');
  box.appendChild(txt);
  var btn = document.createElement('button');
  btn.textContent = 'Калибровка зон';
  btn.style.cssText = 'margin-top:8px;width:auto;padding:7px 12px;font-size:12px;border-radius:999px;background:rgba(14,244,38,.14);border:1px solid rgba(14,244,38,.5);color:#0ef426;cursor:pointer;';
  btn.addEventListener('click', function () { box.style.display = 'none'; box.style.pointerEvents = 'none'; calOpen(); });
  box.appendChild(btn);
  function row(name, val) { return name + ': ' + val; }
  function render() {
    var cs = getComputedStyle(document.documentElement);
    var vs = 'нет свойства';
    if (tg && tg.isVerticalSwipesEnabled !== undefined) vs = tg.isVerticalSwipesEnabled ? 'ВКЛЮЧЕНЫ' : 'ОТКЛЮЧЕНЫ';
    var rows = [
      row('BUILD', '26.12-25'), row('url', location.href),
      row('platform', tg ? tg.platform : '?'), row('version', tg ? tg.version : '?'),
      row('isFullscreen', tg && tg.isFullscreen !== undefined ? tg.isFullscreen : 'нет свойства'),
      row('verticalSwipes', vs),
      row('viewportHeight', tg ? tg.viewportHeight : '?'), row('viewportStableHeight', tg ? tg.viewportStableHeight : '?'),
      row('window.innerHeight', window.innerHeight), row('document.height', document.documentElement.scrollHeight),
      row('safeAreaTop', cs.getPropertyValue('--tg-safe-area-inset-top') || '0'),
      row('contentSafeTop', cs.getPropertyValue('--tg-content-safe-area-inset-top') || '0')
    ];
    txt.textContent = rows.join(String.fromCharCode(10));
  }
  var taps = 0, timer = null;
  document.addEventListener('touchend', function (e) {
    var t = e.changedTouches && e.changedTouches[0];
    if (!t) return;
    if (t.clientX < 70 && t.clientY < 70) {
      taps = taps + 1; clearTimeout(timer);
      timer = setTimeout(function () { taps = 0; }, 1500);
      if (taps >= 3) {
        taps = 0; render();
        box.style.display = box.style.display === 'none' ? 'block' : 'none';
        box.style.pointerEvents = box.style.display === 'none' ? 'none' : 'auto';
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
