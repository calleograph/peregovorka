/** Администрирование открыто не по публичному адресу экземпляра: браузер, cookie и порты проверяют именно публичный адрес. */
export function originMismatch(openedHost: string, publicHost: string): string | null {
  const a = openedHost.trim().toLowerCase();
  const b = publicHost.trim().toLowerCase();
  if (!a || !b || a === b) return null;
  return `Эта страница открыта по адресу «${a}», а основной адрес сервиса в настройках — «${b}». Вход и звонки по HTTPS работают по обоим; ссылки в письмах и приглашениях ведут на основной — проверьте, что именно он доступен снаружи.`;
}
