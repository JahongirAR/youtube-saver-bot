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

`webapp\index.html`, `webapp\style.css` va `webapp\app.js` — Telegram Mini App interfeysi, uslublari va interaktiv logikasi. `webapp` ichidagi uchala faylni birga HTTPS bilan ommaga ochiq statik hostingga joylashtiring, `.env` faylida `MINI_APP_URL` ni `index.html` sahifasining HTTPS manziliga sozlang, botni qayta ishga tushiring va chatda `/start` yuboring. `MINI_APP_URL` bo'sh bo'lsa, bot menyusida Mini App tugmasi ko'rinmaydi. Playlist yuklash botning odatiy menyusida qoladi.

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