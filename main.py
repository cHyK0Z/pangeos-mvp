import os
import json
import random
import string
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import httpx

# --- Конфигурация ---
app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_ANON_KEY = os.environ["SUPABASE_ANON_KEY"]
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")

# --- Модели данных ---
class RegisterRequest(BaseModel):
    email: str
    code: str
    telegram_id: int | None = None

class SendOtpRequest(BaseModel):
    email: str

# --- Вспомогательные функции ---
async def supabase_request(method: str, endpoint: str, json_data: dict = None):
    url = f"{SUPABASE_URL}/auth/v1/{endpoint}"
    headers = {
        "apikey": SUPABASE_ANON_KEY,
        "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
        "Content-Type": "application/json"
    }
    async with httpx.AsyncClient() as client:
        if method == "POST":
            response = await client.post(url, json=json_data, headers=headers)
        return response.status_code, response.json()

# --- API Endpoints ---
@app.post("/api/register/send")
async def send_otp(request: SendOtpRequest):
    email = request.email.lower().strip()
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=400, detail="Некорректный email")
    try:
        status_code, data = await supabase_request("POST", "otp", {"email": email, "data": {}, "create_user": True})
        if status_code == 200:
            return {"status": "ok"}
        else:
            raise HTTPException(status_code=400, detail=data.get("msg", "Ошибка"))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/register/verify")
async def verify_otp(request: RegisterRequest):
    email = request.email.lower().strip()
    code = request.code
    try:
        status_code, data = await supabase_request("POST", "verify", {"email": email, "token": code, "type": "signup"})
        if status_code == 200 and "access_token" in data:
            return {"status": "ok", "access_token": data["access_token"]}
        else:
            raise HTTPException(status_code=400, detail="Неверный код")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

# --- Frontend ---
HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
    <title>PanGeos</title>
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; user-select: none; }
        body, html {
            margin: 0; padding: 0; width: 100%; height: 100dvh;
            background-color: #000; color: white; font-family: sans-serif;
            overflow: hidden; position: fixed; top: 0; left: 0;
        }
        #app-container { width: 100%; height: 100%; max-width: 600px; margin: 0 auto; position: relative; overflow: hidden; }
        
        /* Сплеш */
        #splash-screen { position: absolute; top: 0; left: 0; width: 100%; height: 100%; z-index: 100; background: #000; display: flex; justify-content: center; align-items: center; }
        #splash-video { width: 100%; height: 100%; object-fit: cover; }

        /* Слайдер со сдвигом */
        #promo-slider { display: none; width: 100%; height: 100%; position: relative; }
        .slide {
            position: absolute; top: 0; left: 0; width: 100%; height: 100%;
            transition: transform 0.3s ease-out; transform: translateX(100%);
            pointer-events: none; z-index: 1;
        }
        .slide.active { transform: translateX(0); pointer-events: auto; z-index: 2; }
        .slide.prev { transform: translateX(-100%); z-index: 1; }
        .slide img { width: 100%; height: 100%; object-fit: cover; display: block; }

        /* Баннер и форма */
        #final-banner, #registration-form, #game-main { display: none; width: 100%; height: 100%; position: relative; background: #000; }
        #final-banner { background: linear-gradient(45deg, #111, #333); display: flex; align-items: center; justify-content: center; }
        #start-btn-overlay { position: absolute; bottom: 10%; left: 10%; width: 80%; height: 60px; z-index: 20; }
        
        #registration-form { flex-direction: column; align-items: center; justify-content: center; padding: 20px; background: #111; z-index: 30; }
        input { width: 100%; padding: 15px; margin: 10px 0; border-radius: 8px; border: 1px solid #333; background: #222; color: white; }
        button { width: 100%; padding: 15px; margin-top: 20px; border-radius: 8px; border: none; background: #4CAF50; color: white; font-weight: bold; }
        button:disabled { background: #555; }
        .error-msg { color: #ff4444; margin-top: 10px; text-align: center; }
    </style>
</head>
<body>
<div id="app-container">
    <div id="splash-screen"><video id="splash-video" autoplay muted playsinline><source src="/static/splash_logo.webm" type="video/webm"></video></div>
    
    <div id="promo-slider">
        <div class="slide active" data-index="0"><img src="/static/promo_01.webp"></div>
        <div class="slide" data-index="1"><img src="/static/promo_02.webp"></div>
        <div class="slide" data-index="2"><img src="/static/promo_03.webp"></div>
        <div class="slide" data-index="3"><img src="/static/promo_04.webp"></div>
    </div>

    <div id="final-banner">
        <h2 style="text-align:center;">Добро пожаловать в PanGeos</h2>
        <div id="start-btn-overlay" onclick="showRegistration()"></div>
    </div>

    <div id="registration-form">
        <h2>Регистрация</h2>
        <input type="email" id="email-input" placeholder="Email">
        <button id="send-code-btn">Получить код</button>
        <div id="code-section" style="display:none; width:100%;">
            <input type="text" id="code-input" placeholder="Код (6 цифр)" maxlength="6">
            <button id="verify-code-btn">Зарегистрироваться</button>
        </div>
        <div id="reg-error" class="error-msg"></div>
    </div>

    <div id="game-main"><h1>Главный экран</h1><p>Баланс: 7000</p></div>
</div>

<script>
    const tg = window.Telegram.WebApp;
    tg.ready(); tg.expand(); tg.setHeaderColor('#000'); tg.setBackgroundColor('#000');

    const slides = document.querySelectorAll('.slide');
    let currentSlide = 0;
    let touchStartX = 0;

    setTimeout(() => {
        document.getElementById('splash-screen').style.display = 'none';
        document.getElementById('promo-slider').style.display = 'block';
    }, 4000);

    // Логика свайпа ТОЛЬКО ВЛЕВО (вперед)
    document.getElementById('promo-slider').addEventListener('touchstart', e => touchStartX = e.changedTouches[0].screenX);
    document.getElementById('promo-slider').addEventListener('touchend', e => {
        const diff = touchStartX - e.changedTouches[0].screenX;
        if (diff > 50) { // Свайп влево
            if (currentSlide < 3) {
                slides[currentSlide].classList.remove('active');
                slides[currentSlide].classList.add('prev');
                currentSlide++;
                slides[currentSlide].classList.add('active');
            } else {
                document.getElementById('promo-slider').style.display = 'none';
                document.getElementById('final-banner').style.display = 'flex';
            }
        }
        // Свайп вправо игнорируется
    });

    function showRegistration() {
        document.getElementById('final-banner').style.display = 'none';
        document.getElementById('registration-form').style.display = 'flex';
    }

    // Регистрация
    const emailInput = document.getElementById('email-input');
    const sendBtn = document.getElementById('send-code-btn');
    const codeSec = document.getElementById('code-section');
    const codeInput = document.getElementById('code-input');
    const verifyBtn = document.getElementById('verify-code-btn');
    const errorDiv = document.getElementById('reg-error');
    let userEmail = '';

    sendBtn.onclick = async () => {
        if(!emailInput.value) return errorDiv.textContent = "Введите email";
        sendBtn.disabled = true;
        try {
            const res = await fetch('/api/register/send', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({email: emailInput.value})});
            const data = await res.json();
            if(res.ok) {
                userEmail = emailInput.value;
                codeSec.style.display = 'block'; sendBtn.style.display = 'none';
                errorDiv.textContent = "Код отправлен"; errorDiv.style.color = "#4CAF50";
            } else { throw new Error(data.detail); }
        } catch(e) { errorDiv.textContent = e.message; sendBtn.disabled = false; }
    };

    verifyBtn.onclick = async () => {
        if(codeInput.value.length !== 6) return errorDiv.textContent = "Введите 6 цифр";
        verifyBtn.disabled = true;
        try {
            const res = await fetch('/api/register/verify', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({email: userEmail, code: codeInput.value})});
            const data = await res.json();
            if(res.ok && data.access_token) {
                document.getElementById('registration-form').style.display = 'none';
                document.getElementById('game-main').style.display = 'block';
            } else { 
                throw new Error(data.detail || "Неверный код"); 
            }
        } catch(e) { 
            errorDiv.textContent = e.message; 
            codeInput.value = ''; 
            verifyBtn.disabled = false; 
        }
    };
</script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
async def read_root():
    return HTML_TEMPLATE

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
