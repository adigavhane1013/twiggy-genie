import { createRoot } from "react-dom/client";
import { useEffect, useState, useRef, type ReactNode } from "react";
import { motion } from "motion/react";
import {
  ArrowUp,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  Clock3,
  CircleHelp,
  Leaf,
  LogOut,
  MapPin,
  Menu,
  MessageCircle,
  Mic,
  Plus,
  ReceiptText,
  ShoppingBag,
  SlidersHorizontal,
  Sparkles,
  UserRound,
  X,
  Wallet,
  ShieldCheck,
  LoaderCircle,
  Truck,
  Star,
  Trash2,
  Minus,
} from "lucide-react";
import { Logo, Genie, EmptyBag } from "./art";
import {
  api,
  blank,
  initial,
  stream,
  diets,
  statusLabel,
  type Cart,
  type CartEdit,
  type Order,
  type Result,
  type Tool,
} from "./api";
import { AccountForm, guest, type Account, type Page } from "./account";
import "./style.css";

type Exchange = {
  prompt: string;
  text: string;
  tools: Tool[];
  result?: Result;
  failed?: boolean;
};
type Chat = { id: number; entries: Exchange[] };
type Speech = {
  start: () => void;
  stop: () => void;
  onresult: (e: { results: { transcript: string }[][] }) => void;
  onerror: () => void;
  onend: () => void;
  lang: string;
};
const SpeechAPI = (
  window as unknown as { webkitSpeechRecognition?: new () => Speech }
).webkitSpeechRecognition;
const cards = [
  [
    "Something spicy",
    "1631452180519-c014fe946bc7",
    "Order something spicy under ₹300 that arrives within 30 minutes",
  ],
  [
    "Light & fresh",
    "1512621776951-a57141f2eefd",
    "Show me light vegetarian meals",
  ],
  ["Sweet cravings", "1551024506-0bccd828d307", "Show me desserts under ₹200"],
];
const titles = {
  login: "Sign in",
  signup: "Create account",
  preferences: "Food preferences",
  orders: "My orders",
  help: "How Genie works",
  nav: "Menu",
  cart: "Your cart",
};
const emptyAccount = { token: "", email: "", profile: initial };
const sessionKey = "twiggy-tab-v1";
function load() {
  try {
    return JSON.parse(sessionStorage.getItem(sessionKey) || "{}");
  } catch {
    return {};
  }
}
function Modal({
  title,
  close,
  children,
}: {
  title: string;
  close: () => void;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current!;
    d.showModal();
    return () => d.close();
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={close}
      onClick={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <section>
        <div className="row mb-5">
          <h2>{title}</h2>
          <button className="icon" onClick={close} aria-label="Close">
            <X />
          </button>
        </div>
        {children}
      </section>
    </dialog>
  );
}

function Delivery({ order }: { order: Order }) {
  const stages = [
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
  ];
  return (
    <div className="delivery" aria-live="polite">
      <div className="flex gap-2 items-center">
        <Truck size={18} />
        <strong className="capitalize">{statusLabel(order.status)}</strong>
      </div>
      {order.status !== "CANCELLED" && (
        <div className="flex gap-1 my-3">
          {stages.map((x, i) => (
            <i
              key={x}
              className={i <= stages.indexOf(order.status) ? "lit" : ""}
            />
          ))}
        </div>
      )}
      {order.restaurant_name} · ₹{order.total}
    </div>
  );
}

function Bubble({
  entry,
  active,
  send,
  order,
}: {
  entry: Exchange;
  active: boolean;
  send: (s: string) => void;
  order?: Order;
}) {
  const result = entry.result;
  return (
    <div className="exchange">
      <div className="mine">{entry.prompt}</div>
      <div className="flex items-start gap-3">
        <span className="orb">
          <Sparkles size={17} />
        </span>
        <div className="flex-1 min-w-0 space-y-3">
          <strong>Genie</strong>
          {!!entry.tools.length && (
            <details>
              <summary>
                {entry.tools.length} tool {entry.tools.length === 1 ? "call" : "calls"} <ChevronDown size={13} />
              </summary>
              {entry.tools.map((t, i) => (
                <div key={i} className="row">
                  <code>{t.tool}</code>
                  <span>
                    {t.ok === undefined
                      ? "Running…"
                      : t.ok
                        ? t.elapsed_ms + " ms"
                        : "Failed"}
                  </span>
                </div>
              ))}
            </details>
          )}
          <p className={result?.order_choices ? "whitespace-pre-line" : undefined} role={entry.failed ? "alert" : undefined}>
            {entry.text || "Looking into it…"}
          </p>
          {result?.options?.map((d, i) => (
            <button
              key={i}
              className="option"
              disabled={!active}
              onClick={() => send(result.language === "hinglish" ? `${i + 1} wala` : `Option ${i + 1}`)}
            >
              <b>
                {i + 1}. {d.name} · {d.requested_quantity && d.requested_quantity > 1
                  ? `${d.requested_quantity} × ₹${d.price} = ₹${d.requested_quantity * d.price}`
                  : `₹${d.price}`}
              </b>
              <br />
              {d.restaurant_name} · {d.eta_minutes} min · ★ {d.rating} · Spice {d.spice_level}/5
              <br />
              Listed allergens: {d.allergens.join(", ") || "None"}
              <br />
              <span>{result.language === "hinglish" ? "Review ke liye select karein →" : "Select for review →"}</span>
            </button>
          ))}
          {result?.status === "preview" && result.cart && (
            <div className="review">
              <b>{result.cart.restaurant_name}</b>
              {result.cart.items.map((x) => (
                <div key={x.dish_id}>
                  <div className="row">
                    <span>
                      {x.quantity} × {x.name}
                    </span>
                    <b>₹{x.subtotal}</b>
                  </div>
                  <small>
                    Listed allergens: {x.allergens.join(", ") || "None"}
                  </small>
                </div>
              ))}
              <small>
                {result.cart.eta_minutes} min · Simulated delivery
                {result.delivery && (
                  <> to {result.delivery.address || result.delivery.city}</>
                )}
              </small>
              {active && (
                <div className="flex gap-2 flex-wrap mt-3">
                  <button className="primary" onClick={() => send(result.language === "hinglish" ? (result.next_action === "approve_amount" ? "Haan" : "Haan, order kar do") : "Yes")}>
                    {result.next_action === "approve_amount"
                      ? (result.language === "hinglish" ? "Amount approve karein" : "Approve amount")
                      : (result.language === "hinglish" ? "Order place karein" : "Place order")}{" "}
                    · ₹{result.cart.total}
                  </button>
                  <button className="chip" onClick={() => send(result.language === "hinglish" ? "Nahi" : "No")}>
                    {result.language === "hinglish" ? "Nahi, thanks" : "No thanks"}
                  </button>
                </div>
              )}
            </div>
          )}
          {result?.order_choices && active && (
            <div className="flex gap-2 flex-wrap">
              {result.order_choices.map((choice, i) => (
                <button key={choice.order_id} className="chip"
                  onClick={() => send(String(i + 1))}>
                  Order {i + 1}
                </button>
              ))}
            </div>
          )}
          {result?.order && <Delivery order={order || result.order} />}
          {result?.status === "cancel_preview" && active && (
            <div className="flex gap-2 flex-wrap">
              {(order || result.order)?.can_cancel ? (
                <button className="primary" onClick={() => send(result.language === "hinglish" ? "Haan, cancel kar do" : "Yes, cancel it")}>
                  {result.language === "hinglish" ? "Cancellation confirm karein" : "Confirm cancellation"}
                </button>
              ) : <small>This order is no longer eligible for cancellation.</small>}
              <button className="chip" onClick={() => send(result.language === "hinglish" ? "Nahi, cancel mat karo" : "No, keep it")}>
                {result.language === "hinglish" ? "Order rakhein" : "Keep order"}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

function App() {
  const [saved] = useState(load);
  const [account, setAccount] = useState<Account>(
    saved.account || emptyAccount,
  );
  const [chats, setChats] = useState<Chat[]>(saved.chats || []);
  const [selected, select] = useState<number | null>(saved.selected ?? null);
  const [cart, setCart] = useState<Cart>(blank);
  const [orders, setOrders] = useState<Order[]>([]);
  const [page, open] = useState<Page>(null);
  const [draft, write] = useState("");
  const [error, fail] = useState("");
  const [busy, setBusy] = useState(false);
  const [voice, listening] = useState(false);
  const mic = useRef<Speech | null>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const sending = useRef(false);
  const [turn, updateTurn] = useState<string | undefined>(saved.turn);
  const { profile: p, token } = account;
  const activeBudget = cart.budget ?? (token ? undefined : p.budget);
  const entries = chats.find((c) => c.id === selected)?.entries || [];
  const last = entries.at(-1);
  const hasDelivery = orders.some((o) => o.status === "DELIVERED");
  const activeOrders = orders.filter(
    (o) => !["CANCELLED", "DELIVERED"].includes(o.status),
  );
  const watching = activeOrders.map((o) => o.order_id).join(",");
  const [retry, reconnect] = useState(0);

  function changeAccount(next: Account) {
    sessionStorage.removeItem(sessionKey);
    setAccount(next);
    setChats([]);
    select(null);
    updateTurn(undefined);
    setOrders([]);
    setCart(blank);
    write("");
    open(null);
    fail("");
  }
  useEffect(() => {
    if (!busy)
      sessionStorage.setItem(
        sessionKey,
        JSON.stringify({ account, chats: chats.slice(0, 20), selected, turn }),
      );
  }, [account, chats, selected, turn, busy]);
  useEffect(() => {
    if (!token) return;
    let ignore = false;
    Promise.all([
      api<Cart>("/cart", token),
      api<{ orders: Order[] }>("/orders?limit=100", token),
    ])
      .then(([c, h]) => {
        if (!ignore && !sending.current) {
          setCart(c);
          setOrders(h.orders);
        }
      })
      .catch((e) => {
        if (ignore) return;
        if (e.message.includes("expired token")) changeAccount(emptyAccount);
        fail(e.message);
      });
    return () => {
      ignore = true;
    };
  }, [token, retry]);
  useEffect(() => {
    if (!token || !watching) return;
    const control = new AbortController();
    for (const id of watching.split(",")) {
      stream(
        "/genie/orders/" + id + "/stream",
        token,
        undefined,
        control.signal,
        (name, data) => {
          if (name === "order")
            setOrders((old) =>
              old.map((o) =>
                o.order_id === id ? { ...o, ...(data as Order) } : o,
              ),
            );
        },
      ).catch(() => {
        if (!control.signal.aborted)
          fail("Tracking interrupted. Refresh to reconnect.");
      });
    }
    return () => control.abort();
  }, [token, watching, retry]);
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [entries, selected]);
  function choose(id: number | null) {
    if (busy) return;
    select(id);
    write("");
    open(null);
    fail("");
    if (id !== selected || id === null) updateTurn(undefined);
    input.current?.focus();
  }
  function editLine(line: Cart["items"][number], quantity: number) {
    const text = quantity === 0
      ? `Remove ${line.name}`
      : `Set quantity of ${line.name} to ${quantity}`;
    void send(text, { version: cart.version, dish_id: line.dish_id, quantity });
  }
  async function send(value: string, cart_edit?: CartEdit) {
    const prompt = value.trim();
    if (!prompt || sending.current) return;
    sending.current = true;
    setBusy(true);
    write("");
    open(null);
    fail("");
    const id = selected ?? Date.now();
    select(id);
    let current: Exchange = { prompt, text: "", tools: [] };
    function refresh() {
      const entry = { ...current, tools: [...current.tools] };
      setChats((old) => [
        { id, entries: [...entries, entry] },
        ...old.filter((c) => c.id !== id),
      ]);
    }
    refresh();
    const control = new AbortController();
    const timer = setTimeout(() => control.abort(), 120000);
    let reconcile = false;
    try {
      const session = token ? account : await guest(p);
      if (!token) setAccount(session);
      updateTurn(undefined);
      await stream(
        "/genie/chat/stream",
        session.token,
        { text: prompt, reply_to: turn, cart_edit },
        control.signal,
        (event, data) => {
          const tool = data as Tool;
          if (event === "tool_start") current.tools.push(tool);
          if (event === "tool_end")
            current.tools[current.tools.length - 1] = tool;
          if (event === "cart") setCart(data as Cart);
          if (event === "cart_cleared")
            setCart((old) => ({ ...blank, budget: old.budget }));
          if (event === "text") current.text += (data as { text: string }).text;
          if (event === "done") {
            const result = data as Result;
            current.result = result;
            reconcile = !!result.error_source;
            current.tools = result.trace;
            if (!current.text) current.text = result.message;
            updateTurn(result.turn_id);
            if (result.order)
              setOrders((old) => [
                result.order!,
                ...old.filter((o) => o.order_id !== result.order!.order_id),
              ]);
          }
          refresh();
        },
      );
      // Some turns change shared restrictions without emitting a cart event.
      // Read the committed state after the turn, including for an empty cart.
      if (!reconcile) {
        try {
          setCart(await api<Cart>("/cart", session.token, undefined, control.signal));
        } catch {
          reconcile = true;
          fail("Could not refresh the cart. Reconnecting…");
        }
      }
    } catch (e) {
      current.failed = true;
      current.text = (e as Error).message + " Check your cart before retrying.";
      refresh();
      reconcile = true;
    } finally {
      clearTimeout(timer);
      sending.current = false;
      setBusy(false);
      if (reconcile) reconnect((n) => n + 1);
    }
  }
  function speak() {
    if (!SpeechAPI) return;
    if (voice) {
      mic.current?.stop();
      return;
    }
    const s = (mic.current = new SpeechAPI());
    s.lang = "en-IN";
    s.onresult = (e) => write(e.results[0][0].transcript);
    s.onerror = () =>
      fail("Voice input unavailable. Please type your request.");
    s.onend = () => listening(false);
    listening(true);
    s.start();
  }
  const nav = (
    <div className="navBody">
      <button
        className="primary w-full"
        disabled={busy}
        onClick={() => choose(null)}
      >
        <Plus />
        New chat
      </button>
      <button className="navLink" onClick={() => open("orders")}>
        <ReceiptText />
        My orders
      </button>
      <button
        className="navLink"
        disabled={busy}
        onClick={() => open("preferences")}
      >
        <SlidersHorizontal />
        Preferences
      </button>
      <div className="recent">Recent chats</div>
      <div className="history">
        {chats.length ? (
          chats.map((c) => (
            <button
              key={c.id}
              className={"navLink " + (c.id === selected ? "on" : "")}
              disabled={busy}
              onClick={() => choose(c.id)}
            >
              <MessageCircle />
              <span className="truncate">{c.entries[0].prompt}</span>
            </button>
          ))
        ) : (
          <p>Your conversations will appear here.</p>
        )}
      </div>
      <button className="navLink" onClick={() => open("help")}>
        <CircleHelp />
        How Genie works
      </button>
      <div className="account">
        <button
          disabled={busy}
          onClick={() => open(account.email ? "preferences" : "login")}
        >
          <span className="avatar">
            <UserRound />
          </span>
          <span className="truncate">
            {account.email || "Guest user"}
            <small>
              {account.email ? "View profile" : "Sign in or register"}
            </small>
          </span>
        </button>
        {account.email ? (
          <button
            aria-label="Sign out"
            disabled={busy}
            onClick={() => changeAccount(emptyAccount)}
          >
            <LogOut />
          </button>
        ) : (
          <ChevronRight size={16} />
        )}
      </div>
    </div>
  );
  const basket = (
    <div className="basket">
      {activeOrders.map((o) => (
        <Delivery key={o.order_id} order={o} />
      ))}
      {!cart.items.length ? (
        <div className="empty">
          <EmptyBag />
          <h3>Your cart is empty</h3>
          <p>Tell Genie what you’re craving to get started.</p>
        </div>
      ) : (
        <div className="lines space-y-4">
          <h3>{cart.restaurant_name}</h3>
          {cart.items.map((x) => (
            <div key={x.dish_id} className="space-y-2">
              <div className="row">
                <strong>{x.name}</strong>
                <b>₹{x.subtotal}</b>
              </div>
              <small>
                Listed allergens: {x.allergens.join(", ") || "None"}
              </small>
              <div className="stepper">
                <button
                  disabled={busy}
                  aria-label={`${x.quantity === 1 ? "Remove" : "Decrease"} ${x.name}`}
                  onClick={() => editLine(x, x.quantity - 1)}
                >
                  {x.quantity === 1 ? <Trash2 /> : <Minus />}
                </button>
                {x.quantity}
                <button
                  disabled={busy}
                  aria-label={`Increase ${x.name}`}
                  onClick={() => editLine(x, x.quantity + 1)}
                >
                  <Plus />
                </button>
                {x.quantity > 1 && (
                  <button
                    disabled={busy}
                    aria-label={`Remove ${x.name}`}
                    onClick={() => editLine(x, 0)}
                  >
                    <Trash2 />
                  </button>
                )}
              </div>
            </div>
          ))}
          <div className="row">
            <span>Estimated delivery</span>
            <b>{cart.eta_minutes} min</b>
          </div>
          <div className="row">
            <strong>Total</strong>
            <b>₹{cart.total}</b>
          </div>
          {cart.blocked_reason && <p role="alert">{cart.blocked_reason}</p>}
          <button
            className="primary w-full"
            disabled={busy || !!cart.blocked_reason}
            onClick={() => send("preview")}
          >
            Review cart
          </button>
        </div>
      )}
      <div className="prefs">
        <div className="row mb-4">
          <b>Saved preferences</b>
          <button
            className="link"
            disabled={busy}
            onClick={() => open("preferences")}
          >
            {account.email ? "View" : "Edit"}
          </button>
        </div>
        <div>
          <Leaf />
          {diets[p.diet]}
        </div>
        <div>
          <ShieldCheck />
          {p.allergens.length
            ? "Avoid " + p.allergens.join(", ")
            : "No allergens set"}
        </div>
        <div>
          <Wallet />
          {activeBudget === undefined ? "Checking active budget…" : `₹${activeBudget} active budget`}
        </div>
        {activeBudget !== p.budget && (
          <p className="budget-note">Saved budget: ₹{p.budget}. Chat limits apply across chats.</p>
        )}
        {token && (
          <>
            <button
              className="link reset-limits"
              disabled={busy || cart.items.length > 0 || cart.budget === undefined}
              onClick={() => send("reset chat restrictions")}
            >
              Reset chat limits
            </button>
            <p className="budget-note">
              {cart.items.length
                ? "Empty your cart to reset chat limits."
                : "Clears chat limits only. Saved preferences still apply."}
            </p>
          </>
        )}
      </div>
    </div>
  );
  const count = cart.items.reduce((sum, x) => sum + x.quantity, 0);
  return (
    <div className="shell">
      <aside>
        <Logo />
        {nav}
      </aside>
      <main>
        <header>
          <button
            className="mobile icon"
            aria-label="Menu"
            onClick={() => open("nav")}
          >
            <Menu />
          </button>
          <div className="flex items-center gap-2">
            <Sparkles className="accent" size={21} fill="currentColor" />
            <b>Genie</b>
            <span className="tag">AI assistant</span>
          </div>
          <button
            className="location"
            disabled={busy}
            onClick={() => open("preferences")}
          >
            <MapPin size={18} />
            {p.city}
            <ChevronDown size={15} />
          </button>
          <button
            className="cartToggle icon"
            aria-label="Cart"
            onClick={() => open("cart")}
          >
            <ShoppingBag />
            {count > 0 && <span>{count}</span>}
          </button>
        </header>
        {error && (
          <div className="banner">
            {error}{" "}
            <button
              onClick={() => {
                fail("");
                reconnect((n) => n + 1);
              }}
            >
              Refresh
            </button>
          </div>
        )}
        <div className="scroll">
          {!entries.length ? (
            <motion.section
              initial={{ opacity: 0, y: 6 }}
              animate={{ opacity: 1, y: 0 }}
              className="welcome"
            >
              <Genie />
              <h1>
                What are you <em>craving?</em>
              </h1>
              <p>Tell me your taste, budget, or mood. I’ll find a match.</p>
              <div className="cards">
                {cards.map(([title, pic, idea]) => (
                  <button
                    key={title}
                    onClick={() => {
                      write(idea);
                      input.current?.focus();
                    }}
                  >
                    <img src={"/" + pic + ".webp"} alt="" />
                    <span>
                      {title}
                      <ArrowUpRight size={16} />
                    </span>
                  </button>
                ))}
              </div>
              <div className="ideas">
                {hasDelivery && (
                  <button className="chip" onClick={() => send("Show my usual")}>
                    <ReceiptText />
                    My usual
                  </button>
                )}
                <button
                  className="chip"
                  onClick={() => write("Find me a meal under ₹200")}
                >
                  <Wallet />
                  Under ₹200
                </button>
                <button
                  className="chip"
                  onClick={() =>
                    write("Show me meals that arrive in 30 minutes")
                  }
                >
                  <Clock3 />
                  Under 30 min
                </button>
                <button
                  className="chip"
                  onClick={() =>
                    write("Show me the highest rated vegetarian dishes")
                  }
                >
                  <Star />
                  Top rated
                </button>
              </div>
            </motion.section>
          ) : (
            <div className="feed">
              {entries.map((e, i) => (
                <Bubble
                  key={i}
                  entry={e}
                  active={
                    !busy &&
                    i === entries.length - 1 &&
                    e.result?.turn_id === turn
                  }
                  send={send}
                  order={orders.find(
                    (o) => o.order_id === e.result?.order?.order_id,
                  )}
                />
              ))}
              <div ref={bottom} />
            </div>
          )}
        </div>
        <footer>
          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              void send(draft);
            }}
          >
            <textarea
              rows={1}
              maxLength={2000}
              aria-label="Message Genie"
              ref={input}
              value={draft}
              placeholder={
                voice ? "Listening…" : "Ask Genie for anything delicious…"
              }
              onChange={(e) => write(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  !e.shiftKey &&
                  !e.nativeEvent.isComposing
                ) {
                  e.preventDefault();
                  void send(draft);
                }
              }}
            />
            {SpeechAPI && (
              <button
                type="button"
                className={"icon " + (voice ? "accent" : "")}
                aria-label="Dictate message"
                onClick={speak}
              >
                <Mic />
              </button>
            )}
            <button
              className="send"
              aria-label="Send"
              disabled={busy || !draft.trim()}
            >
              {busy ? <LoaderCircle className="animate-spin" /> : <ArrowUp />}
            </button>
          </form>
          <small>Genie is an AI assistant. Orders are simulated.</small>
        </footer>
      </main>
      <section className="right">
        <header>
          <ShoppingBag />
          <b>Your cart</b>
          <span className="count">{count}</span>
        </header>
        {basket}
      </section>
      {page && (
        <Modal title={titles[page]} close={() => open(null)}>
          {page === "nav" ? (
            nav
          ) : page === "cart" ? (
            basket
          ) : page === "help" ? (
            <div className="space-y-4">
              <p>
                Describe a meal, delivery time or budget. Genie checks the menu
                against your food preferences.
              </p>
              <p>
                Review ingredients and listed allergens before confirming.
                Orders above ₹2,000 require two approvals. All orders are
                simulated.
              </p>
              <p>
                Chats share your cart, diet, exclusions and spending limit.
                With an empty cart, choose “Reset chat limits” or type “reset chat
                restrictions” to clear chat limits. Your saved preferences still apply.
              </p>
              <p>
                Recent messages stay in this tab for
                this session. Food photos are illustrative.
              </p>
            </div>
          ) : page === "orders" ? (
            <div className="space-y-4">
              {hasDelivery && (
                <div className="flex flex-wrap gap-2">
                  <button className="chip" disabled={busy}
                    onClick={() => send("What did I order last time?")}>
                    Last delivery
                  </button>
                  <button className="chip" disabled={busy}
                    onClick={() => send("Order my usual")}>
                    Review my usual
                  </button>
                  <button className="chip" disabled={busy}
                    onClick={() => send("Repeat my last order")}>
                    Review last delivery
                  </button>
                </div>
              )}
              {orders.length ? (
                orders.map((o) => (
                  <div key={o.order_id}>
                    <Delivery order={o} />
                    {o.can_cancel && (
                      <button
                        className="link mt-2"
                        onClick={async () => {
                          if (
                            !window.confirm(
                              "Cancel the simulated order from " +
                                o.restaurant_name +
                                "?",
                            )
                          )
                            return;
                          try {
                            await api(
                              "/orders/" + o.order_id + "/cancel",
                              token,
                              {},
                            );
                          } catch (e) {
                            fail((e as Error).message);
                            open(null);
                          }
                          reconnect((n) => n + 1);
                        }}
                      >
                        Cancel order
                      </button>
                    )}
                  </div>
                ))
              ) : (
                <p>No orders yet. Confirm a cart to see your order here.</p>
              )}
            </div>
          ) : (
            <AccountForm
              key={page}
              page={page}
              account={account}
              switchTo={open}
              save={changeAccount}
            />
          )}
        </Modal>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(<App />);
