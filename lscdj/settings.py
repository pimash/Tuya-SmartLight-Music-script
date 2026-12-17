"""Instellingen (instellingen.json) en de lampenlijst (lampen.json)."""
import json
import os
import secrets
import sys

SETTINGS = "instellingen.json"


def load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def save_settings(d):
    cur = load_settings()
    cur.update(d)
    tmp = SETTINGS + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cur, f, indent=2, ensure_ascii=False)
        os.replace(tmp, SETTINGS)          # in één keer: nooit een half geschreven bestand
        return True
    except Exception:
        return False


def web_token(cfg):
    """Geheime sleutel voor het dashboard (in de link). Wordt één keer gemaakt en onthouden."""
    tok = cfg.get("web_token")
    if not isinstance(tok, str) or len(tok) < 6:
        tok = secrets.token_urlsafe(6)
        save_settings({"web_token": tok})
    return tok


def load_lamps(path):
    if not os.path.exists(path):
        sys.exit(f"{path} niet gevonden. Draai eerst: python lsc_dj.py setup")
    try:
        with open(path, encoding="utf-8") as f:
            lamps = json.load(f)
    except ValueError as e:
        sys.exit(f"{path} is geen geldige JSON ({e}). Controleer komma's en aanhalingstekens.")
    lamps = [l for l in lamps if l.get("enabled", True)]
    if not lamps:
        sys.exit(f"Geen lampen ingeschakeld in {path}.")
    return lamps


def count_lamps(path, default=3):
    """Aantal ingeschakelde lampen (voor de analyse zonder lampen); standaard 3."""
    try:
        with open(path, encoding="utf-8") as f:
            n = sum(1 for l in json.load(f) if l.get("enabled", True))
        return n or default
    except Exception:
        return default
