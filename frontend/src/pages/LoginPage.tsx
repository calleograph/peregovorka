import { Suspense, lazy } from "react";
import { type Me } from "../api";
import LoginForm from "../components/LoginForm";
import { CookieNotice, LoginFooter, type BuildInfo } from "../components/ProductInfo";
import { Icon } from "../components/Icons";
import { useSite } from "../site";

// Фон — только здесь (после входа компонент размонтируется); отдельный чанк, чтобы не утяжелять основной пакет
const LoginScenes = lazy(() => import("../components/LoginScenes"));            // фон: четыре сцены (компьютер) или статичная «волна» (телефон, планшет)

/** Страница входа: бренд, одна фраза, форма и мелкая служебная строка. Всё остальное — внутри продукта. */
export default function LoginPage({ onLogin, info }: { onLogin: (m: Me) => void; info: BuildInfo | null }) {
  const site = useSite();
  return (
    <div className="login-simple login-px">
      <Suspense fallback={null}><LoginScenes /></Suspense>
      <main className="login-center">
        <div className="px-shell">
          <div className="px-brand">
            {site.assets.logo
              ? <img className="px-logo" src={site.assets.logo} alt={site.name} draggable={false} />
              : <><span className="px-mark" aria-hidden><Icon name="video" size={34} /></span><div className="px-name">{site.name}</div></>}
            <p className="px-tag">{site.subtitle}</p>
          </div>
          <LoginForm onLogin={onLogin} />
        </div>
      </main>
      <LoginFooter info={info} />
      <CookieNotice />
    </div>
  );
}
