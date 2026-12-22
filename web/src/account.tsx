import { useState } from "react";
import { api, diets, type Profile } from "./api";
import { Check } from "lucide-react";

export type Account = { token: string; email: string; profile: Profile };
export type Page =
  | "login"
  | "signup"
  | "preferences"
  | "orders"
  | "help"
  | "cart"
  | "nav"
  | null;
export async function guest(profile: Profile): Promise<Account> {
  const { token } = await api<{ token: string }>("/eval/token", "", profile);
  return { profile, email: "", token };
}

export function AccountForm({
  page,
  account,
  switchTo,
  save,
}: {
  page: Page;
  account: Account;
  switchTo: (p: Page) => void;
  save: (a: Account) => void;
}) {
  const [p, set] = useState(account.profile);
  const [error, fail] = useState("");
  const [waiting, wait] = useState(false);
  const edit = page === "preferences",
    signup = page === "signup";
  const locked = edit && !!account.email;
  async function submit(form: HTMLFormElement) {
    const data = new FormData(form);
    wait(true);
    fail("");
    try {
      if (edit) return save(await guest(p));
      const email = String(data.get("email")).trim();
      const info = {
        email,
        password: data.get("password"),
        ...(signup ? { profile: p } : {}),
      };
      const { token } = await api<{ token: string }>("/auth/" + page, "", info);
      save({ email, token, profile: await api<Profile>("/profile", token) });
    } catch (e) {
      fail((e as Error).message);
    } finally {
      wait(false);
    }
  }
  return (
    <form
      className="form space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        void submit(e.currentTarget);
      }}
    >
      {!edit && (
        <>
          <label>
            Email
            <input name="email" type="email" autoComplete="email" required />
          </label>
          <label>
            Password
            <input
              name="password"
              type="password"
              required
              minLength={8}
              maxLength={256}
              placeholder="At least 8 characters"
              autoComplete={signup ? "new-password" : "current-password"}
            />
          </label>
        </>
      )}
      {(edit || signup) && (
        <fieldset disabled={locked} className="space-y-4">
          <div className="grid grid-cols-2 gap-3">
            <label>
              City
              <select
                value={p.city}
                onChange={(e) => set({ ...p, city: e.target.value })}
              >
                {[
                  "Pune",
                  "Mumbai",
                  "Bengaluru",
                  "Hyderabad",
                  "Delhi",
                  "Chennai",
                ].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
            <label>
              Diet
              <select
                value={p.diet}
                onChange={(e) => set({ ...p, diet: e.target.value })}
              >
                {Object.entries(diets).map(([k, v]) => (
                  <option value={k} key={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label>
            Delivery address {edit && !locked ? "(optional)" : ""}
            <input
              value={p.address || ""}
              onChange={(e) => set({ ...p, address: e.target.value || null })}
              required={signup}
              maxLength={500}
            />
          </label>
          <label>
            Budget per order (₹)
            <input
              type="number"
              min={1}
              max={1000000}
              required
              value={p.budget || ""}
              onChange={(e) => set({ ...p, budget: Number(e.target.value) })}
            />
          </label>
          <span>Allergens to avoid</span>
          <div className="flex flex-wrap gap-2">
            {[
              "peanut",
              "tree_nut",
              "dairy",
              "soy",
              "gluten",
              "egg",
              "shellfish",
            ].map((x) => {
              const on = p.allergens.includes(x);
              return (
                <button
                  className="chip capitalize"
                  key={x}
                  type="button"
                  aria-pressed={on}
                  onClick={() =>
                    set({
                      ...p,
                      allergens: on
                        ? p.allergens.filter((a) => a !== x)
                        : [...p.allergens, x],
                    })
                  }
                >
                  {on && <Check size={14} />}
                  {x.replace("_", " ")}
                </button>
              );
            })}
          </div>
        </fieldset>
      )}
      {edit && (
        <p>
          {locked
            ? "Your saved account preferences apply to each order. You can add restrictions in chat."
            : account.token
              ? "Saving starts a fresh guest session. Your current guest cart, orders and chats will no longer be accessible."
              : "These settings apply to your guest session."}
        </p>
      )}
      {!edit && account.token && !account.email && (
        <p>
          Signing in replaces the current guest session, including its cart and
          history.
        </p>
      )}
      {error && <p role="alert">{error}</p>}
      {!locked && (
        <button className="primary w-full" disabled={waiting}>
          {waiting
            ? "Please wait…"
            : edit
              ? "Start guest session"
              : signup
                ? "Create account"
                : "Sign in"}
        </button>
      )}
      {!edit && (
        <button
          type="button"
          className="link w-full"
          onClick={() => switchTo(signup ? "login" : "signup")}
        >
          {signup
            ? "Already registered? Sign in"
            : "New to Twiggy? Create an account"}
        </button>
      )}
    </form>
  );
}
