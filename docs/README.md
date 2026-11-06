# Документація PBNify

Як працює кожен модуль. Що лишилось зробити — [TODO.md](TODO.md); огляд і запуск — [README](../README.md) у корені.

## Сайти й інфраструктура

| Документ | Про що |
|---|---|
| [INFRASTRUCTURE.md](INFRASTRUCTURE.md) | Launch, домени й DNS, розміщення й автоперенос, сервери й аудит, файловий менеджер, деплой на ноду |
| [ACCESS.md](ACCESS.md) | Ролі, проєкти, облікові записи, 2FA, аудит |
| [COSTS.md](COSTS.md) | Регулярні рахунки й витрати, бюджети, продовження доменів |
| [BACKUPS.md](BACKUPS.md) | Дампи бази, їхня зашифрована копія поза хостом (restic), перевірка й відновлення |
| [CONSOLE_TUNNEL.md](CONSOLE_TUNNEL.md) | Консоль на публічному домені через Cloudflare Tunnel і Access, без відкритих портів |

## Контент

| Документ | Про що |
|---|---|
| [WAYBACK.md](WAYBACK.md) | Відновлення з Web Archive: знімок, завантаження, чистка, сканер, проксі |
| [MIGRATION.md](MIGRATION.md) | Перенесення живого сайту: правила заміни, переклад, AI Rewrite, ізольований JS-рендеринг |
| [AI_GENERATOR.md](AI_GENERATOR.md) | Сайт від Claude: план, SEO, сторінки, QA, релізи, мови, гроші |
| [EDITORS.md](EDITORS.md) | Content, Visual Editor, AI Editor |
| [PUBLISHING.md](PUBLISHING.md) | Нові статті на живих сайтах за розкладом |
| [HREFLANG.md](HREFLANG.md) | Hreflang-копії: той самий сайт для іншої країни, заголовок Link, синхронізація |

## Посилання й доступ ботів

| Документ | Про що |
|---|---|
| [LINK_PLACEMENT.md](LINK_PLACEMENT.md) | Посилання на акцептори: донори, місце, preview, approve, перевірка живого HTML |
| [INTERNAL_LINKING.md](INTERNAL_LINKING.md) | Внутрішні посилання без AI: граф, пропозиції, безпечна вставка, rollback |
| [REDIRECTS.md](REDIRECTS.md) | Redirect Manager: перевірка графа, деплой у Caddy, імпорт |
| [CRAWLER_ACCESS.md](CRAWLER_ACCESS.md) | Правила для ботів, джерела, шаблони відповідей, A/B, rollout |

## Нагляд

| Документ | Про що |
|---|---|
| [MONITORING.md](MONITORING.md) | Аптайм, SSL, строки, ресурси серверів, індексація Google |
| [TRAFFIC.md](TRAFFIC.md) | Люди й боти з логів Caddy: агент на ноді, збір, сигнали |
| [NOTIFICATIONS.md](NOTIFICATIONS.md) | Notification Center: події, правила, канали, доставлення |
| [SECURITY_AUDIT.md](SECURITY_AUDIT.md) | Аудит безпеки за OWASP (2026-10-23) і перевірка живих сайтів |
