// Формат пакованого контакту. Ті самі префікси використовує бекенд
// (src/domain/contact_format.py); збіг префіксів перевіряє tests/test_contact_format_contract.py.
export const PHONE_PREFIX = "Тел.: ";
export const LOCATION_PREFIX = "Локація: ";

// Бекенд зберігає один рядок contact (до 200 символів), тому телефон і локацію
// пакуємо в нього окремими рядками; старі односкладові контакти читаються як є.
export function packContact(parts: { main: string; phone: string; location: string }): string {
  return [
    parts.main.trim(),
    parts.phone.trim() ? `${PHONE_PREFIX}${parts.phone.trim()}` : "",
    parts.location.trim() ? `${LOCATION_PREFIX}${parts.location.trim()}` : "",
  ].filter(Boolean).join("\n");
}

export function unpackContact(raw: string): { main: string; phone: string; location: string } {
  const result = { main: "", phone: "", location: "" };
  const rest: string[] = [];
  raw.split("\n").forEach((line) => {
    const value = line.trim();
    if (value.startsWith(PHONE_PREFIX)) result.phone = value.slice(PHONE_PREFIX.length).trim();
    else if (value.startsWith(LOCATION_PREFIX)) result.location = value.slice(LOCATION_PREFIX.length).trim();
    else if (value) rest.push(value);
  });
  result.main = rest.join(" ");
  return result;
}
