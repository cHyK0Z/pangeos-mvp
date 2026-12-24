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
        /* Сброс стилей */
        * {
            box-sizing: border-box;
            margin: 0;
            padding: 0;
            -webkit-tap-highlight-color: transparent;
            user-select: none;
        }

        body, html {
            width: 100%;
            height: 100%;
            background-color: #000000;
            color: white;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            overflow: hidden; /* Блокируем скролл */
            position: fixed; /* Фиксируем позицию */
            top: 0;
            left: 0;
        }

        /* Основной контейнер приложения */
        #app-container {
            width: 100%;
            height: 100%;
            position: relative;
            background: #000;
            /* Убрали padding-top, так как дизайн уже учтен */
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
        
        /* Заглушка для остального контента */
        .content-placeholder {
            display: flex;
            justify-content: center;
            align-items: center;
            height: 100%;
            color: #555;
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
    
    <div class="content-placeholder">
        Проверка хедера
    </div>
</div>

<script>
    // --- Инициализация Telegram WebApp ---
    const tg = window.Telegram.WebApp;
    
    // Сообщаем Телеграму, что приложение готово
    tg.ready();
    
    // Устанавливаем цвета, чтобы хедер сливался с фоном (на случай, если Fullscreen не сработает мгновенно)
    tg.setHeaderColor('#000000'); 
    tg.setBackgroundColor('#000000'); 

    // ГЛАВНОЕ ИСПРАВЛЕНИЕ:
    // Пытаемся запросить полноэкранный режим. Это должно убрать нативную шапку Telegram.
    if (tg.requestFullscreen) {
        tg.requestFullscreen();
    } else {
        // Fallback на старый метод, если новый недоступен
        tg.expand();
    }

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
