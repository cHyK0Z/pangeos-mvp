import os
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")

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
        }

        :root {
            /* Используем переменные Telegram для безопасных зон */
            --tg-safe-area-top: var(--tg-safe-area-inset-top, env(safe-area-inset-top, 0px));
            --tg-safe-area-bottom: var(--tg-safe-area-inset-bottom, env(safe-area-inset-bottom, 0px));
            --tg-viewport-height: var(--tg-viewport-stable-height, 100vh);
        }

        body, html {
            width: 100%;
            /* Высота равна стабильной высоте вьюпорта Telegram */
            height: var(--tg-viewport-height);
            background-color: #000000;
            color: white;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
            overflow: hidden; /* Блокируем скролл всей страницы */
            position: fixed; /* Фиксируем body */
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
            background: #000;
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
        
        /* Заглушка для остального контента, чтобы проверить хедер */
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
    
    // Разворачиваем на весь экран
    tg.expand();
    
    // Устанавливаем цвета, чтобы хедер сливался с фоном
    tg.setHeaderColor('#000000'); 
    tg.setBackgroundColor('#000000'); 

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
