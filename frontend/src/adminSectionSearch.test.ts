import { describe, expect, it } from "vitest";
import { findSections } from "./pages/AdminPage";

describe("поиск разделов администрирования", () => {
  it("выше совпадений по описанию и группе ставит названия", () => {
    expect(findSections("журнал")?.slice(0, 2).map(p => p.id)).toEqual(["audit", "journal"]);
    expect(findSections("  ОБНОВЛЕНИЯ ")?.[0].id).toBe("updates");
  });

  it("находит несколько слов независимо от порядка, регистра и е/ё", () => {
    expect(findSections("событ   Журнал")?.[0].id).toBe("journal");
    expect(findSections("записи учетные")?.[0].id).toBe("users");
    expect(findSections("копия базы")?.[0].id).toBe("updates");
    expect(findSections("папка SMB")?.[0].id).toBe("storages");
  });

  it("отличает пустое поле от отсутствия результатов", () => {
    expect(findSections("   ")).toBeNull();
    expect(findSections("неттакогораздела")).toEqual([]);
  });
});
