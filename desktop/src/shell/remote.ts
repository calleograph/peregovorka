// Запрос на управление показываемым экраном: кто просит, что он сможет, как забрать управление. Окно не забирает фокус — ответ только щелчком.
import { call, h } from "./ui";

type Info = { name: string; organization: string; hotkey: string; leftMs: number };

function render(i: Info | null): void {
  if (!i) return;
  const choose = (allow: boolean) => () => void call("shell:remote:choose", { allow });
  // сколько осталось до автоматического отказа (длительность — через CSSOM: встроенные стили запрещены политикой оболочки)
  const timer = h("div", { class: "rc-timer", "aria-hidden": "true" });
  timer.style.animationDuration = `${Math.max(1000, i.leftMs)}ms`;
  document.getElementById("app")!.replaceChildren(
    h("section", { class: "incoming rc-ask", "aria-labelledby": "title" },
      h("h1", { id: "title" }, "Разрешить управление экраном?"),
      h("div", { class: "rc-who" },
        h("span", { class: "rc-avatar", "aria-hidden": "true" }, i.name.trim().charAt(0).toUpperCase() || "?"),
        h("div", { class: "incoming-details" },
          h("b", { title: i.name }, i.name),
          h("span", { title: i.organization }, i.organization))),
      h("p", { class: "rc-note" }, `Сможет управлять мышью и клавиатурой на показываемом экране. Забрать управление — кнопкой на индикаторе или ${i.hotkey}.`),
      h("div", { class: "incoming-actions" },
        h("button", { class: "btn", on: { click: choose(false) } }, "Нет"),
        h("button", { class: "btn incoming-accept", on: { click: choose(true) } }, "Да, разрешить")),
      timer,
    ),
  );
}

void call<Info | null>("shell:remote:data").then(render);
