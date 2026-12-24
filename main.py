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

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CODE_RE = re.compile(r"^\d{6}$")
OTP_TTL = 900          # код живёт 15 минут
RESEND_COOLDOWN = 60   # пауза между отправками, секунд
MAX_ATTEMPTS = 3       # попыток ввода одного кода

# Память сервера о выданных кодах (сбрасывается при перезапуске Render)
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
        raw = (data.get("msg") or data.get("error_description") or data.get("message") or "").lower()
        if "expired" in raw:
            return JSONResponse(status_code=400, content={"detail": "Код устарел. Запросите новый", "attempts_left": left, "blocked": False, "expired": True})
        if left <= 0:
            return JSONResponse(status_code=400, content={"detail": "Попытки исчерпаны. Запросите новый код", "attempts_left": 0, "blocked": True, "expired": False})
        return JSONResponse(status_code=400, content={"detail": f"Неверный код. Осталось попыток: {left}", "attempts_left": left, "blocked": False, "expired": False})

    # Контроль в БД: запись аккаунта реально существует в Supabase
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
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        * { box-sizing: border-box; margin: 0; padding: 0; -webkit-tap-highlight-color: transparent; user-select: none; }
        body, html {
            width: 100%; height: 100vh; background-color: #000; color: white; font-family: sans-serif;
            overflow: hidden; position: fixed; top: 0; left: 0; overscroll-behavior: none; touch-action: none;
        }
        #app-container { width: 100%; height: 100%; position: relative; background: #000; overflow: hidden; contain: strict; }
        .screen { position: absolute; top: 0; left: 0; width: 100%; height: 100%; display: none; flex-direction: column; align-items: center; justify-content: center; }
        .screen.active { display: flex; }
        #splash-screen { z-index: 100; background: #000; }
        video { width: 100%; height: 100%; object-fit: cover; }
        #promo-slider { z-index: 90; position: relative; width: 100%; height: 100%; touch-action: pan-x; }
        .slide { position: absolute; top: 0; left: 0; width: 100%; height: 100%; transform: translateX(100%); transition: transform 0.3s ease-out; pointer-events: none; }
        .slide.active { transform: translateX(0); pointer-events: auto; z-index: 2; }
        .slide.prev { transform: translateX(-100%); z-index: 1; }
        .slide img { width: 100%; height: 100%; object-fit: cover; display: block; }
        #final-banner { z-index: 80; background: linear-gradient(45deg, #111, #333); }
        .tap-zone { position: absolute; bottom: 10%; left: 10%; width: 80%; height: 60px; }
        #reg-form { z-index: 70; background: #111; padding: 20px; }
        input { width: 100%; padding: 15px; margin: 10px 0; background: #222; border: 1px solid #444; color: white; border-radius: 8px; font-size: 16px; touch-action: manipulation; }
        button { width: 100%; padding: 15px; background: #4CAF50; color: white; border: none; border-radius: 8px; font-weight: bold; font-size: 16px; cursor: pointer; touch-action: manipulation; }
        button:disabled { background: #555; }
        .error-msg { color: #ff5555; margin-top: 10px; text-align: center; min-height: 18px; }
        #game-screen { z-index: 60; background: #1a1a1a; }

        /* Новое: шаги регистрации и приветственный баннер */
        .reg-step { width: 100%; display: flex; flex-direction: column; align-items: center; }
        .hint { color: #8a8a8a; font-size: 13px; margin-top: 10px; text-align: center; }
        .attempts { color: #8a8a8a; font-size: 14px; margin-top: 4px; }
        .btn-secondary { background: #2b2b2b; color: #e0e0e0; border: 1px solid #444; margin-top: 10px; }
        .btn-secondary:disabled { background: #1d1d1d; color: #777; }
        .link-btn { margin-top: 14px; color: #8ab4ff; font-size: 14px; padding: 8px 12px; cursor: pointer; touch-action: manipulation; }
        #welcome-screen { z-index: 65; background: radial-gradient(circle at 50% 30%, #14260f 0%, #000 70%); }
        .welcome-card { text-align: center; padding: 24px; }
        .welcome-title { color: #4CAF50; font-size: 22px; font-weight: bold; }
        .welcome-sum { font-size: 64px; font-weight: 800; color: #ffc94d; margin: 18px 0 6px; text-shadow: 0 0 24px rgba(255,201,77,0.35); }
        .welcome-sub { color: #cfcfcf; font-size: 16px; }
    </style>
</head>
<body>
<div id="app-container">
    <div id="splash-screen" class="screen active">
        <video id="splash-video" autoplay muted playsinline><source src="/static/splash_logo.webm" type="video/webm"></video>
    </div>
    <div id="promo-slider" class="screen">
        <div class="slide active"><img src="/static/promo_01.webp"></div>
        <div class="slide"><img src="/static/promo_02.webp"></div>
        <div class="slide"><img src="/static/promo_03.webp"></div>
        <div class="slide"><img src="/static/promo_04.webp"></div>
    </div>
    <div id="final-banner" class="screen">
        <h2>PanGeos</h2>
        <div class="tap-zone" onclick="nextScreen('reg-form')"></div>
    </div>
    <div id="reg-form" class="screen">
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
            <div class="hint">Код действует 15 минут</div>
        </div>
        <div id="msg" class="error-msg"></div>
    </div>
    <div id="welcome-screen" class="screen">
        <div class="welcome-card">
            <div class="welcome-title">Регистрация завершена!</div>
            <div class="welcome-sum" id="welcome-sum">7 000</div>
            <div class="welcome-sub">монет зачислено на ваш баланс</div>
        </div>
    </div>
    <div id="game-screen" class="screen">
        <h1>Главный экран</h1><p id="game-balance">Баланс: 7000</p>
    </div>
</div>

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
    setTimeout(() => nextScreen('promo-slider'), 4000);

    // Свайп: проверенная логика, без изменений
    let startX = 0, startY = 0, currentSlide = 0;
    const slides = document.querySelectorAll('#promo-slider .slide');
    const totalSlides = slides.length;
    const slider = document.getElementById('promo-slider');
    slider.addEventListener('touchstart', e => {
        startX = e.touches[0].clientX;
        startY = e.touches[0].clientY;
    }, {passive: false});
    slider.addEventListener('touchend', e => {
        const endX = e.changedTouches[0].clientX;
        const endY = e.changedTouches[0].clientY;
        const diffX = startX - endX;
        const diffY = Math.abs(startY - endY);
        if (diffX > 50 && diffX > diffY) {
            if (currentSlide < totalSlides - 1) {
                slides[currentSlide].classList.remove('active');
                slides[currentSlide].classList.add('prev');
                currentSlide++;
                slides[currentSlide].classList.add('active');
            } else {
                nextScreen('final-banner');
            }
        }
    }, {passive: false});

    // Регистрация: полный поток с контролем попыток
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

    function showWelcome(balance) {
        document.getElementById('welcome-sum').textContent = Number(balance).toLocaleString('ru-RU');
        document.getElementById('game-balance').textContent = 'Баланс: ' + balance;
        nextScreen('welcome-screen');
        setTimeout(() => nextScreen('game-screen'), 5000);
    }
</script>

<script>
/* ВРЕМЕННАЯ ДИАГНОСТИКА. Ничего из существующего кода не меняет. */
(function () {
  var tg = window.Telegram && window.Telegram.WebApp;
  var box = document.createElement('div');
  box.style.cssText = 'position:fixed;left:8px;top:8px;z-index:99999;max-width:92vw;background:rgba(0,0,0,0.88);color:#7CFC00;font:12px/1.6 monospace;padding:10px 12px;border:1px solid #7CFC00;border-radius:8px;display:none;white-space:pre-wrap;pointer-events:none;';
  document.body.appendChild(box);
  function row(name, val) { return name + ': ' + val; }
  function render() {
    var cs = getComputedStyle(document.documentElement);
    var vs = 'нет свойства';
    if (tg && tg.isVerticalSwipesEnabled !== undefined) {
      vs = tg.isVerticalSwipesEnabled ? 'ВКЛЮЧЕНЫ (окно будет ездить)' : 'ОТКЛЮЧЕНЫ (окно закреплено)';
    }
    var rows = [
      row('platform', tg ? tg.platform : '?'),
      row('version', tg ? tg.version : '?'),
      row('isExpanded', tg ? tg.isExpanded : '?'),
      row('isFullscreen', tg && tg.isFullscreen !== undefined ? tg.isFullscreen : 'нет свойства'),
      row('verticalSwipes', vs),
      row('viewportHeight', tg ? tg.viewportHeight : '?'),
      row('viewportStableHeight', tg ? tg.viewportStableHeight : '?'),
      row('window.innerHeight', window.innerHeight),
      row('document.height', document.documentElement.scrollHeight),
      row('safeAreaTop', cs.getPropertyValue('--tg-safe-area-inset-top') || '0'),
      row('contentSafeTop', cs.getPropertyValue('--tg-content-safe-area-inset-top') || '0'),
      row('safeAreaBottom', cs.getPropertyValue('--tg-safe-area-inset-bottom') || '0')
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
    return HTML_TEMPLATE
