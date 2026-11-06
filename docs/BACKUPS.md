# Бекапи бази

Два рівні: щоденний дамп на цьому хості і його зашифрована копія поза хостом.

```
db ──pg_dump щодня──► volume backups: pbnify-YYYY-MM-DD.dump (14 днів; перевірено pg_restore --list)
                              │
                     backup-offsite (restic) ──► RESTIC_REPOSITORY: S3 / Backblaze B2 / SFTP
                              │                  шифрує RESTIC_PASSWORD; 14 денних, 8 тижневих, 12 місячних
                              ▼
                       offsite.json ──► check_backups (щогодини) ──► сповіщення адмінам
```

## Дамп на хості

Сервіс `backup` у `docker-compose.yml` (скрипт `deploy/backup.sh`): `pg_dump -Fc` пишеться поруч, перевіряється `pg_restore --list` і лише тоді
отримує ім'я дня; старші за 14 днів видаляються тільки після вдалого. Невдача повторюється через 5 хвилин.
`apps.monitoring.tasks.check_backups` щогодини: немає непорожнього дампу, молодшого за `BACKUP_MAX_AGE_HOURS`
(26), — Critical `system.backup_missing`.

## Копія поза хостом

Сервіс `backup-offsite` (`deploy/backup-offsite.sh`, образ `restic/restic`): щойно з'являється дамп дня — `restic
backup`, потім `forget --prune` (14/8/12). Раз на тиждень `restic check --read-data-subset=5%` і відновлення
найновішої копії з побайтовим порівнянням із дампом (який уже перевірено `pg_restore`). Стан — у
`/backups/offsite.json`; контейнер отримує лише змінні restic, не весь `.env`.

`check_backups` за ним стежить (`system.offsite_backup_missing`, одне відкрите сповіщення до виправлення):

| Стан | Важливість |
|---|---|
| не налаштовано (`RESTIC_REPOSITORY` порожній) | Warning: усі бекапи на одному хості |
| остання копія старша за 26 год або помилка | Critical, з текстом помилки restic |
| відновлення не перевірялось понад `BACKUP_VERIFY_MAX_AGE_DAYS` (8) днів | Warning |

### Увімкнути

1. Сховище, будь-яке з тих, що бере restic. Наприклад, бакет у Backblaze B2, Cloudflare R2, Wasabi чи AWS S3, з
   ключем лише на цей бакет; або SFTP на іншому сервері.
2. У `.env` на хості:
   ```
   RESTIC_REPOSITORY=s3:https://<endpoint>/<bucket>/pbnify   # або b2:<bucket>:pbnify, sftp:user@host:/srv/pbnify
   RESTIC_PASSWORD=<довгий випадковий пароль>
   BACKUP_S3_KEY_ID=…  BACKUP_S3_SECRET=…  BACKUP_S3_REGION=auto   # для s3:
   BACKUP_B2_ID=…      BACKUP_B2_KEY=…                            # для b2:
   ```
3. `docker compose up -d backup-offsite`. Репозиторій створиться сам; перша копія — за хвилину, перевірка
   відновлення — одразу за нею.

**`RESTIC_PASSWORD` зберегти окремо від хоста** (менеджер паролів): без нього копії не розшифрувати, а з хостом
він зникне разом із дампами.

### Відновити

На новому хості з тим самим `.env` (або лише змінними restic):

```
docker compose run --rm --entrypoint restic backup-offsite snapshots --tag dump      # які є
docker compose run --rm --entrypoint restic backup-offsite restore latest --tag dump --target /backups/restore
docker compose exec -T db pg_restore -U pbnify -d pbnify --clean --if-exists < "$(docker volume inspect -f '{{.Mountpoint}}' pbnify_backups)/restore/backups/pbnify-YYYY-MM-DD.dump"
```

Замість `latest` — id знімка з `snapshots`, якщо потрібен старіший день.
