import { call, h, pg } from "./ui";

type Info = { id: string; caller: string; room: string; organization: string };

function render(info: Info | null): void {
  if (!info) return;
  const choose = (accept: boolean) => () => void call("shell:incoming:choose", { id: info.id, accept });
  document.getElementById("app")!.replaceChildren(
    h("section", { class: "incoming", "aria-labelledby": "title" },
      h("h1", { id: "title" }, "Входящий вызов"),
      h("div", { class: "incoming-details" },
        h("b", { title: info.caller }, info.caller || "Вас зовут во встречу"),
        info.room && h("span", { title: info.room }, info.room),
        info.organization && h("span", { title: info.organization }, info.organization),
      ),
      h("div", { class: "incoming-actions" },
        h("button", { class: "btn", on: { click: choose(false) } }, "Отклонить"),
        h("button", { class: "btn incoming-accept", on: { click: choose(true) } }, "Принять"),
      ),
    ),
  );
}

// Изменение приватности может прийти раньше ответа на первоначальный запрос.
let updated = false;
pg.on("shell:incoming", (data) => { updated = true; render(data as Info); });
void call<Info | null>("shell:incoming:data").then((info) => { if (!updated) render(info); });
