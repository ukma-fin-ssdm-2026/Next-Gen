import { useCallback, useEffect, useRef, useState } from "react";
import { getNotificationSettings, linkTelegram, unlinkTelegram, updateNotificationSettings } from "./api";
import type { NotificationSettings, NotificationSettingsUpdate, TelegramLoginData } from "./types";
import "./notifications.css";

type TelegramWindow = Window & { onTelegramAuth?: (data: TelegramLoginData) => void };

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Не вдалося виконати запит";
}

/** Налаштування сповіщень: email, Telegram (через Login Widget) і видимість Telegram в оголошеннях. */
export function NotificationsPanel({ onError, onNotice }: {
  onError: (message: string) => void;
  onNotice: (message: string) => void;
}) {
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const widgetHost = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    getNotificationSettings()
      .then((item) => { if (!cancelled) setSettings(item); })
      .catch((requestError) => { if (!cancelled) onError(errorMessage(requestError)); });
    return () => { cancelled = true; };
  }, [onError]);

  const run = useCallback(async (action: () => Promise<NotificationSettings>, success?: string) => {
    setBusy(true);
    try {
      setSettings(await action());
      if (success) onNotice(success);
    } catch (requestError) {
      onError(errorMessage(requestError));
    } finally {
      setBusy(false);
    }
  }, [onError, onNotice]);

  const botUsername = settings?.telegram.available && !settings.telegram.linked ? settings.telegram.bot_username : null;
  useEffect(() => {
    const host = widgetHost.current;
    if (!host || !botUsername) return;
    const target = window as TelegramWindow;
    target.onTelegramAuth = (data) => { void run(() => linkTelegram(data), "Telegram підключено"); };
    const script = document.createElement("script");
    script.async = true;
    script.src = "https://telegram.org/js/telegram-widget.js?22";
    script.setAttribute("data-telegram-login", botUsername);
    script.setAttribute("data-size", "large");
    script.setAttribute("data-radius", "10");
    script.setAttribute("data-request-access", "write");
    script.setAttribute("data-onauth", "onTelegramAuth(user)");
    host.appendChild(script);
    return () => { host.replaceChildren(); delete target.onTelegramAuth; };
  }, [botUsername, run]);

  if (!settings) return null;
  const { telegram } = settings;
  const update = (payload: NotificationSettingsUpdate) => run(() => updateNotificationSettings(payload));

  return (
    <section className="form-block notify-block" aria-labelledby="notify-title">
      <div className="form-block-head">
        <div>
          <h2 id="notify-title">Сповіщення</h2>
          <p className="form-hint">Повідомимо про нове повідомлення в чаті, не частіше ніж раз на кілька хвилин на розмову. Тексту повідомлень у сповіщеннях немає.</p>
        </div>
      </div>

      <label className="notify-row">
        <input type="checkbox" checked={settings.email_enabled} disabled={busy || !settings.email_available} onChange={(event) => void update({ email_enabled: event.target.checked })} />
        <span>
          <strong>Email</strong>
          <small>{settings.email_available ? `Листи на ${settings.email}` : "Пошта на сервері ще не налаштована"}</small>
        </span>
      </label>

      <div className="notify-telegram">
        {!telegram.available ? (
          <p className="form-hint">Telegram-сповіщення на сервері ще не налаштовані.</p>
        ) : telegram.linked ? (
          <>
            <label className="notify-row">
              <input type="checkbox" checked={settings.telegram_enabled} disabled={busy} onChange={(event) => void update({ telegram_enabled: event.target.checked })} />
              <span>
                <strong>Telegram{telegram.username ? ` · @${telegram.username}` : ""}</strong>
                <small>Сповіщення приходитимуть у чат із ботом</small>
              </span>
            </label>
            {telegram.username ? (
              <label className="notify-row">
                <input type="checkbox" checked={telegram.contact_hidden} disabled={busy} onChange={(event) => void update({ telegram_contact_hidden: event.target.checked })} />
                <span>
                  <strong>Приховати Telegram в оголошеннях</strong>
                  <small>За замовчуванням ваш @{telegram.username} автоматично показується в контактах оголошень. Змінити його не можна, лише приховати.</small>
                </span>
              </label>
            ) : (
              <p className="form-hint">У вашому Telegram немає username, тому в оголошеннях його не буде видно. Сповіщення працюватимуть.</p>
            )}
            <button className="button button-text" type="button" disabled={busy} onClick={() => void run(unlinkTelegram, "Telegram відключено")}>Відключити Telegram</button>
          </>
        ) : (
          <div className="notify-connect">
            <p className="form-hint">Увійдіть через Telegram, щоб отримувати сповіщення й автоматично показувати свій @username в оголошеннях.</p>
            <div ref={widgetHost} className="notify-widget" />
          </div>
        )}
      </div>
    </section>
  );
}
