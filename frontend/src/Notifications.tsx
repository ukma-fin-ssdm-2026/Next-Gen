import { useCallback, useEffect, useState } from "react";
import { getNotificationSettings, startTelegramLink, unlinkTelegram, updateNotificationSettings } from "./api";
import type { NotificationSettings, NotificationSettingsUpdate } from "./types";
import "./notifications.css";

const POLL_MS = 3000;

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Не вдалося виконати запит";
}

/** Налаштування сповіщень: email, Telegram (через посилання на бота) і видимість Telegram в оголошеннях. */
export function NotificationsPanel({ onError, onNotice }: {
  onError: (message: string) => void;
  onNotice: (message: string) => void;
}) {
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState<{ url: string; until: number } | null>(null);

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

  async function connectTelegram() {
    setBusy(true);
    try {
      const created = await startTelegramLink();
      setLink({ url: created.url, until: Date.now() + created.expires_in_seconds * 1000 });
    } catch (requestError) {
      onError(errorMessage(requestError));
    } finally {
      setBusy(false);
    }
  }

  // Поки чекаємо Start у боті, раз на кілька секунд питаємо сервер, чи вже прив'язано.
  const waiting = link !== null && !settings?.telegram.linked;
  useEffect(() => {
    if (!link || !waiting) return;
    const timer = window.setInterval(() => {
      if (Date.now() > link.until) { setLink(null); return; }
      getNotificationSettings()
        .then((item) => {
          if (!item.telegram.linked) return;
          setSettings(item);
          setLink(null);
          onNotice("Telegram підключено");
        })
        .catch(() => undefined);
    }, POLL_MS);
    return () => window.clearInterval(timer);
  }, [link, waiting, onNotice]);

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
            {telegram.username && !telegram.contact_hidden && (
              <label className="notify-row">
                <input type="checkbox" checked={settings.email_contact_hidden} disabled={busy} onChange={(event) => void update({ email_contact_hidden: event.target.checked })} />
                <span>
                  <strong>Приховати пошту в оголошеннях</strong>
                  <small>Покупці бачитимуть лише ваш Telegram. Якщо приховати й Telegram, пошту буде показано знову.</small>
                </span>
              </label>
            )}
            {telegram.username ? (
              <label className="notify-row">
                <input type="checkbox" checked={!telegram.contact_hidden} disabled={busy} onChange={(event) => void update({ telegram_contact_hidden: !event.target.checked })} />
                <span>
                  <strong>Використовувати Telegram в оголошеннях</strong>
                  <small>Ваш @{telegram.username} показується покупцям поруч із поштою. Змінити його не можна, лише вимкнути.</small>
                </span>
              </label>
            ) : (
              <p className="form-hint">У вашому Telegram немає username, тому в оголошеннях його не буде видно. Сповіщення працюватимуть.</p>
            )}
            <button className="button button-text" type="button" disabled={busy} onClick={() => void run(unlinkTelegram, "Telegram відключено")}>Відключити Telegram</button>
          </>
        ) : (
          <div className="notify-connect">
            <p className="form-hint">Підключіть Telegram: відкриється наш бот, натисніть там <strong>Start</strong>. Тоді сповіщення приходитимуть у Telegram, а ваш @username автоматично показуватиметься в контактах оголошень.</p>
            {link ? (
              <>
                <a className="button button-primary" href={link.url} target="_blank" rel="noreferrer">Відкрити бота в Telegram</a>
                <p className="form-hint">Після Start повертайтеся сюди: сторінка сама побачить підключення. Посилання діє 10 хвилин.</p>
                <button className="button button-text" type="button" onClick={() => setLink(null)}>Скасувати</button>
              </>
            ) : (
              <button className="button button-primary" type="button" disabled={busy} onClick={() => void connectTelegram()}>Підключити Telegram</button>
            )}
          </div>
        )}
      </div>
      <p className="notify-saved">Налаштування сповіщень зберігаються одразу, окремо від кнопки «Зберегти профіль».</p>
    </section>
  );
}

/** Галочка «Використовувати Telegram» у блоці контактів: керує тим самим налаштуванням, що й профіль. */
export function UseTelegramToggle({ onError }: { onError: (message: string) => void }) {
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    getNotificationSettings()
      .then((item) => { if (!cancelled) setSettings(item); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);

  if (!settings || !settings.telegram.available) return null;
  const { telegram } = settings;
  const usable = telegram.linked && Boolean(telegram.username);

  async function toggle(use: boolean) {
    setBusy(true);
    try {
      setSettings(await updateNotificationSettings({ telegram_contact_hidden: !use }));
    } catch (requestError) {
      onError(errorMessage(requestError));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="notify-block use-telegram">
      <label className="notify-row">
        <input type="checkbox" checked={usable && !telegram.contact_hidden} disabled={busy || !usable} onChange={(event) => void toggle(event.target.checked)} />
        <span>
          <strong>Використовувати Telegram{usable ? ` · @${telegram.username}` : ""}</strong>
          <small>{usable ? "Покупці побачать ваш Telegram поруч із поштою." : "Підключіть Telegram у налаштуваннях профілю, щоб показувати його в оголошеннях."}</small>
        </span>
      </label>
    </div>
  );
}
