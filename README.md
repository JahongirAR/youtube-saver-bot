# YouTube Saver Bot

YouTube video, playlist va MP3 audio yuklab beruvchi Telegram bot.

## O'rnatish

1. `pip install -r requirements.txt` orqali kerakli kutubxonalarni o'rnating.
2. `ytbot` nomli PostgreSQL bazasini yarating yoki boshqa `DATABASE_URL` belgilang.
3. `.env.example` faylidan `.env` nusxa olib, `BOT_TOKEN` qiymatini kiriting.
4. Botni loyiha ildiz papkasidan ishga tushiring:

   ```powershell
   python bot\YouTubeSaverBot.py
   ```

Bot ishga tushganda kerakli jadvallarni yaratadi va fayllarni `downloads` papkasiga saqlaydi. PostgreSQL serveri ishlayotgan bo'lishi, `BOT_TOKEN` esa BotFather orqali olingan bo'lishi kerak.

## Mini App

`webapp\index.html`, `webapp\style.css` va `webapp\app.js` — Telegram Mini App interfeysi, uslublari va interaktiv logikasi. `.github\workflows\deploy-mini-app.yml` `main` branchga `webapp` o'zgarishlari tushganda statik fayllarni GitHub Pages'ga chiqaradi.

Hostingni faollashtirish:

1. GitHub repozitoriyida **Settings → Pages → Build and deployment → Source** bo'limida **GitHub Actions** ni tanlang.
2. Workflow faylini `main` branchga yuboring (yoki GitHub'dagi **Actions → Deploy Mini App to GitHub Pages → Run workflow** orqali ishga tushiring) va muvaffaqiyatli deploy tugashini kuting.
3. Sahifa manzili `https://jahongirar.github.io/youtube-saver-bot/` bo'ladi. `.env.example` dagi `MINI_APP_URL` qiymatini `.env` ga kiriting, botni qayta ishga tushiring va chatda `/start` yuboring.

GitHub Pages sozlamasi yoki deploy ishlamasa, private repozitoriy uchun Pages rejangiz mosligini tekshiring. Repozitoriyani ommaga ochishdan oldin unda maxfiy ma'lumotlar yo'qligiga ishonch hosil qiling; Mini App sahifasining o'zi ommaga ochiq bo'ladi. `MINI_APP_URL` bo'sh bo'lsa, bot menyusida Mini App tugmasi ko'rinmaydi. Playlist yuklash botning odatiy menyusida qoladi.

## Testlar

Regressiya testlarini ishga tushirish:

```powershell
python -m unittest discover -s tests
```

## Loyiha tuzilishi

- `bot\YouTubeSaverBot.py` — Telegram bot dasturi.
- `bot\db.py` — PostgreSQL va kunlik yuklash limiti.
- `webapp\index.html` — Telegram Mini App sahifasi.
- `webapp\style.css` — Mini App dizayni va moslashuvchan uslublar.
- `webapp\app.js` — havola/form tekshiruvi, clipboard boshqaruvi va botga so'rov yuborish.
- `tests\` — regressiya testlari.
- `downloads\` — yuklangan media fayllar.