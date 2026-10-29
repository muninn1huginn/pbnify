# Notification Center

Централізовані сповіщення для всіх модулів PBNify: дзвіночок у консолі, Telegram і email.

```
модуль ──emit()──▶ NotificationEvent ──dispatch──▶ Notification (на кожного одержувача) ──▶ NotificationDelivery (на канал)
          (та сама транзакція: outbox)    (черга notifications)      (дзвіночок)                      (Telegram, email)
```

## Як модуль повідомляє про подію

```python
from apps.notifications.events import emit, resolve

emit("deploy.failed", obj=site, message="health check failed")   # подія про об'єкт
resolve("monitoring.site_down", obj=site)                           # інцидент закрито → recovery-сповіщення
```

- Тип події має бути в `apps/notifications/catalog.py`, а невідомий тип дає `ValueError` (це помилка програміста).
  Щоб додати подію, потрібні один рядок у каталозі та виклик `emit()` у модулі.
- `obj` визначає і посилання (`targets.url_for`, лише шлях усередині консолі), і одержувачів (`targets.audience`):
  адміни бачать усе, а оператори — об'єкти своїх проєктів. Сервери, провайдери й бюджети бачать лише адміни.
- `emit()`/`resolve()` ніколи не ламають операцію, яка їх викликала: якщо записати подію не вдалося, це
  логується, а бізнес-операція йде далі.
- Подія записується в транзакції операції. Якщо операцію відкочено, події немає. Fan-out ставиться в чергу
  `on_commit`; якщо цю задачу втрачено, подію за хвилину підбирає sweep (transactional outbox).
- Двигун задач (`apps/core/jobs.py`) нічого не імпортує з цього застосунку: він надсилає сигнал
  `core.signals.job_finished`, а `integrations.py` перетворює його на `deploy.*`, `wayback.*` або `jobs.*`.

## Підключені модулі

| Модуль | Події | Де |
|---|---|---|
| Server Monitoring | `monitoring.site_down`, `server_down`, `server_resources` (+ recovery) | `monitoring/alerts.py`, `monitoring/tasks.py`, `infra/resources.py` |
| SSL Monitoring | `ssl.expiring` (≤14 днів — Warning, ≤3 — Critical) → `ssl.renewed` | `monitoring/tasks.py` |
| Domain Lifecycle | `domains.expiring`, `domains.purchased`, `domains.sync_failed` → `sync_recovered` | `monitoring/tasks.py`, `pipeline/launch.py`, `domains/sync.py` |
| Deployment Pipeline | `deploy.failed` → `deploy.recovered`, `deploy.succeeded` | сигнал `job_finished` |
| AI Generator | `ai_generator.review_needed`, `draft_ready`, `deployed`, `budget_paused`, `failed` | `GenerationRun.transition` |
| Wayback | `wayback.failed` → `restored_after_failure`, `wayback.restored`, `wayback.needs_review` | сигнал, `wayback/services.py` |
| Link Placement | `link_placement.ready_for_review`, `published`, `failed`, `verify_failed` → `verify_recovered` | `Placement.set_status`, `linkplacement/verify.py` |
| Celery Jobs | `jobs.failed` → `jobs.recovered` (решта типів задач) | сигнал `job_finished` |
| API / Billing | `billing.budget_exceeded`, `billing.sync_failed` → `sync_recovered` | `core/paid.py`, `infra/billing.py` |

## Правила

- **Severity**: Info / Success / Warning / Critical. Success має той самий рівень, що й Info.
- **Preferences**: для кожного користувача, каналу й типу події (`deploy.failed`), модуля (`deploy.*`) або всього
  (`*`). Діє найконкретніше правило. Якщо правила немає, діють типові: дзвіночок — усе, Telegram — Warning і
  вище, email — лише Critical. Для Telegram і email режим може бути «одразу» або «у денний дайджест».
- **Deduplication**: інцидент (тип із recovery) — це одна відкрита подія на ключ. Повтори лише збільшують
  `occurrences`, нових повідомлень немає. Задача, що падає на кожному retry, дає одне сповіщення.
- **Grouping**: інші події з тим самим ключем у межах вікна (60 хв) згортаються в одну, а сповіщення знову стає
  непрочитаним.
- **Recovery**: `resolve()` закриває інцидент і повідомляє тих самих людей.
- **Quiet Hours**: усе, крім Critical, чекає кінця тихих годин.
- **Daily Digest**: одне повідомлення на канал о вибраній годині.
- **Ліміт частоти**: понад N повідомлень на годину на людину й канал некритичні йдуть у дайджест.
- **Escalation**: якщо відкритий Critical-інцидент ніхто не підтвердив за 30 хв, він іде всім адмінам усіма
  каналами (без огляду на їхні налаштування й тихі години), один раз. Кнопка «Acknowledge» зупиняє ескалацію.

## Доставлення

- Окрема черга `notifications` і воркер `worker-notifications`, тож Telegram або SMTP ніколи не тримають бізнес-задачі.
- Retry: експоненційний backoff (30 с, 60 с, 120 с… до 1 год, ±10 %). Після `max_attempts` (6) доставлення стає
  **dead letter**, і адмін може надіслати її знову (Delivery Logs → Send again, з записом в аудит).
- Telegram 429: чекаємо стільки, скільки сказав Telegram (`retry_after`). Пауза діє на всіх воркерах і не
  рахується як спроба. Помилки 400/401/403 (бот заблоковано, невірний токен) стають dead letter одразу.
- SMTP: 4xx і мережеві збої повторюються, а 5xx, відхилена адреса й невірний пароль стають dead letter одразу.
- Ідемпотентність: унікальні ключі `(event, recipient)` і `(notification, channel, purpose)`. Перед
  надсиланням доставлення «займається» (`SENDING`), і результат пишеться лише поверх цього стану.
  Повторний dispatch або передоставлена задача нічого не дублюють. Гарантія — at-least-once: якщо воркер
  втрачено між відправкою й записом, через 10 хв буде повтор.

## Безпека

- Кожен бачить лише власні сповіщення та доставлення (`tests/test_isolation.py` перевіряє кожен маршрут).
  Канали, налаштування, чужі логи й повторне надсилання доступні лише адмінам.
- Посилання будуються з об'єкта й перевіряються `safe_path`: лише `/шлях` усередині консолі, без схеми, `//`
  і `\`. Тому відкритого редиректу немає.
- `redact.py` маскує в title, message і metadata ключі Claude, токени ботів, `password=`/`token=`, Bearer,
  облікові дані в URL, приватні ключі та email-адреси (метадані з «секретними» ключами повністю).
  Тексти помилок Telegram ніколи не містять URL із токеном.
- Bot token і SMTP-пароль зберігаються в `NotificationChannelConfig.encrypted_credentials` (Fernet,
  `FIELD_ENCRYPTION_KEY`) і через API доступні лише на запис.
- Прив'язка Telegram: одноразовий код (у БД зберігається лише sha256) на 15 хв, лише з приватного чату.
  Адреса `t.me/<bot>?start=<code>`, і chat id вручну ніхто не вводить.
- В аудит пишуться: зміни каналів і налаштувань, тестові повідомлення, прив'язка й відв'язка Telegram,
  Acknowledge, повторні надсилання.
- Retention: події, сповіщення й логи старші за `retention_days` (90) видаляються щодня. Відкриті інциденти
  залишаються.

## Налаштування

- **Notifications → Channels** (адмін): токен бота (getMe сам визначає @ім'я бота), SMTP, «правила для всіх»
  (вікно групування, ескалація, ліміт на годину, спроби, retention, адреса консолі для посилань).
- **Notifications → Preferences**: Telegram, email, тихі години, година дайджесту, правила, тестове повідомлення.
- **Адреса в посиланнях** (текст і кнопка «🔗 Open in PBNify»): поле консолі, якщо задане, інакше `PLATFORM_URL`,
  інакше `SITE_ADDRESS` — його ставить `deploy.sh`. Тож перехід консолі на домен (`./deploy.sh --domain <домен>
  --allow …`) сам переводить усі посилання; поле в консолі лишають порожнім. Telegram не бере кнопку на деякі
  адреси (голий IP): тоді вона пропадає, а посилання лишається в тексті.
- **Вигляд повідомлень** (`render.py`): одне джерело — HTML Telegram (`parse_mode=HTML`: важливість і модуль, заголовок,
  об'єкт, текст події цитатою, повтори, тривалість інциденту при відновленні, очікування підтвердження, час і
  хештеги `#модуль #подія` для пошуку в чаті); email отримує його як HTML, простий текст — без тегів. Усе з події
  екранується. `manage.py notification_samples <user> [--only <модуль>]` шле в Telegram по одному вигаданому
  повідомленню кожного типу (нічого не зберігає), ескалацію, дайджест і звіт дня — подивитись, як усе виглядає.
- **Змінні середовища**: `PLATFORM_URL` (порожньо — `SITE_ADDRESS`). `TELEGRAM_BOT_TOKEN` — лише запасний
  варіант, поки адмін не збереже токен у консолі. `RATE_LIMIT_TELEGRAM` — повідомлень на хвилину на платформу.
- **Beat**: `notifications-sweep` (щохвилини: outbox relay, retry, утримані на тихі години, ескалація,
  прив'язки Telegram), `notifications-digest` (щоп'ятнадцять хвилин), `notifications-purge-daily`.

Попередня поведінка: моніторинг слав `[WARNING] …` прямо в `TELEGRAM_CHAT_ID`. Тепер ті самі алерти йдуть
через Notification Center кожному, хто бачить сайт або сервер. `TELEGRAM_CHAT_ID` більше не використовується.
