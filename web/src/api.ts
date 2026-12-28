export type Profile = {
  city: string;
  diet: string;
  allergens: string[];
  budget: number;
  address?: string | null;
};
export type CartEdit = { version: number; dish_id: string; quantity: number };
export type Line = {
  dish_id: string;
  name: string;
  quantity: number;
  subtotal: number;
  allergens: string[];
};
export type Cart = {
  version: number;
  budget?: number;
  blocked_reason?: string | null;
  restaurant_name: string | null;
  total: number;
  items: Line[];
  eta_minutes: number | null;
};
export type Order = {
  order_id: string;
  restaurant_name: string;
  total: number;
  status: string;
  can_cancel?: boolean;
  items?: Line[];
};
export type Option = {
  requested_quantity?: number;
  spice_level: number;
  name: string;
  restaurant_name: string;
  price: number;
  rating: number;
  eta_minutes: number;
  allergens: string[];
};
export type Tool = { tool: string; ok?: boolean; elapsed_ms?: number };
export type Result = {
  status: string;
  error_source?: string;
  language?: 'en' | 'hinglish';
  message: string;
  turn_id: string;
  delivery?: { city: string; address: string | null };
  next_action?: string;
  cart?: Cart;
  options?: Option[];
  order?: Order;
  order_choices?: Order[];
  trace: Tool[];
  expires_at?: string;
};
export const blank: Cart = {
  version: 0,
  items: [],
  total: 0,
  restaurant_name: null,
  eta_minutes: null,
};
export const initial: Profile = {
  city: "Pune",
  diet: "veg",
  allergens: [],
  budget: 500,
};
export const diets: Record<string, string> = {
  veg: "Vegetarian",
  jain: "Jain",
  eggetarian: "Eggetarian",
  nonveg: "Non-vegetarian",
};
export const statusLabel = (s: string) => s.toLowerCase().replaceAll("_", " ");

async function request(
  path: string,
  token: string,
  body?: unknown,
  signal?: AbortSignal,
) {
  const res = await fetch("/api" + path, {
    method: body === undefined ? "GET" : "POST",
    signal,
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: "Bearer " + token } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok) {
    const error = await res.json().catch(() => ({}));
    const detail = Array.isArray(error.detail)
      ? error.detail.map((d: { msg: string }) => d.msg).join(", ")
      : error.detail;
    throw new Error(
      detail || "Cannot reach Twiggy. Check that the backend is running.",
    );
  }
  return res;
}

export async function api<T>(
  path: string,
  token = "",
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  return (await request(path, token, body, signal)).json();
}

export async function stream(
  path: string,
  token: string,
  body: unknown,
  signal: AbortSignal,
  onEvent: (event: string, data: unknown) => void,
) {
  const response = await request(path, token, body, signal);
  if (!response.body) throw new Error("Streaming unavailable");
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "",
    finished = false;
  try {
    while (!finished) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += value;
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop()!;
      for (const frame of frames) {
        const lines = frame.split(/\r?\n/);
        const name = lines
          .find((x) => x.startsWith("event:"))
          ?.slice(6)
          .trim();
        const raw = lines
          .filter((x) => x.startsWith("data:"))
          .map((x) => x.slice(5))
          .join("\n");
        if (!name || !raw) continue;
        const data = JSON.parse(raw);
        if (name === "error") throw new Error(data.message);
        onEvent(name, data);
        if (name === "done") finished = true;
      }
    }
    if (!finished)
      throw new Error(
        "Connection lost. Check your cart and orders before trying again.",
      );
  } finally {
    await reader.cancel();
  }
}
