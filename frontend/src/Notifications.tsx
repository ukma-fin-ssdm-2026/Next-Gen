import { useCallback, useEffect, useState } from "react";
import { getNotificationSettings, startTelegramLink, unlinkTelegram, updateNotificationSettings } from "./api";
import type { NotificationSettings, NotificationSettingsUpdate } from "./types";
import "./notifications.css";

const POLL_MS = 3000;

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : "Не вдалося виконати запит";
}

export interface NotifyState {
  settings: NotificationSettings | null;
  busy: boolean;
  link: { url: string; until: number } | null;
  update: (payload: NotificationSettingsUpdate) => Promise<void>;
  connect: () => Promise<void>;
  cancelLink: () => void;
  disconnect: () => Promise<void>;
}

/** Спільний стан налаштувань: ним користуються блоки «Контакти» (Telegram) і «Сповіщення». */
export function useNotificationSettings(enabled: boolean, onError: (message: string) => void, onNotice: (message: string) => void): NotifyState {
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  const [busy, setBusy] = useState(false);
  const [link, setLink] = useState<{ url: string; until: number } | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    getNotificationSettings()
      .then((item) => { if (!cancelled) setSettings(item); })
      .catch((requestError) => { if (!cancelled) onError(errorMessage(requestError)); });
    return () => { cancelled = true; };
  }, [enabled, onError]);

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

  const update = useCallback((payload: NotificationSettingsUpdate) => run(() => updateNotificationSettings(payload)), [run]);
  const disconnect = useCallback(() => run(unlinkTelegram, "Telegram відключено"), [run]);
  const cancelLink = useCallback(() => setLink(null), []);
  const connect = useCallback(async () => {
    setBusy(true);
    try {
      const created = await startTelegramLink();
      setLink({ url: created.url, until: Date.now() + created.expires_in_seconds * 1000 });
    } catch (requestError) {
      onError(errorMessage(requestError));
    } finally {
      setBusy(false);
    }
  }, [onError]);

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

  return { settings, busy, link, update, connect, cancelLink, disconnect };
}

/** Сповіщення про нові повідомлення: лише галочки email і Telegram. */
export function NotificationsPanel({ state }: { state: NotifyState }) {
  const { settings, busy, update } = state;
  if (!settings) return null;
  const { telegram } = settings;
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
          <small>{settings.email_available ? `Листи на ${settings.email}` : "Work in progress"}</small>
        </span>
      </label>

      <label className="notify-row">
        <input type="checkbox" checked={telegram.linked && settings.telegram_enabled} disabled={busy || !telegram.linked} onChange={(event) => void update({ telegram_enabled: event.target.checked })} />
        <span>
          <strong>Telegram{telegram.linked && telegram.username ? ` · @${telegram.username}` : ""}</strong>
          <small>{!telegram.available ? "Telegram-сповіщення на сервері ще не налаштовані" : telegram.linked ? "Сповіщення приходитимуть у чат із ботом" : "Спершу підключіть Telegram у блоці «Контакти»"}</small>
        </span>
      </label>
    </section>
  );
}

type ContactKey = "email" | "telegram" | "phone" | "location";

const CONTACT_OPTIONS: { key: ContactKey; label: string }[] = [
  { key: "email", label: "Пошта" },
  { key: "telegram", label: "Telegram" },
  { key: "phone", label: "Телефон" },
  { key: "location", label: "Локація" },
];

/** Які контакти зараз бачать покупці: прапорець «приховано» інвертується в «показано». */
function shownContacts(settings: NotificationSettings, hasPhone: boolean, hasLocation: boolean): Record<ContactKey, boolean> {
  const { telegram } = settings;
  return {
    email: !settings.email_contact_hidden,
    telegram: telegram.linked && Boolean(telegram.username) && !telegram.contact_hidden,
    phone: hasPhone && !settings.phone_contact_hidden,
    location: hasLocation && !settings.location_contact_hidden,
  };
}

/** Вибір контактів, які бачать покупці: пошта, Telegram, телефон, локація (можна кілька). Зберігається одразу. */
export function TelegramContacts({ state, hasPhone, hasLocation }: { state: NotifyState; hasPhone: boolean; hasLocation: boolean }) {
  const { settings, busy, update, disconnect } = state;
  if (!settings) return null;
  const { telegram } = settings;
  const usable = telegram.linked && Boolean(telegram.username);
  const shown = shownContacts(settings, hasPhone, hasLocation);
  const hiddenFlag: Record<ContactKey, keyof NotificationSettingsUpdate> = {
    email: "email_contact_hidden",
    telegram: "telegram_contact_hidden",
    phone: "phone_contact_hidden",
    location: "location_contact_hidden",
  };
  // Пошта або Telegram мають лишатися завжди: останній з двох не вимикається.
  const lastOfTwo = (key: ContactKey) =>
    (key === "email" && shown.email && !shown.telegram) || (key === "telegram" && shown.telegram && !shown.email);
  const unavailable = (key: ContactKey) =>
    (key === "telegram" && !usable) || (key === "phone" && !hasPhone) || (key === "location" && !hasLocation) || lastOfTwo(key);
  const hints: string[] = [];
  if (telegram.available && !telegram.linked) hints.push("Telegram недоступний: підключіть його нижче.");
  else if (telegram.linked && !usable) hints.push("У вашому Telegram немає username, тому в оголошеннях його не буде видно.");
  if (usable) hints.push("Пошта або Telegram мають лишатися завжди.");
  if (!hasPhone) hints.push("Щоб показувати телефон, вкажіть його вище.");
  if (!hasLocation) hints.push("Щоб показувати локацію, вкажіть її вище.");

  return (
    <fieldset className="notify-block contact-choice">
      <legend>Що бачать покупці</legend>
      <div className="contact-choice-options">
        {CONTACT_OPTIONS.map((option) => (
          <label key={option.key} className="contact-choice-option">
            <input type="checkbox" checked={shown[option.key]} disabled={busy || unavailable(option.key)} onChange={(event) => void update({ [hiddenFlag[option.key]]: !event.target.checked })} />
            <span>{option.label}</span>
          </label>
        ))}
      </div>
      {hints.length > 0 && <small>{hints.join(" ")}</small>}
      {telegram.linked && (
        <button className="button button-text" type="button" disabled={busy} onClick={() => void disconnect()}>Відключити Telegram{usable ? ` · @${telegram.username}` : ""}</button>
      )}
    </fieldset>
  );
}

/** Що покупці побачать як контакт оголошення — за налаштуваннями профілю. */
export function useContactPreview(email: string, phone: string, location: string): string {
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  useEffect(() => {
    let cancelled = false;
    getNotificationSettings()
      .then((item) => { if (!cancelled) setSettings(item); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, []);
  if (!settings) return email;
  const shown = shownContacts(settings, Boolean(phone.trim()), Boolean(location.trim()));
  const parts = [
    shown.email ? email : "",
    shown.telegram && settings.telegram.username ? `@${settings.telegram.username}` : "",
    shown.phone ? phone.trim() : "",
    shown.location ? location.trim() : "",
  ].filter(Boolean);
  return parts.length ? parts.join(" · ") : "Нічого не показується";
}

/** Кнопка підключення Telegram у кінці блоку «Контакти»; для підключеного Telegram нічого не показує. */
export function TelegramConnect({ state }: { state: NotifyState }) {
  const { settings, busy, link, connect, cancelLink } = state;
  if (!settings || !settings.telegram.available || settings.telegram.linked) return null;
  return (
      <div className="notify-block">
        <div className="notify-connect">
          <p className="form-hint">Відкриється наш бот, натисніть там <strong>Start</strong>. Тоді ваш @username можна показувати в оголошеннях, а сповіщення приходитимуть у Telegram.</p>
          {link ? (
            <>
              <a className="button button-primary" href={link.url} target="_blank" rel="noreferrer">Відкрити бота в Telegram</a>
              <p className="form-hint">Після Start повертайтеся сюди: сторінка сама побачить підключення. Посилання діє 10 хвилин.</p>
              <button className="button button-text" type="button" onClick={cancelLink}>Скасувати</button>
            </>
          ) : (
            <button className="button button-primary" type="button" disabled={busy} onClick={() => void connect()}>Підключити Telegram</button>
          )}
        </div>
      </div>
  );
}
