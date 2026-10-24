<div align="center">

<img src="frontend/public/brand/icon-512.png" alt="PBNify" width="120" />

# PBNify

### Від домену у вашому акаунті до живого, захищеного й моніторованого сайту — одним кліком

Домени · DNS · сервери · відновлення з Wayback · AI-сайти з SEO · деплой · HTTPS · моніторинг · сповіщення —
в одній консолі оператора.

<br />

[**Можливості**](#-можливості) ·
[**Архітектура**](#-архітектура) ·
[**Продуктивність**](#-продуктивність-і-масштаб) ·
[**Швидкий старт**](#-швидкий-старт) ·
[**Продакшн**](#-продакшн) ·
[**Документація**](#-документація)

<br />

<img src="https://skillicons.dev/icons?i=py,django,react,ts,vite,postgres,redis,docker,ansible,cloudflare,debian,linux&perline=12" alt="Технології" />

<br /><br />

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![Django](https://img.shields.io/badge/Django-5.2-092E20?logo=django&logoColor=white)
![DRF](https://img.shields.io/badge/DRF-3.18-A30000?logo=django&logoColor=white)
![Celery](https://img.shields.io/badge/Celery-5.6-37814A?logo=celery&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7.4-DC382D?logo=redis&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5.6-3178C6?logo=typescript&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-6-646CFF?logo=vite&logoColor=white)
![Mantine](https://img.shields.io/badge/Mantine-8-339AF0?logo=mantine&logoColor=white)
<br />
![Caddy](https://img.shields.io/badge/Caddy-2.11-1F88C0?logo=caddy&logoColor=white)
![Cloudflare](https://img.shields.io/badge/Cloudflare-DNS%20%7C%20Tunnel-F38020?logo=cloudflare&logoColor=white)
![Ansible](https://img.shields.io/badge/Ansible-core-EE0000?logo=ansible&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![Claude](https://img.shields.io/badge/Claude-API-D97757?logo=anthropic&logoColor=white)
![uv](https://img.shields.io/badge/uv-package%20manager-DE5FE9?logo=astral&logoColor=white)
![Ruff](https://img.shields.io/badge/Ruff-lint%20%2B%20format-D7FF64?logo=ruff&logoColor=black)
![Tests](https://img.shields.io/badge/pytest-655%20passed-0A9EDC?logo=pytest&logoColor=white)
![OWASP](https://img.shields.io/badge/OWASP-Top%2010%20audited-000000?logo=owasp&logoColor=white)
![Scale](https://img.shields.io/badge/перевірено-20%20000%20сайтів-2EA44F)

</div>

---

> [!NOTE]
> PBNify — внутрішня платформа. Платні операції (купівля доменів і серверів) за замовчуванням **вимкнені**:
> щоб вони працювали, потрібні глобальний прапорець, прапорець у провайдера і підтвердження оператора.

## 📑 Зміст

<table>
<tr><td valign="top">

- [Що це](#-що-це)
- [Можливості](#-можливості)
- [Архітектура](#-архітектура)
- [Як запускається сайт](#-як-запускається-сайт)
- [AI Generator і SEO](#-ai-generator-і-seo)
- [Notification Center](#-notification-center)
- [Infrastructure Cost Center](#-infrastructure-cost-center)
- [Content Manager](#-content-manager)

</td><td valign="top">

- [Модулі](#-модулі)
- [Провайдери](#-провайдери)
- [Ролі й доступ](#-ролі-й-доступ)
- [Продуктивність і масштаб](#-продуктивність-і-масштаб)
- [Безпека](#-безпека)

</td><td valign="top">

- [Швидкий старт](#-швидкий-старт)
- [Продакшн](#-продакшн)
- [Конфігурація](#-конфігурація)
- [Тести й якість](#-тести-й-якість)
- [CI/CD (Forgejo)](#-cicd-forgejo)
- [Документація](#-документація)
- [Структура репозиторію](#-структура-репозиторію)
- [Стан і обмеження](#-стан-і-обмеження)

</td></tr>
</table>

---

## 💡 Що це

PBNify бере домен, яким ви вже володієте, і доводить його до живого сайту. Він відновлює контент з Web Archive
або генерує сайт через Claude з SEO-оптимізацією, створює DNS-зону й ставить сайт на власний чи орендований
сервер. Далі видає HTTPS, стежить за аптаймом і сповіщає людей, яких це стосується.

Кожен крок — ідемпотентна задача з повтором. Оператор бачить усе в одній консолі, а небезпечні й платні дії
вимагають явного підтвердження.

<div align="center">

| 🐍 Python | ⚛️ TypeScript | 🧩 Django-застосунки | ✅ Тести | 📈 Перевірено на |
|:---:|:---:|:---:|:---:|:---:|
| **32 тис.** рядків | **20 тис.** рядків | **20** | **655** | **20 000** сайтів |

</div>

## ✨ Можливості

<table>
<tr><th colspan="2" align="left">🌐 Сайти й інфраструктура</th></tr>
<tr><td width="230"><b>Домени й сайти в одній вкладці</b></td><td>Масове додавання доменів, «New site» з новим або наявним доменом, фільтри, масові Launch / Redeploy / Delete, «вибрати всі за фільтром» через усі сторінки, CSV-експорт</td></tr>
<tr><td><b>Теги</b></td><td>Мітки на доменах і їхніх сайтах (ніша, мова, клієнт): масово додати чи зняти, фільтр «будь-який із тегів» або «без тегів», клік по тегу в рядку фільтрує. Оператор бачить лише теги на своїх доменах і створені ним; перейменування, колір і видалення — в адміна, із записом в аудит</td></tr>
<tr><td><b>Launch одним кліком</b></td><td>Перевірка власності в реєстратора → DNS-зона й NS → розміщення на сервері → збірка → rsync-деплой → атомарне перемикання релізу → HTTPS-перевірка</td></tr>
<tr><td><b>Розміщення з поясненням</b></td><td>Автовибір сервера й DNS за правилами (ліміти сайтів на /24, ASN і провайдера, найменший спільний слід) з поясненням «чому»; ручний вибір із попередженнями</td></tr>
<tr><td><b>Сервери</b></td><td>VPS у провайдера або власна машина (Proxmox LXC тощо), «Test connection», Ansible-налаштування й незалежний аудит, знімок ресурсів, файловий менеджер з редактором і diff</td></tr>
<tr><td><b>Cloudflare Tunnel</b></td><td>Сайти за NAT без жодного відкритого вхідного порту (лише SSH)</td></tr>
<tr><td><b>Повне видалення</b></td><td>Сайт, DNS-зона, NS назад до реєстратора, сервер у провайдера, доступ платформи на власній машині — однією кнопкою</td></tr>

<tr><th colspan="2" align="left">📝 Контент</th></tr>
<tr><td><b>Відновлення з Wayback</b></td><td>Аналіз CDX, автовибір знімка з відсіюванням паркінгу, спаму й інших власників, композитний знімок без змішування епох, докачка, звіт якості й ручне рев'ю</td></tr>
<tr><td><b>Чистка спадщини</b></td><td>Прибирає трекери, рекламу, форми, сторонні скрипти, рештки archive.org; сканер шкідливого коду й SEO-спаму; режим «без JavaScript»</td></tr>
<tr><td><b>AI Generator</b></td><td>Claude дає план, тексти й дизайн-специфікацію у вигляді типізованих даних, а HTML будує платформа з шаблонів. Кілька мов із hreflang, ревізії, часткова регенерація, preview → затвердження релізу, бюджет і ledger токенів, промпти з версіями</td></tr>
<tr><td><b>SEO</b></td><td>Ключові слова сторінки, топ-10 конкурентів (DataForSEO), TF-IDF з діапазонами, структура H1–H4, FAQ з People Also Ask, SEO QA й технічний SEO кожного білду</td></tr>
<tr><td><b>Publishing</b></td><td>Живі сайти ростуть: N статей на місяць у дати з розкидом і випадковий час (без спільного ритму між сайтами). Теми — дешево з підказок Google (один запит DataForSEO ≈ $0.002 на десяток тем) або від Claude; стаття під ключ із питаннями з People also ask і 2–4 внутрішніми посиланнями, перевірена до публікації. Сторінка поста — з власної сторінки сайту (той самий head, шапка, підвал, стилі), розділ статей із пагінацією, найновіші на головній, посилання в меню, sitemap, Article JSON-LD. Рев'ю за бажанням, бюджет на сайт</td></tr>
<tr><td><b>Link Placement</b></td><td>Dofollow-посилання на акцептори: на головній, наявній або новій сторінці у стилі сайту. Preview «до/після» і diff, approve точної ревізії, деплой, щоденна перевірка живого HTML</td></tr>

<tr><th colspan="2" align="left">🛰️ Нагляд</th></tr>
<tr><td><b>Індексація</b></td><td>Скільки сторінок кожного живого сайту є в індексі Google: сторінки живого релізу проти <code>site:</code> через DataForSEO. Історія, перша й остання поява кожної сторінки в індексі, адреси, які Google тримає, хоча на сайті їх немає. Розклад запусків задає адмін. Алерти: сайт випав з індексу, сайт не проіндексований після запуску, індекс упав удвічі</td></tr>
<tr><td><b>Трафік</b></td><td>Люди й боти на кожному сайті з логів Caddy, без лічильника на сайті: перегляди, відвідувачі на день, Googlebot, Bing та інші боти, топ сторінок і джерел, 404. Рахує сам сервер раз на годину (один SSH на сервер), курсор лога — в одній транзакції з цифрами. Сигнали: Googlebot перестав заходити, трафік упав до нуля, сплеск 404 (<code>docs/TRAFFIC.md</code>)</td></tr>
<tr><td><b>Моніторинг</b></td><td>Щогодинні HTTPS-перевірки, аптайм і час відповіді, строк SSL, ресурси серверів, групування алертів (впав увесь сервер — один алерт), строки доменів</td></tr>
<tr><td><b>Notification Center</b></td><td>Дзвіночок, Telegram, email. Правила кожної людини, дедуплікація, recovery, тихі години, денний дайджест, ескалація непідтверджених Critical, retry з backoff і dead letter</td></tr>
<tr><td><b>Crawler Access</b></td><td>Реєстр User-Agent за категоріями, дії Allow / Log Only / 403–503, A/B-експерименти з метриками з логів Caddy, поступовий rollout з автоматичним відкатом</td></tr>
<tr><td><b>Дашборд</b></td><td>Період 7/30/90 днів, KPI з порівнянням, графіки по днях, «Needs attention», стан безпеки</td></tr>
<tr><td><b>Jobs & Logs</b></td><td>Кожна дія — задача з кроками, логом і повтором кроку; історія зберігається 180 днів (остання задача кожного типу — завжди)</td></tr>

<tr><th colspan="2" align="left">💸 Гроші й команда</th></tr>
<tr><td><b>Гроші під контролем</b></td><td>Платні операції вимкнені за замовчуванням, місячні бюджети на домени, сервери, Claude і DataForSEO, кожна витрата записана один раз</td></tr>
<tr><td><b>Costs</b></td><td>Усі витрати в одному місці: сервери, домени, проксі, Claude і DataForSEO. Місячна сума, вартість живого сайту, розподіл по проєктах і сайтах, прогноз на 12 місяців, бюджети на кожен вид витрат; усі сервери й домени з цінами (нараховане й тарифи — з API Vultr і DigitalOcean)</td></tr>
<tr><td><b>Проєкти й ролі</b></td><td>Адмін і оператор; оператор бачить лише свої й спільні проєкти; запрошення за одноразовим посиланням; обов'язкова 2FA</td></tr>
<tr><td><b>Облікові записи</b></td><td>Зміна власного пароля (з поточним; інші сесії завершуються). Хто не може увійти — одноразове посилання від адміна на 24 год, за потреби зі скиданням 2FA (загублений телефон); посилання не входить саме, тож без 2FA нічого не відкриває. Вимкнути людину або видалити назовсім: її проєкти переходять адміну чи обраній людині, історія дій лишається під її ім'ям</td></tr>
<tr><td><b>CSV на кожній сторінці</b></td><td>UTF-8 з BOM, захист від формул; пагіновані списки експортує сервер із поточними фільтрами</td></tr>
</table>

## 🏗 Архітектура

```mermaid
flowchart LR
    Operator((Оператор)) -->|HTTPS + 2FA| Proxy[Caddy<br/>TLS · 80/443]
    Proxy --> SPA[React SPA<br/>Mantine · TanStack Query]
    SPA -->|REST /api| Django[Django + DRF<br/>gunicorn 6×4<br/>без приватних SSH-ключів]
    Django --> PG[(PostgreSQL 16)]
    Django -->|черги · кеш · ліміти| Redis[(Redis)]
    Redis --> Workers[Celery workers<br/>provisioning · deploy · wayback<br/>generation · monitoring · notifications]
    Beat[Celery beat] --> Redis
    Workers -->|API| Registrars[Реєстратори<br/>Hostinger · Namecheap · Dynadot]
    Workers -->|API| CF[Cloudflare<br/>DNS · Tunnel]
    Workers -->|API| Hosting[Хостинг<br/>Vultr · DigitalOcean]
    Workers -->|CDX + raw| WA[(Web Archive)]
    Workers -->|Messages · Batches| Claude[Claude API]
    Workers -->|SERP| D4S[DataForSEO]
    Workers -->|Bot API · SMTP| Notify[Telegram · Email]
    Django -->|SSH-робота, чекає відповіді| Workers
    Workers -->|Ansible · SSH · rsync<br/>deploy key · admin key| Nodes[Ноди сайтів<br/>Caddy · nftables · fail2ban<br/>cloudflared]
    Visitors((Відвідувачі)) -->|HTTPS| CF -->|tunnel або A/AAAA| Nodes
```

<details>
<summary><b>Черги й воркери</b></summary>

<br />

| Черга | Воркер | Паралельно | Що робить | SSH-ключі |
|---|---|:---:|---|---|
| `default`, `provisioning` | `worker-provisioning` | 4 | Launch, підготовка й аудит серверів, видалення, Collect stats | deploy + admin |
| `deploy` | `worker-deploy` | 4 | Збірка й rsync, активація релізів, Crawler Access, файловий менеджер | deploy |
| `generation` | `worker-generation` | 4 | AI Generator, SEO-аналіз | — |
| `wayback` | `worker-wayback` | 2 | CDX, завантаження й постобробка архівів | — |
| `monitoring` | `worker-monitoring` | 8 | Щогодинні перевірки, перевірка Link Placement | — |
| `notifications` | `worker-notifications` | 4 | Розсилка Telegram/email, retry, дайджест, ескалація | — |

Окремі воркери потрібні, щоб масова генерація не голодила моніторинг, а недоступний Telegram не тримав деплой.
Консоль (`web`) бачить лише публічні половини ключів: усе, що ходить на сервери по SSH, вона доручає воркеру й
чекає відповіді (`apps/core/remote.py`).

</details>

## 🚀 Як запускається сайт

```mermaid
flowchart LR
    V[validate<br/>контент + власність] --> R[register_domain<br/>пропуск, якщо вже наш]
    R --> Z[setup_dns_zone<br/>зона · NS · HTTPS]
    Z --> A[assign_server<br/>найменш завантажений]
    A --> P[prepare_server<br/>Ansible + аудит]
    P --> D[dns_records<br/>A/AAAA або tunnel CNAME]
    D --> B[build_and_upload<br/>rsync-реліз]
    B --> X[activate<br/>атомарне перемикання · Caddy]
    X --> H[health<br/>HTTPS 200 · SSL]
```

Кожен крок — окремий `JobStep` з лічильником спроб. Падіння одного кроку не губить попередні, а повторний Launch
продовжує з місця зупинки. Тимчасові збої (сервер ще завантажується, сертифікат ще не виданий) переходять у
`waiting` і повторюються самі.

## 🤖 AI Generator і SEO

```mermaid
flowchart LR
    S[Spec<br/>тема · мови · бюджет] --> BP[Blueprint<br/>план сторінок]
    BP -->|рев'ю| SEO[SEO<br/>ключі · конкуренти · TF-IDF]
    SEO -->|рев'ю структури| G[Сторінки<br/>Claude → JSON-блоки]
    G --> QA[QA<br/>схема · SEO · технічний SEO]
    QA --> PV[Preview<br/>правки · ревізії · diff]
    PV -->|approve релізу| L[launch_site / redeploy_site]
```

- **Claude ніколи не віддає HTML чи shell.** Відповідь — JSON за схемою, HTML рендерить платформа з шаблонів
  `site_templates/ai-editorial/` з екрануванням.
- Ревізії незмінні. Approve прив'язаний до хешу ревізії, тож затверджено саме те, що буде опубліковано.
- Від 40 сторінок генерація йде через Message Batches (удвічі дешевше). Є бюджет на запуск, пауза при
  вичерпанні, ledger токенів і вартості.
- Промпти мають версії з тестом, публікацією, відкатом і аудитом (`/ai-prompts`).
- **Мову можна додати до вже створеного сайту** (Content → ⋯ → Add a language). Спершу показується оцінка
  вартості, потім Claude перекладає всі сторінки, меню, метадані, alt-тексти й підписи зображень. Сторінки
  основної мови не змінюються. Нові проходять QA і погодження, а з наступним релізом сайт отримує `/<lang>/`,
  перемикач мов, hreflang і sitemap.

## 🔔 Notification Center

```mermaid
flowchart LR
    M[Модуль<br/>emit · resolve] -->|та сама транзакція| E[(NotificationEvent<br/>outbox)]
    E -->|on commit · sweep| F[Fan-out<br/>одержувачі · правила]
    F --> B[🔔 Дзвіночок]
    F --> T[Telegram]
    F --> EM[Email]
    T & EM -.->|помилка| RT[Retry з backoff<br/>→ dead letter]
```

- **Підключені модулі:** моніторинг серверів, SSL, домени, індексація, деплой, AI Generator, Wayback, Link Placement,
  Celery jobs і білінг.
- **Без спаму:** задача, що падає на кожному retry, — це одне сповіщення. Масова аварія 2000 сайтів згортається
  в 100 подій «сервер лежить». Recovery закриває інцидент.
- **Не ламає бізнес-логіку:** подія пишеться в транзакції операції, розсилка йде в окремій черзі. Недоступний
  канал ніколи не валить задачу.

Детально: [`docs/NOTIFICATIONS.md`](docs/NOTIFICATIONS.md)

## 💰 Infrastructure Cost Center

Сторінка **Costs** розділяє гроші двох видів:

| | Що це | Звідки |
|---|---|---|
| **Регулярні рахунки** | сервери й проксі щомісяця, домени щороку | ціни серверів з API Vultr і DigitalOcean (або вручну), ціни продовження доменів з API реєстраторів, вартість проксі на сторінці Providers |
| **Витрати** | купівля домену, замовлення сервера, кожен виклик Claude і DataForSEO | реєстр `Charge`: кожна платна дія пише рядок один раз (ключ ідемпотентності), із сайтом і проєктом |

```mermaid
flowchart LR
    P[Покупка домену] & S[Новий сервер] & C[Виклик Claude] & D[Виклик DataForSEO] -->|charge| L[(Charge)]
    L --> B[Бюджети<br/>domains · servers · claude · dataforseo]
    L --> O[Overview · Usage · Dashboard]
    R[Регулярні рахунки<br/>сервери · домени · проксі] --> O
```

- **Overview.** Місячна сума = регулярні рахунки + API в темпі останніх 30 днів. Вартість живого сайту, розподіл
  по проєктах (сервер ділиться між своїми сайтами порівну, проксі й сервери без сайтів — спільні), прогноз на
  12 місяців, витрати по місяцях, блок «API and generation» (на що пішли гроші й які сайти найдорожчі).
- **Domains: Health & Renewal.** Термін, автопродовження, ціна і стан у реєстрі (RDAP, щодня й кнопкою **Check health**):
  hold, redemption, pending delete, делегування не на нашу DNS-зону, немає transfer lock, розбіжність дати з реєстратором.
  Критичне — інцидент `domains.at_risk` до одужання. **Продовження** одного чи вибраних доменів на 1–5 років і **автопродовження**
  в реєстраторі, де це вміє його API (Namecheap: продовження; Dynadot: обидва; Hostinger: лише в hPanel). Продовження платне:
  `PAID_OPERATIONS_ENABLED`, перемикач реєстратора, бюджет `domains`, запис витрати. Алерт про закінчення терміну — лише для
  доменів з вимкненим автопродовженням (`Domain.lapsing`, одне правило для Costs і моніторингу).
- **Usage.** Будь-який місяць: кожен сайт із сумами по бюджетах, на що саме витрачено; експорт у CSV.
- **Бюджети.** Місячна стеля на кожен вид: домени й сервери — покупку відхилено; Claude — запуски стають на
  паузу; DataForSEO — дослідження зупиняється перед наступним платним викликом. Перевищення надсилає
  `billing.budget_exceeded`.
- Вартість Claude рахується з токенів і таблиці цін (`AIGEN_MODEL_PRICES_JSON`), позначена як оцінка;
  DataForSEO повертає ціну кожного виклику сам.

## ✍️ Content Manager

Один редактор для відновлених (Wayback) і AI-сайтів: **Sites → Content** або кнопка **Content** на сторінці сайту.

| | Wayback | AI Generator |
|---|---|---|
| Сторінки | HTML-файли відновленого архіву | сторінки генерації (усі мови) |
| Що редагується | текстова область сторінки, `<title>`, meta description | блоки сторінки, title, meta description, summary |
| Редактор | візуальний (заголовки, списки, таблиці, зображення, посилання…) і HTML | візуальний, у словнику блоків: заголовки, абзаци, списки, цитати, FAQ, callout, CTA |
| Збереження | чернетка: ревізія в базі, архів на диску не змінюється | наступна ревізія сторінки (автор — оператор), QA перевіряє її |
| Публікація | редеплой сайту; правки накладаються на кожну збірку | погодження сторінок → реліз → погодження релізу → деплой |
| Хто публікує | адміни й право `cms.publish_content` | ті, хто погоджує AI-контент |

- **Прев'ю** показує сайт зі збереженими чернетками. **Історія** дає порівняння будь-якої ревізії з поточною і відновлення ревізії.
  Для Wayback є ще «скинути чернетку» і «повернути сторінку як відновлено».
- **Без слідів на сайтах.** Незмінені блоки тексту лишаються байт у байт, змінюються лише відредаговані. Маркерів редактора й
  платформи на сторінках немає. Блоки, яких редактор не показує (скрипти, вбудовування), лишаються на місці. Деталі:
  [`docs/SECURITY_AUDIT.md`](docs/SECURITY_AUDIT.md).
- **Повторне відновлення архіву правку не стирає.** Якщо текстова область сторінки переїхала, деплой зупиняється з поясненням,
  а не пише правку не туди.
- Код: `apps/cms` (джерела контенту, ревізії, злиття, накладання на збірку), `apps/builder/sanitize.py`, `frontend/src/pages/content`.

## 🧩 Модулі

| Модуль | Відповідальність |
|---|---|
| `apps/api` | REST API для SPA, дашборд, прев'ю в пісочниці, огляд сайту, перевірка провайдерів |
| `apps/core` | Задачі й кроки, віддалені виклики у воркер із потрібним ключем, аудит, бюджети, шифрування секретів, ліміти зовнішніх API, 2FA, блокування входу, IP-allowlist |
| `apps/projects` | Проєкти, спільний доступ, правила видимості для кожного queryset API (`access.py`) |
| `apps/domains` | Домени, адаптери реєстраторів, перевірка власності, повернення NS, щоденна синхронізація строків і цін |
| `apps/dns` | DNS-провайдери: зони, записи, Always Use HTTPS, Cloudflare Tunnel, live-перевірка через DoH |
| `apps/infra` | Сервери, хостинг-адаптери, розміщення, Ansible, аудит безпеки, ресурси, файловий менеджер, білінг |
| `apps/deploy` | Збірка й rsync-деплой, релізи й відкат, конфіг Caddy з CSP, health-check |
| `apps/pipeline` | Пайплайни Launch, переїзд на інший сервер чи DNS, підготовка сервера, масові дії |
| `apps/wayback` | CDX-індекс, вибір знімка й епох, завантажувач, постобробка, санітизація, сканер, оцінка якості |
| `apps/sites` · `apps/builder` | Сайти, бренд-профілі, шаблони; статичний білдер (Jinja), i18n, Look |
| `apps/ai` · `apps/aigen` | Акаунт Claude; AI Generator: spec, run, blueprint, сторінки, ревізії, релізи, медіа, промпти, ledger |
| `apps/seo` | DataForSEO, кеш SERP і сторінок конкурентів, TF-IDF, SEO QA, технічний SEO |
| `apps/cms` | Content Manager: один редактор для Wayback і AI-сторінок, ревізії, злиття зі збереженням байтів, накладання на збірку |
| `apps/linkplacement` | Link Placement Manager: акцептори, анкор-плани, розміщення, ревізії, overlay на збірку, перевірки |
| `apps/crawlers` | Crawler Access: правила, мережеві джерела, шаблони відповідей, A/B, rollout |
| `apps/publishing` | Publishing: план нових статей на живих сайтах, теми з підказок Google (related, People also ask) або від Claude, статті через Claude з перевірками, пости зі сторінки самого сайту (overlay на кожну збірку), розділ статей, блок на головній, меню, sitemap, публікація за датою через redeploy |
| `apps/indexing` | Індексація: перевірки `site:` через DataForSEO, сторінки в індексі, розклад запусків (`IndexingSettings`), алерти |
| `apps/monitoring` | Аптайм, SSL, ресурси серверів, алерти, денні агрегати; автоперенос сайтів з мертвого сервера (`apps/infra/failover.py`, Servers → Placement rules, вимкнено за замовчуванням) |
| `apps/traffic` | Трафік: агент на ноді (stdlib, надсилається з кожним збором), збір по серверу, денні підсумки, звіти, сигнали й сповіщення |
| `apps/notifications` | Notification Center: події, правила, канали, доставлення |
| `apps/costs` | Реєстр витрат (`Charge`: кожна покупка й кожен платний виклик API) і бюджети; регулярні рахунки серверів, доменів і проксі; огляд, вкладка Usage, прогноз |
| `apps/editorial` | Перевірені зовнішні джерела й партнери для редакційних посилань |
| `frontend/` | SPA (Vite, Mantine): Dashboard, Sites, Monitoring, Crawler Access, Link Placement, Servers, Providers, Jobs, Notifications, Costs, AI prompts, Settings |
| `ansible/roles/site_node` | Нода: оновлення, nftables (SSH з лімітом на адресу, платформа без ліміту), fail2ban, SSH лише ключі й лише для своїх користувачів, без SHA-1/CBC, заблокований пароль root, автооновлення (і Caddy, cloudflared) з нічним перезавантаженням, синхронізація часу, обмежений журнал, Caddy, deploy-користувач, cloudflared |

<details>
<summary><b>Crawler Access — детально</b></summary>

<br />

Єдиний реєстр User-Agent за категоріями. Дії: Allow / Log Only / 403 / 404 / 410 / 429 / 500 / 503, з
перевизначенням для окремого сайту.

- **Генерація правил Caddy.** Пошукові системи ніколи не отримують відповідь замість сайту.
- **Застосування з автовідкатом:** `caddy validate` → health-check (як відвідувач і як пошукова система) →
  перевірка відповідей (статус і сторінка шаблону байт у байт) → автоматичний відкат при збої.
- **Поступовий rollout:** спершу один сервер, потім хвилями.
- **A/B-експерименти:** відтворюваний розподіл за seed, метрики з access-логів Caddy (запити, статуси, P50/P95,
  CPU/RAM, хибні блокування, повтори, показ шаблонів), журнал змін.
- **Network Sources** (`sources.py`): тестові IPv4/IPv6/CIDR, групи, імпорт і експорт CSV. Самі нічого не
  блокують — лише обмежують контрольований A/B-тест і живлять симулятор.
- **Response Templates** (`templates.py`): HTML/CSS-сторінки для статусів із власними заголовками, незмінні версії
  й rollback. Тіло вбудовується в сніпет сайту, тож валідація, відкат і rollout ті самі.

</details>

<details>
<summary><b>Link Placement — детально</b></summary>

<br />

- **Акцептори:** каталог веде адмін; оператор бачить активні й дозволені.
- **Що робить Claude:** повертає лише дані — блок із 2–4 речень або типізовані блоки нової сторінки. HTML будує й
  екранує платформа. Посилання — звичайне dofollow, без `rel` і без позначки.
- **Ревізія — незмінна специфікація зміни, а не файл.** `overlay.py` накладає її на кожну збірку донора, тож
  будь-який наступний деплой її зберігає.
- **Мінімальні правки:** точкова вставка у вихідний HTML (`dom.py`), решта сторінки — байт у байт. Нова сторінка
  будується з внутрішньої сторінки самого сайту (його CSS, header, footer) і отримує запис у sitemap.
- **Шлях:** Prepare → Preview (до/після) і diff → Approve точної ревізії → Deploy адміном → перевірка живого HTML.
  Є Rollback і щоденна повторна перевірка.
- **Дублікати** розміщуються лише з підтвердженням оператора, яке записується в аудит. CSV-імпорт у план
  перевіряє кожен рядок наперед.

</details>

## 🔌 Провайдери

| Тип | Провайдер | Стан |
|---|---|---|
| Реєстратор | **Hostinger** | ✅ перевірено на реальному акаунті (власні домени, NS; купівля — у hPanel) |
| Реєстратор | **Namecheap**, **Dynadot** | 🧪 написано за документацією API, на реальних акаунтах не перевірялось |
| DNS | **Cloudflare** | ✅ перевірено: зона, NS, Tunnel, Always Use HTTPS |
| Хостинг | **Власний сервер** (будь-яка машина з SSH) | ✅ перевірено на Proxmox LXC (Debian 12) |
| Хостинг | **Vultr**, **DigitalOcean** | 🧪 за документацією API, включно з білінгом |
| AI | **Claude** (Anthropic) | ✅ SDK, structured output, Batches, prompt caching |
| SEO | **DataForSEO** | ✅ SERP, People Also Ask, частотність Google Ads |
| Сповіщення | **Telegram Bot API**, **SMTP** | ✅ |
| Проксі | **HTTP**, **HTTPS**, **SOCKS5** | 🧪 вихідні запити до Web Archive; на реальних проксі ще не перевірялось |
| Усі типи | **fake** | для розробки й тестів, без платних викликів |

Ключі вводяться на сторінці Providers і зберігаються зашифрованими (Fernet). Кнопка **Check** перевіряє доступ і
показує, яких прав бракує токену.

**Проксі для Web Archive.** archive.org обмежує запити з однієї IP (~1/с), і завантаження — основна частина часу
відновлення. Кожен активний проксі з призначенням «Web Archive» — окрема адреса зі своїм лімітом
(`requests_per_minute`, 60 за замовчуванням), тож N проксі дають приблизно N× швидкість. Щойно є хоч один такий
проксі, власна IP платформи для archive.org не використовується. Запити чергуються між проксі; проксі, що отримав
429 або не відповів, відпочиває сам, решта працює далі. **Check** робить CDX-запит через проксі й показує вихідну
IP; якщо вона збігається з `PLATFORM_PUBLIC_IP`, перевірка не проходить.

## 👥 Ролі й доступ

| | Адмін | Оператор |
|---|:---:|:---:|
| Сайти, домени, задачі, моніторинг | усі | своїх і спільних проєктів |
| Сервери, провайдери, Costs, Crawler Access | ✅ | — |
| AI prompts, налаштування, канали сповіщень | ✅ | — |
| Approve AI-релізу, деплой Link Placement | ✅ | за правом |
| Власні сповіщення й налаштування | ✅ | ✅ |

Кожен маршрут API має задане правило доступу: `tests/test_isolation.py` перевіряє, що чуже недосяжне, а новий
маршрут без правила валить тести.

## 📈 Продуктивність і масштаб

Виміряно на ізольованій копії стеку з синтетичними даними: ті самі образи й налаштування, хост 8 vCPU / 7 ГБ RAM.
Навантаження генерувалося справжніми логінами та сумішшю запитів, яку робить SPA.

<table>
<tr><th>Масштаб</th><th>Запитів/с</th><th>p95</th><th>Помилки</th><th>Щогодинна перевірка всіх сайтів</th></tr>
<tr><td>2 000 сайтів, 25 клієнтів</td><td><b>535</b></td><td>101 мс</td><td>0</td><td>~4,5 с запису</td></tr>
<tr><td>20 000 сайтів, 25 клієнтів</td><td><b>372</b></td><td>201 мс</td><td>0</td><td>37 с запису + ~4 хв HTTPS-проб</td></tr>
</table>

<details>
<summary><b>Де межі та що їх визначає</b></summary>

<br />

| Ресурс | Межа на 8 vCPU / 7 ГБ | Примітка |
|---|---|---|
| Згенеровані сайти | **~40–50 тис.** | далі БД перестає вміщатися в пам'ять; сторінки адміна, що агрегують усі сайти, — понад 1 с |
| Wayback-сайти | **~15–20 тис.** | відновлений архів на платформі ≈ 10–100 МБ на сайт; межа — диск |
| Сервери | 25 сайтів на сервер | 20 тис. сайтів — це 800 серверів |
| Користувачі консолі | не обмежені | відкрита консоль ≈ 0,1 запиту/с; сторінка Jobs ≈ 0,4 |
| Запуски сайтів | **~250–300 на годину** | ліміти API спільні на тип провайдера (див. нижче) |

> [!IMPORTANT]
> Ліміти зовнішніх API (`RATE_LIMIT_*`) діють на **тип** провайдера, а не на акаунт: реєстратори 20/хв, DNS 60/хв,
> хостинг 30/хв на всі акаунти разом. Додатковий акаунт Cloudflare чи Namecheap не пришвидшує запуски.

**Що зроблено для масштабу:**
- Моніторинг фільтрує, сортує й пагінує на сервері.
- Дашборд кешується на 20 с.
- Записи щогодинної перевірки групуються в транзакції по 200 сайтів.
- Лічильник дзвіночка читає частковий індекс.
- Історія задач чиститься.
- Gunicorn — 6 процесів × 4 потоки.

Для 20 тис. сайтів вистачає 7 ГБ RAM (~3,5–4 ГБ у роботі). Для запасу варто дати 12–16 ГБ і підняти
`shared_buffers` у Postgres.

</details>

## 🔒 Безпека

<details open>
<summary><b>Відвідувачі сайтів</b></summary>

- Content-Security-Policy «лише власні файли» на кожному сайті: нічого не вантажиться з інших доменів і нікуди не
  відправляється, форми нікуди не постять, без плагінів і чужих фреймів. Плюс X-Frame-Options, Permissions-Policy, COOP.
- Dot-файли, дампи, бекапи, конфіги, ключі й архіви не потрапляють у реліз і не віддаються Caddy.
- Сканер відновлених сайтів шукає обфускований і packed `eval`, закодовані payload-и, майнери, редиректи на чужі
  сайти й приховані блоки спам-посилань. Будь-яка знахідка вимагає ручної перевірки перед Launch. ClamAV
  підключається, якщо встановлений.
- Режим «Remove all JavaScript» → `script-src 'none'`; звіт про застарілі бібліотеки.

</details>

<details>
<summary><b>Сервери</b></summary>

- nftables (вхідне — лише SSH і веб; з тунелем — лише SSH; SSH з лімітом на кожну адресу, платформа без ліміту), fail2ban (платформу не банить), SSH тільки ключі, тільки адмін-логін і deploy (`AllowUsers`), без пересилання портів і слабких алгоритмів, пароль root заблокований, автооновлення безпеки й Caddy/cloudflared з перезавантаженням о 04:30 за потреби, NTP, журнал до 500 МБ.
- Аудит після налаштування і щодня (beat `servers-security-audit`): кожен пункт вище, відкриті порти фаєрвола, адмін-API Caddy лише на localhost, оновлення, що довго чекає перезавантаження; сторонні SSH-ключі показуються. Провал — інцидент `monitoring.server_insecure`.
- Ключ платформи працює лише з адреси платформи (`from=…,restrict`); незалежний аудит після кожного налаштування.
- Два ключі: **deploy** (користувач `deploy`) і **admin** (root/sudo, лише на `worker-provisioning`). Консоль
  приватних ключів не має. Ключі хостів перевіряються (trust on first use), а при видаленні сервера забуваються.

</details>

<details>
<summary><b>Платформа</b></summary>

- 2FA (TOTP), обов'язкова в продакшні, у тому числі для кожного адмінського ендпоінта; блокування після 5 невдалих входів; кожен вхід, невдала спроба й блокування — в аудиті. Django admin — лише через той самий вхід.
- Консоль має власну CSP без inline-скриптів (`frame-ancestors 'none'`) і Permissions-Policy; вхід і прийняття запрошення захищені від CSRF.
- Сесії на 12 год. Продакшн не стартує з дефолтним `DJANGO_SECRET_KEY`. Консоль доступна лише з IP-allowlist.
- Прев'ю відновлених сайтів відкривається в пісочниці (CSP `sandbox`, opaque origin) за короткоживучими підписаними URL.
- Секрети в БД — Fernet із ротацією ключа (`FIELD_ENCRYPTION_KEY=новий,старий` + `rotate_encryption_key`).
- Сповіщення маскують ключі, токени, паролі й email-адреси; посилання в них ведуть лише всередину консолі.
- Усе, що стає шляхом, аргументом SSH чи конфігом (домени, хости, імена серверів), перевіряється в моделі.
- За проксі клієнт визначається за `X-Forwarded-For` лише від довіреної адреси (`TRUSTED_PROXIES`); увімкнено HSTS.

</details>

## ⚡ Швидкий старт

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
> Фронтенд у режимі розробки: `cd frontend && npm run dev` (http://localhost:5173, проксі `/api`, `/preview`,
> `/admin` на Django :8000).

> [!WARNING]
> У режимі `CELERY_TASK_ALWAYS_EAGER` задачі виконуються всередині `runserver`, тому запускайте його з
> `--noreload`, інакше автоперезавантаження обірве задачу. Відкладені повтори (`waiting`) без Celery самі не
> стартують — натисніть дію ще раз.

<details>
<summary><b>Інші команди</b></summary>

```bash
uv run python manage.py launch_demo my-brand.test             # наскрізний fake-запуск; результат у var/local_nodes/
RATE_LIMIT_ARCHIVE_ORG=60 WAYBACK_CONCURRENCY=3 WAYBACK_MAX_FILES=60 \
uv run python manage.py wayback_trial bam.gov girlshealth.gov # пробне відновлення з archive.org без деплою
uv run python manage.py rotate_encryption_key                 # перешифрувати секрети новим ключем
```

Щоб деплоїти на справжні сервери поза Docker, на машині платформи потрібні `rsync` і `openssh-client`, а також
Ansible-колекції: `uv run ansible-galaxy collection install -r ansible/requirements.yml -p ansible/collections`.

</details>

## 🚢 Продакшн

Усе піднімає один скрипт — `deploy.sh`: на цьому хості чи на іншому, за IP-адресою чи з доменом. Запускати його
можна скільки завгодно разів: секрети в `.env`, SSH-ключі в `secrets/` і всі дані лишаються, образи
перезбираються, сервіси перезапускаються, міграції застосовуються до старту воркерів.

```bash
./deploy.sh                                          # цей хост, https://<його IP>
./deploy.sh --domain pbnify.dev --allow 10.8.0.0/24  # цей хост, https://pbnify.dev
./deploy.sh --host root@203.0.113.5 --domain pbnify.net --allow any   # інший хост по SSH
./deploy.sh --admin boss                             # створити першого адміна (спитає пароль)
./deploy.sh --help                                   # усі опції
```

**Що потрібно на хості:** Docker із плагіном Compose (`--install-docker` поставить його сам, від root), `openssl`,
`ssh-keygen`, `curl`; вільні порти 80 і 443. Для `--host` — SSH-доступ і `rsync` на обох машинах.

<details>
<summary><b>Що робить скрипт і як влаштовано</b></summary>

<br />

1. Перший запуск створює `.env` з новими секретами: ключ Django, ключ шифрування, пароль PostgreSQL.
2. Генерує два SSH-ключі в `secrets/` (deploy і admin), якщо їх ще немає.
3. Записує в `.env` адресу консолі, дозволені мережі й довірений проксі.
4. Збирає образи й запускає сервіси; `migrate` завершується до того, як стартує будь-який воркер.
5. Чекає, поки відповість застосунок і HTTPS через проксі, і друкує підсумок.

| Режим адреси | Сертифікат | Хто може відкрити консоль |
|---|---|---|
| за IP (за замовчуванням) | від власного CA Caddy: браузер один раз попросить йому довіритися | приватні мережі (10/8, 172.16/12, 192.168/16) |
| `--domain` | Let's Encrypt; A-запис має вказувати на хост, порти 80/443 відкриті ззовні | лише те, що задано в `--allow` |

Перед застосунком стоїть Caddy (`deploy/Caddyfile`) — єдиний сервіс із відкритими портами; `web` назовні не
слухає. Django довіряє `X-Forwarded-For` лише від фіксованої адреси Caddy, тож allowlist і блокування входу бачать
справжню адресу клієнта.

**Сервіси Compose:**
- `proxy` (Caddy), `web` (gunicorn), `db`, `redis`, `beat`, `migrate`;
- воркери: `worker-provisioning`, `worker-deploy`, `worker-generation`, `worker-wayback`, `worker-monitoring`,
  `worker-notifications`;
- `backup` — щоденний `pg_dump`, зберігається 14 днів.

**Час** (8 ядер): перший запуск з нуля — близько хвилини, повторний деплой — 30–35 с.

</details>

```bash
docker compose ps                          # стан сервісів
docker compose logs -f web proxy           # логи консолі й проксі
docker compose exec web python manage.py createsuperuser
./deploy.sh                                # оновлення: git pull, потім цей скрипт
```

## 🛠 Конфігурація

Повний перелік — у [`.env.example`](.env.example). Основне:

<details>
<summary><b>Платформа й безпека</b></summary>

| Змінна | Призначення |
|---|---|
| `DJANGO_SECRET_KEY`, `DJANGO_DEBUG`, `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` | Django |
| `DATABASE_URL`, `REDIS_URL`, `POSTGRES_PASSWORD` | PostgreSQL і Redis |
| `FIELD_ENCRYPTION_KEY` | Fernet-ключ секретів у БД; для ротації `новий,старий`, потім `rotate_encryption_key` |
| `ADMIN_IP_ALLOWLIST`, `TRUSTED_PROXIES` | Мережі, з яких доступна консоль; адреса проксі для `X-Forwarded-For` |
| `REQUIRE_2FA`, `SESSION_COOKIE_AGE` | Обов'язкова 2FA; тривалість сесії (12 год) |
| `SECURE_SSL_REDIRECT`, `SECURE_HSTS_SECONDS` | Редирект на HTTPS у Django і HSTS |
| `PAID_OPERATIONS_ENABLED` | Глобальний вимикач платних операцій |
| `SITE_ADDRESS`, `TLS_MODE`, `DEFAULT_SNI`, `CADDY_GLOBAL`, `PBNIFY_SUBNET`, `PBNIFY_PROXY_IP` | Адреса й сертифікат проксі, мережа Compose (заповнює deploy.sh) |

</details>

<details>
<summary><b>Продуктивність</b></summary>

| Змінна | За замовчуванням | Призначення |
|---|:---:|---|
| `WEB_WORKERS`, `WEB_THREADS` | 6, 4 | Процеси й потоки gunicorn |
| `DASHBOARD_CACHE_SECONDS` | 20 | Скільки живе відповідь Dashboard |
| `JOB_RETENTION_DAYS` | 180 | Скільки зберігаються завершені задачі (0 — завжди) |
| `MONITOR_CONCURRENCY`, `COLLECT_CONCURRENCY` | 32, 16 | Паралельні HTTPS-проби й зчитування ресурсів серверів |
| `RATE_LIMIT_*` | | Ліміти зовнішніх API на хвилину (на тип провайдера) |

</details>

<details>
<summary><b>Сервери, деплой, Wayback</b></summary>

| Змінна | Призначення |
|---|---|
| `DEPLOY_SSH_USER`, `DEPLOY_SSH_KEY_PATH`, `DEPLOY_REMOTE_ROOT` | Деплой на ноди (deploy-ключ) |
| `ADMIN_SSH_KEY_PATH` | Admin-ключ (root/sudo); не задано — той самий, що deploy |
| `PLATFORM_PUBLIC_IP`, `PLATFORM_SSH_EXTRA_SOURCES` | Публічна IP платформи; додаткові адреси для ключа на серверах |
| `PBNIFY_DATA_DIR` | Каталог даних (ключі, архіви, збірки) |
| `WAYBACK_*` | Паралельність, ліміти файлів, поріг якості відновлення |
| `WAYBACK_MAX_CONCURRENCY` | Стеля паралельних завантажень одного сайту з проксі: `WAYBACK_CONCURRENCY × проксі` (24) |
| `WAYBACK_WORKERS` | Скільки відновлень іде одночасно (процеси черги `wayback`, 2); має сенс ≈ кількості проксі |

</details>

<details>
<summary><b>AI, SEO, сповіщення</b></summary>

| Змінна | Призначення |
|---|---|
| `AIGEN_PROVIDER` | `claude` або `fake` (CI, тестові стенди); ключ Claude — у Settings, зашифровано |
| `AIGEN_MAX_ACTIVE_RUNS`, `AIGEN_BATCH_MIN_PAGES`, `AIGEN_MODEL_PRICES_JSON` | Паралельні запуски, поріг Batches, ціни моделей |
| `SEO_MAX_KEYWORDS`, `SEO_MAX_COMPETITORS`, `SEO_SERP_CACHE_DAYS` | Обсяг і кеш SEO-аналізу |
| `INDEXING_MAX_DEPTH`, `INDEXING_COST_PER_100`, `INDEXING_GRACE_DAYS` | Індексація: скільки результатів `site:` читати максимум (700), оцінка ціни для бюджету, скільки днів новий сайт може бути без індексу. Розклад і частота перевірок задаються на сторінці Indexing |
| `PLATFORM_URL` | Адреса консолі для посилань у Telegram і email (порожньо — `SITE_ADDRESS`) |
| `TELEGRAM_BOT_TOKEN` | Лише запасний варіант: бот і SMTP задаються в Notifications → Channels |

</details>

<details>
<summary><b>Розробка</b></summary>

| Змінна | Призначення |
|---|---|
| `CELERY_TASK_ALWAYS_EAGER`, `RATE_LIMIT_BACKEND=memory` | Режим розробки без Celery і Redis |

</details>

## ✅ Тести й якість

```bash
uv run pytest                                   # 655 тестів
uv run ruff check . && uv run ruff format --check .
cd frontend && npx tsc --noEmit && npm run build
```

- **Без зовнішніх сервісів:** у тестах їх замінюють fake-адаптери та записані HTTP-відповіді, тож справжні
  archive.org, Cloudflare, реєстратори й Claude тести не викликають.
- **Що покрито:** пайплайни, провайдери, Wayback, AI Generator, SEO, Link Placement, Crawler Access (з реальним
  Caddy 2.8 і 2.11, якщо задано `CADDY_BIN`), сповіщення, безпека й ізоляція доступу для кожного маршруту API.
- **Браузерні e2e-тести:** Playwright, окремо від основного набору — див. [`e2e/conftest.py`](e2e/conftest.py).

## 🔁 CI/CD (Forgejo)

Пайплайн [`.forgejo/workflows/ci.yml`](.forgejo/workflows/ci.yml) запускається на раннері `docker` для кожного
push у `main`, кожного pull request, щоночі та вручну.

1. **Що змінилось** ([`deploy/ci/changed-areas.sh`](deploy/ci/changed-areas.sh)): запускаються лише перевірки тих
   частин, яких торкнулась зміна. Зміна самого пайплайна (`.forgejo/`, `deploy/ci/`), нічний запуск, ручний або
   з `[full ci]` у повідомленні коміту запускають усе.
2. **Перевірки:**
   - Django: ruff, актуальність міграцій, pytest на **PostgreSQL** (як на проді), pip-audit;
   - фронтенд: типи, збірка, `npm audit`;
   - gitleaks по всій історії;
   - shellcheck і actionlint.

   Браузерні e2e-тести на одноразовому стенді йдуть, коли змінились застосунок або фронтенд.
3. **Образ** (лише `main`): збірка, Trivy (виправні HIGH/CRITICAL зупиняють пайплайн), SBOM. Push у реєстр
   Forgejo `git.infrapoint.dev/kly/pbnify:<sha>` і підпис cosign — лише якщо задано їхні секрети.
4. **Деплой** (лише `main` і лише з `FORGEJO_AUTO_DEPLOY=true`): по SSH запускає
   [`deploy/ci/server-deploy.sh`](deploy/ci/server-deploy.sh) у каталозі, з якого працює консоль:
   - відмовляє, якщо там є незакомічені зміни або коміт не з `origin/main`;
   - пересуває `main` лише вперед (fast-forward);
   - знімає дамп БД у `var/predeploy/` (зберігає 5 останніх);
   - запускає `./deploy.sh` і перевіряє `/login` та API через проксі;
   - якщо щось не так, сам повертає попередній коміт. Код відкочується, а БД ні: дамп лишається для ручного
     відновлення, бо автоматичне стерло б усе, що записали після нього.

   Результат і посилання на запуск приходять у Telegram.

| У Forgejo (Settings → Actions) | Що це |
|---|---|
| var `FORGEJO_AUTO_DEPLOY` | `true` вмикає деплой; без нього пайплайн лише перевіряє |
| secret `DEPLOY_SSH_KEY` | приватний ключ, яким CI заходить на сервер |
| secret `DEPLOY_KNOWN_HOSTS` | рядок `ssh-keyscan` сервера (ключ хоста перевіряється) |
| vars `DEPLOY_HOST`, `DEPLOY_USER`, `DEPLOY_PORT`, `DEPLOY_DIR` | куди й під ким; `DEPLOY_DIR` — каталог із `.env` і `secrets/` |
| var `REGISTRY_USER`, secret `REGISTRY_TOKEN` | токен Forgejo з `write:package`: публікувати образ |
| secrets `COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD` | підпис образу (`cosign generate-key-pair`) |
| secrets `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID` | сповіщення про деплой |

## 📚 Документація

| Документ | Про що |
|---|---|
| [`docs/TODO.md`](docs/TODO.md) | Що треба зробити: відкрите від найважливішого |
| [`docs/NOTIFICATIONS.md`](docs/NOTIFICATIONS.md) | Notification Center: події, правила, доставлення, безпека |
| [`docs/TRAFFIC.md`](docs/TRAFFIC.md) | Traffic: архітектура збору відвідувачів і ботів з логів Caddy (проєкт) |
| [`docs/SECURITY_AUDIT.md`](docs/SECURITY_AUDIT.md) | Аудит безпеки за OWASP Top 10 і API Top 10: знахідки, виправлення, залишкові ризики |

## 🗂 Структура репозиторію

```
apps/                   Django-застосунки (див. «Модулі»)
config/                 налаштування, Celery, URL
frontend/               React SPA (Vite, Mantine); бренд — frontend/public/brand
ansible/                роль site_node; колекції — ansible/requirements.yml (ставляться при збірці образу)
site_templates/         шаблони сайтів (editorial-classic, ai-editorial)
tests/                  pytest (655)
e2e/                    браузерні тести (Playwright)
docs/                   що треба зробити (TODO), документація модулів, аудит безпеки
deploy/Caddyfile        HTTPS-проксі перед консоллю
docker-compose.yml      продакшн-стек
deploy.sh               розгортання одним скриптом (цей хост чи інший, IP чи домен)
```

## 🧭 Стан і обмеження

> [!CAUTION]
> Не все перевірено на реальних акаунтах і в реальному масштабі.
>
> - Реєстратори Namecheap і Dynadot, хостинги Vultr і DigitalOcean написані за документацією API й ще не
>   перевірялися на реальних акаунтах.
> - Ansible-роль ще не запускалася на хмарному VPS.
> - Wayback-відновлення на реальному archive.org масово не приймалося.
> - AI Generator: адаптери Astro/Hugo не реалізовано, а реальні провайдери стоків і генерації зображень існують
>   лише як інтерфейс і fake.
> - Ліміти API рахуються на тип провайдера, а не на акаунт.

<div align="center">
<br />
<sub>PBNify · внутрішня платформа · Django + React</sub>
</div>
