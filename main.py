import os
import asyncpg
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
DSN = DATABASE_URL.replace("postgresql+asyncpg://", "postgresql://")

app = FastAPI(title="TG MiniApp Backend")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

PAGE = """<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PanGeos MVP</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
  body{margin:0;font-family:system-ui,sans-serif;background:#0f1220;color:#e8ecff;
       display:flex;min-height:100vh;align-items:center;justify-content:center}
  .card{background:#171b2e;padding:24px;border-radius:16px;max-width:420px;width:90%;
        box-shadow:0 8px 30px rgba(0,0,0,.4)}
  h1{margin:0 0 8px;font-size:22px}
  p{margin:6px 0;color:#aab3d6}
  .ok{color:#7CFC9A}
</style>
</head>
<body>
<div class="card">
  <h1>🌍 PanGeos — MVP</h1>
  <p id="status">Загрузка…</p>
  <p id="user"></p>
</div>
<script>
  const tg = window.Telegram && window.Telegram.WebApp;
  const status = document.getElementById('status');
  const user = document.getElementById('user');
  if (tg) {
    tg.ready();
    tg.expand();
    status.innerHTML = '<span class="ok">✅ Открыто внутри Telegram</span>';
    const u = tg.initDataUnsafe && tg.initDataUnsafe.user;
    user.textContent = u
      ? ('Привет, ' + (u.first_name || '') + ' ' + (u.last_name || '') + '! id=' + u.id)
      : 'initData пуст';
  } else {
    status.textContent = '⚠️ Открыто вне Telegram (обычный браузер). Для проверки это нормально.';
  }
</script>
</body>
</html>"""

@app.get("/", response_class=HTMLResponse)
def index():
    return PAGE

@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/health/db")
async def health_db():
    try:
        conn = await asyncpg.connect(dsn=DSN, ssl="require", statement_cache_size=0)
        try:
            value = await conn.fetchval("SELECT 1")
        finally:
            await conn.close()
        return {"database": "ok", "select_1": value}
    except Exception as e:
        return {"database": "error", "detail": str(e)}