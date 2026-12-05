# История версий

Версия берётся из `version.py` и должна совпадать с `versionName` в Android. Сборка по тегу `vX.Y.Z` кладёт артефакты в GitHub Actions и сама релиз не публикует. Встроенное обновление смотрит `releases/latest` и файлы постоянных имён. Как выложить релиз — в конце этого файла.

## 1.7.0

Всё новое по желанию и только на чтение. Пока кнопку не нажали, опрос серверов идёт как раньше: журнал DNS выключен, снимки conntrack не снимаются, список сетей РФ не скачивается.

- **DNS по клиентам.** Домены, число запросов и последнее время по имени клиента (allowed-ips и clientsTable), поиск, сортировка, обратный переход «домен → кто». Сводка на главном экране и подробности в карточке сервера. Если Unbound видит только `127.0.0.1` или docker `172.x`, панель пишет, что запросы прошли через NAT и клиента по журналу не определить. `127.0.0.1` никому не приписывается.
- **Бейдж обфускации.** На строке сервера и в карточке. Зелёный «AWG (защита заголовков)», если есть защита заголовка, S3/S4 или RandomTrailers. Жёлтый «handshake как WG» — только старый AmneziaWG с H1–H4 = 1–4 и без этих признаков. Значение ключа не сохраняется и не показывается.
- **Шкала блокировок.** На главном экране: проверки портов рядом с handshake, подключением и DNS. Совпадение незадолго до «блокировка в РФ» подсвечивается. Проверки редкие, это не доказательство, какой именно клиент вызвал блокировку.
- **Российский трафик по клиентам.** Кнопка включает чтение всей таблицы conntrack в контейнере AmneziaWG (туннельный адрес → адрес, порт, пакеты и байты). Имя — по allowed-ips. Сети РФ — из локальной копии публичного списка RIPE, которая скачивается отдельной кнопкой и никуда не отправляет адреса клиентов. Домены `.ru` / `.рф` / `.su` и известные сервисы считаются из DNS-журнала и без списка. На главном экране доля, объём, топ и время; такие клиенты подсвечены, на шкале у них своя метка. Если conntrack нет, панель так и пишет и ничего не устанавливает. Подсказка: российские приложения на полном туннеле лучше пустить мимо VPN.

### English

- DNS by client, including an honest NAT warning when Unbound only sees loopback or a Docker address.
- Obfuscation badge. Green when header protection (or S3/S4, RandomTrailers) is present. Amber “handshake like WireGuard” only for older AmneziaWG with H1–H4 = 1–4 and none of those signs. The key value is never stored.
- Block timeline on the home screen, next to handshake, connect and DNS.
- Opt-in, read-only Russian-traffic view: conntrack snapshots, a local RIPE cache downloaded only by button, and `.ru` / known-service domains from the DNS log.

## Как выпустить релиз

1. Влить ветку в `main`. Тег и релиз ставятся уже на `main`.
2. Убедиться, что `__version__` в `version.py` и `versionName` в `android/app/build.gradle.kts` равны, например `1.7.0`.
3. Поставить тег и отправить его: `git tag v1.7.0 && git push origin v1.7.0`. Workflow Windows и Android запустятся на теге (`on.push.tags: v*`). Они собирают артефакты и релиз не создают (`permissions: contents: read`).
4. Скачать из успешных прогонов `AmneziaMonitor-win-x64.zip`, `AmneziaMonitor-android.apk` и лежащие рядом файлы `.sha256`.
5. Положить их в одну папку и выполнить `scripts/publish_release.sh <папка> CHANGELOG.md`. Скрипт сверяет суммы и вызывает `gh release create v1.7.0` с целью `main`. Черновик: третьим аргументом `--draft`.
6. Встроенное обновление (Windows и Android) запрашивает `GET https://api.github.com/repos/freeon1989/amnezia-monitor/releases/latest`, берёт тег `vX.Y.Z` и ищет вложения ровно с этими именами: `AmneziaMonitor-win-x64.zip` + `.sha256` и `AmneziaMonitor-android.apk` + `.sha256`. Черновики и prerelease оно пропускает.
