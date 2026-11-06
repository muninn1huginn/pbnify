<div align="center">

<img src="frontend/public/brand/icon-512.png" alt="PBNify" width="120" />

# PBNify

### Від домену у вашому акаунті до живого, захищеного й моніторованого сайту — одним кліком

Домени · DNS · сервери · Wayback · міграція · AI-сайти з SEO · редактори · деплой · HTTPS · моніторинг · сповіщення

<br />

[**Можливості**](#можливості) ·
[**Архітектура**](#архітектура) ·
[**Масштаб**](#продуктивність-і-масштаб) ·
[**Запуск**](#запуск) ·
[**Документація**](#документація)

<br />

<img src="https://skillicons.dev/icons?i=py,django,react,ts,vite,postgres,redis,docker,ansible,cloudflare,linux&perline=11" alt="Технології" />

<br /><br />

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5-092E20?logo=django&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-5-37814A?logo=celery&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![Mantine](https://img.shields.io/badge/Mantine-8-339AF0?logo=mantine&logoColor=white)
<br />
![Caddy](https://img.shields.io/badge/Caddy-2-1F88C0?logo=caddy&logoColor=white)
![Cloudflare](https://img.shields.io/badge/Cloudflare-DNS%20%7C%20Tunnel-F38020?logo=cloudflare&logoColor=white)
![Ansible](https://img.shields.io/badge/Ansible-core-EE0000?logo=ansible&logoColor=white)
![Claude](https://img.shields.io/badge/Claude-API-D97757?logo=anthropic&logoColor=white)

</div>

---

## Що це

PBNify бере домен, яким ви вже володієте, і доводить його до живого сайту:
1. Наповнює сайт: відновлює контент з Web Archive, переносить ваш наявний сайт або генерує новий через Claude з
   SEO-оптимізацією.
2. Створює DNS-зону й ставить сайт на власний чи орендований сервер.
3. Видає HTTPS, стежить за аптаймом і сповіщає людей, яких це стосується.

Сайти редагуються в консолі: текст — у Content, сторінки AI-сайтів — у візуальному редакторі, будь-що — словами
через AI.

Кожен крок — ідемпотентна задача з повтором. Платні й небезпечні дії вимагають явного підтвердження. Задача,
яку обірвав деплой чи падіння worker'а, продовжується з того самого кроку, щойно worker знову стартує (до 3 разів);
крок, що міг витратити гроші (продовження домену, замовлення VPS), лишається людині (`register_pipeline(..., not_resumed=)`).

<p align="center">
  <img src="docs/screenshots/dashboard.png" alt="Dashboard консолі PBNify: живі сайти, відвідувачі, Googlebot, аптайм, задачі, сервери" width="900" />
  <br />
  <sub>Dashboard консолі (демо-стенд, домени вигадані)</sub>
</p>

<div align="center">

| 🧩 Django-застосунки | ✅ Тести | 🌐 Браузерні e2e | 📈 Перевірено на |
|:---:|:---:|:---:|:---:|
| **29** | **1 100** | **61** | **20 000** сайтів |

</div>

## Можливості

<table>
<tr><th colspan="2" align="left">🌐 Сайти й інфраструктура</th></tr>
<tr><td width="200"><b>Launch одним кліком</b></td><td>Власність у реєстратора → DNS-зона й NS → сервер → збірка → rsync → атомарне перемикання релізу → HTTPS-перевірка</td></tr>
<tr><td><b>Домени й сайти</b></td><td>Масові дії (Launch, Redeploy, Delete, Move to project), теги, «вибрати всі за фільтром», CSV; домени підтягуються з акаунта реєстратора просто у формі</td></tr>
<tr><td><b>Hreflang-копії</b></td><td>Той самий сайт на іншому домені для іншої країни (en-ZW → en-CA): адреси переписані на свій домен, HTTP-заголовок <code>Link</code> на обох, копія йде за кожним релізом головного</td></tr>
<tr><td><b>Розміщення</b></td><td>Автовибір сервера й акаунта DNS за правилами (/24, ASN, провайдер) з поясненням «чому»; автоперенос з мертвого сервера</td></tr>
<tr><td><b>Сервери</b></td><td>VPS у провайдера або власна машина (Proxmox LXC), Ansible-налаштування, щоденний аудит безпеки, ресурси, файловий менеджер з diff, Cloudflare Tunnel для сайтів за NAT</td></tr>
<tr><td><b>Повне видалення</b></td><td>Сайт, DNS-зона, NS назад до реєстратора, сервер у провайдера — однією кнопкою</td></tr>

<tr><th colspan="2" align="left">📝 Контент</th></tr>
<tr><td><b>Відновлення з Wayback</b></td><td>Аналіз CDX, вибір знімка без паркінгу й спаму, композитне відновлення, звіт якості; чистка трекерів, реклами, шкідливого коду</td></tr>
<tr><td><b>Міграція сайту</b></td><td>Живий сайт за URL → знімок → заміна бренду, переклад, AI Rewrite, JS-рендеринг в ізоляції → Preview → затвердження</td></tr>
<tr><td><b>AI Generator і SEO</b></td><td>Claude дає план і тексти як дані, HTML будує платформа. Конкуренти з DataForSEO, TF-IDF, FAQ, кілька мов з hreflang, ревізії й бюджет</td></tr>
<tr><td><b>Publishing</b></td><td>N статей на місяць з розкидом дат, теми з підказок Google, статті з внутрішніми посиланнями на сторінці самого сайту</td></tr>
<tr><td><b>Редактори</b></td><td>Content (текст і CSS будь-якого сайту), Visual Editor (блоки, компоненти, шаблони), AI Editor (зміна словами, пакетом до 30 сторінок)</td></tr>
<tr><td><b>Посилання</b></td><td>Link Placement на акцептори з preview і approve; Internal Linking без AI; Redirect Manager з перевіркою графа й відкатом, де живі сторінки не платять за тисячі редиректів</td></tr>

<tr><th colspan="2" align="left">🛰️ Нагляд</th></tr>
<tr><td><b>Моніторинг</b></td><td>Щогодинні HTTPS-перевірки, аптайм, SSL, ресурси серверів, групування алертів (впав сервер — один алерт)</td></tr>
<tr><td><b>Трафік і індексація</b></td><td>Люди й боти з логів Caddy без лічильника на сайті; сторінки в індексі Google через <code>site:</code></td></tr>
<tr><td><b>Crawler Access</b></td><td>Реєстр User-Agent, дії Allow / Log / 403–503, A/B-експерименти, поступовий rollout з автовідкатом</td></tr>
<tr><td><b>Сповіщення</b></td><td>Дзвіночок, Telegram, email: дедуплікація, recovery, тихі години, дайджест, ескалація</td></tr>

<tr><th colspan="2" align="left">💸 Гроші й команда</th></tr>
<tr><td><b>Costs</b></td><td>Сервери, домени, проксі, Claude і DataForSEO в одному місці; бюджети, вартість сайту, прогноз на 12 місяців, продовження доменів</td></tr>
<tr><td><b>Проєкти й ролі</b></td><td>Адмін і оператор; доступ визначає проєкт; передача й шаринг проєктів; запрошення; обов'язкова 2FA</td></tr>
</table>

## Архітектура

```mermaid
flowchart LR
    Operator((Оператор)) -->|HTTPS + 2FA| Proxy[Caddy<br/>TLS · 80/443]
    Proxy --> SPA[React SPA]
    SPA -->|REST /api| Django[Django + DRF<br/>gunicorn 6×4<br/>без приватних SSH-ключів]
    Django --> PG[(PostgreSQL 16)]
    Django -->|черги · кеш · ліміти| Redis[(Redis)]
    Redis --> Workers[Celery workers]
    Beat[Celery beat] --> Redis
    Workers -->|API| Ext[Реєстратори · Cloudflare<br/>Vultr · DigitalOcean]
    Workers -->|API| AI[Claude · DataForSEO]
    Workers -->|CDX| WA[(Web Archive)]
    Workers -->|Ansible · SSH · rsync| Nodes[Ноди сайтів<br/>Caddy · nftables · cloudflared]
    Visitors((Відвідувачі)) -->|HTTPS| Nodes
```

| Черга | Що робить | SSH-ключі |
|---|---|---|
| `provisioning` | Launch, підготовка й аудит серверів, видалення, ресурси, RDAP | deploy + admin |
| `deploy` | Збірка й rsync, релізи, Crawler Access, файловий менеджер | deploy |
| `generation` | AI Generator, SEO, переклад | — |
| `wayback` | Web Archive, міграція сайтів | — |
| `monitoring` · `traffic` | Перевірки сайтів; збір трафіку (один SSH на сервер на годину) | — · deploy |
| `notifications` | Telegram і email, retry, дайджест, ескалація | — |

Окремі черги потрібні, щоб масова генерація не голодила моніторинг, а недоступний Telegram не тримав деплой.
Консоль не має приватних ключів: усе, що йде по SSH, вона доручає воркеру й чекає відповіді (`apps/core/remote.py`).

**Як запускається сайт.** Кроки: `validate` → `register_domain` → `setup_dns_zone` → `assign_server` →
`prepare_server` → `dns_records` → `build_and_upload` → `activate` → `health`. Кожен крок — `JobStep` з
лічильником спроб. Повторний Launch продовжує з місця зупинки. Тимчасові збої переходять у `waiting` і
повторюються самі.

## AI Generator і SEO

```mermaid
flowchart LR
    S[Spec] --> BP[Blueprint] -->|рев'ю| SEO[SEO<br/>ключі · конкуренти] -->|рев'ю| G[Сторінки<br/>Claude → JSON] --> QA[QA] --> PV[Preview] -->|approve| L[Launch]
```

- **Claude ніколи не віддає HTML чи shell.** Відповідь — JSON за схемою, HTML рендерить платформа з шаблонів з
  екрануванням.
- **Затверджено саме те, що опублікують.** Ревізії незмінні, approve прив'язаний до хешу ревізії.
- **Від 40 сторінок — Message Batches** (удвічі дешевше). Бюджет на запуск, пауза при вичерпанні, облік токенів.
- **Промпти мають версії:** тест, публікація, відкат.
- **Мову можна додати до готового сайту.** Спершу оцінка вартості, потім `/<lang>/`, перемикач мов, hreflang і
  sitemap.

## Редактори

Три інструменти на тих самих ревізіях. Нічого не потрапляє на сайт без публікації, і на сторінках немає слідів
редактора.

- **Content** — текст, `<title>` і meta будь-якої сторінки:
  - у відновлених і мігрованих решта сторінки лишається байт у байт;
  - CSS сайту поверх старої верстки (allowlist, без `url()`);
  - зображення з бібліотеки з перевіркою прав;
  - історія з diff і відновленням.
- **Visual Editor** — сторінки AI-сайтів:
  - canvas, Navigator, Inspector, 4 брейкпоінти, секції з колонками, undo/redo;
  - дизайн-токени, компоненти з варіантами й override, шаблони сторінок;
  - Page Manager, переклад сторінок;
  - асистент: три версії на вибір.
- **AI Editor** — зміна словами: план → перевірка фактів і посилань → preview → чернетка. Пакетом до 30 сторінок з
  оцінкою й бюджетом.

## Сповіщення й витрати

**Notification Center.** Модуль пише подію в тій самій транзакції, що й операцію (outbox), а розсилка йде окремою
чергою. Тому недоступний канал ніколи не валить задачу.
- Задача, що падає на кожному retry, дає одне сповіщення.
- Аварія 2000 сайтів згортається в 100 подій «сервер лежить».
- Recovery закриває інцидент.

Докладно — [`docs/NOTIFICATIONS.md`](docs/NOTIFICATIONS.md).

**Costs** розрізняє регулярні рахунки й разові витрати:
- **Регулярні рахунки:** сервери, домени, проксі. Ціни беруться з API провайдерів або вводяться вручну.
- **Разові витрати:** купівля домену, сервер, кожен виклик Claude і DataForSEO. Кожна записується в `Charge` рівно
  один раз, з сайтом і проєктом.

Є місячні бюджети на кожен вид витрат. При перевищенні покупку відхилено, а генерація стає на паузу.

**Domains: Health & Renewal.** Розділ Costs, присвячений доменам:
- RDAP-перевірка: hold, redemption, делегування, transfer lock;
- продовження на 1–5 років і автопродовження там, де це вміє API реєстратора.

## Провайдери

| Тип | Провайдер | Стан |
|---|---|---|
| Реєстратор | **Hostinger** | ✅ перевірено на реальному акаунті (купівля — у hPanel) |
| Реєстратор | **Namecheap**, **Dynadot** | 🧪 за документацією API |
| DNS | **Cloudflare** | ✅ зона, NS, Tunnel, Always Use HTTPS |
| Хостинг | **Власний сервер** (SSH) | ✅ Proxmox LXC, Debian 12 |
| Хостинг | **Vultr**, **DigitalOcean** | 🧪 за документацією API, з білінгом |
| AI · SEO | **Claude**, **DataForSEO** | ✅ |
| Сповіщення | **Telegram**, **SMTP** | ✅ |
| Проксі | **HTTP**, **HTTPS**, **SOCKS5** | 🧪 для Web Archive, N проксі ≈ N× швидкість |
| Усі типи | **fake** | розробка й тести без платних викликів |

Ключі зберігаються зашифрованими (Fernet). Кнопка **Check** перевіряє доступ і показує, яких прав бракує.

Ліміти запитів (`RATE_LIMIT_*`) діють на **кожен акаунт** окремо. Відповідь 429 ставить на паузу лише той акаунт,
який її отримав.

## Ролі й доступ

| | Адмін | Оператор |
|---|:---:|:---:|
| Сайти, домени, задачі, моніторинг | усі | своїх і спільних проєктів |
| Сервери, провайдери, Costs, Crawler Access | ✅ | — |
| AI prompts, налаштування, канали сповіщень | ✅ | — |
| Approve AI-релізу, деплой Link Placement | ✅ | за правом |

Кожен маршрут API має правило доступу. `tests/test_isolation.py` перевіряє, що чуже недосяжне, а новий маршрут без
правила валить тести.

## Продуктивність і масштаб

Стрес-тест на синтетичній мережі (хост 8 vCPU / 7 ГБ RAM):
- **20 000 сайтів**, 800 серверів, 22 000 доменів;
- ~35 млн рядків, база 8,3 ГБ.

| Що | Час |
|---|---|
| Списки сайтів, доменів, задач, серверів | 5–60 мс |
| Monitoring, Traffic, Costs → Domains (пагінація на сервері) | 0,1–0,2 с |
| Dashboard | 1,1 с без кешу (кеш 20 с) |
| Costs, Publishing, Monitoring (огляд) | 0,2–0,6 с |
| CSV-експорти (20–100 тис. рядків) | 0,7–1,7 с, потоком |
| Uptime-прогін, запис | ~5 с на 20 000 сайтів (пакетами по 200) |
| Publishing tick · розклад Internal Linking | 0,2 с · 0,9 с |

Під навантаженням 25 клієнтів без пауз сервер тримає **64 запити/с**. Це приблизно кілька сотень відкритих консолей.
Межа — CPU Postgres.

> [!TIP]
> Для мережі від 20 000 сайтів поставте 16 ГБ RAM і задайте в `.env`: `PG_SHARED_BUFFERS=2GB`–`4GB`,
> `PG_EFFECTIVE_CACHE_SIZE` ≈ ¾ RAM.

## Безпека

<details>
<summary><b>Сайти, сервери, платформа</b></summary>

<br />

**Сайти**
- CSP «лише власні файли», X-Frame-Options, Permissions-Policy.
- Dot-файли, дампи й ключі не потрапляють у реліз.
- Сканер шкідливого коду й SEO-спаму у відновлених сайтах.
- Режим «без JavaScript».

**Сервери**
- nftables, fail2ban, SSH лише за ключами, заблокований пароль root, автооновлення безпеки.
- Аудит після налаштування й щодня; провал аудиту — інцидент.
- Два ключі: deploy і admin. Admin-ключ є лише у воркера `provisioning`.
- Ключ платформи працює лише з адреси платформи.

**Платформа**
- 2FA (TOTP), блокування після 5 невдалих входів, IP-allowlist, сесії на 12 год.
- Власна CSP консолі.
- Секрети в БД — Fernet із ротацією ключа.
- Прев'ю відкривається в пісочниці за підписаними URL.

Повний аудит — [`docs/SECURITY_AUDIT.md`](docs/SECURITY_AUDIT.md).

</details>

## Запуск

Від чистого сервера до першого живого сайту — близько 30 хвилин. Сама установка займає 5–10 хвилин, решта —
акаунти провайдерів.

### 0. Що потрібно

| Що | Навіщо | Мінімум |
|---|---|---|
| **Сервер консолі** | PBNify: консоль, база, воркери | Debian 12/13 або Ubuntu 22.04+, 2 CPU, 4 ГБ RAM (8 ГБ для тисяч сайтів), 40 ГБ диску, root |
| **Домен консолі** (необов'язково) | `https://pbnify.example.com` із сертифікатом Let's Encrypt | A-запис на IP сервера, відкриті 80 і 443 |
| **Сервери сайтів** | там живуть сайти, PBNify їх налаштує сам | Debian 12, root по SSH; або VPS у Vultr / DigitalOcean |
| **Реєстратор** | домени: перевірка власності, NS, продовження | Hostinger, Namecheap або Dynadot (API-токен) |
| **Cloudflare** | DNS-зони сайтів, Tunnel для серверів за NAT | API-токен + Account ID |
| **Claude** | AI Generator, редактори, переклад | API-ключ Anthropic |
| Необов'язково | DataForSEO (SEO й індексація), Telegram-бот (сповіщення), S3/B2/SFTP (бекапи поза хостом) | |

Без домену консоль відкривається за IP сервера, з власним сертифікатом. Браузер один раз попросить йому довіряти.

### 1. Установка

```bash
apt update && apt install -y git curl          # усе інше, включно з Docker, поставить install.sh
git clone https://git.infrapoint.dev/kly/pbnify.git /opt/pbnify
cd /opt/pbnify && ./install.sh
```

`install.sh` іде так:

1. **Перевіряє машину.** CPU, RAM, диск, `git`/`curl`/`openssl`/`ssh-keygen`/`flock`, Docker і Compose (якщо Docker
   немає, а ви root, пропонує поставити), вільні порти 80 і 443. Що не так — каже, і нічого не робить.
2. **Питає:**
   - адресу — домен (з перевіркою, що A-запис дивиться на цей сервер) або IP;
   - звідки пускати в консоль — лише приватні мережі, ваші CIDR (VPN, офіс) або звідусіль. Вхід і 2FA захищають
     завжди;
   - логін першого адміна (пароль спитає в кінці);
   - вихідний IP — його вписують у whitelist API провайдерів (Namecheap, Vultr);
   - бекапи поза хостом (restic у S3 / B2 / R2 / SFTP), можна пропустити й увімкнути пізніше.

   Пам'ять PostgreSQL підбирає під RAM сам.
3. **Показує план** і після «Go?» запускає `./deploy.sh`. Той генерує секрети й SSH-ключі платформи, збирає образи,
   запускає сервіси (17 з рендерером), чекає, поки кожен стане healthy, і перевіряє HTTPS.
4. **Наприкінці** виводить адресу консолі й наступні кроки.

Без запитань, для автоматизації: `./install.sh --yes --domain pbnify.example.com --allow 203.0.113.0/24 --admin boss`.
Пароль адміна в такому запуску береться з `PBNIFY_ADMIN_PASSWORD` (з правилами складності Django). Якщо змінна не
задана, скрипт генерує пароль і показує один раз у підсумковій рамці. З терміналом пароль питають наприкінці.
Лише перевірити, чи готова машина: `./install.sh --check`. Повторний запуск безпечний: `.env`, ключі й дані
лишаються.

### 2. Перший вхід

1. Відкрийте адресу з підсумку й увійдіть адміном.
2. Консоль одразу попросить налаштувати 2FA: відскануйте QR у Google Authenticator / 1Password / Aegis.
3. Інших людей запрошуйте в **Settings → People** (адмін або оператор). Що кому видно, задають **Projects**.

### 3. Провайдери (Providers)

Кожен акаунт додається з ключами й перевіряється кнопкою **Check**. Вона показує, яких прав бракує. Ключі
зберігаються в базі зашифрованими.

- **Реєстратор:** Hostinger — API-токен з hPanel; Namecheap — API-ключ і whitelist вихідного IP з кроку 1.
- **DNS — Cloudflare:** API-токен з правами *Zone: Edit*, *DNS: Edit*, *Zone Settings: Edit* (і
  *Account → Cloudflare Tunnel: Edit*, якщо будуть сервери за NAT), плюс Account ID.
- **Сервери:** власна машина (адреса й SSH-порт; **Test connection** один раз за одноразовим паролем root ставить
  ключ платформи, пароль не зберігається) або акаунт Vultr / DigitalOcean.
- Далі **Servers → Prepare**: Ansible налаштовує ноду (nftables, fail2ban, SSH лише за ключами, Caddy, deploy-
  користувач). Після нього проходить аудит безпеки.

**Settings → Claude API** і, за бажанням, **DataForSEO**. **Notifications:** Telegram-бот і email.

> [!NOTE]
> Купівля доменів і замовлення VPS вимкнені, поки в `.env` не стоїть `PAID_OPERATIONS_ENABLED=true` (потім
> `make deploy`). Без цього платформа працює лише з тим, що вже є в акаунтах.

### 4. Перший сайт

**Sites → New site:**
1. Оберіть реєстратора: поле Domain підкаже домени з його акаунта, на яких ще немає сайту.
2. Як зробити сайт: **AI Generator**, **Web Archive** чи **Migrate a website**.
3. Затвердіть контент на його вкладці.
4. Натисніть **Launch**: DNS-зона й NS, сервер, збірка, HTTPS, моніторинг.

Масово: **Add domains** бере одразу всі домени акаунта, яких ще немає на платформі.

### 5. Щодня — `make`

`make` без аргументів показує список.

| Команда | Що робить |
|---|---|
| `make status` · `make logs s=web` | Стан і здоров'я сервісів · логи (усі або одного) |
| `make update` | Найновіший `main`: дамп, деплой, перевірка, відкат при збої |
| `make deploy` | Перезбирає й перезапускає з тими самими налаштуваннями (після зміни `.env`) |
| `make backup` · `make restore f=…` | Дамп бази зараз · база з дампу (спершу знімається поточна) |
| `make bundle` | Усе для переїзду на іншу машину |
| `make shell` · `make admin` | Django shell · новий адмін |
| `make check` | Чи готова машина (ті самі перевірки, що в `install.sh`) |
| `make test` · `make lint` · `make dev` | Тести на PostgreSQL · ruff і типи · консоль локально |

### 6. Оновлення

- **Автоматично з CI:** у Forgejo задайте `vars.FORGEJO_AUTO_DEPLOY=true` і SSH-секрети деплою (`DEPLOY_SSH_KEY`,
  `DEPLOY_KNOWN_HOSTS`, `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_DIR`). Кожен зелений push у `main` деплоїться сам.
- **Вручну:** `make update`.

І те, і інше йде через `deploy/ci/server-deploy.sh`:
1. Бере лок `var/deploy.lock`: два деплої (CI і ручний) не йдуть одночасно. Перевіряє, що робоче дерево чисте.
2. Знімає дамп бази в `var/predeploy/` (останні 5).
3. Деплоїть: міграції (лише додавання, CI це перевіряє), blue-green для web. Потім чекає, поки **кожен** сервіс стане
   healthy (воркери відповідають на ping через брокер, `deploy/worker_health.py`) і жоден не перезапуститься за
   10 с.
4. Перевіряє `/login` і API. Якщо щось не так на кроці 3 чи 4, повертає попередній коміт. Дамп лишається для ручного
   відновлення.

### 7. Бекапи

- **Щодня** сервіс `backup` робить `pg_dump` і перевіряє, що дамп читається. Дампи зберігаються 14 днів. Немає
  свіжого — Critical-сповіщення.
- **Поза хостом** `backup-offsite` (restic) шифрує й відправляє копію: 14 денних, 8 тижневих, 12 місячних. Раз на
  тиждень пробує відновити. Вмикається на кроці 1 або пізніше: `RESTIC_*` в `.env`, потім `make deploy`
  ([`docs/BACKUPS.md`](docs/BACKUPS.md)).
- **Руками:** `make backup` (у `var/backups/`), `make restore f=<файл>`. Restore спершу знімає дамп поточної бази й
  питає підтвердження.

### 8. Переїзд на іншу машину

1. **На старій:** додайте IP нової машини в `PLATFORM_SSH_EXTRA_SOURCES` у `.env`, виконайте `make deploy` і
   натисніть **Prepare** на кожному сервері. Сервери пускають ключ платформи лише з її адрес.
2. **На старій:** `make bundle`. Буде файл `var/bundles/…tar` (mode 600) з дампом бази, `.env` (у ньому ключ, яким
   зашифровані ключі провайдерів) і SSH-ключами платформи. Тримайте його як ключ.
3. **Скопіюйте** архів на нову машину: `scp`, лише по SSH.
4. **На новій:** `git clone … /opt/pbnify && cd /opt/pbnify && ./install.sh --from <bundle.tar>`. Майстер розкладе
   налаштування й ключі, підніме PBNify, відновить базу й дочекається, поки все стане healthy.
5. Переведіть DNS консолі на нову машину, перевірте, видаліть архів і вимкніть стару.

### 9. Якщо щось не так

| Що бачите | Що робити |
|---|---|
| `install.sh` зупинився на перевірках | Він каже, чого бракує; `make check` після виправлення |
| Сертифікат не видається (домен) | A-запис має дивитися на сервер, порти 80/443 відкриті; `make logs s=proxy` |
| Консоль відповідає 403 | Ваша адреса поза allowlist: `ADMIN_IP_ALLOWLIST` в `.env`, потім `make deploy` |
| Деплой відкотився | Причина — у його виводі (CI або термінал); `make status` покаже сервіс, що не піднявся, `make logs s=<сервіс>` |
| Воркер `unhealthy` | `make logs s=worker-<черга>`: зазвичай Redis недоступний або воркер упав на старті |
| Задача висить у Jobs | Вона продовжиться сама, щойно воркер її черги знову підніметься; кнопка Retry на кроці |
| Треба повернути базу | `make restore f=var/predeploy/<дамп перед деплоєм>.dump` |

### Під капотом

`install.sh` і `make` лише питають і викликають `deploy.sh`. Його можна запускати й напряму, скільки завгодно разів:
`.env`, ключі в `secrets/` і дані лишаються.

```bash
./deploy.sh                                          # цей хост, https://<IP>
./deploy.sh --domain pbnify.dev --allow 10.8.0.0/24  # з доменом і allowlist
./deploy.sh --host root@203.0.113.5 --domain pbnify.net --allow any   # інший хост (код копіюється rsync)
./deploy.sh --admin boss                             # перший адмін
./deploy.sh --set PG_SHARED_BUFFERS=2GB              # будь-яке налаштування в .env
```

| Адреса | Сертифікат | Хто відкриває консоль за замовчуванням |
|---|---|---|
| за IP | власний CA Caddy | приватні мережі |
| `--domain` | Let's Encrypt | лише `--allow` |

**Сервіси:**
- `proxy` (Caddy) — єдиний із відкритими портами;
- `web`, `db`, `redis`, `beat`, `migrate`;
- сім воркерів, кожен із healthcheck;
- `renderer` і `render-proxy` — ізольований Chromium для міграції (профіль `renderer`);
- `backup` — щоденний `pg_dump`, зберігається 14 днів; `backup-offsite` — його зашифрована копія поза хостом.

Усі сторонні образи закріплені за digest.

<details>
<summary><b>Конфігурація</b></summary>

<br />

Повний перелік — у [`.env.example`](.env.example).

| Змінна | Призначення |
|---|---|
| `DJANGO_SECRET_KEY`, `DATABASE_URL`, `REDIS_URL` | Основа |
| `FIELD_ENCRYPTION_KEY` | Ключ секретів у БД; ротація — `новий,старий` + `rotate_encryption_key` |
| `ADMIN_IP_ALLOWLIST`, `TRUSTED_PROXIES`, `REQUIRE_2FA` | Доступ до консолі |
| `PAID_OPERATIONS_ENABLED` | Глобальний вимикач платних операцій |
| `RATE_LIMIT_*` | Ліміти зовнішніх API на хвилину, на кожен акаунт |
| `WEB_WORKERS`, `WEB_THREADS`, `MONITOR_CONCURRENCY` | Продуктивність (6, 4, 64) |
| `PLATFORM_PUBLIC_IP`, `DEPLOY_*`, `ADMIN_SSH_KEY_PATH` | Деплой на ноди |
| `WAYBACK_*`, `WAYBACK_WORKERS` | Паралельність і якість відновлення |
| `AIGEN_PROVIDER`, `AIGEN_MODEL_PRICES_JSON` | `claude` або `fake`; ціни моделей |
| `CELERY_TASK_ALWAYS_EAGER`, `RATE_LIMIT_BACKEND=memory` | Розробка без Celery і Redis |

</details>

### Локально, для розробки

Без сервера й справжніх провайдерів: fake-реєстратор, DNS і хостинг. Усе нижче робить одна команда `make dev`.
Покроково:

```bash
uv sync
export DJANGO_DEBUG=1 RATE_LIMIT_BACKEND=memory CELERY_TASK_ALWAYS_EAGER=1
uv run python manage.py migrate
uv run python manage.py seed_fake                  # fake-реєстратор, DNS, хостинг, шаблон
uv run python manage.py createsuperuser
(cd frontend && npm ci && npm run build)
uv run python manage.py runserver --noreload 0.0.0.0:8000
```

> [!TIP]
> - Фронтенд у режимі розробки: `cd frontend && npm run dev` (порт 5173, проксі на Django).
> - Наскрізний fake-запуск: `uv run python manage.py launch_demo my-brand.test`.

> [!WARNING]
> З `CELERY_TASK_ALWAYS_EAGER` задачі виконуються всередині `runserver`, тому запускайте його з `--noreload`.

## Тести й якість

```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest -n 8                                   # ~1 100 тестів (SQLite)
cd frontend && npx tsc --noEmit && npm run build
```

> [!IMPORTANT]
> Перед мерджем запускайте тести на **PostgreSQL**: SQLite пропускає помилки, які бувають лише на проді.
> ```bash
> docker run -d --rm --name pbn-test-pg -e POSTGRES_USER=pbnify -e POSTGRES_PASSWORD=pbnify \
>   -e POSTGRES_DB=pbnify -p 127.0.0.1:55432:5432 postgres:16-alpine
> DATABASE_URL=postgres://pbnify:pbnify@127.0.0.1:55432/pbnify uv run pytest -n 8 -p no:cacheprovider
> docker stop pbn-test-pg
> ```

- **Без зовнішніх сервісів:** їх замінюють fake-адаптери та записані HTTP-відповіді.
- **Справжній Caddy в тестах.** Crawler Access, редиректи й hreflang-заголовок перевіряються справжнім Caddy, якщо він
  є в `PATH` або в `CADDY_BIN`. В образі застосунку він є: так правило Crawler Access перевіряється ще при збереженні.
- **e2e (Playwright, 61 сценарій).** Запустіть `deploy/ci/e2e-stand.sh <каталог>`, потім `pytest e2e/` у контейнері
  `mcr.microsoft.com/playwright/python:v1.48.0-jammy`.

**CI** ([`.forgejo/workflows/ci.yml`](.forgejo/workflows/ci.yml)) запускає лише перевірки змінених частин:
- ruff і актуальність міграцій;
- pytest на PostgreSQL;
- pip-audit, `npm audit`, gitleaks, shellcheck;
- e2e;
- образ: smoke-тест усередині нього (`deploy/ci/image_smoke.py`: кожен пакет, який імпортує код, навіть у функції;
  імпорт усіх модулів; `check --deploy`; міграції на порожній базі; задачі beat), Trivy-гейт, SBOM, підпис cosign;
- Trivy на сторонніх образах проду (postgres, redis, caddy, restic, усі закріплені за digest): звіт, а не гейт;
- вночі — усе, включно зі збіркою й скануванням образу (без публікації й деплою): нові CVE видно до наступного push.

Деплой із CI вмикає `FORGEJO_AUTO_DEPLOY=true`.

## Документація

Кожен модуль описано окремо — [**`docs/`**](docs/README.md):

| Сайти й інфраструктура | Контент | Посилання й боти | Нагляд |
|---|---|---|---|
| [Інфраструктура](docs/INFRASTRUCTURE.md) | [Wayback](docs/WAYBACK.md) | [Link Placement](docs/LINK_PLACEMENT.md) | [Моніторинг](docs/MONITORING.md) |
| [Доступ](docs/ACCESS.md) | [Міграція](docs/MIGRATION.md) | [Internal Linking](docs/INTERNAL_LINKING.md) | [Трафік](docs/TRAFFIC.md) |
| [Costs](docs/COSTS.md) | [AI Generator](docs/AI_GENERATOR.md) | [Redirects](docs/REDIRECTS.md) | [Сповіщення](docs/NOTIFICATIONS.md) |
| [Hreflang](docs/HREFLANG.md) | [Редактори](docs/EDITORS.md) · [Publishing](docs/PUBLISHING.md) | [Crawler Access](docs/CRAWLER_ACCESS.md) | [Аудит безпеки](docs/SECURITY_AUDIT.md) |

Що лишилось зробити — [`docs/TODO.md`](docs/TODO.md).

<details>
<summary><b>Модулі й структура репозиторію</b></summary>

<br />

| Модуль | Відповідальність |
|---|---|
| `apps/core` | Задачі й кроки, віддалені виклики, аудит, шифрування, ліміти API, 2FA |
| `apps/projects` | Проєкти, спільний доступ, правила видимості (`access.py`) |
| `apps/sites` | Сайти, бренд-профілі, hreflang-копії (`hreflang.py`) |
| `apps/domains` · `apps/dns` | Реєстратори, перевірка власності, домени акаунта, RDAP; DNS-зони, Cloudflare Tunnel |
| `apps/infra` · `apps/deploy` · `apps/pipeline` | Сервери, розміщення, Ansible, аудит, файли; збірка, rsync, релізи; Launch |
| `apps/wayback` · `apps/migration` | Відновлення з Web Archive; міграція живих сайтів |
| `apps/aigen` · `apps/seo` · `apps/publishing` | AI Generator; DataForSEO і SEO QA; нові статті на живих сайтах |
| `apps/cms` · `apps/visualeditor` · `apps/aieditor` | Content, Visual Editor, AI Editor |
| `apps/linkplacement` · `apps/interlinking` · `apps/redirects` | Зовнішні посилання, внутрішні посилання, редиректи |
| `apps/monitoring` · `apps/traffic` · `apps/indexing` | Аптайм і SSL; трафік з логів Caddy; індекс Google |
| `apps/crawlers` | Crawler Access: правила, джерела, шаблони відповідей, A/B |
| `apps/notifications` · `apps/costs` | Сповіщення; витрати й бюджети |

```
apps/            Django-застосунки (apps/builder/site_templates/ — шаблони сайтів)
config/          налаштування, Celery, URL
frontend/        React SPA (Vite, Mantine)
tests/  e2e/     pytest і Playwright
deploy/          Caddyfile, renderer, CI-скрипти, ansible/ (роль site_node для нод сайтів)
docs/            документація модулів; docs/brand/ — обої й інша графіка
deploy.sh        розгортання одним скриптом
```

</details>

## Стан і обмеження

> [!CAUTION]
> Не все перевірено на реальних акаунтах і в реальному масштабі.
>
> - **Реєстратори й хостинги:** Namecheap, Dynadot, Vultr і DigitalOcean написані за документацією API. Пул проксі
>   для Web Archive на реальних проксі не перевірявся.
> - **Мережа:** на проді один сервер сайтів і один акаунт Cloudflare, тож розподіл і автоперенос наживо не
>   перевірені.
> - **Масштаб 20 000 сайтів** перевірено лише на синтетиці.
> - **Бекапи:** копія поза хостом (restic) готова в коді, але працює лише з репозиторієм і паролем у `.env`
>   ([`docs/TODO.md`](docs/TODO.md), п. 2).
> - **Hreflang-копії** перевірено тестами й справжнім Caddy, на живій парі сайтів — ще ні.
> - **CI/CD:** прод збирає образ сам, а не тягне перевірений з реєстру, бо реєстр із сервера недоступний.
> - **AI-редактори:** Visual Editor з асистентом і переклад зверстаних сторінок перевірено лише на fake-провайдері.
>
> Повний перелік — [`docs/TODO.md`](docs/TODO.md).

<div align="center">
<br />
<sub>PBNify · внутрішня платформа · Django + React</sub>
</div>
