# Указатель документов

Техническая документация репозитория. Руководства и архитектура — в [вики](https://github.com/calleograph/peregovorka/wiki).

| Документ | О чём |
| --- | --- |
| [CHANGELOG.md](../CHANGELOG.md) | что нового в каждой версии |
| [docs/TECHNICAL_PASSPORT.md](TECHNICAL_PASSPORT.md) | технический паспорт программного комплекса: состав, архитектура, требования, сеть, хранение, безопасность, производительность, ограничения |
| [docs/STAND_PASSPORT_TEMPLATE.md](STAND_PASSPORT_TEMPLATE.md) | шаблон эксплуатационного паспорта вашего экземпляра |
| [Вики](https://github.com/calleograph/peregovorka/wiki) | руководства пользователя, администратора и поддержки, справочники |
| [docs/INSTALL_GUIDE.md](INSTALL_GUIDE.md) | установка сервера и клиентов для тех, кто делает это впервые: шаги, ожидаемый результат, проверка |
| [docs/INSTALL_AND_UPDATE.md](INSTALL_AND_UPDATE.md) | установка, обновление, откат, восстановление доступа |
| [DEPLOYMENT.md](../DEPLOYMENT.md) · [ARCHITECTURE.md](../ARCHITECTURE.md) | порты, прокси, ручная установка; принятые архитектурные решения |
| [docs/STORAGE.md](STORAGE.md) · [docs/MIGRATIONS.md](MIGRATIONS.md) · [docs/MAIL.md](MAIL.md) · [docs/SIP.md](SIP.md) | хранилища; миграции и копии; почта; телефония |
| [docs/PERFORMANCE.md](PERFORMANCE.md) · [docs/COMPATIBILITY.md](COMPATIBILITY.md) · [docs/DEPENDENCIES.md](DEPENDENCIES.md) · [docs/HTTPS_AND_HSTS.md](HTTPS_AND_HSTS.md) · [docs/ACCEPTANCE_TEST.md](ACCEPTANCE_TEST.md) | презентации и приоритеты; версии компонентов; HSTS; приёмка |
| [docs/SITE_SETTINGS.md](SITE_SETTINGS.md) | оформление под организацию: название, логотип, документы, контакты, темы |
| [docs/ADMIN_SETUP.md](ADMIN_SETUP.md) | первая настройка в браузере |
| [docs/ROOMS_AND_ROLES.md](ROOMS_AND_ROLES.md) | роли, комнаты, сцена встречи, модерация |
| [docs/COLLABORATION.md](COLLABORATION.md) | общая доска, чат, гостевой доступ |
| [docs/ENCRYPTION.md](ENCRYPTION.md) | шифрование: соединение, хранилище, индикатор защиты |
| [docs/CHATS.md](CHATS.md) | корпоративные чаты: возможности, устройство, права, хранение, диктовка |
| [docs/DESKTOP_USER.md](DESKTOP_USER.md) | приложение для Windows: установка, вход, организации, трей, уведомления |
| [docs/DESKTOP_ADMIN.md](DESKTOP_ADMIN.md) | приложение для Windows: MSI, тихая установка, преднастройка, групповые политики |
| [docs/DESKTOP_SIGNING.md](DESKTOP_SIGNING.md) | приложение для Windows: подпись, сертификат организации (AD CS), корпоративные сборки, ключи обновлений |
| [docs/DESKTOP_ACCEPTANCE.md](DESKTOP_ACCEPTANCE.md) | приложение для Windows: план ручной приёмки на Windows 10/11 |
| [docs/ANDROID.md](ANDROID.md) | приложение для Android: установка, возможности, безопасность, сборка, что проверено |
| [docs/DESKTOP.md](DESKTOP.md) · [DESKTOP_SUPPORT.md](DESKTOP_SUPPORT.md) | устройство и разработка приложения; диагностика для службы поддержки |
| [docs/OUTLOOK_ADDIN.md](OUTLOOK_ADDIN.md) | надстройка Outlook: установка администратором и работа, две ссылки и гостевая ссылка |
| [docs/OUTLOOK_CALENDAR.md](OUTLOOK_CALENDAR.md) | календарь Outlook в Peregovorka: права Graph и EWS, согласие, создание встреч, ограничения |
| [docs/NETWORK.md](NETWORK.md) | сетевые порты и публикация в интернете: перечень по настройкам сервера, `scripts/ports.sh`; адреса для звонков за NAT, `scripts/medianet.sh` |
| [docs/RESTORE.md](RESTORE.md) | паспорт встречи (`manifest.json`) и восстановление материалов после переноса хранилища |
| [docs/PEER_ROOMS.md](PEER_ROOMS.md) | временные равноправные комнаты по ссылке |
| [docs/PROFILE_EDIT.md](PROFILE_EDIT.md) | правка профиля пользователем и приоритет над каталогом |
| [docs/AUDIO_QUALITY.md](AUDIO_QUALITY.md) | шумоподавление и адаптивное качество видео |
| [docs/TWO_FACTOR.md](TWO_FACTOR.md) | двухфакторная аутентификация: коды из приложения, MULTIFACTOR, политика, резервные коды, восстановление доступа |
| [docs/CAPTCHA.md](CAPTCHA.md) | локальная CAPTCHA: режимы и устройство |
| [docs/AUDIT_LOG.md](AUDIT_LOG.md) | журнал аудита: события, поля, выгрузка, проверка целостности |
| [docs/CONFIG_BACKUP.md](CONFIG_BACKUP.md) | резервная копия конфигурации: шифрованный экспорт и перенос на новый сервер |
| [docs/RECORDINGS.md](RECORDINGS.md) | общая запись встречи, плеер в истории |
| [docs/VIDEO_RECORDING.md](VIDEO_RECORDING.md) | видеозапись встреч (LiveKit Egress): режимы, установка, пределы, что не проверено |
| [docs/BROADCASTS.md](BROADCASTS.md) | массовые трансляции: HLS, внешние площадки, CDN, пароли, нагрузка, что не проверено |
| [docs/BROADCAST_CDN.md](BROADCAST_CDN.md) | свои узлы CDN: аудит, решения, подключение по SSH, безопасность, нагрузочные испытания |
| [docs/ROOM_ICONS.md](ROOM_ICONS.md) | значки комнат: библиотека, загрузка, кадрирование, права, лицензии |
| [docs/DB_AND_SCALING.md](DB_AND_SCALING.md) | масштабирование: процессы, пулы базы, синтетические замеры, сбои, расчёт медиасервера |
| [docs/CORPORATE_CHECKS.md](CORPORATE_CHECKS.md) | проверки, возможные только в корпоративной среде (AD, SMTP/Exchange, нагрузка) |
| [docs/LLM.md](LLM.md) | языковые модели по API, протоколы и резюме |
| [docs/ANONYMIZATION.md](ANONYMIZATION.md) | обезличивание: категории, профили, словари, комнаты, лаборатория |
| [docs/MAPS_AND_KNOWLEDGE.md](MAPS_AND_KNOWLEDGE.md) | карта разговора |
| [docs/api/README.md](api/README.md) | публичный API и события |
| [docs/INTERNALS.md](INTERNALS.md) | устройство системы, данные, ограничения |
| [docs/VERSIONING.md](VERSIONING.md) | версии и выпуск релизов |
| [HISTORY.md](../HISTORY.md) | технический журнал разработки |
