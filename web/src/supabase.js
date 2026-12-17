// One Supabase client for the whole app (database + Realtime relay).
// URL and publishable key come from env vars (VITE_SUPABASE_URL,
// VITE_SUPABASE_PUBLISHABLE_KEY) set in Vercel / web/.env.local.
import { createClient } from "@supabase/supabase-js";

const url = import.meta.env.VITE_SUPABASE_URL;
const key = import.meta.env.VITE_SUPABASE_PUBLISHABLE_KEY;

// Each browser gets a random secret "device key". Rows in the database are
// only visible to the browser that holds the key (RLS checks the
// x-device-key header, see supabase/migrations).
function deviceKey() {
  let k = localStorage.getItem("glove.deviceKey");
  if (!k || k.length < 32) {
    const bytes = crypto.getRandomValues(new Uint8Array(24));
    k = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    localStorage.setItem("glove.deviceKey", k);
  }
  return k;
}

export const configured = Boolean(url && key);
export const DEVICE_KEY = deviceKey();

export const supabase = configured
  ? createClient(url, key, {
      auth: { persistSession: false, autoRefreshToken: false },
      global: { headers: { "x-device-key": DEVICE_KEY } },
      realtime: { params: { eventsPerSecond: 50 } },
    })
  : null;
