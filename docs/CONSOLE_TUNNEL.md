# Консоль на домені через Cloudflare Tunnel

Як відкрити консоль за публічним іменем (наприклад, `https://pbnify.net`), коли сервер стоїть у LAN за NAT, а
порти 80/443 зовнішньої адреси вже зайняті. Код: `apps/core/tunnel.py`, сервіс `tunnel` у `docker-compose.yml`,
внутрішній вхід `:8080` у `deploy/caddy/Caddyfile`. Доступ з LAN за `https://<IP>` лишається як був.

```
браузер ──HTTPS──► Cloudflare (Access: хто ви?) ──тунель──► cloudflared ──► Caddy :8080 ──► web (перевіряє токен Access)
                                              (вихідне з'єднання, жодного відкритого порту)
LAN ──HTTPS──► Caddy :443 ──► web (ADMIN_IP_ALLOWLIST), як і раніше
```

## Захист: чотири шари

1. **Cloudflare Access** до консолі: на сторінку входу PBNify потрапляють лише ті, кого пропускає політика (код на
   пошту або вхід через Google).
2. **Токен Access перевіряє сама консоль.** Кожен запит через тунель має нести `Cf-Access-Jwt-Assertion`: RS256,
   ключі команди, аудиторія застосунку (`CF_ACCESS_AUD`), строк дії. Без токена — 403. Помилка в налаштуваннях
   Cloudflare (Access вимкнули, додали ім'я без політики) закриває консоль, а не відкриває. Поки `CF_ACCESS_*` не
   задані, через тунель не входить ніхто.
3. **Вхід PBNify з 2FA і блокуванням після 5 невдалих спроб.** Справжня адреса клієнта (та, яку бачив Cloudflare)
   доходить до консолі, тож блокування стосується зловмисника, а не всіх.
4. **Внутрішній вхід `:8080` не опубліковано.** Caddy приймає на ньому лише контейнер тунелю (фіксована адреса);
   будь-хто інший у мережі Docker отримує 403. Клієнт не може видати себе за тунель: останній hop
   `X-Forwarded-For` пише сам Caddy.

## Без Cloudflare Access

`CF_ACCESS_REQUIRED=false` у `.env` прибирає перший і другий шари: `https://pbnify.net` одразу відкриває вхід PBNify,
без коду з пошти. Тоді консоль захищають лише пароль, 2FA і блокування після невдалих спроб, а сторінку входу бачить
увесь інтернет. Працює лише з `REQUIRE_2FA` увімкненим: без 2FA тунель і далі вимагає токен Access.

Як перейти:

1. `.env`: `CF_ACCESS_REQUIRED=false`, потім `make deploy` (`./deploy.sh`).
2. Cloudflare Zero Trust → **Access → Applications** → застосунок `pbnify.net` → **Delete**. Поки він є, Cloudflare
   і далі питає пошту.
3. Бажано: **Security → WAF → Rate limiting rules** на `/api/auth/` і `TUNNEL_IP_ALLOWLIST`, якщо ваші адреси
   постійні.

Повернути Access: створіть застосунок знову (AUD зміниться: новий у `CF_ACCESS_AUD`), приберіть
`CF_ACCESS_REQUIRED=false`, `make deploy`.

## Перед стартом: слід мережі

- **Окремий акаунт Cloudflare лише для консолі.** Cloudflare дає акаунту одну пару NS на всі зони. Консоль в
  акаунті, де є сайти мережі, дає кожному з них ті самі NS, що й домен консолі.
- **Жодного сайту мережі в цьому акаунті**, жодних спільних пошт, карток чи реєстратора з сайтами, якщо можна.
- Назва `pbnify.net` прямо каже, що це. Нейтральне ім'я привертає менше уваги; рішення за вами.

## 1. Домен

1. Купіть `pbnify.net` у будь-якого реєстратора.
2. Створіть **новий** акаунт Cloudflare (окрема пошта, увімкніть 2FA на акаунті), **Add a site** → `pbnify.net` →
   план **Free**.
3. У реєстратора замініть NS на дві адреси, які покаже Cloudflare. Дочекайтесь статусу **Active** (від хвилин до
   кількох годин).
4. **SSL/TLS → Edge Certificates:** Always Use HTTPS — on, Minimum TLS Version — 1.2.

## 2. Cloudflare Access (спершу Access, потім тунель: так не буде жодної хвилини без захисту)

1. **Zero Trust** (меню акаунта) → створіть команду: ім'я команди дає адресу `<команда>.cloudflareaccess.com`.
   План **Free** (до 50 користувачів; Cloudflare може попросити картку, плата не знімається).
2. **Settings → Authentication → Login methods:** One-time PIN є з коробки; за бажанням додайте Google.
3. **Access → Applications → Add an application → Self-hosted:**
   - Application domain: `pbnify.net`, шлях порожній (уся консоль);
   - Session duration: 24 hours;
   - Policy: **Allow**, Include → **Emails** → пошти людей, яким можна в консоль (або Emails ending in
     `@ваш-домен`). Нічого на кшталт «Everyone».
   - Збережіть. На вкладці **Overview** застосунку скопіюйте **Application Audience (AUD) Tag**.

## 3. Тунель

1. **Zero Trust → Networks → Tunnels → Create a tunnel → Cloudflared**, ім'я `pbnify-console`.
2. На кроці встановлення **нічого не встановлюйте**: скопіюйте лише токен — довгий рядок після `--token` у
   будь-якій з команд. Це секрет: не пишіть його в чат, тікет чи історію shell.
3. **Public Hostname:** Domain `pbnify.net`, Path порожній, Service **HTTP**, URL `proxy:8080`. Збережіть
   (Cloudflare сам створить CNAME).

## 4. Сервер

Відкрийте `.env` редактором (файл уже `600`; токен не передавайте аргументом команди: він потрапить в історію і в
список процесів):

```bash
cd /home/developer/pbnify
nano .env
```

Додайте або змініть:

```
PBNIFY_PUBLIC_HOST=pbnify.net
CLOUDFLARE_TUNNEL_TOKEN=<токен з кроку 3>
CF_ACCESS_TEAM_DOMAIN=<команда>.cloudflareaccess.com
CF_ACCESS_AUD=<AUD Tag з кроку 2>
COMPOSE_PROFILES=renderer,tunnel
```

`TUNNEL_IP_ALLOWLIST` — за бажанням: мережі, з яких можна ходити через тунель (порожньо — кого пропустив Access).
`ADMIN_IP_ALLOWLIST` не чіпайте: він для LAN.

Потім:

```bash
make deploy
```

Деплой підніме контейнер `tunnel`. Якщо токен неправильний, `cloudflared` падатиме, і деплой відкотиться з його
логом.

## 5. Перевірка

1. `docker compose logs tunnel | grep -i registered` — чотири рядки `Registered tunnel connection`.
2. З телефона без Wi-Fi відкрийте `https://pbnify.net`: має з'явитись сторінка Cloudflare Access, після коду з
   пошти — вхід PBNify, потім 2FA.
3. `curl -sI https://pbnify.net | head -3` з будь-якої машини — `302` на `…cloudflareaccess.com`, а не сторінка
   консолі.
4. У консолі **Notifications → Settings**: якщо Public URL задано з IP, очистіть його — посилання в Telegram і
   листах самі візьмуть `https://pbnify.net`.
5. LAN: `https://10.0.60.11` відкривається як раніше.

## Обмеження

- **Запити довші за 100 с** Cloudflare обриває (помилка 524): видалення сервера, великі операції файлового
  менеджера, збір семплів у Crawler Access. Сама дія на воркері доходить до кінця; для таких дій користуйтесь LAN.
  Перенести їх у фон — у [`TODO.md`](TODO.md), розділ Q7.
- **Cloudflare розшифровує трафік** консолі на своєму боці (сесії, коди 2FA). Хоп від `cloudflared` до Caddy — HTTP
  усередині мережі Docker цього хоста.
- Посилання в повідомленнях ведуть на публічне ім'я; з LAN їх теж відкриває Access.

## Обслуговування

- **Ротація токена тунелю:** Zero Trust → Tunnels → `pbnify-console` → Refresh token → новий у `.env` →
  `make deploy`.
- **Хто має доступ:** лише політика Access; прибрали пошту з політики — людина втрачає доступ з наступним входом
  (не пізніше ніж за Session duration).
- **Вимкнути тунель:** прибрати `tunnel` з `COMPOSE_PROFILES`, `make deploy`, видалити тунель у Zero Trust.
