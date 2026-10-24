# Website Migration: архітектура (v2.1)

Стан: етап 1 реалізовано (`apps/migration`, вкладка Migration, `Site.Kind.MIGRATED`); етапи 2–4 — далі.

Один застосунок `apps/migration`: перенести **власний** живий сайт за URL на домен і сервер платформи, за бажанням
перекласти, замінити бренд і тексти. Без окремих пунктів меню: вхід — **Sites → New site → «Migrate a website»**,
далі сторінка сайту, вкладка **Migration** (як Wayback для відновлених сайтів). Archive / ZIP / TAR не робимо.

## 1. Підтвердження права на джерело (декларація)

Технічної перевірки власності немає (ні TXT, ні файлу, ні домену в реєстрі). Міграція стартує лише з
обов'язковою галочкою: «I confirm that I own this website or am permitted to copy, move and change its content».
Це **декларація користувача, а не перевірка**: в Audit Log (`migration_declared`) — user, source_domain, URL,
текст, його версія (`ATTESTATION_VERSION`) і час; кожна нова міграція — нова декларація.

Обмеження: темп (`MIGRATION_REQUESTS_PER_SECOND`, 4/с на джерело), сторінки (`MIGRATION_MAX_PAGES`, 500),
обсяг (`MIGRATION_MAX_BYTES` на джобу, `MIGRATION_FILE_BYTES` на файл). 401 / 403 / 407 / 429 — помилка в звіті:
авторизація, CAPTCHA і блокування не обходяться; cookies не зберігаються.

## 2. Повторне використання (нічого робочого не переписуємо)

| Потреба | Наявне | Що додаємо |
|---|---|---|
| Безпечні запити (SSRF, кожен редирект, лише публічні адреси) | `apps/seo/fetch` (`public_host`, `public_transport`), `apps/linkplacement/safety` | ліміти розміру/часу на файл і на джобу |
| Пул запитів, повтори, rate limit | `apps/wayback/downloader` (`AsyncPool`, `Engine`), `apps/core/ratelimit` | сімейство `migration@<host>` (≤ N запитів/с на джерело) |
| Перезапис посилань, `srcset`, CSS `url()`, санітизація, сканер шкідливого, sitemap/robots | `apps/wayback/postprocess` (`Rewriter`, `process_site`, `write_meta_files`), `apps/wayback/malware` | вхід — знімок живого сайту замість архіву |
| Текстові регіони сторінки, правка зі збереженням байтів | `apps/builder/dom`, `apps/cms` | регіони header / footer / nav / main / meta / contact |
| Переклад і AI Rewrite з бюджетом, кешем, журналом витрат | `aigen.runtime.call` (ключ ідемпотентності = вже оплачене не платиться вдруге), `aigen/prompting`, Prompts | промпти `migration.translate`, `migration.rewrite` (версійовані, як решта) |
| Мови: `/<lang>/`, hreflang, перемикач, `lang` | `apps/builder/i18n` | застосування до мігрованого HTML |
| Зміна шляхів | `apps/redirects` (правила, деплой) | правила 301 зі старих шляхів, якщо slug перекладено |
| Preview, деплой, перевірка, відкат | `apps/api/preview`, `deploy.services.build` / pipeline, релізи й rollback | `Site.Kind.MIGRATED` і гілка `build_migrated` у `deploy.services.build` |
| Редагування після міграції | `apps/cms` (джерело — файли сайту, правки — ContentRevision) | мігрований сайт — ще одне джерело CMS, як restored |

## 3. Шари (не змішуються)

```
Source        краул + завантаження → незмінний Snapshot (файли на диску, SHA-256, маніфест у БД)
Transform     Snapshot + версійовані правила → TransformationResult (Translation Memory, правила, бренд)
Build         результат → статичний артефакт (Rewriter wayback, i18n, sitemap, валідація)
Deploy        Preview → Approval → наявний деплой → перевірка → rollback
```

- **Snapshot незмінний.** Кожен результат будується з оригінального знімка і версії правил (`manifest_hash`);
  трансформації ніколи не застосовуються поверх змінених файлів. Повторна трансформація = новий результат.
- **Файли — на диску** (`DATA_DIR/migration/<job>/snapshot|results/<hash>`), у БД — лише маніфест, хеші,
  текстові блоки. Дедуплікація за SHA-256 (однакові CSS/шрифти/картинки зберігаються раз).
- **Мережевий краулер** (черга `migration`), **Claude-виклики** (черга `generation`) і **файловий деплой**
  (`deploy`) — різні задачі на різних воркерах.

## 4. Конвеєр (Job з кроками, як у Wayback / Launch)

| Крок | Що | Checkpoint |
|---|---|---|
| 1 Analyze | перевірка власності, robots, sitemap, оцінка обсягу, виявлення JS-сторінок, форм, API | `MigrationJob.analysis` |
| 2 Crawl | sitemap + внутрішні посилання в межах хоста, ліміт сторінок/глибини; Full або Selected | `MigrationPage` (url, статус) |
| 3 Download | HTML + реквізити (CSS, JS, img, srcset, шрифти, медіа) потоково, SHA-256, повтори лише невдалих | `MigrationAsset` |
| 4 Parse | сторінка → текстові блоки (регіон, шлях у DOM, хеш тексту) | `MigrationBlock` |
| 5 Transform | глосарій бренду → переклад (TM) → заміни мовою цілі → URL-мапінг → AI Rewrite (лише обрані блоки) | `TransformationResult` + блоки |
| 6 Build | HTML з оригіналу + змінені блоки, Rewriter, i18n, sitemap/robots | артефакт на диску |
| 7 Validate | битi посилання, відсутні ресурси, залишки старого бренду, неперекладене, зовнішні ресурси | звіт |
| 8 Await approval | Preview (оригінал / результат поруч), Diff, звіт, очікувана вартість Claude | — |
| 9 Deploy | наявний пайплайн на домен і сервер | реліз |
| 10 Verify | сторінки й ресурси на живому сайті, canonical, hreflang | перевірка |

Кожен крок — ідемпотентний, з логом і прогресом; повтор — лише невдалого кроку; Cancel / Resume. Сторінка з
помилкою не валить джобу — вона в звіті, а неповний артефакт деплоїться лише з явним підтвердженням.

## 5. Трансформації (усі опційні)

**Порядок фіксований:** бренд-глосарій (терміни, що не перекладаються або мають переклад) → переклад →
заміни (вже мовою цілі) → URL rewrite → збірка. Так «Old Brand» не перекладається як звичайне слово, а правила
заміни пишуться мовою результату.

- **Заміни** працюють на текстових вузлах і атрибутах (`alt`, `title`, meta, OG), не на сирому HTML; URL, email,
  телефони й JSON-LD — типізованими правилами (`href="mailto:"`, `tel:`, поля JSON-LD). Типи: exact, без
  регістру, ціле слово, фраза, regex (лише Advanced, з лімітом часу). Скоуп: усі/обрані сторінки, main,
  заголовки, навігація, метадані, контакти. **Перед застосуванням — кількість входжень** (dry run).
- **Бренд-профілі** (`BrandReplacementProfile`) — повторно використовувані: бренд, домен, компанія, email, телефон,
  словник. Логотипи й брендовані зображення — позначаються для ручної заміни (медіатека), не генеруються.
  Юридичні дані, контакти, відгуки, сертифікації — **не вигадуються**: лише те, що в профілі.
- **Переклад**: Replace Original або Add Language; slug і метадані — за перемикачами; глосарій. Перекладається
  видимий текст, заголовки, меню, header/footer, кнопки, FAQ, title/description, alt, OG, текстові поля JSON-LD;
  не чіпаються класи, ID, змінні JS, URL, імена файлів. **Translation Memory**: (хеш тексту, мова, версія
  глосарію) → переклад; незмінений блок не перекладається вдруге ні в цьому сайті, ні в інших проєкту.
- **AI Rewrite** — лише на обраних блоках, з diff; HTML/CSS/JS не змінюються; факти не змінюються.

## 6. URL і SEO

`source_url → destination_url` зберігається (`MigrationPage.url` → шлях у знімку й артефакті). Перевіряються
колізії slug, кінцевий слеш, query-параметри, canonical, sitemap, внутрішні посилання, hreflang. 301 через
Redirect Manager — **лише на доменах, якими керує платформа** (новий домен сайту); контроль над новим сервером
не означає контролю над старим доменом: для старого — список редиректів у звіті, щоб їх поставив власник.
Шляхи зберігаються (або перекладаються, тоді — 301 як вище). Canonical, title/description, OG,
JSON-LD, sitemap.xml, robots.txt — переписуються на новий домен. Add Language: `/<lang>/`, hreflang,
self-canonical, перемикач, `lang`, локалізовані внутрішні посилання (`apps/builder/i18n`).

## 7. Безпека

- SSRF: лише публічні адреси, перевірка після **кожного** редиректу (наявні `public_transport` / `safety`),
  без облікових даних в URL, ліміти розміру й часу; хост джерела — лише підтверджений.
- Path traversal: шляхи файлів — через `wayback.downloader._safe_target` / `builder.files.inside`.
- Preview — у пісочниці (`apps/api/preview`), HTML санітизований; JS джерела в Preview не виконується з нашого
  домену.
- JS-rendered сторінки (Playwright): **окремий ізольований контейнер** — без доступу до внутрішньої мережі,
  без SSH-ключів, токенів і секретів платформи, ліміти CPU/RAM/часу, перевірка адрес усіх його запитів, без
  спільного монтування файлової системи; платформа лише отримує з нього HTML. Етап 4.
- RBAC: як решта (`sites_for`, `test_isolation`). Код із джерела на сервері платформи **ніколи не виконується**.

## 8. Моделі

`MigrationJob` (джерело, підтвердження власності, налаштування, стан), `MigrationPage`, `MigrationAsset`
(sha256, шлях, тип, розмір), `MigrationSnapshot` (маніфест), `MigrationBlock` (сторінка, регіон, DOM-шлях,
хеш, текст), `ReplacementRule`, `BrandReplacementProfile`, `TranslationMemory`, `TransformationResult`
(`manifest_hash`, версії правил, звіт). Повторно: `Site` (`Kind.MIGRATED`), `Job`/`JobStep`, ревізії CMS,
релізи деплою.

## 9. Етапи

Коректність деплою (усі етапи): Preview і Deploy — один затверджений артефакт (`approved_hash` = sha256
маніфесту; `build_migrated` перевіряє його перед копіюванням і відмовляє, якщо файл змінився); помилки
сторінок і файлів — у звіті до затвердження, неповний — лише з явною згодою адміна; невдала збірка — нова тека,
активний сайт не чіпає; відкат — звичайний rollback релізів.

1. ✅ **Імпорт без трансформацій:** перевірка власності, Analyze, Crawl, Download, Snapshot, Build через Rewriter
   Wayback, Preview, Approval, Deploy, Verify, CMS як джерело. Тести: SSRF, traversal, srcset/CSS, ідемпотентність.
2. **Заміни і бренд-профілі:** блоки, правила, dry-run підрахунок, Diff, звіт залишків бренду.
3. **Переклад:** Translation Memory, Replace / Add Language, i18n, Redirect Manager для slug; AI Rewrite.
4. **JS-рендеринг:** ізольований контейнер Playwright.

Кожен етап — окремий деплой; Wayback, AI Generator, Publishing і Link Placement не змінюються, крім точки
`deploy.services.build` (нова гілка для `MIGRATED`).
