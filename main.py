import os, json, time, hmac, hashlib, asyncio, urllib.request, urllib.error
from urllib.parse import parse_qsl
import asyncpg
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

load_dotenv()
app = FastAPI(title="TG MiniApp Backend")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True,
                   allow_methods=["*"], allow_headers=["*"])

AUTH_MAX_AGE_SECONDS = 600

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
  .ok{color:#7CFC9A}.bad{color:#ff8080}
  input{width:100%;box-sizing:border-box;margin:6px 0;padding:10px;border-radius:8px;
        border:1px solid #2a2f4a;background:#0f1220;color:#e8ecff}
  button{width:100%;margin:6px 0;padding:10px;border-radius:8px;border:0;
         background:#4c6fff;color:#fff;font-weight:600}
</style>
</head>
<body>
<div class="card">
  <h1>🌍 PanGeos — MVP</h1>
  <p id="status">Загрузка…</p>
  <p id="user"></p>
  <p id="account"></p>
  <div id="reg" style="display:none">
    <p>Регистрация: введите email для получения кода</p>
    <input id="email" type="email" placeholder="you@example.com">
    <button id="send">Получить код</button>
    <input id="code" placeholder="6-значный код" style="display:none">
    <button id="verify" style="display:none">Подтвердить и создать аккаунт</button>
    <p id="regmsg"></p>
  </div>
</div>
<script>
  const tg = window.Telegram && window.Telegram.WebApp;
  const status = document.getElementById('status');
  const user = document.getElementById('user');
  const account = document.getElementById('account');
  const reg = document.getElementById('reg');
  const emailInput = document.getElementById('email');
  const codeInput = document.getElementById('code');
  const sendBtn = document.getElementById('send');
  const verifyBtn = document.getElementById('verify');
  const regmsg = document.getElementById('regmsg');
  const post = (url, body) => fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},
                                        body:JSON.stringify(body)}).then(r=>r.json());
  if (tg && tg.initData) {
    tg.ready(); tg.expand();
    status.textContent = 'Проверяем подпись Telegram…';
    post('/api/auth',{initData:tg.initData}).then(d=>{
      if(!d.ok){ status.innerHTML='<span class="bad">❌ Подпись не прошла: '+(d.detail||'')+'</span>'; return; }
      status.innerHTML='<span class="ok">✅ Подпись Telegram проверена сервером</span>';
      const u=d.user||{}; user.textContent='Привет, '+(u.first_name||'')+'! id='+(u.id||'');
      return post('/api/me',{initData:tg.initData});
    }).then(m=>{
      if(!m) return;
      if(m.ok && m.registered){
        account.innerHTML='<span class="ok">✅ Аккаунт: баланс '+m.balance+', ЕНС '+m.ens_balance+'</span>';
      } else if(m.ok){ reg.style.display=''; }
      else { account.innerHTML='<span class="bad">❌ '+(m.detail||'')+'</span>'; }
    }).catch(e=>{ status.innerHTML='<span class="bad">❌ Ошибка запроса: '+e+'</span>'; });
    sendBtn.onclick = async ()=>{
      regmsg.textContent='Отправляем код…';
      const r = await post('/api/register/send',{initData:tg.initData,email:emailInput.value});
      if(r.ok){ codeInput.style.display=''; verifyBtn.style.display='';
                regmsg.textContent='Код отправлен на почту. Введите его ниже.'; }
      else regmsg.innerHTML='<span class="bad">❌ '+(r.detail||'')+'</span>';
    };
    verifyBtn.onclick = async ()=>{
      regmsg.textContent='Проверяем код…';
      const r = await post('/api/register/verify',{initData:tg.initData,email:emailInput.value,code:codeInput.value});
      if(r.ok){ reg.style.display='none';
                account.innerHTML='<span class="ok">🎉 Аккаунт создан! Баланс '+r.balance+', ЕНС '+r.ens_balance+'</span>'; }
      else regmsg.innerHTML='<span class="bad">❌ '+(r.detail||'')+'</span>';
    };
  } else {
    status.textContent='⚠️ Открыто вне Telegram (браузер).
