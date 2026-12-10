const PHONE_CHARS = /^\+?[0-9\s()-]+$/;

export const PHONE_ERROR = "Перевірте номер телефону";

/**
 * Текст помилки для номера телефону або `null`, якщо номер правдоподібний.
 * Правила збігаються з бекендом (`phone_error` у contact_format.py): номер
 * будь-якої країни, 7–15 цифр, не самі нулі; для +380 — рівно 12.
 */
export function phoneError(raw: string): string | null {
  const value = raw.trim();
  if (!value) return null;
  if (!PHONE_CHARS.test(value)) return PHONE_ERROR;
  const digits = value.replace(/\D/g, "");
  if (digits.length < 7 || digits.length > 15 || !digits.replace(/0/g, "")) return PHONE_ERROR;
  if (value.startsWith("+380") && (digits.length !== 12 || !digits.slice(3).replace(/0/g, ""))) return PHONE_ERROR;
  return null;
}
