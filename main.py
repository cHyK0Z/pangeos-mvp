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

# Подключение статики
app.mount("/static", StaticFiles(directory="static"), name="static")

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_ANON_KEY = os.environ["SUPABASE_ANON_KEY"]
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")

# --- Модели данных ---
class RegisterRequest(BaseModel):
    email: str
    code: str
    telegram_id: int | None = None # Опционально, если передаем из TG

class SendOtpRequest(BaseModel):
    email: str

# --- Вспомогательные функции ---

async def supabase_request(method: str, endpoint: str, json_data: dict = None, headers: dict = None):
    """Прямой запрос к Supabase Auth API"""
    url = f"{SUPABASE_URL}/auth/v1/{endpoint}"
    default_headers = {
        "apikey": SUPABASE_ANON_KEY,
        "Authorization": f"Bearer {SUPABASE_ANON_KEY}",
        "Content-Type": "application/json"
    }
    if headers:
        default_headers.update(headers)
    
    async with httpx.AsyncClient() as client:
        if method == "POST":
            response = await client.post(url, json=json_data, headers=default_headers)
        elif method == "GET":
            response = await client.get(url, headers=default_headers)
        else:
            raise ValueError("Unsupported method")
        
        return response.status_code, response.json()

def generate_otp():
    """Генерация 6-значного кода"""
    return ''.join(random.choices(string.digits, k=6))

# Хранилище OTP в памяти (для MVP). В продакшене лучше использовать Redis или таблицу в БД.
otp_store = {}

# --- API Endpoints ---

@app.post("/api/register/send")
async def send_otp(request: SendOtpRequest):
    """Отправка OTP на email"""
    email = request.email.lower().strip()
    
    if "@" not in email or "." not in email:
        raise HTTPException(status_code=400, detail="Некорректный email")

    try:
        # Используем стандартный эндпоинт Supabase для отправки OTP
        status_code, data = await supabase_request("POST", "otp", {
            "email": email,
            "data": {}, 
            "create_user": True
        })
        
        if status_code == 200:
            return {"status": "ok", "message": "Код отправлен на почту"}
        else:
            raise HTTPException(status_code=400, detail=data.get("msg", "Ошибка отправки"))
            
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/register/verify")
async def verify_otp(request: RegisterRequest):
    """Проверка OTP и создание сессии"""
    email = request.email.lower().strip()
    code = request.code
    
    try:
        # Используем стандартный эндпоинт верификации Supabase
        status_code, data = await supabase_request("POST", "verify", {
            "email": email,
            "token": code,
            "type": "signup"
        })
        
        if status_code == 200 and "access_token" in data:
            user_id = data.get("user", {}).get("id")
            
            return {
                "status": "ok", 
                "access_token": data["access_token"],
                "refresh_token": data.get("refresh_token"),
                "user_id": user_id
            }
        else:
            raise HTTPException(status_code=400, detail="Неверный код или истек срок действия")
            
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# --- Frontend (HTML Template) ---

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <!-- Важно: viewport-fit=cover разрешает контенту занимать всю область, включая safe area -->
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
    <title>PanGeos</title>
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        /* Сброс стилей */
        * {
            box-sizing: border-box;
            -webkit-tap-highlight-color: transparent;
        }

        :root {
            /* Используем переменные Telegram, если они доступны, иначе fallback */
            --tg-safe-area-top: var(--tg-safe-area-inset-top, env(safe-area-inset-top, 0px));
            --tg-safe-area-bottom: var(--tg-safe-area-inset-bottom, env(safe-area-inset-bottom, 0px));
            --tg-viewport-height: var(--tg-viewport-stable-height, 100vh);
        }

        body, html {
            margin: 0;
            padding: 0;
            width: 100%;
            /* Высота равна стабильной высоте вьюпорта Telegram */
            height: var(--tg-viewport-height);
            background-color: #000000;
            color: white;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            overflow: hidden; /* Запрещаем скролл всей страницы */
            position: fixed; /* Фиксируем body, чтобы избежать скролла на iOS */
            top: 0;
            left: 0;
        }

        /* Основной контейнер приложения */
        #app-container {
            width: 100%;
            height: 100%;
            position: relative;
            /* Отступ сверху равен безопасной зоне Telegram */
            padding-top: var(--tg-safe-area-top);
            padding-bottom: var(--tg-safe-area-bottom);
            display: flex;
            flex-direction: column;
        }

        /* Сплеш экран */
        #splash-screen {
            position: absolute;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            z-index: 100;
            background: #000;
            display: flex;
            justify-content: center;
            align-items: center;
        }

        #splash-video {
            width: 100%;
            height: 100%;
            object-fit: cover;
        }

        /* Промо слайдер */
        #promo-slider {
            display: none;
            width: 100%;
            height: 100%;
            position: relative;
        }

        .slide {
            position: absolute;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            opacity: 0;
            transition: opacity 0.5s ease-in-out;
            pointer-events: none;
        }

        .slide.active {
            opacity: 1;
            pointer-events: auto;
        }

        .slide img {
            width: 100%;
            height: 100%;
            object-fit: cover;
            display: block;
        }

        /* Презентационные пометки +1500 */
        .bonus-label {
            position: absolute;
            top: 20%;
            right: 10%;
            background: rgba(255, 215, 0, 0.8);
            color: #000;
            padding: 5px 10px;
            border-radius: 12px;
            font-weight: bold;
            font-size: 14px;
            pointer-events: none;
            z-index: 10;
        }

        /* Финальный баннер */
        #final-banner {
            display: none;
            width: 100%;
            height: 100%;
            position: relative;
            background: #000;
        }
        
        #final-banner img {
            width: 100%;
            height: 100%;
            object-fit: cover;
        }

        /* Невидимая кнопка на финальном баннере */
        #start-btn-overlay {
            position: absolute;
            bottom: 15%;
            left: 10%;
            width: 80%;
            height: 60px;
            z-index: 10;
            cursor: pointer;
        }

        .bonus-label-final {
            position: absolute;
            bottom: 18%;
            left: 50%;
            transform: translateX(-50%);
            background: rgba(255, 215, 0, 0.9);
            color: #000;
            padding: 8px 16px;
            border-radius: 16px;
            font-weight: bold;
            font-size: 16px;
            pointer-events: none;
            z-index: 11;
        }

        /* Форма регистрации */
        #registration-form {
            display: none;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            width: 100%;
            height: 100%;
            padding: 20px;
            background: #111;
        }

        input {
            width: 100%;
            padding: 15px;
            margin: 10px 0;
            border-radius: 8px;
            border: 1px solid #333;
            background: #222;
            color: white;
            font-size: 16px;
        }

        button {
            width: 100%;
            padding: 15px;
            margin-top: 20px;
            border-radius: 8px;
            border: none;
            background: #4CAF50;
            color: white;
            font-size: 16px;
            font-weight: bold;
            cursor: pointer;
        }

        button:disabled {
            background: #555;
        }

        .error-msg {
            color: #ff4444;
            margin-top: 10px;
            font-size: 14px;
            text-align: center;
        }
        
        /* Главный экран игры (заглушка) */
        #game-main {
            display: none;
            width: 100%;
            height: 100%;
            background: #1a1a1a;
            color: white;
            padding: 20px;
        }

        /* Диагностический блок (скрыт по умолчанию) */
        #debug-info {
            display: none; /* Включите 'block' для отладки */
            position: fixed;
            bottom: 0;
            left: 0;
            background: rgba(0,0,0,0.8);
            color: lime;
            font-size: 10px;
            padding: 5px;
            z-index: 9999;
            width: 100%;
        }
    </style>
</head>
<body>

<div id="app-container">
    <!-- Splash Screen -->
    <div id="splash-screen">
        <video id="splash-video" autoplay muted playsinline>
            <source src="/static/splash_logo.webm" type="video/webm">
        </video>
    </div>

    <!-- Promo Slider -->
    <div id="promo-slider">
        <div class="slide active" data-index="0">
            <img src="/static/promo_01.webp" alt="Promo 1">
            <div class="bonus-label">+1500</div>
        </div>
        <div class="slide" data-index="1">
            <img src="/static/promo_02.webp" alt="Promo 2">
            <div class="bonus-label">+1500</div>
        </div>
        <div class="slide" data-index="2">
            <img src="/static/promo_03.webp" alt="Promo 3">
            <div class="bonus-label">+1500</div>
        </div>
        <div class="slide" data-index="3">
            <img src="/static/promo_04.webp" alt="Promo 4">
            <div class="bonus-label">+1500</div>
        </div>
    </div>

    <!-- Final Banner -->
    <div id="final-banner">
        <div style="width:100%; height:100%; background: linear-gradient(45deg, #111, #333); display:flex; align-items:center; justify-content:center;">
            <h2 style="text-align:center; padding:20px;">Добро пожаловать в PanGeos<br><small>reel|life • VisitHub • HN-Market</small></h2>
        </div>
        <div class="bonus-label-final">+1000</div>
        <div id="start-btn-overlay"></div>
    </div>

    <!-- Registration Form -->
    <div id="registration-form">
        <h2>Регистрация</h2>
        <p style="color:#aaa; font-size:12px; text-align:center;">Введите email для восстановления доступа</p>
        <input type="email" id="email-input" placeholder="Ваш Email">
        <button id="send-code-btn">Получить код</button>
        
        <div id="code-section" style="display:none; width:100%;">
            <input type="text" id="code-input" placeholder="Код из письма (6 цифр)" maxlength="6">
            <button id="verify-code-btn">Зарегистрироваться</button>
        </div>
        
        <div id="reg-error" class="error-msg"></div>
    </div>
    
    <!-- Game Main Screen (Placeholder) -->
    <div id="game-main">
        <h1>Главный экран</h1>
        <p>Баланс: <span id="balance-display">Загрузка...</span></p>
        <p>Добро пожаловать в игру!</p>
    </div>
</div>

<!-- Debug Info Block -->
<div id="debug-info">Loading...</div>

<script>
    // --- Инициализация Telegram WebApp ---
    const tg = window.Telegram.WebApp;
    
    // Функция для обновления диагностической информации
    function updateDebugInfo() {
        const debugDiv = document.getElementById('debug-info');
        if (debugDiv.style.display === 'none') return;
        
        const info = {
            platform: tg.platform,
            version: tg.version,
            isExpanded: tg.isExpanded,
            viewportHeight: tg.viewportHeight,
            viewportStableHeight: tg.viewportStableHeight,
            headerColor: tg.headerColor,
            bgColor: tg.backgroundColor,
            safeAreaTop: getComputedStyle(document.documentElement).getPropertyValue('--tg-safe-area-inset-top'),
            cssSafeAreaTop: getComputedStyle(document.documentElement).getPropertyValue('--safe-area-inset-top')
        };
        debugDiv.innerText = JSON.stringify(info, null, 2);
    }

    // Сообщаем Телеграму, что приложение готово
    tg.ready();
    
    // Устанавливаем цвета ДО расширения, чтобы хедер слился с фоном
    tg.setHeaderColor('#000000'); 
    tg.setBackgroundColor('#000000'); 
    
    // Пробуем новый метод requestFullscreen (если доступен в версии API)
    if (tg.requestFullscreen) {
        tg.requestFullscreen();
    } else {
        // Fallback на старый метод
        tg.expand();
    }

    // Слушаем изменения вьюпорта
    tg.onEvent('viewportChanged', updateDebugInfo);
    
    // Получаем данные пользователя
    const user = tg.initDataUnsafe?.user;
    const telegramId = user?.id;

    // Обновляем дебаг сразу
    setTimeout(updateDebugInfo, 1000);

    // --- Логика интерфейса ---
    
    const splashScreen = document.getElementById('splash-screen');
    const promoSlider = document.getElementById('promo-slider');
    const finalBanner = document.getElementById('final-banner');
    const regForm = document.getElementById('registration-form');
    const gameMain = document.getElementById('game-main');
    
    let currentSlide = 0;
    const totalSlides = 4;
    let touchStartX = 0;
    let touchEndX = 0;

    // Переход от Splash к Promo
    setTimeout(() => {
        splashScreen.style.display = 'none';
        promoSlider.style.display = 'block';
    }, 4000); 

    // Свайпы для промо
    promoSlider.addEventListener('touchstart', e => {
        touchStartX = e.changedTouches[0].screenX;
    });

    promoSlider.addEventListener('touchend', e => {
        touchEndX = e.changedTouches[0].screenX;
        handleSwipe();
    });

    function handleSwipe() {
        if (touchEndX < touchStartX - 50) {
            if (currentSlide < totalSlides - 1) {
                changeSlide(currentSlide + 1);
            } else {
                showFinalBanner();
            }
        }
    }

    function changeSlide(index) {
        const slides = document.querySelectorAll('.slide');
        slides[currentSlide].classList.remove('active');
        currentSlide = index;
        slides[currentSlide].classList.add('active');
    }

    function showFinalBanner() {
        promoSlider.style.display = 'none';
        finalBanner.style.display = 'block';
    }

    document.getElementById('start-btn-overlay').addEventListener('click', () => {
        finalBanner.style.display = 'none';
        regForm.style.display = 'flex';
    });

    // --- Логика регистрации ---
    
    const emailInput = document.getElementById('email-input');
    const sendCodeBtn = document.getElementById('send-code-btn');
    const codeSection = document.getElementById('code-section');
    const codeInput = document.getElementById('code-input');
    const verifyCodeBtn = document.getElementById('verify-code-btn');
    const regError = document.getElementById('reg-error');

    let userEmail = '';

    sendCodeBtn.addEventListener('click', async () => {
        const email = emailInput.value.trim();
        if (!email) {
            regError.textContent = "Введите email";
            return;
        }
        
        sendCodeBtn.disabled = true;
        sendCodeBtn.textContent = "Отправка...";
        regError.textContent = "";

        try {
            const response = await fetch('/api/register/send', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ email: email })
            });
            
            const data = await response.json();
            
            if (response.ok) {
                userEmail = email;
                codeSection.style.display = 'block';
                sendCodeBtn.style.display = 'none';
                regError.textContent = "Код отправлен на почту";
                regError.style.color = "#4CAF50";
            } else {
                regError.textContent = data.detail || "Ошибка отправки";
                sendCodeBtn.disabled = false;
                sendCodeBtn.textContent = "Получить код";
            }
        } catch (e) {
            regError.textContent = "Ошибка сети";
            sendCodeBtn.disabled = false;
            sendCodeBtn.textContent = "Получить код";
        }
    });

    verifyCodeBtn.addEventListener('click', async () => {
        const code = codeInput.value.trim();
        if (!code || code.length !== 6) {
            regError.textContent = "Введите 6-значный код";
            return;
        }

        verifyCodeBtn.disabled = true;
        verifyCodeBtn.textContent = "Проверка...";
        regError.textContent = "";

        try {
            const response = await fetch('/api/register/verify', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({ 
                    email: userEmail, 
                    code: code,
                    telegram_id: telegramId 
                })
            });
            
            const data = await response.json();
            
            if (response.ok && data.access_token) {
                localStorage.setItem('tg_token', data.access_token);
                
                regForm.style.display = 'none';
                gameMain.style.display = 'block';
                document.getElementById('balance-display').textContent = "7000 монет";
            } else {
                regError.textContent = data.detail || "Неверный код";
                verifyCodeBtn.disabled = false;
                verifyCodeBtn.textContent = "Зарегистрироваться";
            }
        } catch (e) {
            regError.textContent = "Ошибка сети";
            verifyCodeBtn.disabled = false;
            verifyCodeBtn.textContent = "Зарегистрироваться";
        }
    });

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
