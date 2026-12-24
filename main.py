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
    telegram_id: int | None = None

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
            # Supabase возвращает 400 или 422 при неверном коде
            raise HTTPException(status_code=400, detail="Неверный код. Попробуйте еще раз.")
            
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# --- Frontend (HTML Template) ---

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="UTF-8">
    <!-- Важно: viewport-fit=cover разрешает контенту занимать всю область -->
    <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0, user-scalable=no, viewport-fit=cover">
    <title>PanGeos</title>
    <script src="https://telegram.org/js/telegram-web-app.js"></script>
    <style>
        /* Сброс стилей */
        * {
            box-sizing: border-box;
            -webkit-tap-highlight-color: transparent;
            user-select: none; /* Запрет выделения текста */
            -webkit-user-select: none;
        }

        :root {
            --tg-safe-area-top: var(--tg-safe-area-inset-top, env(safe-area-inset-top, 0px));
            --tg-safe-area-bottom: var(--tg-safe-area-inset-bottom, env(safe-area-inset-bottom, 0px));
            --tg-viewport-height: var(--tg-viewport-stable-height, 100vh);
        }

        body, html {
            margin: 0;
            padding: 0;
            width: 100%;
            height: var(--tg-viewport-height);
            background-color: #000000;
            color: white;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            overflow: hidden; /* БЛОКИРУЕМ СКРОЛЛ */
            position: fixed; /* ФИКСИРУЕМ BODY */
            top: 0;
            left: 0;
            touch-action: none; /* ОТКЛЮЧАЕМ ЖЕСТЫ БРАУЗЕРА */
        }

        /* Основной контейнер приложения */
        #app-container {
            width: 100%;
            height: 100%;
            max-width: 600px;
            margin: 0 auto;
            position: relative;
            padding-top: var(--tg-safe-area-top);
            padding-bottom: var(--tg-safe-area-bottom);
            display: flex;
            flex-direction: column;
            background: #000;
            overflow: hidden; /* Доп. защита от скролла внутри контейнера */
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

        /* Промо слайдер (Контейнер для слайдов) */
        #promo-slider {
            display: none;
            width: 100%;
            height: 100%;
            position: relative;
            overflow: hidden; /* Обрезаем выезжающие слайды */
        }

        .slide {
            position: absolute;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            opacity: 1; /* Всегда видимы, управляем позицией */
            transition: transform 0.4s cubic-bezier(0.25, 0.46, 0.45, 0.94); /* Плавная анимация сдвига */
            pointer-events: none;
            z-index: 1;
            /* По умолчанию сдвинуты вправо */
            transform: translateX(100%); 
        }

        .slide.active {
            transform: translateX(0); /* Активный слайд по центру */
            pointer-events: auto;
            z-index: 2;
        }

        .slide.prev {
            transform: translateX(-100%); /* Предыдущий слайд слева */
            z-index: 1;
        }

        .slide img {
            width: 100%;
            height: 100%;
            object-fit: cover;
            display: block;
        }

        /* Зоны навигации (невидимые кнопки) */
        /* Правая зона: 20% ширины, нижняя половина экрана (где обычно стрелка) */
        .nav-next {
            position: absolute;
            right: 0;
            bottom: 0;
            width: 20%;
            height: 50%;
            z-index: 10;
            cursor: pointer;
            /* background: rgba(255,0,0,0.2); Для отладки можно раскомментировать */
        }
        
        /* Левая зона: для возврата назад */
        .nav-prev {
            position: absolute;
            left: 0;
            bottom: 0;
            width: 20%;
            height: 50%;
            z-index: 10;
            cursor: pointer;
        }

        /* Финальный баннер */
        #final-banner {
            display: none;
            width: 100%;
            height: 100%;
            position: relative;
            background: #000;
        }
        
        .final-banner-placeholder {
            width: 100%;
            height: 100%;
            background: linear-gradient(45deg, #111, #333);
            display: flex;
            align-items: center;
            justify-content: center;
            text-align: center;
            padding: 20px;
        }

        /* Невидимая кнопка на финальном баннере */
        #start-btn-overlay {
            position: absolute;
            bottom: 10%;
            left: 10%;
            width: 80%;
            height: 60px;
            z-index: 20;
            cursor: pointer;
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
            z-index: 30;
            overflow-y: auto; /* Разрешаем скролл только внутри формы, если клавиатура закрывает поля */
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
            outline: none;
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
            transition: background 0.2s;
        }

        button:disabled {
            background: #555;
            cursor: not-allowed;
        }

        .error-msg {
            color: #ff4444;
            margin-top: 10px;
            font-size: 14px;
            text-align: center;
            min-height: 20px;
        }
        
        /* Главный экран игры (заглушка) */
        #game-main {
            display: none;
            width: 100%;
            height: 100%;
            background: #1a1a1a;
            color: white;
            padding: 20px;
            z-index: 40;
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
        <!-- Слайд 1 -->
        <div class="slide active" data-index="0">
            <img src="/static/promo_01.webp" alt="Promo 1">
            <div class="nav-prev" onclick="prevSlide()"></div>
            <div class="nav-next" onclick="nextSlide()"></div>
        </div>
        <!-- Слайд 2 -->
        <div class="slide" data-index="1">
            <img src="/static/promo_02.webp" alt="Promo 2">
            <div class="nav-prev" onclick="prevSlide()"></div>
            <div class="nav-next" onclick="nextSlide()"></div>
        </div>
        <!-- Слайд 3 -->
        <div class="slide" data-index="2">
            <img src="/static/promo_03.webp" alt="Promo 3">
            <div class="nav-prev" onclick="prevSlide()"></div>
            <div class="nav-next" onclick="nextSlide()"></div>
        </div>
        <!-- Слайд 4 -->
        <div class="slide" data-index="3">
            <img src="/static/promo_04.webp" alt="Promo 4">
            <div class="nav-prev" onclick="prevSlide()"></div>
            <div class="nav-next" onclick="nextSlide()"></div>
        </div>
    </div>

    <!-- Final Banner -->
    <div id="final-banner">
        <div class="final-banner-placeholder">
            <h2>Добро пожаловать в PanGeos<br><small>reel|life • VisitHub • HN-Market</small></h2>
        </div>
        <div id="start-btn-overlay" onclick="showRegistration()"></div>
    </div>

    <!-- Registration Form -->
    <div id="registration-form">
        <h2>Регистрация</h2>
        <p style="color:#aaa; font-size:12px; text-align:center; margin-bottom: 20px;">Введите email для восстановления доступа</p>
        <input type="email" id="email-input" placeholder="Ваш Email">
        <button id="send-code-btn">Получить код</button>
        
        <div id="code-section" style="display:none; width:100%;">
            <p style="color:#aaa; font-size:12px; text-align:center;">Введите код из письма</p>
            <input type="text" id="code-input" placeholder="6 цифр" maxlength="6" inputmode="numeric">
            <button id="verify-code-btn">Зарегистрироваться</button>
            <div id="attempts-info" style="color:#777; font-size:12px; text-align:center; margin-top:5px;"></div>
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

<script>
    // --- Инициализация Telegram WebApp ---
    const tg = window.Telegram.WebApp;
    
    tg.ready();
    tg.expand();
    tg.setHeaderColor('#000000'); 
    tg.setBackgroundColor('#000000'); 
    
    // Принудительно устанавливаем высоту через JS для iOS
    function setFullHeight() {
        document.documentElement.style.height = tg.viewportStableHeight + 'px';
        document.body.style.height = tg.viewportStableHeight + 'px';
    }
    
    tg.onEvent('viewportChanged', setFullHeight);
    setFullHeight();

    const user = tg.initDataUnsafe?.user;
    const telegramId = user?.id;

    // --- Логика интерфейса ---
    
    const splashScreen = document.getElementById('splash-screen');
    const promoSlider = document.getElementById('promo-slider');
    const finalBanner = document.getElementById('final-banner');
    const regForm = document.getElementById('registration-form');
    const gameMain = document.getElementById('game-main');
    
    let currentSlide = 0;
    const totalSlides = 4;

    // Переход от Splash к Promo
    setTimeout(() => {
        splashScreen.style.display = 'none';
        promoSlider.style.display = 'block';
    }, 4000); 

    // Функции навигации по клику
    function nextSlide() {
        if (currentSlide < totalSlides - 1) {
            changeSlide(currentSlide + 1);
        } else {
            showFinalBanner();
        }
    }

    function prevSlide() {
        if (currentSlide > 0) {
            changeSlide(currentSlide - 1);
        }
    }

    function changeSlide(newIndex) {
        const slides = document.querySelectorAll('.slide');
        
        // Убираем классы со всех слайдов
        slides.forEach(slide => {
            slide.classList.remove('active', 'prev');
            // Сбрасываем transform, чтобы сработала анимация
            slide.style.transform = ''; 
        });

        // Настраиваем предыдущий слайд (чтобы он уехал влево или остался слева)
        if (newIndex > currentSlide) {
            // Движение вперед: старый слайд становится prev
            slides[currentSlide].classList.add('prev');
        } else {
            // Движение назад: новый слайд был prev, теперь станет active
            // А старый слайд просто исчезнет
        }

        currentSlide = newIndex;
        slides[currentSlide].classList.add('active');
    }

    function showFinalBanner() {
        promoSlider.style.display = 'none';
        finalBanner.style.display = 'block';
    }

    function showRegistration() {
        finalBanner.style.display = 'none';
        regForm.style.display = 'flex';
    }

    // Поддержка свайпов (для плавности)
    let touchStartX = 0;
    let touchEndX = 0;
    let touchStartY = 0;
    let touchEndY = 0;

    promoSlider.addEventListener('touchstart', e => {
        touchStartX = e.changedTouches[0].screenX;
        touchStartY = e.changedTouches[0].screenY;
    }, {passive: false});

    promoSlider.addEventListener('touchend', e => {
        touchEndX = e.changedTouches[0].screenX;
        touchEndY = e.changedTouches[0].screenY;
        handleSwipe();
    }, {passive: false});

    function handleSwipe() {
        const diffX = touchStartX - touchEndX;
        const diffY = touchStartY - touchEndY;

        // Проверяем, что свайп горизонтальный, а не вертикальный
        if (Math.abs(diffX) > Math.abs(diffY) && Math.abs(diffX) > 50) {
            if (diffX > 0) {
                nextSlide(); // Свайп влево
            } else {
                prevSlide(); // Свайп вправо
            }
        }
    }

    // --- Логика регистрации ---
    
    const emailInput = document.getElementById('email-input');
    const sendCodeBtn = document.getElementById('send-code-btn');
    const codeSection = document.getElementById('code-section');
    const codeInput = document.getElementById('code-input');
    const verifyCodeBtn = document.getElementById('verify-code-btn');
    const regError = document.getElementById('reg-error');
    const attemptsInfo = document.getElementById('attempts-info');

    let userEmail = '';
    let attemptCount = 0;
    const maxAttempts = 5; // Даем 5 попыток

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
                updateAttemptsInfo();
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

    function updateAttemptsInfo() {
        attemptsInfo.textContent = `Попытка ${attemptCount + 1} из ${maxAttempts}`;
    }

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
                // Успех
                localStorage.setItem('tg_token', data.access_token);
                regForm.style.display = 'none';
                gameMain.style.display = 'block';
                document.getElementById('balance-display').textContent = "7000 монет";
            } else {
                // Ошибка
                attemptCount++;
                if (attemptCount >= maxAttempts) {
                    regError.textContent = "Слишком много ошибок. Попробуйте получить новый код.";
                    verifyCodeBtn.disabled = true;
                    codeInput.disabled = true;
                } else {
                    regError.textContent = data.detail || "Неверный код";
                    codeInput.value = ''; // Очищаем поле для нового ввода
                    codeInput.focus();
                    updateAttemptsInfo();
                    verifyCodeBtn.disabled = false;
                    verifyCodeBtn.textContent = "Зарегистрироваться";
                }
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
