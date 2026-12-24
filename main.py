import os
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import httpx

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_ANON_KEY = os.environ["SUPABASE_ANON_KEY"]

class AuthRequest(BaseModel):
    email: str
    code: str | None = None

async def supabase_post(endpoint: str, data: dict):
    url = f"{SUPABASE_URL}/auth/v1/{endpoint}"
    headers = {
        "apikey": SUPABASE_ANON_KEY,
        "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
        "Content-Type": "application/json"
    }
    async with httpx.AsyncClient() as client:
        resp = await client.post(url, json=data, headers=headers)
        return resp.status_code, resp.json()

@app.post("/api/register/send")
async def send_otp(req: AuthRequest):
    status, data = await supabase_post("otp", {"email": req.email, "create_user": True})
    if status == 200:
        return {"status": "ok"}
    raise HTTPException(status_code=400, detail=data.get("msg", "Ошибка отправки"))

@app.post("/api/register/verify")
async def verify_otp(req: AuthRequest):
    status, data = await supabase_post("verify", {"email": req.email, "token": req.code, "type": "signup"})
    if status == 200 and "access_token" in data:
        return {"status": "ok", "access_token": data["access_token"]}
    raise HTTPException(status_code=400, detail=data.get("msg", "Неверный код"))

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
    <title>PanGeos</title>
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        /* Базовые настройки */
        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            -webkit-tap-highlight-color: transparent;
            user-select: none;
        }

        body, html {
            width: 100%;
            height: 100vh; /* Жесткая привязка к высоте экрана */
            background-color: #000000;
            color: white;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            overflow: hidden;
            position: fixed;
            top: 0;
            left: 0;
            /* Запрещаем любые системные жесты, которые могут вызвать смещение окна */
            touch-action: none; 
        }

        /* Контейнер приложения */
        #app-container {
            width: 100%;
            height: 100%;
            position: relative;
            background: #000;
            overflow: hidden;
        }

        /* Экраны */
        .screen {
            position: absolute;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            display: none;
            flex-direction: column;
            align-items: center;
            justify-content: center;
        }

        .screen.active {
            display: flex;
        }

        /* Сплеш */
        #splash-screen { z-index: 100; background: #000; }
        video { width: 100%; height: 100%; object-fit: cover; }

        /* Промо слайдер */
        #promo-slider { 
            z-index: 90; 
            position: relative;
            width: 100%;
            height: 100%;
            /* Разрешаем только горизонтальные жесты (свайп) */
            touch-action: pan-x; 
        }
        
        .slide {
            position: absolute;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            transform: translateX(100%); 
            transition: transform 0.3s cubic-bezier(0.25, 0.46, 0.45, 0.94);
            pointer-events: none;
        }
        
        .slide.active { 
            transform: translateX(0); 
            pointer-events: auto; 
            z-index: 2;
        }
        
        .slide.prev { 
            transform: translateX(-100%); 
            z-index: 1;
        }

        .slide img { 
            width: 100%; 
            height: 100%; 
            object-fit: cover; 
            display: block;
        }

        /* Баннер */
        #final-banner { z-index: 80; background: linear-gradient(45deg, #111, #333); }
        .tap-zone {
            position: absolute;
            bottom: 10%;
            left: 10%;
            width: 80%;
            height: 60px;
        }

        /* Форма регистрации */
        #reg-form { z-index: 70; background: #111; padding: 20px; }
        input {
            width: 100%;
            padding: 15px;
            margin: 10px 0;
            background: #222;
            border: 1px solid #444;
            color: white;
            border-radius: 8px;
            font-size: 16px;
            /* Разрешаем взаимодействие с полями ввода */
            touch-action: manipulation;
        }
        button {
            width: 100%;
            padding: 15px;
            background: #4CAF50;
            color: white;
            border: none;
            border-radius: 8px;
            font-weight: bold;
            font-size: 16px;
            cursor: pointer;
            touch-action: manipulation;
        }
        button:disabled { background: #555; }
        .error-msg { color: #ff5555; margin-top: 10px; text-align: center; }

        /* Игра */
        #game-screen { z-index: 60; background: #1a1a1a; }
    </style>
</head>
<body>

<div id="app-container">
    <!-- 1. Сплеш -->
    <div id="splash-screen" class="screen active">
        <video id="splash-video" autoplay muted playsinline>
            <source src="/static/splash_logo.webm" type="video/webm">
        </video>
    </div>

    <!-- 2. Промо -->
    <div id="promo-slider" class="screen">
        <div class="slide active" data-index="0"><img src="/static/promo_01.webp"></div>
        <div class="slide" data-index="1"><img src="/static/promo_02.webp"></div>
        <div class="slide" data-index="2"><img src="/static/promo_03.webp"></div>
        <div class="slide" data-index="3"><img src="/static/promo_04.webp"></div>
    </div>

    <!-- 3. Баннер -->
    <div id="final-banner" class="screen">
        <h2>PanGeos</h2>
        <div class="tap-zone" onclick="nextScreen('reg-form')"></div>
    </div>

    <!-- 4. Регистрация -->
    <div id="reg-form" class="screen">
        <h2>Регистрация</h2>
        <input type="email" id="email" placeholder="Email">
        <button id="btn-send" onclick="sendCode()">Получить код</button>
        
        <div id="code-block" style="display:none; width:100%">
            <input type="text" id="code" placeholder="Код из письма" maxlength="6">
            <button id="btn-verify" onclick="verifyCode()">Войти</button>
        </div>
        <div id="msg" class="error-msg"></div>
    </div>

    <!-- 5. Игра -->
    <div id="game-screen" class="screen">
        <h1>Главный экран</h1>
        <p>Баланс: 7000</p>
    </div>
</div>

<script>
    const tg = window.Telegram.WebApp;
    
    // Инициализация (НЕ МЕНЯЕМ)
    tg.ready();
    if (tg.requestFullscreen) {
        tg.requestFullscreen();
    } else {
        tg.expand();
    }
    tg.setHeaderColor('#000000');
    tg.setBackgroundColor('#000000');

    // Управление экранами
    function nextScreen(id) {
        document.querySelectorAll('.screen').forEach(el => el.classList.remove('active'));
        document.getElementById(id).classList.add('active');
    }

    // Переход Сплеш -> Промо
    setTimeout(() => {
        nextScreen('promo-slider');
    }, 4000);

    // Свайпы (ТОЛЬКО ВПЕРЕД)
    let startX = 0;
    let currentSlide = 0;
    const slides = document.querySelectorAll('#promo-slider .slide');
    const totalSlides = slides.length;
    const slider = document.getElementById('promo-slider');
    
    slider.addEventListener('touchstart', e => {
        startX = e.touches[0].clientX;
    }, {passive: false});

    slider.addEventListener('touchend', e => {
        const endX = e.changedTouches[0].clientX;
        const diff = startX - endX;

        // Свайп влево (вперед)
        if (diff > 50) {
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

    // Регистрация
    let userEmail = "";
    
    async function sendCode() {
        const email = document.getElementById('email').value;
        if (!email) return document.getElementById('msg').innerText = "Введите email";
        
        document.getElementById('btn-send').disabled = true;
        try {
            const res = await fetch('/api/register/send', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({email: email})
            });
            const data = await res.json();
            if (res.ok) {
                userEmail = email;
                document.getElementById('code-block').style.display = 'block';
                document.getElementById('btn-send').style.display = 'none';
                document.getElementById('msg').innerText = "Код отправлен";
                document.getElementById('msg').style.color = "#4CAF50";
            } else {
                throw new Error(data.detail);
            }
        } catch (e) {
            document.getElementById('msg').innerText = e.message;
            document.getElementById('btn-send').disabled = false;
        }
    }

    async function verifyCode() {
        const code = document.getElementById('code').value;
        if (code.length !== 6) return document.getElementById('msg').innerText = "Нужно 6 цифр";

        document.getElementById('btn-verify').disabled = true;
        try {
            const res = await fetch('/api/register/verify', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({email: userEmail, code: code})
            });
            const data = await res.json();
            if (res.ok) {
                nextScreen('game-screen');
            } else {
                throw new Error(data.detail);
            }
        } catch (e) {
            document.getElementById('msg').innerText = e.message;
            document.getElementById('code').value = '';
            document.getElementById('btn-verify').disabled = false;
        }
    }
</script>
</body>
</html>
"""

@app.get("/", response_class=HTMLResponse)
async def root():
    return HTML_TEMPLATE
