# YouTube Saver Bot

YouTube video, playlist va MP3 audio yuklab beruvchi Telegram bot.

## O'rnatish

1. `pip install -r requirements.txt` orqali kerakli kutubxonalarni o'rnating.
2. Windows PowerShell’da loyiha ildizidan `.env` faylini oching. Fayl hali bo'lmasa, avval namunadan nusxa oling:

   ```powershell
   if (-not (Test-Path .env)) { Copy-Item .env.example .env }
   notepad .env
   ```

   `BOT_TOKEN=` qatoriga BotFather’dan olingan faol tokenni kiriting va saqlang. Bot uchun boshqa majburiy sozlama yo'q: ma'lumotlar bazasi avtomatik ravishda `data\youtube_saver.sqlite3` faylida yaratiladi. Mavjud PostgreSQL serveri bo'lsa, uning `DATABASE_URL` qiymatini ixtiyoriy ravishda saqlab ishlatish mumkin. Tokenni kodga yozmang yoki chatga yubormang; `.env` Git’dan chiqarilgan.

3. Botni ishga tushiring:

   ```powershell
   python bot\YouTubeSaverBot.py
   ```

Bot ishga tushganda ma'lumotlar bazasi jadvalini avtomatik yaratadi va media fayllarni `downloads` papkasiga vaqtincha saqlaydi. `DATABASE_URL` bo'sh bo'lsa, lokal SQLite ishlatiladi; mavjud PostgreSQL manzili ko'rsatilsa, o'sha baza ishlatiladi. Bot bilan birga qurilmaga yuklash uchun HTTP server ham `127.0.0.1:8080` manzilida ishga tushadi (`DEVICE_DOWNLOAD_HOST` va `DEVICE_DOWNLOAD_PORT` bilan o'zgartiriladi). Ixtiyoriy `ADMIN_IDS` qiymatiga admin Telegram ID’larini vergul bilan ajratib yozish mumkin; `MINI_APP_URL` bo'sh qolsa, Mini App tugmasi ko'rsatilmaydi.

## Mini App

`webapp\index.html`, `webapp\style.css` va `webapp\app.js` — Telegram Mini App interfeysi, uslublari va interaktiv logikasi. `.github\workflows\deploy-mini-app.yml` `main` branchga `webapp` o'zgarishlari tushganda statik fayllarni GitHub Pages'ga chiqaradi.

Hostingni faollashtirish:

1. GitHub repozitoriyida **Settings → Pages → Build and deployment → Source** bo'limida **GitHub Actions** ni tanlang.
2. Workflow faylini `main` branchga yuboring (yoki GitHub'dagi **Actions → Deploy Mini App to GitHub Pages → Run workflow** orqali ishga tushiring) va muvaffaqiyatli deploy tugashini kuting.
3. Sahifa manzili `https://jahongirar.github.io/youtube-saver-bot/` bo'ladi. `.env.example` dagi `MINI_APP_URL` qiymatini `.env` ga kiriting, botni qayta ishga tushiring va chatda `/start` yuboring.

GitHub Pages sozlamasi yoki deploy ishlamasa, private repozitoriy uchun Pages rejangiz mosligini tekshiring. Repozitoriyani ommaga ochishdan oldin unda maxfiy ma'lumotlar yo'qligiga ishonch hosil qiling; Mini App sahifasining o'zi ommaga ochiq bo'ladi. `MINI_APP_URL` bo'sh bo'lsa, bot menyusida Mini App tugmasi ko'rinmaydi. Playlist yuklash botning odatiy menyusida qoladi.

### Qurilmaga bevosita saqlash

Mini App'da **Telegram botga yuborish** faylni chatga jo'natadi; **Qurilmaga saqlash** esa bot yonidagi serverdan faylni brauzer orqali yuklaydi va chatga yubormaydi. Buning uchun bot serveridagi `DEVICE_DOWNLOAD_PORT` portni ommaviy HTTPS domeniga reverse proxy yoki tunnel orqali ulang. Masalan, `https://download.example.uz` domenini `http://127.0.0.1:8080` ga yo'naltiring.

So'ng `webapp\index.html` ichidagi `device-download-api` meta tegining bo'sh `content` qiymatini server domeniga o'zgartiring:

```html
<meta name="device-download-api" content="https://download.example.uz">
```

`DEVICE_MAX_MB` qurilmaga to'g'ridan-to'g'ri yuklanadigan faylning yuqori hajmini belgilaydi (standart: 2000 MB). Telegram Mini App sessiyasi serverda tekshiriladi, yuborilgan `Origin` esa `MINI_APP_URL` manzili bilan solishtiriladi. Ochiq internetdan foydalanish uchun HTTPS majburiy.

## Testlar

Regressiya testlarini ishga tushirish:

```powershell
python -m unittest discover -s tests
```

## Loyiha tuzilishi

- `bot\YouTubeSaverBot.py` — Telegram bot dasturi.
- `bot\db.py` — SQLite/PostgreSQL ma'lumotlar bazasi va kunlik yuklash limiti.
- `webapp\index.html` — Telegram Mini App sahifasi.
- `webapp\style.css` — Mini App dizayni va moslashuvchan uslublar.
- `webapp\app.js` — havola/form tekshiruvi, clipboard boshqaruvi va botga so'rov yuborish.
- `bot\YouTubeSaverBot.py` — bot va Mini App qurilmaga yuklash HTTP serveri.
- `tests\` — regressiya testlari.
- `downloads\` — yuklangan media fayllar.
- `data\youtube_saver.sqlite3` — avtomatik yaratiladigan, Git’dan chiqarilgan bot bazasi.