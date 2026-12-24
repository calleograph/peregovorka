# managed-by: peregovorka:@@PROJECT@@
#
# Отдельный site-файл экземпляра "@@PROJECT@@". Создан scripts/install.sh.
# Независим от остальных site-файлов сервера (в т.ч. sites-available/projects).
# Никаких map{}/upstream{} в глобальном http-контексте — чтобы не конфликтовать
# с чужими конфигурациями; имена zone/upstream не используются.
#
# Режим: HTTP-слушатель за внешним reverse proxy (TLS завершается выше и
# передаёт X-Forwarded-Proto: https). Для прямого TLS см. site.tls.conf.tpl.

server {
    listen @@LISTEN_PORT@@;
    server_name @@SERVER_NAME@@;

    # Реальная схема публичного URL: если внешний прокси передал X-Forwarded-Proto — сохраняем его как есть
    # (https не подменяется на http); если нет — схема этого соединения. Без map{} в http-контексте.
    set $xfp $http_x_forwarded_proto;
    if ($xfp = "") { set $xfp $scheme; }

    client_max_body_size 100m;

    # Внутренние API наружу не отдаются.
    location /internal/ { return 404; }

    # WebSocket приложения и сигналинг LiveKit.
    location /api/v1/ws {
        proxy_pass http://127.0.0.1:@@WEB_PORT@@;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $xfp;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        # realtime: без буферизации и с отключённым алгоритмом Нейгла — задержка сигналинга/событий минимальна (у Jitsi тот же tcp_nodelay на WebSocket)
        proxy_buffering off;
        proxy_request_buffering off;
        tcp_nodelay on;
    }

    location /livekit/ {
        proxy_pass http://127.0.0.1:@@WEB_PORT@@;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $xfp;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        # realtime: без буферизации и с отключённым алгоритмом Нейгла — задержка сигналинга/событий минимальна (у Jitsi тот же tcp_nodelay на WebSocket)
        proxy_buffering off;
        proxy_request_buffering off;
        tcp_nodelay on;
    }

    # эфир с низкой задержкой: плейлист отвечает, когда готова новая часть, поэтому буферизация здесь добавила бы задержку
    location /llhls/ {
        proxy_pass http://127.0.0.1:@@WEB_PORT@@;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $xfp;
        proxy_buffering off;
        proxy_read_timeout 15s;
        access_log off;        # в пути лежит подпись
    }

    location / {
        proxy_pass http://127.0.0.1:@@WEB_PORT@@;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $xfp;
        proxy_read_timeout 120s;
        # Запись встречи не копируется в /var/lib/nginx (до 1 ГБ на каждого медленного зрителя): место на системном диске кончалось бы. Буферы в памяти остаются
        proxy_max_temp_file_size 0;
    }
}
