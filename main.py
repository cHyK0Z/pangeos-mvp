import os
import json
import hmac
import hashlib
from datetime import datetime, timezone
from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, JSONResponse
import httpx
from dotenv import load_dotenv

# Загрузка переменных окружения
load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_ANON_KEY = os.getenv("SUPABASE_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")

app = FastAPI()

# Подключение папки static для раздачи графики
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/health")
async def health_check():
    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}


@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    """
    Витрина онбординга + форма регистрации.
    Логика переключения слайдов работает на чистом JS внутри HTML.
    """
    html_content = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no">
    <title>PanGeos Onboarding</title>
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body { 
            background: #000; color: #fff; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
            overflow: hidden; height: 100vh; width: 100vw; position: relative;
        }
        
        /* Общие стили для экранов */
        .screen { 
            position: absolute; top: 0; left: 0; width: 100%; height: 100%; 
            display: none; flex-direction: column; align-items: center; justify-content: center;
        }
        .screen.active { display: flex; }
        
        /* Splash Screen */
        #splash-screen video { width: 100%; height: 100%; object-fit: cover; }
        
        /* Promo Screens */
        .promo-slide { 
            width: 100%; height: 100%; position: relative; 
            background-size: cover; background-position: center; background-repeat: no-repeat;
        }
        
        /* Бейдж +1500 (рисуется кодом поверх картинки) */
        .reward-badge {
            position: absolute; bottom: 40px; left: 30px;
            font-size: 28px; font-weight: 800; color: #00FF66;
            text-shadow: 0 2px 10px rgba(0,255,102,0.4);
            z-index: 10; pointer-events: none;
        }
        
        /* Зона тапа на стрелки (скрытая кнопка справа внизу) */
        .tap-zone {
            position: absolute; bottom: 20px; right: 20px;
            width: 80px; height: 80px; z-index: 20; cursor: pointer;
            /* Раскомментируй ниже для отладки: background: rgba(255,0,0,0.3); */
        }
        
        /* Форма регистрации */
        #reg-form { 
            width: 90%; max-width: 400px; padding: 30px; 
            background: rgba(20,20,20,0.95); border-radius: 16px; 
            border: 1px solid #333; text-align: center;
        }
        #reg-form h2 { margin-bottom: 20px; font-size: 22px; }
        #reg-form input { 
            width: 100%; padding: 14px; margin-bottom: 15px; 
            background: #1a1a1a; border: 1px solid #444; border-radius: 8px; 
            color: #fff; font-size: 16px; outline: none;
        }
        #reg-form input:focus { border-color: #00FF66; }
        #reg-form button { 
            width: 100%; padding: 14px; background: #00FF66; color: #000; 
            border: none; border-radius: 8px; font-size: 16px; font-weight: 700; cursor: pointer;
        }
        #reg-form button:disabled { background: #333; color: #666; cursor: not-allowed; }
        .error-msg { color: #ff4444; font-size: 14px; margin-top: 10px; min-height: 20px; }
        
        /* Анимация появления */
        .fade-in { animation: fadeIn 0.4s ease forwards; }
        @keyframes fadeIn { from { opacity: 0; } to { opacity: 1; } }
    </style>
</head>
<body>

    <!-- 1. Splash Screen (Видео) -->
    <div id="splash-screen" class="screen active">
        <video autoplay muted playsinline>
            <source src="/static/splash_logo.webm" type="video/webm">
        </video>
    </div>

    <!-- 2. Promo Slides (4 штуки) -->
    <div id="promo-container" class="screen">
        <div class="promo-slide fade-in" style="background-image: url('/static/promo_01.webp');">
            <div class="reward-badge">+1500</div>
            <div class="tap-zone" onclick="nextSlide()"></div>
        </div>
        <div class="promo-slide fade-in" style="background-image: url('/static/promo_02.webp'); display:none;">
            <div class="reward-badge">+1500</div>
            <div class="tap-zone" onclick="nextSlide()"></div>
        </div>
        <div class="promo-slide fade-in" style="background-image: url('/static/promo_03.webp'); display:none;">
            <div class="reward-badge">+1500</div>
            <div class="tap-zone" onclick="nextSlide()"></div>
        </div>
        <div class="promo-slide fade-in" style="background-image: url('/static/promo_04.webp'); display:none;">
            <div class="reward-badge">+1500</div>
            <div class="tap-zone" onclick="showRegistration()"></div>
        </div>
    </div>

    <!-- 3. Registration Form -->
    <div id="reg-screen" class="screen">
        <div id="reg-form" class="fade-in">
            <h2>Добро пожаловать в PanGeos</h2>
            <input type="email" id="email-input" placeholder="Ваш email" autocomplete="email">
            <input type="text" id="code-input" placeholder="Код из письма" maxlength="6" style="display:none;">
            <button id="action-btn" onclick="handleAction()">Получить код</button>
            <div class="error-msg" id="error-msg"></div>
        </div>
    </div>

<script>
    const tg = window.Telegram.WebApp;
    tg.expand();
    
    let currentSlide = 0;
    const slides = document.querySelectorAll('.promo-slide');
    const totalSlides = slides.length;
    let touchStartX = 0;

    // 1. Логика Splash Screen (4 секунды)
    setTimeout(() => {
        document.getElementById('splash-screen').classList.remove('active');
        document.getElementById('promo-container').classList.add('active');
    }, 4000);

    // 2. Переключение слайдов
    function nextSlide() {
        if (currentSlide < totalSlides - 1) {
            slides[currentSlide].style.display = 'none';
            currentSlide++;
            slides[currentSlide].style.display = 'block';
            // Перезапуск анимации
            slides[currentSlide].classList.remove('fade-in');
            void slides[currentSlide].offsetWidth; 
            slides[currentSlide].classList.add('fade-in');
        }
    }

    function showRegistration() {
        document.getElementById('promo-container').classList.remove('active');
        document.getElementById('reg-screen').classList.add('active');
    }

    // 3. Свайп влево для переключения
    document.addEventListener('touchstart', e => { touchStartX = e.changedTouches[0].screenX; });
    document.addEventListener('touchend', e => {
        const touchEndX = e.changedTouches[0].screenX;
        if (touchStartX - touchEndX > 50) { // Свайп влево > 50px
            if (document.getElementById('promo-container').classList.contains('active')) {
                if (currentSlide < totalSlides - 1) nextSlide();
                else showRegistration();
            }
        }
    });

    // 4. Логика регистрации (Email -> Код)
    let step = 'email'; // 'email' или 'code'
    
    async function handleAction() {
        const btn = document.getElementById('action-btn');
        const err = document.getElementById('error-msg');
        const emailInp = document.getElementById('email-input');
        const codeInp = document.getElementById('code-input');
        
        err.textContent = '';
        btn.disabled = true;

        if (step === 'email') {
            const email = emailInp.value.trim();
            if (!email || !email.includes('@')) {
                err.textContent = 'Введите корректный email';
                btn.disabled = false;
                return;
            }
            
            try {
                const res = await fetch('/api/send-code', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({ email: email })
                });
                const data = await res.json();
                
                if (res.ok) {
                    step = 'code';
                    emailInp.style.display = 'none';
                    codeInp.style.display = 'block';
                    codeInp.focus();
                    btn.textContent = 'Войти';
                } else {
                    err.textContent = data.detail || 'Ошибка отправки кода';
                }
            } catch (e) {
                err.textContent = 'Ошибка сети';
            }
        } else {
            // Шаг с кодом
            const code = codeInp.value.trim();
            const email = emailInp.value.trim();
            
            if (code.length < 4) {
                err.textContent = 'Введите код';
                btn.disabled = false;
                return;
            }

            try {
                const res = await fetch('/api/verify-code', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({ email: email, code: code })
                });
                const data = await res.json();
                
                if (res.ok) {
                    // Успешная регистрация/вход
                    tg.close(); // Или редирект на главную, если она есть
                    // Для теста покажем алерт
                    alert('Успех! Токен: ' + data.token?.substring(0,10) + '...');
                } else {
                    err.textContent = data.detail || 'Неверный код';
                }
            } catch (e) {
                err.textContent = 'Ошибка проверки';
            }
        }
        btn.disabled = false;
    }
</script>
</body>
</html>
    """
    return HTMLResponse(content=html_content)


@app.post("/api/send-code")
async def send_code(request: Request):
    """Отправка кода подтверждения на email через Supabase Auth API."""
    try:
        body = await request.json()
        email = body.get("email")
        if not email:
            return JSONResponse(status_code=400, content={"detail": "Email required"})
            
        # Прямой HTTP-запрос к Supabase Auth API
        async with httpx.AsyncClient() as client:
            res = await client.post(
                f"{SUPABASE_URL}/auth/v1/otp",
                json={"email": email, "create_user": True},
                headers={
                    "apikey": SUPABASE_ANON_KEY,
                    "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
                    "Content-Type": "application/json"
                }
            )
            
        if res.status_code != 200:
            return JSONResponse(status_code=400, content={"detail": res.json().get("msg", "Ошибка отправки")})
            
        return {"status": "sent"}
    except Exception as e:
        return JSONResponse(status_code=500, content={"detail": str(e)})


@app.post("/api/verify-code")
async def verify_code(request: Request):
    """Проверка кода и выдача токена через Supabase Auth API."""
    try:
        body = await request.json()
        email = body.get("email")
        token = body.get("code")
        
        if not email or not token:
            return JSONResponse(status_code=400, content={"detail": "Email and code required"})
            
        # Прямой HTTP-запрос к Supabase Auth API
        async with httpx.AsyncClient() as client:
            res = await client.post(
                f"{SUPABASE_URL}/auth/v1/verify",
                json={"email": email, "token": token, "type": "email"},
                headers={
                    "apikey": SUPABASE_ANON_KEY,
                    "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
                    "Content-Type": "application/json"
                }
            )
            
        if res.status_code != 200:
            return JSONResponse(status_code=401, content={"detail": res.json().get("msg", "Неверный код")})
            
        data = res.json()
        return {"token": data.get("access_token"), "user_id": data.get("user", {}).get("id")}
        
    except Exception as e:
        return JSONResponse(status_code=500, content={"detail": str(e)})


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)))
