"""Localhost-only web interface for configuring AI Slop Delivery and managing the card vault."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import AppConfig, load_config, save_encrypted_config
from .ledger import SubscriptionLedger
from .models import VirtualCard
from .rotation import ROTATION_SCHEDULE, pick_next_eligible_vendor
from .vault import CardVault, VaultError


def _toml_str(val: str) -> str:
    escaped = val.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _toml_list(items: list[str]) -> str:
    return "[" + ", ".join(_toml_str(x) for x in items) + "]"


def write_config_toml(config_path: Path, cfg: AppConfig) -> None:
    """Serialize AppConfig back to config.toml cleanly."""
    lines = [
        "# AI Slop Delivery local configuration (gitignored)",
        "",
        "[user]",
        f"base_email = {_toml_str(cfg.user.base_email)}",
        f"alias_prefix = {_toml_str(cfg.user.alias_prefix)}",
        f"full_name = {_toml_str(cfg.user.full_name)}",
        f"phone = {_toml_str(cfg.user.phone)}",
        "",
        "[address]",
        f"street = {_toml_str(cfg.address.street)}",
        f"unit = {_toml_str(cfg.address.unit)}",
        f"city = {_toml_str(cfg.address.city)}",
        f"state = {_toml_str(cfg.address.state)}",
        f"zip_code = {_toml_str(cfg.address.zip_code)}",
        "",
        "[dietary]",
        f"min_protein_g = {cfg.dietary.min_protein_g}",
        f"excluded_ingredients = {_toml_list(cfg.dietary.excluded_ingredients)}",
        f"default_meals = {cfg.dietary.default_meals}",
        f"prefer_ready_to_eat = {'true' if cfg.dietary.prefer_ready_to_eat else 'false'}",
        "",
        "[guardrails]",
        f"cooldown_days = {cfg.guardrails.cooldown_days}",
        f"parent_spacing_days = {cfg.guardrails.parent_spacing_days}",
        f"low_stock_card_threshold = {cfg.guardrails.low_stock_card_threshold}",
        f"default_card_cap_usd = {cfg.guardrails.default_card_cap_usd}",
        f"local_kitchen_card_cap_usd = {cfg.guardrails.local_kitchen_card_cap_usd}",
        f"winback_min_discount_pct = {cfg.guardrails.winback_min_discount_pct}",
        "",
        "[vault]",
        f"backend = {_toml_str(cfg.vault.backend)}",
        f"vault_path = {_toml_str(cfg.vault.vault_path)}",
        f"age_recipient = {_toml_str(cfg.vault.age_recipient)}",
        f"age_identity = {_toml_str(cfg.vault.age_identity)}",
        f"gpg_recipient = {_toml_str(cfg.vault.gpg_recipient)}",
        "",
        "[imap]",
        f"host = {_toml_str(cfg.imap.host)}",
        f"port = {cfg.imap.port}",
        f"username = {_toml_str(cfg.imap.username)}",
        f"password_env = {_toml_str(cfg.imap.password_env)}",
        f"mailbox = {_toml_str(cfg.imap.mailbox)}",
        "",
        "[notifications]",
        f"slack_webhook_url = {_toml_str(cfg.notifications.slack_webhook_url)}",
        f"telegram_bot_token = {_toml_str(cfg.notifications.telegram_bot_token)}",
        f"telegram_chat_id = {_toml_str(cfg.notifications.telegram_chat_id)}",
        f"desktop_alert = {'true' if cfg.notifications.desktop_alert else 'false'}",
        "",
        "[browser]",
        f"profile_dir = {_toml_str(cfg.browser.profile_dir)}",
        f"headless = {'true' if cfg.browser.headless else 'false'}",
        f"slow_mo_ms = {cfg.browser.slow_mo_ms}",
        "",
    ]
    config_path.write_text("\n".join(lines), encoding="utf-8")


def _set_user_env_var(name: str, value: str) -> None:
    os.environ[name] = value
    if sys.platform == "win32":
        subprocess.run(["setx", name, value], capture_output=True, check=False)


_HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>AI Slop Delivery — Setup</title>
<style>
  :root { --bg:#0f172a; --card:#1e293b; --border:#334155; --text:#f1f5f9; --muted:#94a3b8; --accent:#38bdf8; --ok:#22c55e; --err:#ef4444; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: system-ui, -apple-system, sans-serif; background:var(--bg); color:var(--text); padding:24px; }
  .wrap { max-width:960px; margin:0 auto; }
  h1 { margin:0 0 6px; font-size:1.6rem; }
  .sub { color:var(--muted); margin:0 0 20px; font-size:.95rem; }
  .grid { display:grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap:16px; }
  .card { background:var(--card); border:1px solid var(--border); border-radius:10px; padding:18px; margin-bottom:16px; }
  .card h2 { margin:0 0 12px; font-size:1.1rem; color:var(--accent); }
  label { display:block; font-size:.82rem; color:var(--muted); margin:10px 0 4px; }
  input[type=text], input[type=email], input[type=number], input[type=password], select {
    width:100%; padding:8px 10px; border-radius:6px; border:1px solid var(--border);
    background:#0f172a; color:var(--text); font-size:.92rem;
  }
  .row { display:flex; gap:10px; }
  .row > div { flex:1; }
  .chk { display:flex; align-items:center; gap:8px; margin-top:12px; font-size:.9rem; }
  button {
    background:var(--accent); color:#0f172a; border:none; border-radius:6px;
    padding:10px 16px; font-weight:600; cursor:pointer; margin-top:14px;
  }
  button:hover { opacity:.9; }
  .msg { margin-top:10px; font-size:.9rem; }
  .ok { color:var(--ok); }
  .err { color:var(--err); }
  table { width:100%; border-collapse:collapse; font-size:.88rem; margin-top:10px; }
  th, td { text-align:left; padding:7px 8px; border-bottom:1px solid var(--border); }
  th { color:var(--muted); font-weight:600; }
  .pill { display:inline-block; padding:2px 8px; border-radius:999px; font-size:.78rem; background:#0f172a; border:1px solid var(--border); }
</style>
</head>
<body>
<div class="wrap">
  <h1>AI Slop Delivery — Local Setup</h1>
  <p class="sub">Everything stays encrypted on your machine: settings encrypt to <code>data/config.enc</code> and cards encrypt to <code>data/cards_vault.json.enc</code>.</p>

  <div class="card" id="status-card">
    <h2>Status &amp; Next Eligible Brand</h2>
    <div id="status-summary">Loading...</div>
  </div>

  <form id="cfg-form">
    <div class="grid">
      <div class="card">
        <h2>User &amp; Email Alias</h2>
        <div class="row">
          <div><label>Base Email</label><input type="email" id="base_email" required /></div>
          <div><label>Alias Prefix (e.g. meals-)</label><input type="text" id="alias_prefix" placeholder="meals-" /></div>
        </div>
        <label>Full Name</label>
        <input type="text" id="full_name" />
        <label>Phone</label>
        <input type="text" id="phone" />
      </div>

      <div class="card">
        <h2>Shipping Address</h2>
        <label>Street</label>
        <input type="text" id="street" />
        <div class="row">
          <div><label>Unit / Apt</label><input type="text" id="unit" /></div>
          <div><label>City</label><input type="text" id="city" /></div>
        </div>
        <div class="row">
          <div><label>State</label><input type="text" id="state" /></div>
          <div><label>ZIP Code</label><input type="text" id="zip_code" /></div>
        </div>
      </div>

      <div class="card">
        <h2>Pricing &amp; Dietary Rules</h2>
        <div class="row">
          <div>
            <label>Optimization Goal</label>
            <select id="optimization_mode">
              <option value="lowest_price_per_meal">Optimum Pricing (Lowest $/meal)</option>
              <option value="min_protein">High Protein / Fixed Box Size</option>
            </select>
          </div>
          <div><label>Target Max $/Meal ($)</label><input type="number" step="0.25" id="max_cost_per_meal_usd" /></div>
        </div>
        <div class="row">
          <div><label>Min Protein (g, optional)</label><input type="number" id="min_protein_g" placeholder="Optional" /></div>
          <div><label>Meals per Box (optional)</label><input type="number" id="default_meals" placeholder="Auto / Best Promo" /></div>
        </div>
        <label>Excluded Ingredients (comma-separated)</label>
        <input type="text" id="excluded_ingredients" />
        <label class="chk"><input type="checkbox" id="prefer_ready_to_eat" /> Prefer Ready-to-Eat meals</label>
      </div>

      <div class="card">
        <h2>Inbox Watchdog &amp; Alerts</h2>
        <div class="row">
          <div><label>IMAP Host</label><input type="text" id="imap_host" placeholder="imap.gmail.com" /></div>
          <div><label>IMAP Folder / Label</label><input type="text" id="imap_mailbox" placeholder="MealBoxes" /></div>
        </div>
        <label>IMAP Username</label>
        <input type="email" id="imap_username" />
        <label>App Password (encrypted in data/config.enc)</label>
        <input type="password" id="imap_password" placeholder="Leave blank to keep existing" />
        <label>Slack Webhook URL (optional)</label>
        <input type="text" id="slack_webhook_url" />
        <div class="row">
          <div><label>Telegram Bot Token</label><input type="text" id="telegram_bot_token" /></div>
          <div><label>Telegram Chat ID</label><input type="text" id="telegram_chat_id" /></div>
        </div>
        <label class="chk"><input type="checkbox" id="desktop_alert" /> Windows Desktop Alerts</label>
      </div>
    </div>
    <button type="submit">Save Settings</button>
    <div id="cfg-msg" class="msg"></div>
  </form>

  <div class="card" style="margin-top:20px;">
    <h2>Encrypted Virtual Card Pool</h2>
    <form id="card-form">
      <div class="row">
        <div><label>Card ID</label><input type="text" id="card_id" placeholder="priv_01" required /></div>
        <div><label>Card Number</label><input type="password" id="card_number" placeholder="16 digits" required /></div>
        <div><label>Exp (MM/YY)</label><input type="text" id="card_exp" placeholder="08/29" required /></div>
        <div><label>CVV</label><input type="password" id="card_cvv" placeholder="419" required /></div>
        <div><label>Cap ($)</label><input type="number" step="0.01" id="card_limit" value="55.00" required /></div>
      </div>
      <button type="submit">Add Card to Encrypted Vault</button>
      <div id="card-msg" class="msg"></div>
    </form>
    <table>
      <thead><tr><th>ID</th><th>Number</th><th>Exp</th><th>Cap</th><th>Status</th><th>Vendor</th></tr></thead>
      <tbody id="cards-body"></tbody>
    </table>
  </div>
</div>

<script>
async function loadState() {
  const res = await fetch('/api/state');
  const data = await res.json();
  const c = data.config;
  document.getElementById('base_email').value = c.user.base_email || '';
  document.getElementById('alias_prefix').value = c.user.alias_prefix ?? 'meals-';
  document.getElementById('full_name').value = c.user.full_name || '';
  document.getElementById('phone').value = c.user.phone || '';
  document.getElementById('street').value = c.address.street || '';
  document.getElementById('unit').value = c.address.unit || '';
  document.getElementById('city').value = c.address.city || '';
  document.getElementById('state').value = c.address.state || '';
  document.getElementById('zip_code').value = c.address.zip_code || '';
  document.getElementById('optimization_mode').value = c.dietary.optimization_mode || 'lowest_price_per_meal';
  document.getElementById('max_cost_per_meal_usd').value = c.dietary.max_cost_per_meal_usd ?? 6.0;
  document.getElementById('min_protein_g').value = c.dietary.min_protein_g ?? '';
  document.getElementById('default_meals').value = c.dietary.default_meals ?? '';
  document.getElementById('excluded_ingredients').value = (c.dietary.excluded_ingredients || []).join(', ');
  document.getElementById('prefer_ready_to_eat').checked = !!c.dietary.prefer_ready_to_eat;
  document.getElementById('imap_host').value = c.imap.host || 'imap.gmail.com';
  document.getElementById('imap_mailbox').value = c.imap.mailbox || 'INBOX';
  document.getElementById('imap_username').value = c.imap.username || '';
  document.getElementById('slack_webhook_url').value = c.notifications.slack_webhook_url || '';
  document.getElementById('telegram_bot_token').value = c.notifications.telegram_bot_token || '';
  document.getElementById('telegram_chat_id').value = c.notifications.telegram_chat_id || '';
  document.getElementById('desktop_alert').checked = !!c.notifications.desktop_alert;

  const s = data.status;
  document.getElementById('status-summary').innerHTML =
    `<span class="pill">Available Cards: <strong>${s.available_cards}</strong></span> ` +
    `<span class="pill">IMAP Password Set: <strong>${s.imap_password_set ? 'Yes' : 'No'}</strong></span> ` +
    `<span class="pill">Next Brand: <strong>${s.next_vendor || 'None'}</strong></span>`;

  const tbody = document.getElementById('cards-body');
  tbody.innerHTML = data.cards.map(card =>
    `<tr><td>${card.id}</td><td>${card.masked}</td><td>${card.exp}</td><td>$${card.limit_usd.toFixed(2)}</td><td>${card.status}</td><td>${card.assigned_vendor || '-'}</td></tr>`
  ).join('') || '<tr><td colspan="6" style="color:var(--muted)">No cards in vault yet.</td></tr>';
}

document.getElementById('cfg-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const payload = {
    user: {
      base_email: document.getElementById('base_email').value.trim(),
      alias_prefix: document.getElementById('alias_prefix').value.trim(),
      full_name: document.getElementById('full_name').value.trim(),
      phone: document.getElementById('phone').value.trim(),
    },
    address: {
      street: document.getElementById('street').value.trim(),
      unit: document.getElementById('unit').value.trim(),
      city: document.getElementById('city').value.trim(),
      state: document.getElementById('state').value.trim(),
      zip_code: document.getElementById('zip_code').value.trim(),
    },
    dietary: {
      optimization_mode: document.getElementById('optimization_mode').value,
      max_cost_per_meal_usd: Number(document.getElementById('max_cost_per_meal_usd').value) || 6.0,
      min_protein_g: document.getElementById('min_protein_g').value ? Number(document.getElementById('min_protein_g').value) : null,
      default_meals: document.getElementById('default_meals').value ? Number(document.getElementById('default_meals').value) : null,
      excluded_ingredients: document.getElementById('excluded_ingredients').value.split(',').map(s => s.trim()).filter(Boolean),
      prefer_ready_to_eat: document.getElementById('prefer_ready_to_eat').checked,
    },
    imap_host: document.getElementById('imap_host').value.trim() || 'imap.gmail.com',
    imap_mailbox: document.getElementById('imap_mailbox').value.trim() || 'INBOX',
    imap_username: document.getElementById('imap_username').value.trim(),
    imap_password: document.getElementById('imap_password').value,
    notifications: {
      slack_webhook_url: document.getElementById('slack_webhook_url').value.trim(),
      telegram_bot_token: document.getElementById('telegram_bot_token').value.trim(),
      telegram_chat_id: document.getElementById('telegram_chat_id').value.trim(),
      desktop_alert: document.getElementById('desktop_alert').checked,
    }
  };
  const res = await fetch('/api/config', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) });
  const out = await res.json();
  const el = document.getElementById('cfg-msg');
  el.className = 'msg ' + (res.ok ? 'ok' : 'err');
  el.textContent = out.message || out.error;
  document.getElementById('imap_password').value = '';
  if (res.ok) loadState();
});

document.getElementById('card-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const payload = {
    id: document.getElementById('card_id').value.trim(),
    number: document.getElementById('card_number').value.trim(),
    exp: document.getElementById('card_exp').value.trim(),
    cvv: document.getElementById('card_cvv').value.trim(),
    limit_usd: Number(document.getElementById('card_limit').value) || 55.0,
  };
  const res = await fetch('/api/vault/add', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(payload) });
  const out = await res.json();
  const el = document.getElementById('card-msg');
  el.className = 'msg ' + (res.ok ? 'ok' : 'err');
  el.textContent = out.message || out.error;
  if (res.ok) {
    document.getElementById('card-form').reset();
    document.getElementById('card_limit').value = '55.00';
    loadState();
  }
});

loadState();
</script>
</body>
</html>
"""


def _build_state_payload(config_path: Path) -> dict[str, Any]:
    cfg = load_config(config_path)
    ledger = SubscriptionLedger(cfg.resolved_db_path)
    vault = CardVault(cfg.resolved_vault_path, cfg.vault)
    vault_data = vault.load()
    nxt = pick_next_eligible_vendor(ledger, cfg.guardrails.parent_spacing_days)
    next_str = f"Week {nxt[0].week}: {nxt[0].vendor_name}" if nxt else None

    return {
        "config": {
            "user": cfg.user.model_dump(),
            "address": cfg.address.model_dump(),
            "dietary": cfg.dietary.model_dump(),
            "imap": {
                "host": cfg.imap.host,
                "mailbox": cfg.imap.mailbox,
                "username": cfg.imap.username,
            },
            "notifications": cfg.notifications.model_dump(),
        },
        "status": {
            "available_cards": len(vault.available_cards()),
            "imap_password_set": bool(cfg.imap.password or os.environ.get(cfg.imap.password_env)),
            "next_vendor": next_str,
            "rotation_count": len(ROTATION_SCHEDULE),
        },
        "cards": [
            {
                "id": c.id,
                "masked": c.masked_number(),
                "exp": c.exp,
                "limit_usd": c.limit_usd,
                "status": c.status.value,
                "assigned_vendor": c.assigned_vendor,
            }
            for c in vault_data.cards
        ],
    }


def make_handler(config_path: Path) -> type[BaseHTTPRequestHandler]:
    class SetupHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, status: HTTPStatus, data: dict[str, Any]) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/":
                body = _HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if self.path == "/api/state":
                self._send_json(HTTPStatus.OK, _build_state_payload(config_path))
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length)
            try:
                payload = json.loads(raw.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON"})
                return

            if self.path == "/api/config":
                cfg = load_config(config_path)
                cfg.user = cfg.user.model_copy(update=payload.get("user", {}))
                cfg.address = cfg.address.model_copy(update=payload.get("address", {}))
                cfg.dietary = cfg.dietary.model_copy(update=payload.get("dietary", {}))
                cfg.imap.host = payload.get("imap_host", cfg.imap.host)
                cfg.imap.mailbox = payload.get("imap_mailbox", cfg.imap.mailbox)
                cfg.imap.username = payload.get("imap_username", cfg.imap.username)
                pw = payload.get("imap_password", "")
                if pw:
                    cfg.imap.password = pw
                cfg.notifications = cfg.notifications.model_copy(
                    update=payload.get("notifications", {})
                )
                enc_path = save_encrypted_config(cfg, config_path=config_path)
                self._send_json(HTTPStatus.OK, {"message": f"Encrypted and saved settings to {enc_path}."})
                return

            if self.path == "/api/vault/add":
                cfg = load_config(config_path)
                vault = CardVault(cfg.resolved_vault_path, cfg.vault)
                try:
                    card = VirtualCard.model_validate(payload)
                    vault.add_card(card)
                except (VaultError, ValueError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return
                self._send_json(
                    HTTPStatus.OK,
                    {"message": f"Encrypted and added {card.id} ({card.masked_number()})."},
                )
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    return SetupHandler


def run_ui(
    config_path: Path,
    host: str = "127.0.0.1",
    port: int = 8780,
    open_browser: bool = True,
) -> None:
    """Start the local setup web UI on 127.0.0.1."""
    server = ThreadingHTTPServer((host, port), make_handler(config_path))
    url = f"http://{host}:{port}"
    print(f"AI Slop Delivery Setup UI running at {url} (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped setup UI.")
    finally:
        server.server_close()
